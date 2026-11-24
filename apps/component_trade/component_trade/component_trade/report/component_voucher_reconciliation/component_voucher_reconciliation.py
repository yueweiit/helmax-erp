import frappe
from frappe.utils import flt

from component_trade import finance
from component_trade.report_context import period_filters
from component_trade.settlement import require_finance


def execute(filters=None):
	require_finance()
	f = period_filters(filters)
	kinds = finance.SOURCES if not f.source_type else finance.SOURCES & {f.source_type}
	where = {
		"company": f.company,
		"posting_date": ["between", [f.from_date, f.to_date]],
		"custom_component_defer_gl": 1,
		"docstatus": ["in", [1, 2]],
	}
	data = []
	for dt in sorted(kinds):
		for name in frappe.get_all(dt, filters=where, pluck="name", order_by="posting_date asc,creation asc"):
			doc = frappe.get_doc(dt, name)
			criterion = {"source_doctype": dt, "source_name": name}
			vname = frappe.db.get_value(finance.VOUCHER, {**criterion, "source_event": "Posting"}, "name")
			cancel = frappe.db.get_value(
				finance.VOUCHER, {**criterion, "source_event": "Cancellation"}, "name"
			)
			v = frappe.get_doc(finance.VOUCHER, vname) if vname else None
			actual = finance.cn.get_gl_entries(dt, name)
			status = v.custom_component_review_state if v else "缺少凭证"
			if not v and (doc.docstatus == 2 or not finance.expected_entries(doc)):
				status = "无金额分录"
			if doc.docstatus == 2:
				status = "已冲销" if cancel else ("已作废" if not v or v.docstatus == 0 else "缺冲销凭证")
			elif v and v.docstatus == 1 and finance.entry_totals(v.entries) != finance.entry_totals(actual):
				status = "账证不符"
			elif (not v or v.docstatus == 0) and actual:
				status = "复核前已有总账"
			data.append(
				{
					"event": finance.event(doc),
					"dt": dt,
					"source": name,
					"voucher": vname,
					"number": v.statutory_number if v else None,
					"status": status,
					"amount": v.total_debit if v else 0,
					"debit": sum(flt(r["debit"]) for r in actual),
					"credit": sum(flt(r["credit"]) for r in actual),
					"cancel": cancel,
					"rows": len(actual),
				}
			)
	fields = [
		("event", "业务事件", 155),
		("source", "来源单据", 150),
		("voucher", "贸易凭证", 155),
		("number", "正式字号", 85),
		("status", "核对结果", 115),
		("amount", "凭证金额", 125),
		("debit", "总账借方", 125),
		("credit", "总账贷方", 125),
		("rows", "分录数", 70),
		("cancel", "冲销凭证", 155),
	]
	return [
		{
			"fieldname": k,
			"label": label,
			"width": w,
			"fieldtype": "Currency" if k in ("amount", "debit", "credit") else "Data",
		}
		for k, label, w in fields
	], data
