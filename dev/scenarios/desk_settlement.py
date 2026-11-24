"""Local persisted sale used by the two-person browser posting check."""

import importlib
import json
import os
import re
import sys

import frappe
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice

sys.path.insert(0, "/workspace/scenarios")
flow = importlib.import_module("acceptance")


def prepare(index, tag):
	if index not in (1, 2) or not re.fullmatch(r"DESK-[A-Z0-9-]{1,30}", tag):
		raise ValueError("需要收款序号 1 或 2 及 DESK- 开头的演示样单标识。")
	stock = flow.stock
	code = flow.imports.trade_item(tag, "桌面跨岗验收芯片")
	for price in (10, 14):
		receipt = stock.stock_in(code, 100, price, f"{tag} Moving Average {price}")
		flow.check_voucher(receipt)
		frappe.db.commit()
	order = flow.inquiry(code, tag=tag)
	if not order.per_delivered:
		flow.from_pick(order)
	shipment = frappe.get_value(
		"Delivery Note Item", {"so_detail": order.items[0].name, "docstatus": 1}, "parent"
	)
	doc = frappe.get_doc("Delivery Note", shipment)
	flow.check_voucher(doc)
	cost = -sum(
		row[0]
		for row in frappe.db.sql(
			"select stock_value_difference from `tabStock Ledger Entry` where voucher_no=%s and is_cancelled=0",
			shipment,
		)
	)
	assert round(cost, 2) == 1440
	existing = frappe.get_value("Sales Invoice Item", {"delivery_note": shipment, "docstatus": 1}, "parent")
	invoice = (
		frappe.get_doc("Sales Invoice", existing)
		if existing
		else make_sales_invoice(shipment).insert().submit()
	)
	flow.check_voucher(invoice)
	assert invoice.grand_total == 2034
	frappe.db.commit()
	bank, _ = flow.ensure_bank(stock.COMPANY)
	value = (1000, 1034)[index - 1]
	ref = f"{tag}-P{index}"
	if not frappe.db.exists("Payment Entry", {"reference_no": ref}):
		assert invoice.reload().outstanding_amount == (2034 if index == 1 else 1034)
	pe = flow.payment([invoice.reload()], [value], ref, bank, post=False)
	voucher = frappe.get_doc(flow.finance.VOUCHER, {"source_key": f"Posting|Payment Entry|{pe.name}"})
	frappe.db.commit()
	return dict(
		invoice=invoice.name,
		amount=value,
		balance=invoice.reload().outstanding_amount,
		order=order.name,
		shipment=shipment,
		cost=cost,
		payment=pe.name,
		voucher=voucher.name,
		state=voucher.custom_component_review_state,
	)


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	try:
		frappe.set_user("Administrator")
		print("DESK_RESULT", json.dumps(prepare(int(sys.argv[1]), sys.argv[2]), ensure_ascii=False))
	finally:
		frappe.destroy()
