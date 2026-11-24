"""Replay the original November trade chain and October closing on the isolated development site."""

import importlib
import json
import os
import sys
import time

import frappe
from component_trade import closing, finance, tax
from component_trade.tests.ledger_fixtures import ensure_bank, payment
from erpnext.crm.doctype.opportunity.opportunity import make_quotation
from erpnext.selling.doctype.quotation.quotation import make_sales_order
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice
from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_invoice
from frappe.utils import add_days, today

sys.path.insert(0, "/workspace/scenarios")
stock = importlib.import_module("05_inventory")
imports = importlib.import_module("12_customs")
invoices = importlib.import_module("08_tax")
period = importlib.import_module("10_closing")
TAG = "UAT-202611-R2"
CUSTOMER = "CGD00001"


def check_voucher(source):
	key = f"Posting|{source.doctype}|{source.name}"
	v = frappe.get_doc(finance.VOUCHER, {"source_key": key})
	if not v.docstatus:
		assert not finance.cn.get_gl_entries(source.doctype, source.name)
		frappe.set_user("finance@ct.example")
		finance.review(v.name, "总验收核对原单税额、金额和辅助核算")
		assert not finance.cn.get_gl_entries(source.doctype, source.name)
		frappe.set_user("finance-b@ct.example")
		finance.post(v.name)
		finance.post(v.name)
	frappe.set_user("Administrator")
	v.reload()
	rows = finance.cn.get_gl_entries(source.doctype, source.name)
	debit, credit = (round(sum(r.get(key) or 0 for r in rows), 2) for key in ("debit", "credit"))
	assert debit == credit > 0 and v.custom_component_review_state == "已过账"
	print(
		"凭证", source.doctype, source.name, v.name, v.statutory_number, len(rows), debit, credit, flush=True
	)
	return v.name


def inquiry(code, tag=TAG):
	frappe.set_user("sales-a@ct.example")
	name = frappe.db.get_value("Opportunity Item", {"item_code": code}, "parent")
	line = importlib.import_module("06_sales").order_item(code, 120, 15)
	if not name:
		doc = frappe.get_doc(
			{
				"doctype": "Opportunity",
				"opportunity_from": "Customer",
				"party_name": CUSTOMER,
				"company": stock.COMPANY,
				"transaction_date": today(),
				"currency": "CNY",
				"conversion_rate": 1,
				"with_items": 1,
				"items": [line],
			}
		).insert()
		name = doc.name
		frappe.db.commit()
	frappe.set_user("sales-n@ct.example")
	assert not frappe.has_permission("Opportunity", "read", doc=frappe.get_doc("Opportunity", name))
	frappe.set_user("sales-a@ct.example")
	quote = frappe.db.get_value("Quotation", {"custom_component_inquiry_ref": name})
	if not quote:
		q = make_quotation(name)
		q.custom_component_inquiry_ref = name
		q.valid_till = add_days(today(), 14)
		q.items[0].update(line)
		q.insert()
		frappe.set_user("manager@ct.example")
		q.submit()
		quote = q.name
		frappe.db.commit()
	frappe.set_user("sales-a@ct.example")
	order = frappe.db.get_value("Sales Order", {"po_no": tag})
	if not order:
		so = make_sales_order(quote)
		so.po_no = tag
		so.delivery_date = so.items[0].delivery_date = add_days(today(), 2)
		so.insert()
		frappe.set_user("manager@ct.example")
		so.submit()
		order = so.name
		frappe.db.commit()
	frappe.set_user("Administrator")
	print("询价→报价→销售", name, quote, order, flush=True)
	return frappe.get_doc("Sales Order", order)


def from_pick(order):
	from erpnext.selling.doctype.sales_order.sales_order import create_pick_list
	from erpnext.stock.doctype.pick_list.pick_list import create_delivery_note

	name = frappe.db.get_value("Pick List Item", {"sales_order": order.name, "docstatus": 1}, "parent")
	if not name:
		frappe.set_user("sales-a@ct.example")
		pick = create_pick_list(order.name).insert()
		frappe.set_user("stock@ct.example")
		pick = frappe.get_doc(pick.doctype, pick.name)
		for row in pick.locations:
			row.picked_qty = row.stock_qty
		pick.submit()
		name = pick.name
	frappe.set_user("stock@ct.example")
	doc = create_delivery_note(name)
	doc.submit()
	assert all(r.against_pick_list == name for r in doc.items)
	assert frappe.db.get_value("Pick List", name, "status") == "Completed"
	frappe.set_user("Administrator")
	print("按发货申请出库", order.name, name, doc.name, flush=True)
	return doc


def dispatch_replay():
	# A distinct material keeps both earlier cost examples intact.
	tag = TAG + "-PICK"
	code = imports.trade_item(tag, "原生拣货转出库复验")
	for rate in (10, 14):
		check_voucher(stock.stock_in(code, 100, rate, f"{tag} Moving Average {rate}"))
		frappe.db.commit()
	order = stock.sales_order(code, 120, tag, stock.STORE)
	if not order.per_delivered:
		from_pick(order)
	result = stock.costs(code, "Moving Average", tag, order)
	assert (result.stock_value_difference, result.stock_value, result.qty_after_transaction) == (
		-1440,
		960,
		80,
	)
	delivered = frappe.db.get_value(
		"Delivery Note Item", {"so_detail": order.items[0].name, "docstatus": 1}, "parent"
	)
	dn = frappe.get_doc("Delivery Note", delivered)
	assert all(r.against_pick_list for r in dn.items)
	frappe.db.commit()
	sale = frappe.db.get_value("Sales Invoice Item", {"delivery_note": delivered, "docstatus": 1}, "parent")
	si = frappe.get_doc("Sales Invoice", sale) if sale else make_sales_invoice(delivered).insert().submit()
	check_voucher(si)
	bank, _ = ensure_bank(stock.COMPANY)
	for i, amount in enumerate((1000, 1034), 1):
		pe = payment([si.reload()], [amount], tag + " 收款" + str(i), bank, post=False)
		check_voucher(pe)
		frappe.db.commit()
	assert si.reload().outstanding_amount == 0
	print(
		"拣货闭环",
		code,
		order.name,
		dn.items[0].against_pick_list,
		dn.name,
		si.name,
		si.grand_total,
		si.outstanding_amount,
		flush=True,
	)


def business():
	bank, _ = ensure_bank(stock.COMPANY)
	for suffix, method, values in (("AVG", "Moving Average", (-1440, 960)), ("FIFO", "FIFO", (-1280, 1120))):
		code = imports.trade_item(TAG + "-" + suffix, "整体验收芯片 " + suffix, method)
		frappe.db.commit()
		receipts = []
		for rate in (10, 14):
			pr = stock.stock_in(code, 100, rate, f"{TAG} {method} {rate}")
			receipts.append(pr)
			print(
				"采购→入库",
				pr.items[0].purchase_order,
				pr.name,
				pr.items[0].batch_no,
				pr.base_net_total,
				flush=True,
			)
			check_voucher(pr)
			frappe.db.commit()
		so = inquiry(code) if suffix == "AVG" else stock.sales_order(code, 120, TAG + " FIFO", stock.STORE)
		if suffix == "AVG" and not so.reload().per_delivered:
			from_pick(so)
		result = stock.costs(code, method, TAG, so)
		assert (result.stock_value_difference, result.stock_value, result.qty_after_transaction) == (
			*values,
			80,
		)
		delivered = frappe.db.get_value(
			"Delivery Note Item", {"so_detail": so.items[0].name, "docstatus": 1}, "parent"
		)
		check_voucher(frappe.get_doc("Delivery Note", delivered))
		frappe.db.commit()
		if suffix == "FIFO":
			continue
		si_name = frappe.db.get_value(
			"Sales Invoice Item", {"delivery_note": delivered, "docstatus": 1}, "parent"
		)
		si = (
			frappe.get_doc("Sales Invoice", si_name)
			if si_name
			else make_sales_invoice(delivered).insert().submit()
		)
		check_voucher(si)
		assert (si.net_total, si.total_taxes_and_charges, si.grand_total) == (1800, 234, 2034)
		frappe.db.commit()
		number = TAG + "-BLUE"
		blue = frappe.db.get_value(tax.TAX, {"invoice_number": number})
		if not blue:
			blue = invoices.issue(tax.part_request(si.name), number).name
		assert frappe.db.get_value(tax.TAX, blue, "gross_amount") == 2034
		frappe.db.commit()
		for i, (amount, balance) in enumerate(((1000, 1034), (1034, 0)), 1):
			ref = TAG + f" 收款 {i}"
			replay = frappe.db.exists("Payment Entry", {"reference_no": ref, "docstatus": 1})
			pe = payment([si.reload()], [amount], ref, bank, post=False)
			check_voucher(pe)
			if not replay:
				assert si.reload().outstanding_amount == balance
			print("收款", si.name, blue, pe.name, amount, si.reload().outstanding_amount, flush=True)
			frappe.db.commit()
		assert si.reload().outstanding_amount == 0
		pi_name = frappe.db.get_value("Purchase Invoice", {"bill_no": TAG + " AP"})
		if pi_name:
			pi = frappe.get_doc("Purchase Invoice", pi_name)
		else:
			pi = make_purchase_invoice(receipts[0].name)
			pi.bill_no, pi.bill_date = TAG + " AP", today()
			pi.insert().submit()
		check_voucher(pi)
		assert pi.grand_total == 1130
		frappe.db.commit()
		out = payment([pi.reload()], [1130], TAG + " 付款", bank, post=False)
		check_voucher(out)
		assert pi.reload().outstanding_amount == 0
		print("采购到票→付款", pi.name, out.name, pi.grand_total, pi.outstanding_amount, flush=True)
		frappe.db.commit()


def branches():
	# Each prefix owns a separate set of documents. Replaying this file can resume
	# after an interruption without duplicating stock, receipts or disbursements.
	procurement = TAG + "-采购"
	print(
		"询价比价及分两批验收",
		importlib.import_module("04_purchasing").seed(procurement, procurement + " 采用百件报价"),
		flush=True,
	)
	frappe.db.commit()
	frappe.set_user("Administrator")
	importlib.import_module("06_sales").seed(TAG + "-缺货", TAG + "-GAP")
	frappe.db.commit()
	frappe.set_user("Administrator")
	settle = TAG + "-核销"
	code = imports.trade_item(TAG + "-BILL", "拆并票复验样件")
	stock.costs(code, "Moving Average", settle)
	settlement_order = settle + " Moving Average"
	importlib.import_module("07_settlement").seed(settle, settlement_order, procurement + " 采用百件报价")
	frappe.db.commit()
	frappe.set_user("Administrator")
	invoices.seed(TAG + "-票", settlement_order, settle)
	frappe.db.commit()
	frappe.set_user("Administrator")
	imports.seed(TAG + "-进口", TAG + "-IMP", TAG + "-DECL")
	frappe.set_user("Administrator")
	importlib.import_module("13_quality").seed(TAG + "-质量", TAG + "-QA")
	frappe.db.commit()


def reclose():
	why = f"{TAG} 整体验收复跑，按已复核的十月账重出报表"
	frappe.set_user("finance-b@ct.example")
	former = frappe.db.get_value(
		"Component Audit Event",
		{"reference_type": closing.RUN, "action": "反结账", "reason": why},
		"reference_name",
	)
	if not former:
		former = frappe.db.get_value(
			closing.RUN, {"company": period.CO, "from_date": period.START, "state": "已结账"}
		)
		assert former
		closing.reopen(former, why)
		frappe.db.commit()
	filters = {"company": period.CO, "from_date": period.START, "previous": former}
	name = frappe.db.get_value(closing.RUN, filters)
	if not name:
		name = (
			frappe.get_doc({"doctype": closing.RUN, "company": period.CO, "from_date": period.START})
			.insert()
			.name
		)
		frappe.db.commit()
	for _ in range(16):
		row = closing.advance(name)
		frappe.db.commit()
		print("月结", name, row, flush=True)
		if row == "已结账" or row["step"] == 7:
			break
		if row["pending"]:
			assert row["pending"] == ["等待原生损益结转完成"], row
			time.sleep(1)
	run = frappe.get_doc(closing.RUN, name)
	assert run.state == "已结账" and len(json.loads(run.results)) == 7
	assert sum(r.remaining for r in closing.accrual_balance(period.CO, run.to_date)) == 400
	snaps = frappe.get_all(
		"China Report Snapshot",
		filters={"closing_run": run.native_run},
		fields=["name", "statement_type", "data_json"],
	)
	assert len(snaps) == 4
	for snap in snaps:
		values = {r["row_code"]: r.get("amount") for r in json.loads(snap.data_json)["rows"]}
		if snap.statement_type == "Balance Sheet":
			assert [values[k] for k in ("TOTAL_ASSETS", "TOTAL_LIABILITIES", "OWNERS_EQUITY")] == [
				1000,
				1030,
				-30,
			]
		if snap.statement_type == "Cash Flow":
			assert values["NET_CASH_INCREASE"] == values["CASH_RECONCILIATION_DIFFERENCE"] == 0
		if snap.statement_type == "Profit and Loss":
			assert values["NET_PROFIT"] == -30
		print(
			"月报",
			former,
			name,
			run.native_run,
			snap.statement_type,
			snap.name,
			{
				k: v
				for k, v in values.items()
				if k
				in ("NET_PROFIT", "TOTAL_ASSETS", "TOTAL_LIABILITIES", "OWNERS_EQUITY", "NET_CASH_INCREASE")
			},
			flush=True,
		)
	frappe.set_user("Administrator")


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	try:
		frappe.set_user("Administrator")
		if frappe.local.site != "component-trade.localhost":
			raise RuntimeError("该验收数据仅用于本地联调站点")
		business()
		branches()
		dispatch_replay()
		reclose()
		importlib.import_module("11_reports").seed()
	finally:
		frappe.destroy()
