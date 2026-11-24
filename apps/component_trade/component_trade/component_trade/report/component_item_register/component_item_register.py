import frappe
from frappe.utils import cint


def execute(filters=None):
	filters = frappe._dict(filters or {})
	columns = [
		("name", "物料编码", "Link", "Item", 120),
		("item_name", "物料名称", "Data", None, 150),
		("brand", "品牌", "Link", "Brand", 130),
		("default_manufacturer_part_no", "原厂料号", "Data", None, 140),
		("custom_component_package", "封装", "Data", None, 85),
		("custom_component_mpq", "MPQ", "Float", None, 105),
		("custom_component_rohs", "RoHS", "Data", None, 75),
		("custom_component_reach", "REACH", "Data", None, 75),
		("stock_uom", "库存单位", "Link", "UOM", 85),
		("valuation_method", "计价方式", "Data", None, 115),
		("review", "资料核查", "Data", None, 115),
	]
	groups = frappe.get_all("Item Group", filters={"custom_component_group": 1}, pluck="name")
	where = {"item_group": ["in", groups]}
	if filters.item_group:
		where["item_group"] = ["in", [filters.item_group] if filters.item_group in groups else []]
	if filters.brand:
		where["brand"] = filters.brand
	names = [c[0] for c in columns if c[0] != "review"]
	items = frappe.get_list(
		"Item",
		filters=where,
		fields=[*names, "default_item_manufacturer"],
		order_by="name",
		limit_page_length=0,
	)
	links = (
		{
			r.item_code: (r.manufacturer, r.manufacturer_part_no)
			for r in frappe.get_all(
				"Item Manufacturer",
				filters={"item_code": ["in", [r.name for r in items]], "is_default": 1},
				fields=["item_code", "manufacturer", "manufacturer_part_no"],
			)
		}
		if items
		else {}
	)
	data = []
	for row in items:
		missing = [
			label
			for key, label in (
				("brand", "品牌"),
				("default_manufacturer_part_no", "主料号"),
				("custom_component_rohs", "RoHS"),
				("custom_component_reach", "REACH"),
			)
			if not row.get(key)
		]
		if links.get(row.name) != (row.default_item_manufacturer, row.default_manufacturer_part_no):
			missing.append("原厂关联")
		if len(row.name) > 20:
			missing.append("历史编码超长")
		row.review = "待核对 · " + "、".join(missing) if missing else "已齐全"
		if row.valuation_method:
			row.valuation_method = frappe._(row.valuation_method)
		if missing or not cint(filters.issues_only):
			data.append(row)
	return [
		dict(fieldname=k, label=label, fieldtype=t, options=opts, width=w) for k, label, t, opts, w in columns
	], data
