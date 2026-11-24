"""A sold child reel, a real physical return and two receipts against a partially accepted factory claim."""

import importlib
import os
import sys

import frappe
from component_trade import inventory, quality, tax
from component_trade.tests.ledger_fixtures import approve_voucher, current_cash_mapping
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice
from frappe.utils import today

sys.path.insert(0, "/workspace/scenarios")
physical = importlib.import_module("05_inventory")
selling = importlib.import_module("06_sales")
imp = importlib.import_module("12_customs")
billing = importlib.import_module("08_tax")
CO = physical.COMPANY
WH = physical.STORE
BAD = "A01 不合格 - CTL"


def seed(prefix="M13", item_prefix="CT13"):
	code = imp.trade_item(f"{item_prefix}-RETURN", "批次客诉联调芯片")
	pr = physical.stock_in(code, 50, 12, f"{prefix} 原厂批次")
	approve_voucher(pr)
	child = f"{item_prefix}-CHILD-25"
	batch = pr.items[0].batch_no
	inventory.split_reel(batch, WH, 25, child)
	so = physical.sales_order(code, 10, f"{prefix} 客诉售出10", WH)
	dn = selling.ship(so, 10, child, f"{prefix} 拆盘出库")
	approve_voucher(dn)
	i = frappe.db.get_value(
		"Sales Invoice Item", {"delivery_note": dn.name, "qty": [">", 0], "docstatus": 1}, "parent"
	)
	si = frappe.get_doc("Sales Invoice", i) if i else make_sales_invoice(dn.name).insert().submit()
	approve_voucher(si)
	frappe.db.commit()
	blue = frappe.db.get_value(tax.TAX, {"invoice_number": f"{prefix} 保修销项蓝票"})
	if not blue:
		blue = billing.issue(tax.part_request(si.name, 100), f"{prefix} 保修销项蓝票").name
	subject = f"{prefix} 拆盘来料批次不合格"
	name = frappe.db.get_value("Issue", {"subject": subject})
	if not name:
		frappe.set_user("sales-a@ct.example")
		name = (
			frappe.get_doc(
				{
					"doctype": "Issue",
					"subject": subject,
					"description": "来料焊接检查未通过，要求退回该批10件。",
					"company": CO,
					"customer": dn.customer,
					"custom_component_complaint": 1,
					"custom_component_delivery": dn.name,
					"custom_component_delivery_row": dn.items[0].name,
					"custom_component_lot": child,
					"custom_component_return_qty": 10,
					"custom_component_policy": "退货退款",
				}
			)
			.insert()
			.name
		)
	frappe.set_user("Administrator")
	quality.inspect(name, "原厂", "接受", "核对原批次及来料检测记录")
	frappe.db.commit()
	r = quality.receive(name, BAD)
	approve_voucher(frappe.get_doc("Delivery Note", r))
	c = quality.credit(name, si.name, blue)
	approve_voucher(frappe.get_doc("Sales Invoice", c))
	req = frappe.db.get_value("Issue", name, "custom_component_red_request")
	red = frappe.db.get_value(tax.TAX, {"invoice_number": f"{prefix} 原厂质量红字"})
	if not red:
		red = billing.issue(req, f"{prefix} 原厂质量红字").name
	d = quality.dispose(name, "报损", "Stock Adjustment - CTL")
	approve_voucher(frappe.get_doc("Stock Entry", d))
	frappe.db.commit()
	asset = frappe.db.get_value("Account", {"account_name": "原厂索赔应收款", "company": CO})
	if not asset:
		asset = (
			frappe.get_doc(
				{
					"doctype": "Account",
					"company": CO,
					"account_name": "原厂索赔应收款",
					"parent_account": "Current Assets - CTL",
					"account_currency": "CNY",
				}
			)
			.insert()
			.name
		)
	from china_finance.services.statement_mapping_review import set_mapping_reviewed
	from china_finance.setup.templates import create_automatic_mappings

	create_automatic_mappings(CO, "企业会计准则", "2026-11-01")
	mapping = current_cash_mapping(CO, asset)
	mapping.cash_inflow_row_code = "OTHER_OPERATING_RECEIPTS"
	mapping.cash_outflow_row_code = "OTHER_OPERATING_PAYMENTS"
	mapping.save()
	set_mapping_reviewed(mapping.name, "本地索赔款列其他经营现金收付")
	cid = frappe.db.get_value(quality.CLAIM, {"issue": name})
	claim = (
		frappe.get_doc(quality.CLAIM, cid)
		if cid
		else frappe.get_doc(
			{
				"doctype": quality.CLAIM,
				"company": CO,
				"issue": name,
				"supplier": pr.supplier,
				"qty": 10,
				"posting_date": today(),
				"loss": 120,
				"requested": 120,
				"confirmed": 90,
				"basis": "本地验收样例，原厂对10件同批产品确认赔付90元。",
				"asset_account": asset,
				"loss_account": "Stock Adjustment - CTL",
				"cost_center": "Main - CTL",
			}
		)
		.insert()
		.submit()
	)
	approve_voucher(frappe.get_doc("Journal Entry", claim.journal))
	settlements = []
	for ref, amt in ((f"{prefix} 工厂第一笔", 60), (f"{prefix} 工厂第二笔", 30)):
		id = frappe.db.get_value(quality.SETTLE, {"reference": ref})
		s = (
			frappe.get_doc(quality.SETTLE, id)
			if id
			else frappe.get_doc(
				{
					"doctype": quality.SETTLE,
					"claim": claim.name,
					"company": CO,
					"method": "收款",
					"reference": ref,
					"amount": amt,
					"account": frappe.get_cached_value("Company", CO, "default_bank_account"),
					"posting_date": today(),
				}
			)
			.insert()
			.submit()
		)
		approve_voucher(frappe.get_doc("Journal Entry", s.journal))
		settlements.append(s.name)
	quality.complete(name)
	claim.reload()
	issue = frappe.get_doc("Issue", name)
	credit = frappe.get_doc("Sales Invoice", c)
	value = sum(
		frappe.get_all(
			"Stock Ledger Entry", filters={"voucher_no": r, "is_cancelled": 0}, pluck="stock_value_difference"
		)
	)
	print("客诉", name, issue.custom_component_trace, pr.name, dn.name, r, c, red, d)
	print(
		"退回成本与贷项",
		value,
		credit.net_total,
		credit.total_taxes_and_charges,
		"原厂",
		claim.name,
		claim.confirmed,
		settlements,
		claim.settled,
		claim.open_amount,
		claim.uncovered,
	)
	assert value == 120 and (credit.net_total, credit.total_taxes_and_charges) == (-150, -19.5)
	assert claim.settled == 90 and not claim.open_amount and claim.uncovered == 30
	frappe.db.commit()


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	frappe.set_user("Administrator")
	try:
		seed()
	finally:
		frappe.destroy()
