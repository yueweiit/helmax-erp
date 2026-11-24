import frappe
from frappe.model import get_permitted_fields

from component_trade.access import SALES_MANAGER, active_roles


@frappe.whitelist()
def item_details(ctx, doc=None, for_validate=False, overwrite_warehouse=True):
	from erpnext.stock.get_item_details import get_item_details

	roles = active_roles(frappe.session.user)
	if roles:
		values = frappe._dict(frappe.parse_json(ctx))
		for key, dt in (("customer", "Customer"), ("supplier", "Supplier"), ("warehouse", "Warehouse")):
			if values.get(key):
				frappe.get_doc(dt, values[key]).check_permission("select")
		if values.doctype:
			frappe.has_permission(values.doctype, "read", throw=True)
	out = get_item_details(ctx, doc, for_validate, overwrite_warehouse)
	if roles and SALES_MANAGER not in roles:
		for key in ("valuation_rate", "gross_profit", "incoming_rate", "last_purchase_rate"):
			out.pop(key, None)
	return out


@frappe.whitelist()
def valuation_rate(item_code, company, warehouse=None):
	from erpnext.stock.get_item_details import get_valuation_rate

	roles = active_roles(frappe.session.user)
	if roles and SALES_MANAGER not in roles:
		frappe.throw("当前岗位无权读取成本。", frappe.PermissionError)
	return get_valuation_rate(item_code, company, warehouse)


@frappe.whitelist()
def download_template(doctype, export_fields=None, export_records=None, export_filters=None, file_type="CSV"):
	from frappe.core.doctype.data_import.data_import import download_template as native

	if doctype == "Item" and export_records != "blank_template":
		frappe.has_permission(doctype, "export", throw=True)
	if active_roles(frappe.session.user):
		frappe.has_permission(doctype, "read", throw=True)
		meta = frappe.get_meta(doctype)
		export_fields = frappe.parse_json(export_fields) or {}
		for key, fields in export_fields.items():
			child = meta.get_field(key)
			dt = (
				doctype if key == doctype else child.options if child and child.fieldtype == "Table" else None
			)
			if not dt or not set(fields).issubset(get_permitted_fields(dt, parenttype=doctype)):
				frappe.throw("所选导出列超出当前岗位的字段权限。", frappe.PermissionError)
	return native(doctype, export_fields, export_records, export_filters, file_type)


@frappe.whitelist()
def export_data(
	doctype=None,
	parent_doctype=None,
	all_doctypes=True,
	with_data=False,
	select_columns=None,
	file_type="CSV",
	template=False,
	filters=None,
	export_without_column_meta=False,
):
	from frappe.core.doctype.data_export.exporter import export_data as native

	if active_roles(frappe.session.user):
		dt = doctype if isinstance(doctype, str) else doctype[0]
		meta = frappe.get_meta(dt)
		if meta.istable:
			frappe.throw("请从所属业务单据导出明细。", frappe.PermissionError)
		frappe.has_permission(dt, "export", throw=True)
		requested = frappe.parse_json(select_columns) or {}
		names = [dt, *(df.options for df in meta.get_table_fields())]
		columns = {}
		for name in names:
			permitted = set(get_permitted_fields(name, parenttype=dt))
			chosen = requested.get(name, []) if requested else permitted
			if not set(chosen).issubset(permitted):
				frappe.throw("所选导出列超出当前岗位的字段权限。", frappe.PermissionError)
			columns[name] = list(chosen)
		select_columns = frappe.as_json(columns)
	return native(
		doctype,
		parent_doctype,
		all_doctypes,
		with_data,
		select_columns,
		file_type,
		template,
		filters,
		export_without_column_meta,
	)
