// {% include "component_trade/public/js/report_filters.js" %}

frappe.query_reports["Component Trade Reports"] = {
	...component_trade.reports.settings("Component Trade Reports"),
	after_refresh() {
		frappe.app.sidebar.set_workspace_sidebar();
	},
	after_datatable_render(table) {
		component_trade.reports.fit_columns(table);
		const r = frappe.query_report;
		const ledger = r.get_filter_value("view") === "库存台账";
		r.get_filter("ledger_page").$wrapper.toggle(ledger);
		const exportLabel = __("下载完整库存 Excel");
		const prevLabel = __("上一页");
		const nextLabel = __("下一页");
		for (const label of [exportLabel, prevLabel, nextLabel]) r.page.remove_inner_button(label);
		if (!ledger) return;
		if (r.trade_defaults.can_export_inventory)
			r.page.add_inner_button(exportLabel, () =>
				open_url_post("/api/method/component_trade.reporting.export_inventory", {
					filters: JSON.stringify(r.get_filter_values()),
				}),
			);
		const page = Number(r.get_filter_value("ledger_page")) || 1;
		if (page > 1)
			r.page.add_inner_button(prevLabel, () => r.set_filter_value("ledger_page", page - 1));
		if (r.data.length === 500)
			r.page.add_inner_button(nextLabel, () => r.set_filter_value("ledger_page", page + 1));
	},
	formatter(value, row, column, data, format) {
		const rendered = format(value, row, column, data);
		if (column.fieldname === "metric" && data?.report_view) {
			const filters = frappe.query_report.get_filter_values();
			const url = new URL(window.location.href);
			url.search = new URLSearchParams({ ...filters, view: data.report_view }).toString();
			return $("<a>").attr("href", url.href).text(value).prop("outerHTML");
		}
		return rendered;
	},
};
