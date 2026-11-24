"""Local AR/AP, instalment payments, expense and bank matching evidence."""

import json
import os

import frappe
from component_trade.tests.ledger_fixtures import approve_voucher, ensure_bank, payment
from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import reconcile_vouchers
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice
from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_invoice
from frappe.utils import today


def seed(prefix="M07", sale_order="M05 Moving Average", receipt_order="M03 等于门槛"):
	company = "Component Trade Lab"
	account, bank = ensure_bank(company)
	order = frappe.db.get_value("Sales Order", {"po_no": sale_order})
	delivery = frappe.db.get_value(
		"Delivery Note Item", {"against_sales_order": order, "docstatus": 1}, "parent"
	)
	name = frappe.db.get_value(
		"Sales Invoice Item", {"delivery_note": delivery, "docstatus": 1, "qty": [">", 0]}, "parent"
	)
	si = frappe.get_doc("Sales Invoice", name) if name else make_sales_invoice(delivery).insert().submit()
	approve_voucher(si)
	for ref, value in [(f"{prefix} 收款一千", 1000), (f"{prefix} 收款余款", 1034)]:
		p = payment([si], [value], ref, account)
		print("收款", p.name, value, si.reload().outstanding_amount)
		tx = frappe.db.get_value("Bank Transaction", {"transaction_id": ref})
		if not tx:
			bt = frappe.get_doc(
				{
					"doctype": "Bank Transaction",
					"bank_account": bank,
					"date": today(),
					"deposit": value,
					"currency": "CNY",
					"transaction_id": ref,
					"description": ref,
				}
			).insert()
			bt.submit()
			reconcile_vouchers(
				bt.name,
				json.dumps([{"payment_doctype": "Payment Entry", "payment_name": p.name, "amount": value}]),
			)
	po = frappe.db.get_value("Purchase Order", {"custom_component_change_reason": receipt_order})
	accepted = frappe.get_all(
		"Component Goods Arrival",
		filters={"purchase_order": po, "docstatus": 1},
		pluck="receipt",
		order_by="creation",
	)
	pis = []
	for receipt, qty in zip(accepted, [25, 10], strict=True):
		ref = f"{prefix} 部分到票 " + receipt
		existing = frappe.db.get_value("Purchase Invoice", {"bill_no": ref})
		if not existing:
			pi = make_purchase_invoice(receipt)
			pi.bill_no = ref
			pi.bill_date = today()
			pi.items[0].qty = qty
			pi.insert().submit()
		else:
			pi = frappe.get_doc("Purchase Invoice", existing)
		approve_voucher(pi)
		pis.append(pi.reload())
	p = payment(pis, [282.5, 113], f"{prefix} 合并付款", account)
	print("合并付款", p.name, p.paid_amount, [(r.reference_name, r.allocated_amount) for r in p.references])
	exp = frappe.db.get_value("Component Expense Request", {"expense_type": f"{prefix} 办公耗材"})
	if not exp:
		doc = frappe.get_doc(
			{
				"doctype": "Component Expense Request",
				"company": company,
				"expense_type": f"{prefix} 办公耗材",
				"department": "Accounts - CTL",
				"cost_center": "Main - CTL",
				"bearer": "财务部",
				"amount": 80,
				"expense_account": "Print and Stationery - CTL",
				"payment_account": account,
				"remarks": "打印结算凭证所用耗材",
			}
		).insert()
		doc.submit()
		exp = doc.name
	je = frappe.get_doc(
		"Journal Entry", frappe.db.get_value("Component Expense Request", exp, "journal_entry")
	)
	v = approve_voucher(je)
	tag = f"{prefix} 在途手续费"
	if not frappe.db.exists("Bank Transaction", {"transaction_id": tag}):
		frappe.get_doc(
			{
				"doctype": "Bank Transaction",
				"bank_account": bank,
				"date": today(),
				"withdrawal": 12,
				"currency": "CNY",
				"transaction_id": tag,
				"description": "测试银行手续费",
				"custom_component_unmatched_reason": "银行已扣款，待取得费用凭据",
			}
		).insert().submit()
	print("费用与会计凭证", exp, je.name, v)


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	try:
		frappe.set_user("Administrator")
		seed()
		frappe.db.commit()
	finally:
		frappe.destroy()
