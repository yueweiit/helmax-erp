import frappe

from component_trade.access import ADMIN, FINANCE
from component_trade.report_context import company_filters


def execute(filters=None):
	f = company_filters(filters)
	if not (
		frappe.session.user == "Administrator"
		or set(frappe.get_roles()) & {ADMIN, FINANCE, "Accounts Manager", "System Manager"}
	):
		frappe.throw("当前岗位无权查看库存成本。", frappe.PermissionError)
	groups = frappe.get_all("Item Group", filters={"custom_component_group": 1}, pluck="name")
	items = frappe.get_list(
		"Item",
		filters={"item_group": ["in", groups or [""]], **({"name": f.item_code} if f.item_code else {})},
		fields=["name", "valuation_method"],
		limit=0,
	)
	methods = {r.name: r.valuation_method for r in items}
	criteria = {"company": f.company, "is_cancelled": 0, "item_code": ["in", list(methods) or [""]]}
	for key in ("warehouse", "voucher_type"):
		if f.get(key):
			criteria[key] = f[key]
	data = frappe.get_list(
		"Stock Ledger Entry",
		filters=criteria,
		fields=[
			"posting_date",
			"voucher_type",
			"voucher_no",
			"item_code",
			"actual_qty",
			"stock_value_difference",
			"qty_after_transaction",
			"stock_value",
		],
		order_by="posting_datetime asc,creation asc",
		limit=0,
	)
	for r in data:
		r.method = frappe._(methods[r.item_code] or "")
	fields = [
		("posting_date", "业务日期", "Date", 105),
		("item_code", "物料", "Link", 135),
		("method", "计价方法", "Data", 115),
		("voucher_no", "来源单据", "Dynamic Link", 155),
		("actual_qty", "变动数量", "Float", 100),
		("stock_value_difference", "变动成本", "Currency", 125),
		("qty_after_transaction", "结存数量", "Float", 105),
		("stock_value", "结存成本", "Currency", 125),
	]
	return [
		{
			"fieldname": k,
			"label": label,
			"fieldtype": typ,
			"width": w,
			"options": {"item_code": "Item", "voucher_no": "voucher_type"}.get(k),
		}
		for k, label, typ, w in fields
	], data
