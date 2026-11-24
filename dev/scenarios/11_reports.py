"""Exercise the full §10 catalogue via the same Frappe query-report endpoint as Desk."""

import json
import os

import frappe
from component_trade.reporting import FIN, PURCHASE, SALES, STOCK
from frappe.desk.query_report import run


def seed():
	for v in SALES + PURCHASE + STOCK + FIN + ["经营看板"]:
		closed = v in FIN[-3:]
		filters = {
			"view": v,
			"company": "CT Closing Lab" if closed else "Component Trade Lab",
			"from_date": "2026-10-01" if closed else "2026-11-01",
			"to_date": "2026-10-31" if closed else "2026-11-30",
		}
		frappe.set_user("finance@ct.example")
		r = run("Component Trade Reports", json.dumps(filters), ignore_prepared_report=True)
		print(
			v,
			len(r["result"]),
			[
				row["current"]
				for row in r["result"]
				if row.get("statement") in ("资产总计", "净利润", "现金及现金等价物净增加额")
			],
		)
	frappe.set_user("Administrator")


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	try:
		seed()
	finally:
		frappe.destroy()
