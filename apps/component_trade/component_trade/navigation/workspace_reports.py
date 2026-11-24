"""Turn authorized report views into native Desk sidebar deep links."""

import json
from urllib.parse import urlencode

import frappe

from component_trade.access import ADMIN
from component_trade.reporting import available_views


def filter_sidebar_reports(bootinfo):
	allowed = None
	for area in ("trade purchasing", "trade sales", "trade stock", "trade finance", "trade management"):
		sidebar = bootinfo.workspace_sidebar_item.get(area)
		if not sidebar:
			continue
		items = []
		for item in sidebar["items"]:
			if (
				area == "trade management"
				and item.get("link_to") == "Company"
				and (
					not {ADMIN, "System Manager"}.intersection(frappe.get_roles())
					or not frappe.has_permission("Company", "write")
				)
			):
				continue
			if item.get("link_to") == "Component Trade Reports" and item.get("route_options"):
				options = json.loads(item["route_options"])
				if allowed is None:
					allowed = available_views()
				if options["view"] not in allowed:
					continue
				# Frappe checks the report permission before this hook, but its SidebarItem
				# only passes route_options through for DocTypes and Pages.
				item = {
					**item,
					"url": "/desk/query-report/Component%20Trade%20Reports?" + urlencode(options),
				}
			items.append(item)
		sidebar["items"] = items
