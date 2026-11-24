"""Imported stock, retrospective COGS, and a corrected customs declaration on local fixtures."""

import importlib
import os
import sys

import frappe
from component_trade import customs
from component_trade.tests.ledger_fixtures import approve_voucher
from frappe.utils import today

sys.path.insert(0, "/workspace/scenarios")
inventory = importlib.import_module("05_inventory")
selling = importlib.import_module("06_sales")
CO = inventory.COMPANY
WH = inventory.STORE


def trade_item(mpn, title, valuation_method="Moving Average"):
	name = frappe.db.get_value("Item", {"default_manufacturer_part_no": mpn})
	if not name:
		i = frappe.copy_doc(frappe.get_doc("Item", "ICJX000001"))
		i.item_code = None
		i.item_name = title
		i.default_manufacturer_part_no = mpn
		i.valuation_method = valuation_method
		i.custom_component_rohs = "合规"
		i.country_of_origin = "China"
		name = i.insert().name
	return name


def seed(prefix="M12", item_prefix="CT12", declaration_prefix="CT-LAB-IMP"):
	a = frappe.db.get_value("Account", {"company": CO, "account_name": "待抵扣进口增值税"})
	if not a:
		a = (
			frappe.get_doc(
				{
					"doctype": "Account",
					"company": CO,
					"account_name": "待抵扣进口增值税",
					"parent_account": "Current Assets - CTL",
					"account_currency": "CNY",
				}
			)
			.insert()
			.name
		)
	for variant, ship in (("在库", 0), ("已售", 40)):
		code = trade_item(f"{item_prefix}-" + str(ship), "报关税费测试" + variant)
		pr = inventory.stock_in(code, 100, 10, f"{prefix} 进口" + variant)
		approve_voucher(pr)
		dn = None
		if ship:
			so = inventory.sales_order(code, ship, f"{prefix} 已售40", WH)
			dn = selling.ship(so, ship, pr.items[0].batch_no, f"{prefix} 已售出库")
			dn = frappe.get_doc("Delivery Note", dn) if isinstance(dn, str) else dn
			approve_voucher(dn)
		frappe.db.commit()
		tag = f"{declaration_prefix}-" + str(ship)
		name = frappe.db.get_value(customs.DT, {"declaration_no": tag, "revision": 1})
		if not name:
			doc = (
				frappe.get_doc(
					{
						"doctype": customs.DT,
						"company": CO,
						"posting_date": today(),
						"declaration_no": tag,
						"currency": "USD",
						"exchange_rate": 5,
						"duty_total": 100,
						"vat_total": 143,
						"clearing_account": "Expenses Included In Valuation - CTL",
						"input_account": a,
						"payable_account": "Accrued Expenses - CTL",
						"cost_center": "Main - CTL",
						"lines": [
							{
								"receipt": pr.name,
								"receipt_row": pr.items[0].name,
								"origin": "China",
								"hs_code": "854239",
								"qty": 100,
								"cif": 200,
								"duty_rate": 10,
								"vat_rate": 13,
							}
						],
					}
				)
				.insert()
				.submit()
			)
		else:
			doc = frappe.get_doc(customs.DT, name)
		v = approve_voucher(frappe.get_doc("Journal Entry", doc.journal))
		stock = frappe.db.get_value(
			"Bin", {"item_code": code, "warehouse": WH}, ["actual_qty", "stock_value", "valuation_rate"]
		)
		sle = (
			frappe.db.get_value(
				"Stock Ledger Entry",
				{"voucher_type": "Delivery Note", "voucher_no": dn.name, "is_cancelled": 0},
				"stock_value_difference",
			)
			if dn
			else 0
		)
		print(variant, doc.name, pr.name, doc.landed_cost, doc.journal, v, stock, sle, doc.allocation)
		assert tuple(map(float, stock)) == (100 - ship, (100 - ship) * 11, 11)
		assert sle == -ship * 11
		frappe.db.commit()


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	frappe.set_user("Administrator")
	try:
		seed()
	finally:
		frappe.destroy()
