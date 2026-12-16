import json
from hashlib import sha256

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.custom.doctype.property_setter.property_setter import make_property_setter

from component_trade.access_setup import access_fields, install_access
from component_trade.finance import VOUCHER, finance_fields
from component_trade.master_data import master_fields
from component_trade.receiving import purchasing_fields
from component_trade.workflow_setup import install_workflow_fields


def install_master_lists():
	from frappe.desk.doctype.list_view_settings.list_view_settings import save_listview_settings

	party_terms = ["custom_component_settlement", "payment_terms", "default_price_list", "default_currency"]
	columns = {
		"Item": [
			"default_manufacturer_part_no", "brand", "custom_component_package", "description", "item_group",
			"stock_uom", "custom_component_mpq", "custom_component_rohs", "custom_component_reach", "status_field",
		],
		"Customer": ["custom_component_short_name", "custom_component_buyer_type", *party_terms, "tax_id", "status_field"],
		"Supplier": ["custom_component_short_name", *party_terms, "custom_component_credit", "tax_id", "status_field"],
	}
	for dt, names in columns.items():
		# Install the initial Desk layout once. Later edits in List Settings belong to the site.
		if frappe.db.get_value("List View Settings", dt, "fields"):
			continue
		meta = frappe.get_meta(dt)
		fields = [{"fieldname": meta.title_field, "label": meta.get_label(meta.title_field)}]
		fields.extend(
			{"fieldname": name, "label": "Status" if name == "status_field" else meta.get_label(name)}
			for name in names
		)
		removed = [f.fieldname for f in meta.fields if f.in_list_view and f.fieldname not in names]
		save_listview_settings(dt, {"fields": json.dumps(fields)}, removed)
		if dt == "Item":
			for name, enabled in (("brand", 1), ("default_manufacturer_part_no", 1), ("variant_of", 0), ("has_variants", 0)):
				make_property_setter(dt, name, "in_standard_filter", str(enabled), "Check")


def check_existing_part_numbers():
	conflicts = frappe.db.sql(
		"""select manufacturer, trim(manufacturer_part_no)
           from `tabItem Manufacturer`
           group by manufacturer, trim(manufacturer_part_no)
           having count(*) > 1 or max(manufacturer_part_no regexp '^[[:space:]]|[[:space:]]$')
           limit 5"""
	)
	if conflicts:
		names = "、".join(f"{maker} / {mpn}" for maker, mpn in conflicts)
		frappe.throw(f"以下原厂料号重复或含首尾空白。请在安装前核对 {names}")


def part_index_name():
	# Frappe's MariaDB add_unique checks constraint names across schemas.
	suffix = sha256(frappe.conf.db_name.encode()).hexdigest()[:12]
	return f"component_trade_mpn_{suffix}"


def configure_optional_finance_navigation():
	from china_finance.setup import install

	# The finance workspace references a report delivered by the optional Akivision app.
	# Keep CORE_NAVIGATION intact so an old standard link is not preserved as a custom link.
	if not frappe.db.exists("Report", "China Cost Summary") and hasattr(install, "BUSINESS_NAVIGATION_GROUPS"):
		install.BUSINESS_NAVIGATION_GROUPS = tuple(
			(label, icon, tuple(link for link in links if link[0] != "China Cost Summary"))
			for label, icon, links in install.BUSINESS_NAVIGATION_GROUPS
		)


def install_item_layout():
	meta = frappe.get_meta("Item")
	fields = [f.fieldname for f in meta.fields]
	# Keep the actual Item fields editable on the first tab, including imported records.
	main_fields = [
		"item_code",
		"item_name",
		"item_group",
		"brand",
		"default_item_manufacturer",
		"default_manufacturer_part_no",
		"custom_component_units_column",
		"stock_uom",
		"custom_component_package",
		"custom_component_pack_uom",
		"custom_component_mpq",
		"custom_component_rohs",
		"custom_component_reach",
		"custom_component_stock_column",
		"country_of_origin",
		"customs_tariff_number",
		"shelf_life_in_days",
		"safety_stock",
		"valuation_method",
		"disabled",
		"custom_component_spec_section",
		"description",
		"custom_component_alternative_group",
		"allow_alternative_item",
		"custom_component_trade_defaults",
		"custom_component_standard_section",
	]
	order = [name for name in fields if name not in main_fields]
	start = order.index("naming_series") + 1
	order[start:start] = main_fields
	if meta.quick_entry:
		make_property_setter("Item", None, "quick_entry", "0", "Check", for_doctype=True).db_set(
			"module", "Component Trade"
		)
	if order != fields:
		setter = make_property_setter(
			"Item", None, "field_order", json.dumps(order), "Data", for_doctype=True
		)
		setter.db_set("module", "Component Trade")
	for field, prop, value, kind in (
		("details", "label", "基本资料", "Data"),
		("pricing_tab", "depends_on", "eval:!doc.__islocal && frappe.model.can_read('Item Price')", "Code"),
		("manufacturing", "hidden", "1", "Check"),
		("is_fixed_asset", "hidden", "1", "Check"),
		("auto_create_assets", "hidden", "1", "Check"),
		("is_grouped_asset", "hidden", "1", "Check"),
		("asset_category", "hidden", "1", "Check"),
		("asset_naming_series", "hidden", "1", "Check"),
		("is_customer_provided_item", "hidden", "1", "Check"),
		("default_item_manufacturer", "label", "原厂", "Data"),
		("default_manufacturer_part_no", "label", "原厂料号（MPN）", "Data"),
		("item_group", "label", "物料类别", "Data"),
		("description", "label", "规格描述 / 参数", "Data"),
		("stock_uom", "label", "计量单位", "Data"),
		("customs_tariff_number", "label", "HS 编码", "Data"),
		("valuation_method", "label", "计价方式", "Data"),
		("disabled", "label", "停用", "Data"),
	):
		if str(meta.get_field(field).get(prop)) != value:
			setter = make_property_setter("Item", field, prop, value, kind)
			setter.db_set("module", "Component Trade")


def install_party_layout():
	for dt in ("Customer", "Supplier"):
		meta = frappe.get_meta(dt)
		customer = dt == "Customer"
		section, column = (
			("defaults_tab", "column_break_14") if customer else ("defaults_section", "column_break_10")
		)
		party = dt.lower()
		labels = {
			party + "_type": "主体类型",
			section: "交易条件",
			"default_currency": "结算币种",
			"payment_terms": "账期（天） / 付款条件",
			"default_price_list": "价格等级 / 价格表",
			"tax_tab": "开票资料",
			"tax_id": "税号",
			"accounting_tab": "授信与往来科目",
			"accounts": "应收科目" if customer else "应付科目",
			party + "_primary_address": "默认收货地址",
			party + "_primary_contact": "默认联系人",
		}
		for name, label in labels.items():
			if meta.get_label(name) != label:
				make_property_setter(dt, name, "label", label, "Data").db_set("module", "Component Trade")
		if meta.quick_entry:
			make_property_setter(dt, None, "quick_entry", "0", "Check", for_doctype=True).db_set(
				"module", "Component Trade"
			)

		fields = [f.fieldname for f in meta.fields]
		trade_terms = [
			"custom_component_settlement",
			"payment_terms",
			"default_price_list",
			column,
			"default_currency",
			"custom_component_exchange_type",
		]
		order = [name for name in fields if name not in trade_terms]
		start = order.index(section) + 1
		order[start:start] = trade_terms
		if order != fields:
			make_property_setter(dt, None, "field_order", json.dumps(order), "Data", for_doctype=True).db_set(
				"module", "Component Trade"
			)


def install_purchase_order_layout():
	dt = "Purchase Order Item"
	meta = frappe.get_meta(dt)
	properties = (
		("brand", "label", "品牌", "Data"),
		("brand", "hidden", "0", "Check"),
		("brand", "in_list_view", "1", "Check"),
		("schedule_date", "label", "交货日期", "Data"),
		("qty", "label", "数量", "Data"),
		("uom", "label", "单位", "Data"),
		("rate", "label", "单价", "Data"),
		("amount", "label", "金额", "Data"),
		("received_qty", "label", "已到货数量", "Data"),
		("received_qty", "hidden", "0", "Check"),
		("received_qty", "depends_on", "eval:1", "Code"),
		("received_qty", "in_list_view", "1", "Check"),
		("sales_order", "label", "关联销售订单", "Data"),
		("sales_order", "hidden", "0", "Check"),
		("item_tax_template", "label", "税率模板", "Data"),
		("item_tax_template", "hidden", "0", "Check"),
	)
	for fieldname, prop, value, kind in properties:
		field = meta.get_field(fieldname)
		if not field or str(field.get(prop) or "0") == value:
			continue
		setter = make_property_setter(dt, fieldname, prop, value, kind)
		setter.db_set("module", "Component Trade")

	po_meta = frappe.get_meta("Purchase Order")
	shipping_address = po_meta.get_field("shipping_address")
	if shipping_address and shipping_address.label != "收货地址":
		setter = make_property_setter("Purchase Order", "shipping_address", "label", "收货地址", "Data")
		setter.db_set("module", "Component Trade")

	# Move the existing links only; keep ERPNext's supplier/address handlers intact.
	fields = [field.fieldname for field in po_meta.fields]
	address_columns = (
		("column_break_7", ("supplier_address", "dispatch_address", "billing_address")),
		("column_break1", ("contact_person", "shipping_address")),
	)
	moved_fields = {name for _, names in address_columns for name in names}
	order = [name for name in fields if name not in moved_fields]
	for anchor, names in address_columns:
		if anchor not in order:
			continue
		index = order.index(anchor)
		order[index:index] = [name for name in names if name in fields]
	if order != fields:
		setter = make_property_setter(
			"Purchase Order", None, "field_order", json.dumps(order), "Data", for_doctype=True
		)
		setter.db_set("module", "Component Trade")

	for fieldname in (
		"custom_component_change_reason",
		"custom_component_breach",
		"custom_component_liable_party",
	):
		if not po_meta.get_field(fieldname):
			continue
		if int(po_meta.get_field(fieldname).get("hidden") or 0):
			continue
		setter = make_property_setter("Purchase Order", fieldname, "hidden", "1", "Check")
		setter.db_set("module", "Component Trade")


def install_purchase_order_fields():
	create_custom_fields(purchasing_fields())
	install_purchase_order_layout()
	from component_trade.purchase_order_state import backfill_po_business_states

	backfill_po_business_states()


def install_fields():
	from component_trade.branding import install_site_brand
	from component_trade.closing import closing_fields
	from component_trade.customs import customs_fields
	from component_trade.inventory import inventory_fields
	from component_trade.navigation import install_home_block
	from component_trade.quality import install_roles, quality_fields
	from component_trade.sales import sales_fields
	from component_trade.settlement import settlement_fields
	from component_trade.tax import tax_fields

	create_custom_fields(
		{
			"Item Group": [
				{
					"fieldname": "custom_component_group",
					"fieldtype": "Check",
					"label": "电子元器件类别",
					"insert_after": "is_group",
					"depends_on": "eval:!doc.is_group",
					"default": "0",
					"module": "Component Trade",
				}
			],
			"Brand": [
				{
					"fieldname": "custom_component_manufacturer",
					"fieldtype": "Link",
					"label": "对应原厂",
					"options": "Manufacturer",
					"insert_after": "brand",
					"unique": 1,
					"module": "Component Trade",
				}
			],
			"Item": [
				{
					"fieldname": "custom_component_package",
					"fieldtype": "Data",
					"length": 20,
					"label": "封装",
					"insert_after": "brand",
					"module": "Component Trade",
				}
			],
		}
	)
	create_custom_fields(master_fields())
	create_custom_fields(access_fields())
	install_purchase_order_fields()
	finance = finance_fields()
	# Upstream generates its mandatory hidden source_key in the voucher controller.
	voucher_fields = finance.pop(VOUCHER)
	create_custom_fields(finance)
	create_custom_fields({VOUCHER: voucher_fields}, ignore_validate=bool(frappe.flags.in_install))
	create_custom_fields(inventory_fields())
	create_custom_fields(sales_fields())
	create_custom_fields(settlement_fields())
	create_custom_fields(tax_fields())
	create_custom_fields(closing_fields())
	create_custom_fields(customs_fields())
	create_custom_fields(quality_fields())
	install_access()
	install_roles()
	install_workflow_fields()
	install_home_block()
	install_site_brand()
	from component_trade.draft_alerts import install_rules

	install_rules()
	install_item_layout()
	install_party_layout()
	install_master_lists()
	for field, prop, value in (
		("default_manufacturer_part_no", "read_only", 0),
		("default_manufacturer_part_no", "allow_in_quick_entry", 1),
		("brand", "allow_in_quick_entry", 1),
	):
		if int(frappe.get_meta("Item").get_field(field).get(prop) or 0) == value:
			continue
		if frappe.db.exists("Property Setter", {"doc_type": "Item", "field_name": field, "property": prop}):
			frappe.throw(f"物料已有自定义设置冲突。请核对 {field} 的 {prop}。")
		setter = make_property_setter("Item", field, prop, str(value), "Check")
		setter.db_set("module", "Component Trade")
	frappe.db.add_unique("Item Manufacturer", ["manufacturer", "manufacturer_part_no"], part_index_name())
	# The native default switch updates rows by item_code. Without this index
	# a concurrent save on a different Item can collide with a table-wide scan.
	frappe.db.add_index("Item Manufacturer", ["item_code"], "component_trade_item_code")
	for party in ("Customer", "Supplier"):
		field = party.lower() + "_name"
		index = "component_trade_" + field + "_" + part_index_name()[-12:]
		if not frappe.db.has_index("tab" + party, index):
			conflicts = frappe.db.sql(
				f"SELECT TRIM(`{field}`) FROM `tab{party}` GROUP BY TRIM(`{field}`) HAVING COUNT(*) > 1 "
				f"OR MAX(`{field}` REGEXP '^[[:space:]]|[[:space:]]$') LIMIT 5"
			)
			if conflicts:
				frappe.throw(f"{party} 安装前需核对同名或含首尾空格的档案。涉及 {conflicts}")
			frappe.db.add_unique(party, [field], index)


def remove_constraints():
	# Frappe also runs uninstall hooks during a dry run.
	if "component_trade" not in frappe.get_installed_apps():
		frappe.db.sql_ddl(
			f"ALTER TABLE `tabItem Manufacturer` DROP INDEX IF EXISTS `{part_index_name()}`, "
			"DROP INDEX IF EXISTS `component_trade_item_code`"
		)
		for party in ("Customer", "Supplier"):
			index = f"component_trade_{party.lower()}_name_{part_index_name()[-12:]}"
			frappe.db.sql_ddl(f"ALTER TABLE `tab{party}` DROP INDEX IF EXISTS `{index}`")
