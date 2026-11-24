"""Exercise real finance decisions and anchor eight business events to their immutable sources."""

import os

import frappe
from component_trade import audit, finance
from component_trade.component_trade.report.component_voucher_reconciliation.component_voucher_reconciliation import (
	execute,
)
from component_trade.tests.ledger_fixtures import approve_voucher
from frappe.utils import get_first_day, today


def journal(tag, amount=29, posting_date=None):
	name = frappe.db.get_value("Journal Entry", {"user_remark": tag})
	if name:
		return frappe.get_doc("Journal Entry", name)
	company = "Component Trade Lab"
	return (
		frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"company": company,
				"posting_date": posting_date or today(),
				"user_remark": tag,
				"accounts": [
					{
						"account": "Print and Stationery - CTL",
						"debit_in_account_currency": amount,
						"cost_center": "Main - CTL",
					},
					{
						"account": "Creditors - CTL",
						"party_type": "Supplier",
						"party": "SGD00001",
						"credit_in_account_currency": amount,
					},
				],
			}
		)
		.insert()
		.submit()
	)


def seed():
	for v in frappe.get_all(
		finance.VOUCHER,
		filters={
			"company": "Component Trade Lab",
			"custom_component_review_state": ["in", ["待复核", "已复核"]],
		},
		fields=["source_doctype", "source_name"],
		order_by="creation",
	):
		approve_voucher(frappe.get_doc(v.source_doctype, v.source_name))
	doc = journal("M09 独立复核后冲销")
	v = frappe.db.get_value(finance.VOUCHER, {"source_key": f"Posting|Journal Entry|{doc.name}"})
	if doc.docstatus == 1:
		frappe.set_user("finance@ct.example")
		if frappe.db.get_value(finance.VOUCHER, v, "docstatus") == 0:
			finance.review(v, "核对原始凭据")
			finance.withdraw_review(v, "补充部门凭据")
			finance.review(v, "补证已齐")
			frappe.set_user("finance-b@ct.example")
			finance.post(v)
		frappe.set_user("finance-b@ct.example")
		audit.cancel_with_reason(doc.doctype, doc.name, "联调检验授权冲销")
		frappe.set_user("Administrator")
	result = finance.cn.process_cancellation_snapshot(doc.doctype, doc.name)
	assert result["status"] == "resolved", result
	rev = frappe.get_doc(finance.VOUCHER, result["voucher"])
	assert rev.reversal_of == v
	assert finance.entry_totals(rev.entries) == finance.entry_totals(finance.cn.reverse_voucher_entries(v))
	print("冲销", doc.name, v, rev.name, rev.statutory_number)
	rows = execute(
		{"company": "Component Trade Lab", "from_date": get_first_day(today()), "to_date": today()}
	)[1]
	for e in (
		"合格入库暂估",
		"采购到票转应付",
		"销售出库结转成本",
		"销售开票确认应收",
		"收款",
		"付款",
		"盘盈盘亏",
		"费用报销",
	):
		r = next(r for r in rows if r["event"] == e and r["status"] == "已过账")
		print(e, r["source"], r["voucher"], r["amount"], r["debit"], r["credit"])
		assert r["debit"] == r["credit"] == r["amount"]
	return rows


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	frappe.set_user("Administrator")
	try:
		seed()
		frappe.db.commit()
	finally:
		frappe.destroy()
