"""Exercise supplier comparison, native purchase orders and quality receipts locally."""

import os

import frappe
from component_trade import approval, finance, receiving
from erpnext.buying.doctype.request_for_quotation.request_for_quotation import (
	make_supplier_quotation_from_rfq,
)
from erpnext.buying.doctype.supplier_quotation.supplier_quotation import make_purchase_order
from frappe.utils import add_days, today


def seed(prefix="M04", receipt_order="M03 等于门槛"):
	company = "Component Trade Lab"
	wh = "Stores - CTL"
	frappe.db.set_value("Company", company, {"custom_component_receiving": 1, "custom_component_defer_gl": 1})
	settings = frappe.get_single("Stock Settings")
	settings.enable_serial_and_batch_no_for_item = settings.use_serial_batch_fields = 1
	settings.save()
	profile = "贸易财务记账岗"
	if not frappe.db.exists("Role Profile", profile):
		frappe.get_doc(
			{"doctype": "Role Profile", "role_profile": profile, "roles": [{"role": "China Finance Manager"}]}
		).insert()
	user = frappe.get_doc("User", "finance-b@ct.example")
	if profile not in [r.role_profile for r in user.role_profiles]:
		user.append("role_profiles", {"role_profile": profile})
		user.save()
	centre = "采购预算验收 - CTL"
	if not frappe.db.exists("Cost Center", centre):
		frappe.get_doc(
			{
				"doctype": "Cost Center",
				"company": company,
				"parent_cost_center": "Component Trade Lab - CTL",
				"cost_center_name": "采购预算验收",
			}
		).insert()
	if not frappe.db.exists("Budget", {"cost_center": centre, "docstatus": 1}):
		fy = frappe.db.get_value(
			"Fiscal Year", {"year_start_date": ["<=", today()], "year_end_date": [">=", today()]}
		)
		frappe.get_doc(
			{
				"doctype": "Budget",
				"company": company,
				"from_fiscal_year": fy,
				"to_fiscal_year": fy,
				"budget_against": "Cost Center",
				"cost_center": centre,
				"account": "Cost of Goods Sold - CTL",
				"budget_amount": 1000,
				"distribution_frequency": "Yearly",
				"distribute_equally": 1,
				"applicable_on_purchase_order": 1,
				"applicable_on_booking_actual_expenses": 1,
				"action_if_annual_budget_exceeded_on_po": "Stop",
				"action_if_accumulated_monthly_budget_exceeded_on_po": "Ignore",
			}
		).insert().submit()
	supplier = frappe.db.get_value("Supplier", {"supplier_name": "远芯备选供应商（测试）"})
	if not supplier:
		alternate = frappe.copy_doc(frappe.get_doc("Supplier", "SGD00001"))
		alternate.supplier_name = "远芯备选供应商（测试）"
		alternate.custom_component_short_name = "远芯备选"
		alternate.custom_component_owner = "buyer@ct.example"
		supplier = alternate.insert().name
	frappe.set_user("buyer@ct.example")
	mark = f"{prefix} 双供应商询价"
	rfq = frappe.db.get_value("Request for Quotation", {"subject": mark})
	if not rfq:
		rfq = (
			frappe.get_doc(
				{
					"doctype": "Request for Quotation",
					"subject": mark,
					"company": company,
					"transaction_date": today(),
					"message_for_supplier": "请按数量提供未税单价及交期。",
					"suppliers": [{"supplier": s, "send_email": 0} for s in ("SGD00001", supplier)],
					"items": [
						{
							"item_code": "ICJX000001",
							"schedule_date": add_days(today(), 7),
							"qty": 100,
							"uom": "PCS",
							"conversion_factor": 1,
							"warehouse": wh,
						}
					],
				}
			)
			.insert()
			.submit()
			.name
		)
	for party, amount, price, days in [
		("SGD00001", 50, 11, 3),
		("SGD00001", 100, 10, 4),
		(supplier, 100, 10.5, 2),
	]:
		ref = f"{prefix}-{party}-{amount}"
		quote = frappe.db.get_value("Supplier Quotation", {"supplier": party, "quotation_number": ref})
		if not quote:
			q = make_supplier_quotation_from_rfq(rfq, for_supplier=party)
			q.quotation_number = ref
			q.valid_till = add_days(today(), 14)
			row = q.items[0]
			row.uom, row.conversion_factor, row.qty, row.rate = "PCS", 1, amount, price
			row.custom_component_price_break, row.lead_time_days = amount, days
			quote = q.insert().submit().name
		if (
			party == "SGD00001"
			and amount == 100
			and not frappe.db.exists(
				"Purchase Order", {"custom_component_change_reason": f"{prefix} 采用百件报价"}
			)
		):
			po = make_purchase_order(quote)
			po.custom_component_change_reason = f"{prefix} 采用百件报价"
			po.schedule_date = po.items[0].schedule_date = add_days(today(), days)
			po.insert()
	order = frappe.get_doc("Purchase Order", {"custom_component_change_reason": receipt_order})
	if not order.docstatus:
		import importlib
		import sys

		sys.path.insert(0, "/workspace/scenarios")
		frappe.set_user("buyer@ct.example")
		importlib.import_module("05_inventory").sign_order(order)
		frappe.set_user("Administrator")
	if order.docstatus == 0:
		req = approval.start(order.doctype, order.name)
		for who, step in (("finance", 1), ("finance-b", 1), ("admin", 2)):
			frappe.set_user(who + "@ct.example")
			approval.decide(req, "同意", "复核暂估样单", step)
	for delivered, accepted in [(60, 55), (40, 40)]:
		tag = f"{prefix} 两批交付 " + str(delivered)
		found = frappe.db.get_value(
			"Component Goods Arrival",
			{
				"purchase_order": order.name,
				"docstatus": 1,
				"name": [
					"in",
					frappe.get_all(
						"Component Arrival Item",
						filters={"qualified": accepted, "docstatus": 1},
						pluck="parent",
					)
					or [""],
				],
			},
			"receipt",
		)
		if found:
			continue
		frappe.set_user("buyer@ct.example")
		arr = receiving.prepare_notice(order.name)
		arr.remarks = tag
		line = arr.lines[0]
		line.notified = delivered
		arr.insert()
		frappe.set_user("stock@ct.example")
		arr = frappe.get_doc(arr.doctype, arr.name)
		line = arr.lines[0]
		line.arrived, line.qualified, line.rejected = delivered, accepted, delivered - accepted
		line.original_lot, line.date_code, line.manufactured_on = (
			"JX-L202611-A",
			"2646",
			add_days(today(), -14),
		)
		if line.rejected:
			line.disposition, line.reason = "已退供应商", "包装破损"
		arr.arrival_on = today()
		arr.submit()
		v = frappe.db.get_value(finance.VOUCHER, {"source_key": "Posting|Purchase Receipt|" + arr.receipt})
		frappe.set_user("finance@ct.example")
		finance.review(v, "核对合格入库及采购单价")
		frappe.set_user("finance-b@ct.example")
		finance.post(v)
	frappe.set_user("Administrator")
	return {
		"询价": rfq,
		"订单": order.name,
		"入库": frappe.get_all(
			"Component Goods Arrival",
			filters={"purchase_order": order.name, "docstatus": 1},
			fields=["name", "receipt"],
		),
		"预算": centre,
	}


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	try:
		frappe.set_user("Administrator")
		print(seed())
		frappe.db.commit()
	finally:
		frappe.destroy()
