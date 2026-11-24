import frappe
from erpnext.buying.report.supplier_quotation_comparison import supplier_quotation_comparison as comparison

from component_trade.report_context import period_filters


def execute(filters=None):
	filters = period_filters(filters)
	criteria = {
		"company": filters.company,
		"transaction_date": ["between", [filters.from_date, filters.to_date]],
	}
	if filters.supplier:
		criteria["supplier"] = filters.supplier
		filters.supplier = [filters.supplier]
	names = frappe.get_list("Supplier Quotation", filters=criteria, pluck="name", limit=0)
	if not names:
		return comparison.get_columns(filters), []
	filters.supplier_quotation = names
	if filters.item_code and not frappe.db.get_value(
		"Currency", frappe.db.get_default("currency") or "", "symbol"
	):
		# The upstream chart assumes a site-wide currency symbol. The table
		# remains meaningful on sites using per-company currency defaults.
		records = comparison.get_data(filters)
		table_filters = frappe._dict({**filters, "item_code": None})
		rows, _ = comparison.prepare_data(records, table_filters)
		return comparison.get_columns(filters), rows, comparison.get_message()
	return comparison.execute(filters)
