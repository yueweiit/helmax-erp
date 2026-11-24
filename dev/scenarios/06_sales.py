"""Run the local sales quotation, exception approval and shortage scenario."""

import os

import frappe
from component_trade import approval, receiving, sales
from component_trade.access import SALES_MANAGER
from erpnext.selling.doctype.quotation.quotation import make_sales_order
from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note
from erpnext.stock.doctype.material_request.material_request import make_purchase_order
from frappe.utils import add_days, today

CO = "Component Trade Lab"
WH = "Stores - CTL"


def controls():
	frappe.set_user("Administrator")
	frappe.db.set_value(
		"Company", CO, {"custom_component_margin_method": "目标毛利率", "custom_component_margin_pct": 20}
	)
	frappe.db.set_value("Customer", "CGD00001", "custom_component_require_rohs", 1)
	wf = "贸易销售经理例外审批"
	stage = "销售经理核价"
	if not frappe.db.exists("Workflow State", stage):
		frappe.get_doc({"doctype": "Workflow State", "workflow_state_name": stage}).insert()
	if not frappe.db.exists("Workflow", wf):
		frappe.get_doc(
			{
				"doctype": "Workflow",
				"workflow_name": wf,
				"document_type": approval.REQUEST,
				"workflow_state_field": "current_node",
				"is_active": 0,
				"states": [
					{
						"state": s,
						"doc_status": "0",
						"allow_edit": SALES_MANAGER,
						"custom_component_mode": "或签",
						"custom_component_scope": "同部门",
						"custom_component_hours": 8,
					}
					for s in (stage, "已通过", "已驳回")
				],
				"transitions": [
					{"state": stage, "action": a, "next_state": s, "allowed": SALES_MANAGER}
					for a, s in [("同意", "已通过"), ("驳回", "已驳回")]
				],
			}
		).insert()
	for dt, title in [("Sales Order", "销售订单价格及信用复核"), ("Quotation", "销售报价价格复核")]:
		if not frappe.db.exists(approval.RULE, title):
			frappe.get_doc(
				{
					"doctype": approval.RULE,
					"title": title,
					"source_type": dt,
					"company": CO,
					"active": 1,
					"priority": 5,
					"custom_component_sales_exception": "价格或信用例外",
					"workflow": wf,
				}
			).insert()


def order_item(code, qty, rate):
	return {
		"item_code": code,
		"qty": qty,
		"uom": "PCS",
		"conversion_factor": 1,
		"rate": rate,
		"warehouse": WH,
		"delivery_date": add_days(today(), 2),
		"schedule_date": add_days(today(), 2),
	}


def approve_sales(doc):
	frappe.set_user("sales-a@ct.example")
	req = approval.start(doc.doctype, doc.name)
	frappe.set_user("manager@ct.example")
	approval.decide(req, "同意", "确认该笔例外及本次交期", 1)
	return doc.reload()


def buy_stock(code, po, qty, price, label):
	frappe.set_user("buyer@ct.example")
	if not po.name:
		po.supplier = "SGD00001"
		po.schedule_date = add_days(today(), 2)
		po.custom_component_change_reason = label
		po.items[0].update(order_item(code, qty, price))
		po.insert()
	if not po.docstatus:
		request = approval.start(po.doctype, po.name)
		for u, step in (
			[("finance", 1)]
			if po.base_grand_total < 1130
			else [("finance", 1), ("finance-b", 1), ("admin", 2)]
		):
			frappe.set_user(u + "@ct.example")
			approval.decide(request, "同意", "核对采购来源", step)
	exists = frappe.db.get_value(
		"Component Goods Arrival", {"purchase_order": po.name, "docstatus": 1}, "receipt"
	)
	if not exists:
		frappe.set_user("buyer@ct.example")
		n = receiving.prepare_notice(po.name)
		n.insert()
		frappe.set_user("stock@ct.example")
		n = frappe.get_doc(n.doctype, n.name)
		n.arrival_on = today()
		r = n.lines[0]
		r.arrived = r.qualified = r.notified
		r.original_lot = label
		r.manufactured_on = add_days(today(), -3)
		n.submit()
		exists = n.receipt
	return frappe.get_doc("Purchase Receipt", exists)


def ship(so, qty, batch, tag):
	ref = frappe.db.get_value("Delivery Note", {"custom_component_change_reason": tag, "docstatus": 1})
	if ref:
		return frappe.get_doc("Delivery Note", ref)
	frappe.set_user("Administrator")
	doc = make_delivery_note(so.name)
	doc.custom_component_change_reason = tag
	row = doc.items[0]
	row.qty = qty
	row.serial_and_batch_bundle = None
	row.use_serial_batch_fields = 1
	row.batch_no = batch
	return doc.insert().submit()


def seed(prefix="M06", gap_mpn="CT06-GAP"):
	controls()
	avg = frappe.db.get_value("Item", {"default_manufacturer_part_no": "CT05-AVG"})
	frappe.set_user("sales-a@ct.example")
	quote = frappe.db.get_value("Quotation", {"custom_component_inquiry_ref": f"{prefix} 客户询价例外"})
	if not quote:
		q = frappe.get_doc(
			{
				"doctype": "Quotation",
				"quotation_to": "Customer",
				"party_name": "CGD00001",
				"company": CO,
				"custom_component_inquiry_ref": f"{prefix} 客户询价例外",
				"valid_till": add_days(today(), 14),
				"items": [order_item(avg, 10, 14)],
			}
		).insert()
		approve_sales(q)
		quote = q.name
	mapped = frappe.db.get_value("Sales Order", {"po_no": f"{prefix} 报价转订单"})
	if not mapped:
		frappe.set_user("sales-a@ct.example")
		target = make_sales_order(quote)
		target.po_no = f"{prefix} 报价转订单"
		target.delivery_date = target.items[0].delivery_date = add_days(today(), 2)
		target.insert()
		approve_sales(target)
		mapped = target.name
	frappe.set_user("Administrator")
	if not frappe.db.exists("Pick List Item", {"sales_order": mapped, "docstatus": 1}):
		from erpnext.selling.doctype.sales_order.sales_order import create_pick_list

		frappe.set_user("sales-a@ct.example")
		pick = create_pick_list(mapped).insert()
		frappe.set_user("stock@ct.example")
		pick = frappe.get_doc(pick.doctype, pick.name)
		for line in pick.locations:
			line.picked_qty = line.stock_qty
		pick.submit()
		frappe.set_user("Administrator")
	code = frappe.db.get_value("Item", {"default_manufacturer_part_no": gap_mpn})
	if not code:
		item = frappe.copy_doc(frappe.get_doc("Item", avg))
		item.item_code = None
		item.default_manufacturer_part_no = gap_mpn
		item.item_name = "缺口采购联调芯片"
		code = item.insert().name
	ref = frappe.db.get_value("Purchase Order", {"custom_component_change_reason": f"{prefix} 期初可用60"})
	po = (
		frappe.get_doc("Purchase Order", ref)
		if ref
		else frappe.get_doc({"doctype": "Purchase Order", "company": CO, "items": [order_item(code, 60, 12)]})
	)
	first = buy_stock(code, po, 60, 12, f"{prefix} 期初可用60")
	frappe.set_user("sales-a@ct.example")
	name = frappe.db.get_value("Sales Order", {"po_no": f"{prefix} 订单100件"})
	if not name:
		so = frappe.get_doc(
			{
				"doctype": "Sales Order",
				"customer": "CGD00001",
				"company": CO,
				"po_no": f"{prefix} 订单100件",
				"delivery_date": add_days(today(), 2),
				"items": [order_item(code, 100, 15)],
			}
		).insert()
		frappe.set_user("manager@ct.example")
		so.submit()
		name = so.name
	so = frappe.get_doc("Sales Order", name)
	mr_name = frappe.db.get_value(
		"Material Request Item", {"sales_order": name, "docstatus": ["<", 2]}, "parent"
	)
	if not mr_name:
		frappe.set_user("sales-a@ct.example")
		mr_name = sales.shortage_request(so.name)
		assert sales.shortage_request(so.name) == mr_name
	mr = frappe.get_doc("Material Request", mr_name)
	assert mr.items[0].qty == 40
	frappe.set_user("buyer@ct.example")
	if not mr.docstatus:
		mr.submit()
	d1 = ship(so, 60, first.items[0].batch_no, f"{prefix} 首发60")
	frappe.set_user("buyer@ct.example")
	linked = frappe.db.get_value(
		"Purchase Order Item", {"material_request_item": mr.items[0].name, "docstatus": ["<", 2]}, "parent"
	)
	p2 = frappe.get_doc("Purchase Order", linked) if linked else make_purchase_order(mr.name)
	second = buy_stock(code, p2, 40, 12, f"{prefix} 缺口补采40")
	d2 = ship(so, 40, second.items[0].batch_no, f"{prefix} 补发40")
	print("销售例外", quote, mapped)
	print(
		"缺口采购",
		so.name,
		mr.name,
		p2.name,
		first.name,
		second.name,
		d1.name,
		d2.name,
		so.reload().per_delivered,
	)


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	try:
		frappe.set_user("Administrator")
		seed()
		frappe.db.commit()
	finally:
		frappe.destroy()
