"""Prepare two open work items on the local demo site. Replays preserve later user actions."""

import importlib
import json
import os

import frappe
from component_trade import approval
from erpnext.selling.doctype.sales_order.sales_order import create_pick_list
from frappe.utils import add_days, today

sales = importlib.import_module("06_sales")
QUOTE_TAG = "桌面演示 · 低价报价待审批"
ORDER_TAG = "桌面演示 · 有货订单待拣货"
CUSTOMER = "CGD00001"
SALES = "sales-a@ct.example"


def prepare():
	new_tasks = []
	frappe.set_user(SALES)
	quote = frappe.db.get_value("Quotation", {"custom_component_inquiry_ref": QUOTE_TAG})
	if not quote:
		code = frappe.db.get_value("Item", {"default_manufacturer_part_no": "CT05-AVG"})
		doc = frappe.get_doc(
			{
				"doctype": "Quotation",
				"quotation_to": "Customer",
				"party_name": CUSTOMER,
				"company": sales.CO,
				"custom_component_inquiry_ref": QUOTE_TAG,
				"valid_till": add_days(today(), 14),
				"items": [sales.order_item(code, 2, 14)],
			}
		).insert()
		quote = doc.name
		request = approval.start("Quotation", quote)
		new_tasks.append(frappe.get_doc(approval.REQUEST, request))

	order = frappe.db.get_value("Sales Order", {"po_no": ORDER_TAG})
	if not order:
		# Prefer stock left by the desktop settlement demo. M05 also seeds usable stock.
		for mpn in ("DESK-LIVE-PAYMENT", "CT05-AVG"):
			code = frappe.db.get_value("Item", {"default_manufacturer_part_no": mpn})
			if not code:
				continue
			bin_row = frappe.db.get_value(
				"Bin",
				{"item_code": code, "warehouse": sales.WH},
				["actual_qty", "reserved_qty"],
				as_dict=True,
			)
			if bin_row and bin_row.actual_qty - bin_row.reserved_qty >= 2:
				break
		else:
			frappe.throw("演示物料可用量不足 2 件。请先完成库存演示入库。")
		doc = frappe.get_doc(
			{
				"doctype": "Sales Order",
				"customer": CUSTOMER,
				"company": sales.CO,
				"po_no": ORDER_TAG,
				"delivery_date": add_days(today(), 2),
				"items": [sales.order_item(code, 2, 15)],
			}
		).insert()
		frappe.set_user("manager@ct.example")
		doc.submit()
		frappe.set_user(SALES)
		order = doc.name
		pick = create_pick_list(order)
		pick.custom_component_change_reason = ORDER_TAG
		pick.insert()
		new_tasks.append(pick)
		if sum(row.stock_qty for row in pick.locations) != 2:
			frappe.throw("演示拣货单需分配足量的 2 件库存。")

	# The demo administrator labels only newly created tasks after the business roles finish.
	frappe.set_user("Administrator")
	for task in new_tasks:
		task.add_tag("桌面演示")

	request = frappe.db.get_value(approval.REQUEST, {"source_type": "Quotation", "source_name": quote})
	pick = frappe.db.get_value("Pick List Item", {"sales_order": order}, "parent")
	return {"quotation": quote, "approval": request, "order": order, "pick": pick}


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	try:
		with frappe.cache.lock("component-trade:demo-desk-tasks", timeout=60):
			result = prepare()
			frappe.db.commit()
		print("DESK_RESULT", json.dumps(result, ensure_ascii=False))
	finally:
		frappe.destroy()
