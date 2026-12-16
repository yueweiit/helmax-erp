// Another open Desk tab can keep making requests after the session is logged out elsewhere.
let redirectingExpiredSession = false;
$(document).ajaxError((_event, xhr) => {
	if (redirectingExpiredSession || xhr.status !== 403) return;
	const response = xhr.responseText || "";
	const sessionExpired = [
		"Login to access",
		"Log in to access",
		"请登录后访问",
		"not whitelisted",
		"未添加 @frappe.whitelist",
	].some(message => response.includes(message));
	if (!sessionExpired) return;
	redirectingExpiredSession = true;
	const target = `${location.pathname}${location.search}${location.hash}`;
	window.location.replace(`/login?redirect-to=${encodeURIComponent(target)}`);
});

// Normalize saved module links before the Desk router and the installed tab bar restore them.
(() => {
	const aliases = frappe.boot.trade_workspace_aliases;
	if (!aliases) return;
	const reportCenter = "Component Trade Reports";
	function onReportCenter() {
		const [page, name] = frappe.get_route() || [];
		return page === "query-report" && name === reportCenter;
	}
	// Reopening a Desk tab restores the bare path while QueryReport keeps its mounted filters.
	frappe.router.on("change", () => {
		const report = frappe.query_report;
		if (onReportCenter() && report?.report_name === reportCenter && !frappe.has_route_options()) {
			report.update_url_with_filters();
		}
	});
	// Core schedules refreshes on a shared QueryReport. A pending callback may run
	// after navigating to the next report, before its filter controls are mounted.
	const reports = frappe.views.QueryReport.prototype;
	const refreshReport = reports.refresh;
	reports.refresh = function (...args) {
		const owner = this.filters?.[0]?.df?.trade_report;
		if (owner) {
			const [page, name] = frappe.get_route();
			if (page !== "query-report" || name !== owner || this.report_name !== owner) return;
			const missing = this.filters.some(f => (f.df.mandatory || f.df.reqd) && !f.get_value());
			if (!this.prepared_report_name && missing) {
				this.hide_loading_screen();
				this.toggle_report(false);
				this.toggle_message(true, __("Please set filters"));
				return;
			}
			// Desk replaces the chart inside the same container on every refresh.
			if (owner === reportCenter) this.chart?.destroy();
		}
		return refreshReport.apply(this, args);
	};
	const refreshFilters = reports.refresh_report;
	reports.refresh_report = function (options) {
		if (this.report_name === reportCenter) {
			// A second click can arrive before the first has loaded the filter definitions.
			// Desk calls this again after loading them, with the first click's options.
			if (!onReportCenter() || this.report_settings?.filters?.[0]?.trade_report !== reportCenter) return;
			if (frappe.has_route_options()) options = frappe.route_options;
			this.last_ajax?.abort();
		}
		return refreshFilters.call(this, options);
	};
	// The installed tab bar restores tabs before Desk normally copies the authenticated identity.
	frappe.session.user = frappe.boot.user.name;
	const isCenterLink = link => link.link_type === "Report" && link.link_to === reportCenter;
	const item = frappe.ui.sidebar_item.TypeLink.prototype;
	const getPath = item.get_path;
	item.get_path = function () {
		if (isCenterLink(this.item) && this.item.url) return this.item.url;
		return getPath.call(this);
	};
	const home = "Component Trade";
	const slug = name => frappe.router.slug(name);
	const destinations = new Map(Object.entries(aliases).map(([name, target]) => [slug(name), target]));
	// A saved Workspace tab has an explicit type. A one-segment URL can also be a real DocType list.
	const documentLists = new Set(frappe.boot.user.can_read.map(slug));
	const workspacePaths = new Map([...destinations].filter(([legacy]) => !documentLists.has(legacy)));
	frappe.re_route[""] = slug(home);
	for (const [legacy, target] of workspacePaths) {
		frappe.re_route[legacy] = slug(target || home);
	}
	const landing = window.location.pathname.match(/^\/(desk|app)(?:\/([^/]+))?\/?$/);
	if (landing && (!landing[2] || workspacePaths.has(landing[2]))) {
		const canonical = slug(workspacePaths.get(landing[2]) || home);
		history.replaceState(history.state, "", "/desk/" + canonical + location.search + location.hash);
	}

	const tabKey = "custom_filters:desk_tabs:v1:" + location.host + ":" + frappe.boot.user.name;
	migrateStored(tabKey, state => {
		if (state.version !== 1 || !Array.isArray(state.tabs)) return;
		const tabs = new Map();
		for (const tab of state.tabs) {
			const route = tab.route;
			if (!Array.isArray(route)) continue;
			const workspace = route[0] === "Workspaces" && route.length === 2 ? route[1] : null;
			if (workspace && destinations.has(slug(workspace))) {
				const target = destinations.get(slug(workspace));
				if (state.active_route_key === tab.route_key) {
					state.active_route_key = target ? "Workspaces/" + target : null;
				}
				if (!target) continue;
				tab.route = ["Workspaces", target];
				tab.route_key = tab.route.join("/");
				tab.id = tab.route_key;
			}
			const prior = tabs.get(tab.route_key);
			if (prior) {
				prior.pinned = prior.pinned || tab.pinned;
				prior.last_accessed = Math.max(prior.last_accessed || 0, tab.last_accessed || 0);
			} else {
				tabs.set(tab.route_key, tab);
			}
		}
		state.tabs = [...tabs.values()];
	});
	migrateStored("sidebar_item_map", choices => {
		for (const [entity, names] of Object.entries(choices)) {
			if (!Array.isArray(names)) continue;
			const mapped = names.map(name => destinations.has(slug(name)) ? destinations.get(slug(name)) : name);
			choices[entity] = [...new Set(mapped.filter(name =>
				name && frappe.boot.workspace_sidebar_item[name.toLowerCase()]?.items
					.some(item => item.link_to === entity || item.label === entity)
			))];
			if (!choices[entity].length) delete choices[entity];
		}
	});
	const sidebar = frappe.ui.Sidebar.prototype;
	// Desk matches only the pathname. The authorized report links share it and differ by view.
	const reportMenus = new Map();
	for (const { label: workspace, items } of Object.values(frappe.boot.workspace_sidebar_item)) {
		for (const link of items) {
			if (!isCenterLink(link)) continue;
			const view = link.url ? new URL(link.url, location.origin).searchParams.get("view") : null;
			reportMenus.set(view, { workspace, label: link.label });
		}
	}
	function currentReportMenu(workspace) {
		const general = reportMenus.get(null);
		const requested = frappe.route_options?.view;
		// Keep the general center entry selected when its default or dropdown changes the URL.
		if (!requested && workspace === general?.workspace) return general;
		const report = frappe.query_report;
		const displayed = report?.report_name === reportCenter && report.get_filter_value("view", false);
		const view = requested || displayed || new URLSearchParams(location.search).get("view");
		return reportMenus.get(view) || general;
	}
	const isRouteInSidebar = sidebar.is_route_in_sidebar;
	sidebar.is_route_in_sidebar = function () {
		if (!onReportCenter()) return isRouteInSidebar.call(this);
		const menu = currentReportMenu(this.sidebar_title);
		const active = menu && this.$sidebar[0].querySelector(
			`.sidebar-item-container[data-id="${CSS.escape(menu.label)}"] > .standard-sidebar-item`
		);
		this.active_item?.removeClass("active-sidebar");
		this.active_item = active ? $(active) : null;
		return Boolean(active);
	};
	const resolveSidebar = sidebar.resolve_sidebar;
	sidebar.resolve_sidebar = function (entity, module) {
		const selected = resolveSidebar.call(this, entity, module);
		if (entity === reportCenter) return currentReportMenu(this.sidebar_title)?.workspace || selected;
		// ERPNext owns the DocTypes while this app owns their curated sidebars. Core's
		// app filter can discard every candidate when a bookmark has no prior sidebar.
		const candidates = this.preferred_sidebars || [];
		if (!candidates.length || candidates.includes(selected)) return selected;
		const preferred = module === "Accounts" ? "Trade Finance" : aliases[module];
		return candidates.includes(preferred) ? preferred : candidates[0];
	};
	const setupReload = sidebar.setup_reload;
	sidebar.setup_reload = function () {
		setupReload.call(this);
		// Core starts with an empty map and would overwrite the restored selections on the first render.
		const stored = localStorage.getItem("sidebar_item_map");
		if (stored) {
			try { this.item_sidebar_map = JSON.parse(stored) || {}; } catch { /* Keep the core default. */ }
		}
	};
	function migrateStored(key, update) {
		const raw = localStorage.getItem(key);
		if (!raw) return;
		try {
			const data = JSON.parse(raw);
			if (!data || typeof data !== "object") return;
			update(data);
			const next = JSON.stringify(data);
			if (next !== raw) localStorage.setItem(key, next);
		} catch {
			// The owning Desk component handles outdated or invalid storage formats.
		}
	}
})();

// Purchasing uses Material Requests for procurement. Warehouse transfers use Stock Entry.
frappe.ui.form.on("Material Request", {
	onload(frm) {
		if (frm.is_new() && frm.doc.material_request_type !== "Purchase") {
			return frm.set_value("material_request_type", "Purchase");
		}
	},
	refresh(frm) {
		const purpose = frm.is_new() ? "Purchase" : frm.doc.material_request_type;
		if (purpose) frm.set_df_property("material_request_type", "options", purpose);
	},
	setup(frm) {
		const previous = frm.cscript.custom_refresh;
		frm.cscript.custom_refresh = function (...args) {
			const result = previous?.apply(this, args);
			frm.remove_custom_button(__("Bill of Materials"), __("Get Items From"));
			return result;
		};
	},
});

const copiedSubcontractMessage = __("此副本保留了原单的委外属性。请从采购订单列表新建普通采购单。");
function updatePurchasePendingQty(frm, row) {
	row.custom_component_pending_qty = Math.max(0, flt(row.qty) - flt(row.received_qty));
	frm.fields_dict.items?.grid.grid_rows_by_docname[row.name]?.refresh_field("custom_component_pending_qty");
}

frappe.ui.form.on("Purchase Order", {
	refresh(frm) {
		frm.toggle_display("is_subcontracted", !frm.is_new() && Boolean(frm.doc.is_subcontracted));
		if (frm.is_new() && frm.doc.is_subcontracted) frm.set_intro(copiedSubcontractMessage, "orange");
		(frm.doc.items || []).forEach(row => updatePurchasePendingQty(frm, row));
	},
	items_add(frm, cdt, cdn) {
		updatePurchasePendingQty(frm, locals[cdt][cdn]);
	},
	validate(frm) {
		if (frm.is_new() && frm.doc.is_subcontracted) frappe.throw(copiedSubcontractMessage);
	},
});

frappe.ui.form.on("Purchase Order Item", {
	qty(frm, cdt, cdn) {
		updatePurchasePendingQty(frm, locals[cdt][cdn]);
	},
	received_qty(frm, cdt, cdn) {
		updatePurchasePendingQty(frm, locals[cdt][cdn]);
	},
});
