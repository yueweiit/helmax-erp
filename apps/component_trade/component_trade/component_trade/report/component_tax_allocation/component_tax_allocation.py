import frappe

from component_trade.report_context import company_filters
from component_trade.tax import TAX


def execute(filters=None):
	f = company_filters(filters)
	where = {"company": f.company, "docstatus": 1}
	if f.direction:
		where["direction"] = f.direction
	names = frappe.get_list(TAX, filters=where, pluck="name", order_by="creation asc", limit=0)
	rows = []
	for name in names:
		doc = frappe.get_doc(TAX, name)
		for a in doc.allocations:
			rows.append(
				{
					"ticket": name,
					"number": doc.invoice_number,
					"kind": doc.invoice_status,
					"direction": doc.direction,
					"source": a.reference_name,
					"line": a.custom_component_source_line,
					"receipt": a.custom_component_receipt,
					"net": a.allocated_net_amount,
					"tax": a.allocated_tax_amount,
					"gross": a.allocated_gross_amount,
					"blue": doc.original_invoice,
					"remaining": doc.remaining_red_amount if doc.invoice_status == "蓝票" else None,
					"usage": doc.usage_status,
					"deduction": doc.deduction_status,
				}
			)
	fields = [
		("ticket", "税务票据", 150),
		("number", "票号", 145),
		("kind", "状态", 65),
		("source", "业务发票", 140),
		("receipt", "采购入库", 140),
		("net", "未税额", 98),
		("tax", "税额", 90),
		("gross", "价税合计", 105),
		("blue", "原蓝票", 145),
		("remaining", "可红冲", 110),
		("usage", "用途", 90),
		("deduction", "抵扣", 85),
	]
	return [
		{
			"fieldname": k,
			"label": label,
			"width": w,
			"fieldtype": "Currency"
			if k in ("net", "tax", "gross", "remaining")
			else ("Link" if k == "ticket" else "Data"),
			"options": TAX if k == "ticket" else None,
		}
		for k, label, w in fields
	], rows
