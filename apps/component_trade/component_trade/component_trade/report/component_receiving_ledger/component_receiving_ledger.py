import frappe

from component_trade.receiving import quantities
from component_trade.report_context import company_filters


def execute(filters=None):
	filters = company_filters(filters)
	fields = [
		("order", "采购单", "Link", "Purchase Order", 145),
		("line", "行", "Int", None, 45),
		("item", "物料", "Link", "Item", 130),
		("uom", "单位", "Data", None, 60),
		("ordered", "订购", "Float", None, 80),
		("notified", "通知", "Float", None, 80),
		("arrived", "实到", "Float", None, 80),
		("qualified", "合格", "Float", None, 80),
		("rejected", "不合格", "Float", None, 80),
		("putaway", "已入库", "Float", None, 85),
		("returned", "已退库", "Float", None, 80),
		("remaining", "待到货", "Float", None, 85),
		("state", "到货状态", "Data", None, 110),
	]
	where = {"docstatus": 1}
	for key, target in (("company", "company"), ("purchase_order", "name"), ("supplier", "supplier")):
		if filters.get(key):
			where[target] = filters.get(key)
	data = []
	for order in frappe.get_list(
		"Purchase Order", filters=where, pluck="name", order_by="creation desc", limit=0
	):
		tally = quantities(order)
		for row in frappe.get_doc("Purchase Order", order).items:
			s = tally[row.name]
			left = max(0, row.qty - s.arrived)
			state = "已到齐" if left == 0 else "部分到货" if s.arrived else "待到货"
			data.append(
				{
					"order": order,
					"line": row.idx,
					"item": row.item_code,
					"uom": row.uom,
					"ordered": row.qty,
					**s,
					"remaining": left,
					"state": state,
				}
			)
	return [
		{"fieldname": k, "label": label, "fieldtype": dt, "options": opts, "width": width}
		for k, label, dt, opts, width in fields
	], data
