import re

import frappe

from component_trade.master_data import validate_attributes
from component_trade.setup import part_index_name


class ComponentPartMixin:
	def manage_default_item_manufacturer(self, delete=False):
		if self.is_new() and self.is_default and not delete:
			group, maker, number = frappe.db.get_value(
				"Item",
				self.item_code,
				["item_group", "default_item_manufacturer", "default_manufacturer_part_no"],
			)
			if is_component_group(group) and (maker, number) == (
				self.manufacturer,
				self.manufacturer_part_no,
			):
				# A newly saved Item already has these values. A default switch
				# across an empty range would take gap locks on unrelated Items.
				if not frappe.db.exists("Item Manufacturer", {"item_code": self.item_code, "is_default": 1}):
					return
		return super().manage_default_item_manufacturer(delete=delete)

	def show_unique_validation_message(self, error):
		if part_index_name() in str(error):
			frappe.throw("该品牌和原厂料号已有关联。", frappe.UniqueValidationError)
		return super().show_unique_validation_message(error)


def is_component_group(group):
	return group and frappe.get_cached_value("Item Group", group, "custom_component_group")


def validate_group(doc, method=None):
	if doc.is_group and doc.get("custom_component_group"):
		frappe.throw("请在可直接分配给物料的末级类别勾选电子元器件。")


def validate_brand(doc, method=None):
	old = doc.get_doc_before_save()
	if old and doc.has_value_changed("custom_component_manufacturer"):
		protect_used_brand(old)


def protect_used_brand(doc, method=None):
	maker = doc.get("custom_component_manufacturer")
	if maker and frappe.db.exists("Item Manufacturer", {"manufacturer": maker}):
		frappe.throw("该品牌的原厂已有料号关联。请先处理现有物料映射。")


def validate_item(doc, method=None):
	if not is_component_group(doc.item_group):
		return
	validate_attributes(doc)
	if len(doc.item_code or "") > 20:
		frappe.throw("电子元器件物料编码最多 20 个字符。")
	if doc.customs_tariff_number and not re.fullmatch(r"[0-9]{10}", doc.customs_tariff_number):
		frappe.throw("电子元器件的 HS 编码须为 10 位数字。")
	if not doc.brand:
		frappe.throw("请选择电子元器件的品牌。")
	doc.default_manufacturer_part_no = checked_mpn(doc.default_manufacturer_part_no)
	# Serialize competing writes before ERPNext switches the default association.
	doc.default_item_manufacturer = frappe.db.get_value(
		"Brand", doc.brand, "custom_component_manufacturer", for_update=True
	)
	if not doc.default_item_manufacturer:
		frappe.throw("请先在品牌档案中选择对应原厂。")
	match = find_part(doc.default_item_manufacturer, doc.default_manufacturer_part_no)
	if match and match.item_code != doc.name:
		frappe.throw("该品牌和原厂料号已被其他物料使用。")
	if match:
		doc.default_manufacturer_part_no = match.manufacturer_part_no
	doc.flags.component_part = match
	if not doc.disabled:
		from component_trade.report_context import active_company

		defaults = trading_defaults(doc, active_company())
		if not defaults["account"] or not defaults["Sales"] or not defaults["Purchase"]:
			frappe.throw("启用物料前须配置存货科目和进销税率。请核对物料类别及公司的购销税费模板。")


def checked_mpn(value):
	part = (value or "").strip()
	if not part or len(part) > 40:
		frappe.throw("原厂料号 MPN 必填且最多 40 个字符。")
	return part


def find_part(manufacturer, number):
	return frappe.db.get_value(
		"Item Manufacturer",
		{"manufacturer": manufacturer, "manufacturer_part_no": number},
		["name", "item_code", "is_default", "manufacturer_part_no"],
		as_dict=True,
	)


def validate_renamed_code(doc, method, old, new, merge=False):
	if is_component_group(doc.item_group) and len(new) > 20:
		frappe.throw("电子元器件物料编码最多 20 个字符。")


def sync_primary_part(doc, method=None):
	if not is_component_group(doc.item_group) or not (doc.brand and doc.default_manufacturer_part_no):
		return
	key = {
		"manufacturer": doc.default_item_manufacturer,
		"manufacturer_part_no": doc.default_manufacturer_part_no,
	}
	match = doc.flags.component_part
	if match and match.is_default:
		return

	# Editing the part number corrects the current row. Switching brands keeps
	# the previous brand as a selectable alternative on this item.
	row_name = (
		match.name
		if match
		else frappe.db.get_value(
			"Item Manufacturer", {"item_code": doc.name, "manufacturer": key["manufacturer"], "is_default": 1}
		)
	)
	part = frappe.get_doc("Item Manufacturer", row_name) if row_name else frappe.new_doc("Item Manufacturer")
	part.update({**key, "item_code": doc.name, "is_default": 1})
	part.save(ignore_permissions=True)
	# The native manufacturer controller updates the parent Item timestamp.
	doc.modified = frappe.db.get_value("Item", doc.name, "modified")


def validate_part(doc, method=None):
	old = doc.get_doc_before_save()
	if old and old.item_code != doc.item_code and old.is_default:
		if is_component_group(frappe.db.get_value("Item", old.item_code, "item_group")):
			frappe.throw("请先为原物料选定另一个默认料号再转移此关联。")
	if not doc.item_code:
		return
	group, disabled = frappe.db.get_value("Item", doc.item_code, ["item_group", "disabled"]) or (None, None)
	doc.manufacturer_part_no = (doc.manufacturer_part_no or "").strip()
	if is_component_group(group):
		doc.manufacturer_part_no = checked_mpn(doc.manufacturer_part_no)
		if not frappe.db.get_value(
			"Brand", {"custom_component_manufacturer": doc.manufacturer}, for_update=True
		):
			frappe.throw("请先在品牌档案中关联此原厂。")
		if old and old.is_default and not doc.is_default and not disabled:
			frappe.throw("启用物料需要主料号。请在另一条原厂料号记录上设置默认值。")
	duplicate = find_part(doc.manufacturer, doc.manufacturer_part_no)
	if duplicate and duplicate.name != doc.name:
		frappe.throw("该品牌和原厂料号已有关联。")


def sync_primary_brand(doc, method=None):
	if doc.is_default and is_component_group(frappe.db.get_value("Item", doc.item_code, "item_group")):
		brand = frappe.db.get_value("Brand", {"custom_component_manufacturer": doc.manufacturer})
		if frappe.db.get_value("Item", doc.item_code, "brand") != brand:
			frappe.db.set_value("Item", doc.item_code, "brand", brand)


def protect_primary_part(doc, method=None):
	if doc.is_default:
		group, disabled = frappe.db.get_value("Item", doc.item_code, ["item_group", "disabled"])
		if not disabled and is_component_group(group):
			frappe.throw("启用的电子元器件需要主料号。请先切换默认料号或停用该物料。")


def trading_defaults(item, company, *, defaults=None, tax_context=None):
	"""Use the same percentage overrides as new standard sales and purchase orders."""
	from erpnext.stock.get_item_details import get_item_tax_map, get_item_tax_template
	from frappe.utils import today

	if defaults is None:
		group = frappe.get_cached_doc("Item Group", item.item_group)
		defaults = [*item.item_defaults, *group.item_group_defaults]
		if item.brand:
			defaults.extend(frappe.get_cached_doc("Brand", item.brand).brand_defaults)
	account = next(
		(
			row.default_inventory_account
			for row in defaults
			if row.company == company and row.default_inventory_account
		),
		frappe.get_cached_value("Company", company, "default_inventory_account"),
	)
	templates, rates, directions = tax_context or tax_defaults_context(company)
	# A list page commonly contains hundreds of items with identical inherited taxes.
	key = (item.item_group, tuple(tuple(r.get(f) for f in TAX_RULE_FIELDS) for r in item.taxes))
	if key not in templates:
		templates[key] = get_item_tax_template(
			frappe._dict(company=company, transaction_date=today()), item=item
		)
	template = templates[key]
	if template not in rates:
		rates[template] = {}
		for direction, taxes in directions.items():
			effective = get_item_tax_map(
				doc={"company": company, "taxes": taxes}, tax_template=template, as_json=False
			)
			rates[template][direction] = list(
				dict.fromkeys(
					effective[t.account_head]
					for t in taxes
					if t.charge_type not in ("Actual", "On Item Quantity")
				)
			)
	return {"account": account, **rates[template]}


TAX_RULE_FIELDS = ("item_tax_template", "tax_category", "valid_from", "minimum_net_rate", "maximum_net_rate")


def tax_defaults_context(company):
	from erpnext.controllers.accounts_controller import get_default_taxes_and_charges

	directions = {}
	for direction in ("Sales", "Purchase"):
		source = direction + " Taxes and Charges Template"
		directions[direction] = get_default_taxes_and_charges(source, company=company).get("taxes") or []
	return {}, {}, directions


def readable_alternatives(names):
	from collections import defaultdict

	by_item = defaultdict(list)
	if not frappe.has_permission("Item Alternative") or not names:
		return by_item
	rows = frappe.get_list(
		"Item Alternative",
		filters={"item_code": ["in", names]},
		fields=["name", "item_code", "alternative_item_code"],
		limit=0,
	)
	reverse = frappe.get_list(
		"Item Alternative",
		filters={"alternative_item_code": ["in", names], "two_way": 1},
		fields=["name", "item_code", "alternative_item_code"],
		limit=0,
	)
	links = [(r.item_code, r.alternative_item_code, r.name) for r in rows]
	links.extend((r.alternative_item_code, r.item_code, r.name) for r in reverse)
	if links:
		visible = {
			r.name: r.item_name
			for r in frappe.get_list(
				"Item",
				filters={"name": ["in", {code for _, code, _ in links}]},
				fields=["name", "item_name"],
				limit=0,
			)
		}
		for origin, target, relation in links:
			if target in visible:
				by_item[origin].append(dict(relation=relation, code=target, label=visible[target]))
	return by_item


def item_list_details(names):
	"""Enrich only the Item rows already authorized by the native list entry point."""
	from collections import defaultdict

	from component_trade.report_context import preferred_companies

	if not names:
		return {}
	companies = preferred_companies()
	items = frappe.get_list(
		"Item",
		filters={"name": ["in", names]},
		fields=["name", "item_group", "brand", "valuation_method"],
		limit=0,
	)
	if not items:
		return {}
	parent_names = {value for row in items for value in (row.name, row.item_group, row.brand) if value}
	defaults = defaultdict(list)
	for row in frappe.get_all(
		"Item Default",
		filters={
			"company": ["in", companies],
			"parent": ["in", parent_names],
			"parenttype": ["in", ["Item", "Item Group", "Brand"]],
		},
		fields=["parent", "company", "parenttype", "default_inventory_account"],
	):
		defaults[(row.parenttype, row.parent)].append(row)
	taxes = defaultdict(list)
	for row in frappe.get_all(
		"Item Tax",
		filters={"parenttype": "Item", "parent": ["in", names]},
		fields=["parent", *TAX_RULE_FIELDS],
		order_by="idx asc",
	):
		taxes[row.parent].append(row)
	alternatives = readable_alternatives(names)
	can_read_links = frappe.has_permission("Item Alternative")
	contexts = {company: tax_defaults_context(company) for company in companies}
	can_read_accounts = frappe.has_permission("Account")
	readable_accounts, output = {}, {}
	for row in items:
		row.taxes = taxes[row.name]
		accounts = (
			defaults[("Item", row.name)]
			+ defaults[("Item Group", row.item_group)]
			+ defaults[("Brand", row.brand)]
		)
		record = {
			"trade_alternatives": "、".join(link["code"] for link in alternatives[row.name])
			if can_read_links
			else "当前岗位无权查看",
			"trade_valuation_method": frappe._(
				row.valuation_method or frappe.db.get_single_value("Stock Settings", "valuation_method") or ""
			),
		}
		columns = {"trade_stock_account": [], "trade_sales_tax": [], "trade_purchase_tax": []}
		for company, context in contexts.items():
			terms = trading_defaults(row, company, defaults=accounts, tax_context=context)
			account = terms["account"]
			if account and account not in readable_accounts:
				readable_accounts[account] = (
					account
					if can_read_accounts and frappe.has_permission("Account", doc=account)
					else "当前岗位无权查看"
				)
			prefix = f"{company} · " if len(companies) > 1 else ""
			columns["trade_stock_account"].append(prefix + readable_accounts.get(account, "未配置"))
			for direction, field in (("Sales", "trade_sales_tax"), ("Purchase", "trade_purchase_tax")):
				rates = "、".join("不适用" if r == "N/A" else f"{r:g}%" for r in terms[direction])
				columns[field].append(prefix + (rates or "未配置"))
		record.update({key: "\n".join(values) or "无授权账套" for key, values in columns.items()})
		output[row.name] = record
	return output


@frappe.whitelist()
def item_trade_details(item_group, item_code=None, brand=None):
	from component_trade.report_context import active_company

	group = frappe.get_doc("Item Group", item_group)
	group.check_permission("read")
	if item_code:
		item = frappe.get_doc("Item", item_code)
		item.check_permission("read")
		if item_group != item.item_group or brand != item.brand:
			item.check_permission("write")
	else:
		frappe.has_permission("Item", "create", throw=True)
		item = frappe.new_doc("Item")
	item.item_group, item.brand = item_group, brand
	if brand:
		frappe.get_doc("Brand", brand).check_permission("read")
	company = active_company()
	result = trading_defaults(item, company)
	account = result.get("account")
	if account and not (frappe.has_permission("Account") and frappe.has_permission("Account", doc=account)):
		result["account"] = "当前岗位无权查看"
	result["company"] = company
	if item_code and frappe.has_permission("Item Alternative"):
		result["alternatives"] = readable_alternatives([item_code])[item_code]
	return result
