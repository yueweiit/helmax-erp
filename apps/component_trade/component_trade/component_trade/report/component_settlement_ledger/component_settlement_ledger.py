import frappe
from frappe.utils import flt

from component_trade.report_context import active_company
from component_trade.settlement import require_finance


def execute(filters=None):
	require_finance()
	f = frappe._dict(filters or {})
	if f.source_type not in ("Sales Invoice", "Purchase Invoice") or not f.source_name:
		frappe.throw("请选择业务发票。")
	inv = frappe.get_doc(f.source_type, f.source_name, check_permission="read")
	active_company(inv.company)
	if inv.docstatus != 1:
		frappe.throw("请选择已提交的业务发票。")
	where = {
		"against_voucher_type": inv.doctype,
		"against_voucher_no": inv.name,
		"company": inv.company,
		"delinked": 0,
	}
	if f.report_date:
		where["posting_date"] = ["<=", f.report_date]
	rows = frappe.get_all(
		"Payment Ledger Entry",
		filters=where,
		fields=[
			"posting_date",
			"voucher_type",
			"voucher_no",
			"account",
			"party",
			"account_currency",
			"amount_in_account_currency",
			"amount",
		],
		order_by="posting_date asc,creation asc,name asc",
	)
	balance = base = 0
	for d in rows:
		balance += flt(d.amount_in_account_currency)
		base += flt(d.amount)
		d.balance = balance
		d.base_balance = base
		d.state = "已核销" if not flt(balance, 2) else ("未核销" if d.voucher_no == inv.name else "部分核销")
	fields = [
		("posting_date", "业务时间", "Date", 110),
		("voucher_type", "来源类型", "Link", 130),
		("voucher_no", "来源单号", "Dynamic Link", 150),
		("party", "往来单位", "Data", 125),
		("amount_in_account_currency", "原币变动", "Currency", 140),
		("balance", "原币余额", "Currency", 135),
		("base_balance", "本币余额", "Currency", 135),
		("state", "状态", "Data", 105),
		("account_currency", "往来币种", "Data", 90),
	]
	return [
		{
			"fieldname": k,
			"label": label,
			"fieldtype": typ,
			"width": w,
			"options": {"voucher_type": "DocType", "voucher_no": "voucher_type"}.get(k),
		}
		for k, label, typ, w in fields
	], rows
