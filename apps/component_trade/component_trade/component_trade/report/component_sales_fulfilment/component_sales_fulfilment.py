import frappe
from erpnext.stock.doctype.item_alternative.item_alternative import get_alternative_items

from component_trade.inventory import batch_status
from component_trade.sales import coverage


def execute(filters=None):
	name = frappe._dict(filters or {}).sales_order
	if not name:
		frappe.throw("请选择销售订单。")
	so = frappe.get_doc("Sales Order", name, check_permission="read")
	data = []
	for row, balance in zip(so.items, coverage(so), strict=True):
		alternatives = available_alternatives(so, row) if balance["shortage"] > 0 else []
		where = {"so_detail": row.name, "docstatus": 1}
		delivery = frappe.get_all("Delivery Note Item", filters=where, fields=["parent", "qty"])
		buy = frappe.get_all(
			"Purchase Order Item",
			filters={"sales_order_item": row.name, "docstatus": 1},
			fields=["parent", "name"],
		)
		pr = frappe.get_all(
			"Purchase Receipt Item",
			filters={"purchase_order_item": ["in", [r.name for r in buy] or [""]], "docstatus": 1},
			pluck="parent",
		)
		data.append(
			{
				**balance,
				"alternatives": "、".join(alternatives),
				"qty": row.stock_qty,
				"delivered": sum(max(0, r.qty) * row.conversion_factor for r in delivery),
				"returned": sum(max(0, -r.qty) * row.conversion_factor for r in delivery),
				"mr": "、".join(balance["requests"]),
				"po": "、".join(r.parent for r in buy),
				"dn": "、".join(r.parent for r in delivery),
				"pr": "、".join(pr),
			}
		)
	fields = [
		("item_code", "物料", 130),
		("qty", "订购", 65),
		("delivered", "已发", 65),
		("returned", "已退", 65),
		("reserved", "已锁", 65),
		("available", "可分配", 65),
		("incoming", "在途", 65),
		("shortage", "缺口", 65),
		("alternatives", "可用替代料", 210),
		("mr", "采购申请", 160),
		("po", "采购单", 145),
		("pr", "补货入库", 145),
		("dn", "发货单", 220),
	]
	return [
		{
			"fieldname": k,
			"label": label,
			"width": w,
			"fieldtype": "Float"
			if k in ("qty", "delivered", "returned", "reserved", "available", "incoming", "shortage")
			else "Data",
		}
		for k, label, w in fields
	], data


def available_alternatives(order, row):
	source = frappe.get_cached_doc("Item", row.item_code)
	candidates = set()
	if source.custom_component_alternative_group:
		candidates.update(
			frappe.get_list(
				"Item",
				filters={
					"custom_component_alternative_group": source.custom_component_alternative_group,
					"name": ["!=", row.item_code],
					"disabled": 0,
				},
				pluck="name",
				limit=0,
			)
		)
	if source.allow_alternative_item:
		offset = 0
		while codes := get_alternative_items("Item", "", "name", offset, 100, {"item_code": row.item_code}):
			candidates.update(code for (code,) in codes)
			offset += len(codes)
			if len(codes) < 100:
				break
	customer = frappe.get_cached_doc("Customer", order.customer)
	recommended = []
	for code in sorted(candidates):
		item = frappe.get_cached_doc("Item", code)
		if item.disabled or any(
			customer.get("custom_component_require_" + key) and item.get("custom_component_" + key) != "合规"
			for key in ("rohs", "reach")
		):
			continue
		balances = batch_status(frappe._dict(company=order.company, item_code=code, warehouse=row.warehouse))
		available = sum(max(0, b.available) for b in balances)
		if available:
			recommended.append(f"{code} ({available:g} {item.stock_uom})")
	return recommended
