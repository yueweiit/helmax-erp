"""Allow the native Stock Entry form to read its two operational defaults."""

import frappe
from frappe import client
from frappe.utils import get_safe_filters

from component_trade.access import STOCK, active_roles, allowed_warehouses


def can_create_stock_entry():
	return (
		STOCK in active_roles(frappe.session.user)
		and not frappe.has_permission("Stock Settings", "read")
		and frappe.has_permission("Stock Entry", "create")
	)


@frappe.whitelist()
def get_value(doctype, fieldname, filters=None, as_dict=True, debug=False, parent=None):
	if (
		doctype == "Stock Settings"
		and fieldname == "sample_retention_warehouse"
		and get_safe_filters(filters) == {"name": "Stock Settings"}
		and can_create_stock_entry()
	):
		warehouse = frappe.db.get_single_value(doctype, fieldname)
		if warehouse not in allowed_warehouses(frappe.session.user, "Stock Entry"):
			warehouse = None
		return {fieldname: warehouse} if as_dict else warehouse
	return client.get_value(doctype, fieldname, filters, as_dict, debug, parent)


@frappe.whitelist()
def get_single_value(doctype, field):
	if doctype == "Stock Settings" and field == "disable_serial_no_and_batch_selector" and can_create_stock_entry():
		return frappe.db.get_single_value(doctype, field)
	return client.get_single_value(doctype, field)
