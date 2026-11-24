// {% include "component_trade/public/js/report_layout.js" %}

frappe.query_reports["Component Item Register"] = {
	formatter(value, row, column, data, format) {
		if (column.fieldname === "name") {
			// The adjacent column already displays the full item name.
			return frappe.format(value, column, { label: value }, data);
		}
		return format(value, row, column, data);
	},

	after_datatable_render: component_trade.reports.fit_columns,
};
