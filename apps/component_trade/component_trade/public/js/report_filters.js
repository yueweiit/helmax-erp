// Report scripts are rendered by Frappe before the Desk creates the filter controls.
// {% include "component_trade/public/js/report_layout.js" %}
frappe.provide("component_trade.reports");
component_trade.reports.settings = function (reportName) {
	const center = reportName === "Component Trade Reports";
	const ledger = reportName === "Component Settlement Ledger";
	const filters = frappe.query_report.report_doc.filters.map((df) => ({ ...df, trade_report: reportName }));
	for (const field of filters) {
		if (["source_name", "sales_order"].includes(field.fieldname)) {
			// A typed search term is not a selected document. Desk also refreshes on first paint.
			field.get_value = function () {
				return this.value || null;
			};
		}
	}
	const settings = { filters, after_datatable_render: component_trade.reports.fit_columns };
	if (!ledger && !filters.some((field) => field.fieldname === "company")) return settings;
	if (center) {
		const view = filters.find((f) => f.fieldname === "view");
		view.options = "\n" + view.options;
		view.on_change = (r) => {
			if (r._no_refresh || r.report_name !== reportName) return;
			// A dropdown change stays on the same Desk route, even while its data is loading.
			r.update_url_with_filters();
			frappe.app.sidebar.set_workspace_sidebar();
			return applyView(r);
		};
	}
	if (ledger) {
		const invoice = filters.find((f) => f.fieldname === "source_name");
		invoice.on_change = (r) => {
			if (r.report_name === reportName && !r._no_refresh) r.refresh(true);
		};
		invoice.get_options = () => frappe.query_report.get_filter_value("source_type");
		invoice.get_query = () => ({
			filters: {
				docstatus: 1,
				...(frappe.query_report.trade_defaults?.company
					? { company: frappe.query_report.trade_defaults.company }
					: {}),
			},
		});
		filters.find((f) => f.fieldname === "source_type").on_change = (r) => {
			if (r._no_refresh || r.report_name !== reportName) return;
			const field = r.get_filter("source_name");
			field.set_input("");
			field.awesomplete.list = [];
			r.last_ajax?.abort();
			r.toggle_report(false);
			r.toggle_message(true, __("请选择业务发票"));
		};
	}
	function setPeriod(r, from, to) {
		r.trade_dates = { from_date: from, to_date: to };
		for (const [name, date] of Object.entries(r.trade_dates)) {
			r.get_filter(name, false)?.set_input(date);
		}
	}
	function setCalendarMonth(r, date) {
		if (!date) return;
		const month = moment(date, "YYYY-MM-DD");
		setPeriod(
			r,
			month.clone().startOf("month").format("YYYY-MM-DD"),
			month.endOf("month").format("YYYY-MM-DD"),
		);
	}
	function readDefaults(r, keepPeriod) {
		return frappe.xcall("component_trade.reporting.report_defaults", {
			report_name: reportName,
			company: r.get_filter_value("company", false) || undefined,
			view: r.get_filter_value("view", false) || undefined,
			from_date: keepPeriod ? r.get_filter_value("from_date", false) || undefined : undefined,
			to_date: keepPeriod ? r.get_filter_value("to_date", false) || undefined : undefined,
		});
	}
	function display(r) {
		const ctx = r.trade_defaults;
		const view = r.get_filter_value("view", false);
		const statement = center && ctx.statements.includes(view);
		const group = r.get_filter("company", false);
		if (group) group.$wrapper.toggle(Boolean(statement));
		if (!center) return;
		const selected = ctx.dimensions[view] || [];
		for (const name of [
			"warehouse",
			"brand",
			"customer",
			"supplier",
			"item_code",
			"sales_person",
		]) {
			const filter = r.get_filter(name);
			filter.$wrapper.toggle(selected.includes(name));
			if (!selected.includes(name)) filter.set_input("");
		}
		r.get_filter("ledger_page").$wrapper.toggle(view === "库存台账");
		if (view !== "库存台账") r.get_filter("ledger_page").set_input(1);
	}
	async function applyView(r) {
		const view = r.get_filter_value("view");
		const ctx = r.trade_defaults;
		// A previously chosen interval takes priority over the most recent closed month.
		if (!r.trade_period_chosen && (ctx.statements.includes(view) || r.trade_statement)) {
			const updated = await readDefaults(r, false);
			if (r.report_name !== reportName || r.get_filter_value("view") !== view) return;
			setPeriod(r, updated.from_date, updated.to_date);
		} else if (ctx.statements.includes(view)) {
			setCalendarMonth(r, r.get_filter_value("to_date"));
		}
		r.trade_statement = ctx.statements.includes(view);
		display(r);
		r.refresh(true);
	}
	return {
		...settings,
		async onload(r) {
			const controls = r.filters;
			const range = ["from_date", "to_date"];
			r.trade_period_chosen = range.some((k) => r.get_filter_value(k, false));
			const ctx = await readDefaults(r, true);
			if (r.report_name !== reportName || r.filters !== controls) return;
			r.trade_defaults = ctx;
			r.get_filter("company", false)?.set_input(ctx.company);
			setPeriod(r, ctx.from_date, ctx.to_date);
			if (center) {
				r.trade_statement = ctx.statements.includes(ctx.view);
				const view = r.get_filter("view");
				view.df.options = ["", ...Object.keys(ctx.dimensions)];
				view.set_input(ctx.view);
				r.get_filter("company").on_change = () => {
					if (!r._no_refresh) return applyView(r);
				};
				for (const name of range) {
					r.get_filter(name).on_change = () => {
						const date = r.get_filter_value(name);
						if (r._no_refresh || date === r.trade_dates[name]) return;
						r.trade_period_chosen = true;
						r.trade_dates[name] = date;
						if (ctx.statements.includes(r.get_filter_value("view"))) {
							setCalendarMonth(r, r.get_filter_value(name));
						}
						r.refresh(true);
					};
				}
			}
			const warehouse = r.get_filter("warehouse", false);
			if (warehouse)
				warehouse.get_query = () => ({
					filters: { company: r.get_filter_value("company"), is_group: 0 },
				});
			display(r);
		},
	};
};
