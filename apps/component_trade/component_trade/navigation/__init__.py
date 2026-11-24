import json
from pathlib import Path

import frappe

from component_trade.access import TRADE_ROLES
from component_trade.branding import BRAND_MARK, apply_website_brand
from component_trade.finance import can_review_vouchers
from component_trade.navigation.workspace_reports import filter_sidebar_reports
from component_trade.report_context import active_company

HOME = "Component Trade"
LEGACY_AREAS = {
	"Buying": "Trade Purchasing",
	"Selling": "Trade Sales",
	"CRM": "Trade Sales",
	"Stock": "Trade Stock",
	"Accounting": "Trade Finance",
	"China Finance": "Trade Finance",
	"Invoicing": "Trade Finance",
	"Payments": "Trade Finance",
	"Banking": "Trade Finance",
	"Financial Reports": "Trade Finance",
	"Taxes": "Trade Finance",
	"Support": "Trade Service",
}
# Use the installed ERPNext artwork for the same business areas on the native icon bar.
ARTWORK = {
	"Trade Masters": "crm",
	"Trade Purchasing": "buying",
	"Trade Stock": "stock",
	"Trade Sales": "selling",
	"Trade Finance": "accounting",
	"Trade Service": "support",
	"Trade Management": "financial_reports",
}


def configure_trade_desk(bootinfo):
	sidebars = bootinfo.workspace_sidebar_item
	if HOME.lower() not in sidebars or not bootinfo.sysdefaults.get("setup_complete"):
		return

	menu = sidebars[HOME.lower()]["items"]
	pages = {page["name"]: page for page in bootinfo.workspaces["pages"]}
	areas = [
		entry["link_to"] for entry in menu if entry["link_type"] == "Workspace" and entry["link_to"] in pages
	]
	allowed = set(areas)
	# Keep the core role evaluation and the order of the versioned trade sidebar.
	bootinfo.workspaces["pages"] = [pages[name] for name in areas]
	bootinfo.workspace_sidebar_item = {name.lower(): sidebars[name.lower()] for name in areas}
	bootinfo.module_wise_workspaces = {"Component Trade": areas}
	bootinfo.app_data = [app for app in bootinfo.app_data if app["app_name"] == "component_trade"]
	for app in bootinfo.app_data:
		app.update(workspaces=areas, app_route="/desk/component-trade")

	native = {icon["label"]: icon for icon in bootinfo.desktop_icons}
	icons = []
	for index, name in enumerate(areas):
		# Bootstrap can return a user's old icon layout (including folders), even on upgrade.
		icon = dict(native.get(name, {}))
		icon.update(
			name=name,
			label=name,
			link_to=name,
			app="component_trade",
			icon_type="Link",
			link_type="Workspace Sidebar",
			parent_icon="",
			hidden=0,
			standard=1,
			idx=index,
			bg_color="blue",
		)
		if name == HOME:
			icon["logo_url"] = BRAND_MARK
		elif name in ARTWORK:
			icon["logo_url"] = f"/assets/erpnext/icons/desktop_icons/subtle/{ARTWORK[name]}.svg"
		icons.append(icon)
	bootinfo.desktop_icons = icons

	# Preserve legacy workspace bookmarks while removing modules outside this site's menu.
	old = (
		set(pages)
		| set(ARTWORK)
		| set(LEGACY_AREAS)
		| {
			"Desktop",
			"Manufacturing",
			"Subcontracting",
			"Quality",
			"Projects",
			"Assets",
			"Share Management",
			"Subscription",
		}
	) - allowed
	bootinfo.trade_workspace_aliases = {
		name: LEGACY_AREAS.get(name) if LEGACY_AREAS.get(name) in allowed else None for name in sorted(old)
	}


def add_trade_context(bootinfo):
	bootinfo.trade_can_review_vouchers = can_review_vouchers()
	configure_trade_desk(bootinfo)
	filter_sidebar_reports(bootinfo)
	if not TRADE_ROLES.intersection(frappe.get_roles()) and "Quality Manager" not in frappe.get_roles():
		return
	try:
		bootinfo.trade_company = active_company()
	except (frappe.PermissionError, frappe.ValidationError) as error:
		# People can still use their master data and personal tasks while a ledger is being assigned.
		bootinfo.trade_company_message = str(error)
		frappe.clear_last_message()


def resolve_upstream_assets(context):
	# The pinned custom_filters hook names a Python-package path instead of its Desk asset URL.
	scripts = context.get("app_include_js", [])
	path = "custom_filters/public/js/naming_series_i18n.js"
	if path in scripts:
		scripts[scripts.index(path)] = "/assets/custom_filters/js/naming_series_i18n.js"
	apply_website_brand(context)


def install_home_block():
	"""Keep the Desk widget in sync with the project's versioned markup and script."""
	folder = Path(__file__).parent
	name = "贸易业务导航"
	content = {
		key: (folder / file).read_text()
		for key, file in (("html", "home.html"), ("style", "home.css"), ("script", "home.js"))
	}
	queues = json.loads((folder / "queues.json").read_text())
	content["script"] = (
		f"const trade_queues = {json.dumps(queues, ensure_ascii=False)};\n" + content["script"]
	)
	if frappe.db.exists("Custom HTML Block", name):
		doc = frappe.get_doc("Custom HTML Block", name)
		if any(doc.get(key) != value for key, value in content.items()) or doc.private:
			doc.update({**content, "private": 0})
			doc.save()
	else:
		frappe.get_doc({"doctype": "Custom HTML Block", "name": name, "private": 0, **content}).insert()
