"""Seed only the dedicated local acceptance site. Test users share a local-only lab password."""

import os
from pathlib import Path

import frappe
from frappe.utils.password import update_password
from component_trade.access import ADMIN, BUYING, FINANCE, SALES, SALES_MANAGER, STOCK
from frappe.utils import add_days, today


def grant_business_company(company="Component Trade Lab"):
	if frappe.local.site != "component-trade.localhost":
		raise ValueError("此授权仅适用于本地演示站点。")
	for key in ("sales-a", "sales-b", "sales-n", "manager", "buyer", "stock", "cross"):
		values = {"user": key + "@ct.example", "allow": "Company", "for_value": company}
		if not frappe.db.exists("User Permission", values):
			frappe.get_doc({"doctype": "User Permission", **values}).insert()


def seed():
	company = "Component Trade Lab"
	password = Path("../config/lab-password").read_text().strip()
	staff = [
		("sales-a", "销售甲", SALES, "华南销售部"),
		("sales-b", "销售乙", SALES, "华南销售部"),
		("sales-n", "销售丙", SALES, "华东销售部"),
		("manager", "销售经理", SALES_MANAGER, "华南销售部"),
		("buyer", "采购甲", BUYING, "采购部"),
		("stock", "仓管甲", STOCK, "仓储部"),
		("finance", "财务复核", FINANCE, "财务部"),
		("admin", "主数据管理员", ADMIN, "管理部"),
		("cross", "采购兼仓管", BUYING, "采购部"),
	]
	for key, label, role, department in staff:
		user = key + "@ct.example"
		dept = frappe.db.get_value("Department", {"company": company, "department_name": department}, "name")
		if not dept:
			dept = (
				frappe.get_doc(
					{
						"doctype": "Department",
						"department_name": department,
						"company": company,
						"parent_department": "All Departments",
					}
				)
				.insert()
				.name
			)
		if not frappe.db.exists("User", user):
			profiles = [role, STOCK] if key == "cross" else [role]
			frappe.get_doc(
				{
					"doctype": "User",
					"email": user,
					"first_name": label,
					"language": "zh",
					"send_welcome_email": 0,
					"role_profiles": [{"role_profile": p} for p in profiles],
				}
			).insert()
			update_password(user, password)
		if not frappe.db.exists("Employee", {"user_id": user}):
			frappe.get_doc(
				{
					"doctype": "Employee",
					"first_name": label,
					"gender": "Other",
					"date_of_birth": "1990-01-01",
					"date_of_joining": "2025-01-01",
					"status": "Active",
					"company": company,
					"department": dept,
					"user_id": user,
					"create_user_permission": 0,
				}
			).insert()
	grant_business_company(company)
	for key in ("stock", "cross"):
		u = key + "@ct.example"
		permission = {"user": u, "allow": "Warehouse", "for_value": "Stores - CTL"}
		if not frappe.db.exists("User Permission", permission):
			frappe.get_doc({"doctype": "User Permission", **permission}).insert()
	for dt, key, name in (("Customer", "sales-a", "CGD00001"), ("Supplier", "buyer", "SGD00001")):
		doc = frappe.get_doc(dt, name)
		if doc.custom_component_owner != key + "@ct.example":
			doc.custom_component_owner = key + "@ct.example"
			doc.save()
	parties = {}
	for key, label in (
		("sales-a", "华南器件贸易（测试）"),
		("sales-b", "华南微电（权限样例）"),
		("sales-n", "华东芯材（权限样例）"),
	):
		name = frappe.db.exists("Customer", {"customer_name": label})
		if not name:
			customer = frappe.copy_doc(frappe.get_doc("Customer", "CGD00001"))
			customer.customer_name = label
			customer.custom_component_short_name = label[:4]
			customer.custom_component_owner = key + "@ct.example"
			name = customer.insert().name
		parties[key] = name
		ref = "M02-" + key
		if not frappe.db.exists("Sales Order", {"po_no": ref}):
			frappe.get_doc(
				{
					"doctype": "Sales Order",
					"company": company,
					"customer": name,
					"po_no": ref,
					"transaction_date": today(),
					"delivery_date": add_days(today(), 7),
					"items": [
						{"item_code": "ICJX000001", "qty": 10, "rate": 15, "warehouse": "Stores - CTL"}
					],
				}
			).insert()
	return parties


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	try:
		frappe.set_user("Administrator")
		print(seed())
		frappe.db.commit()
	finally:
		frappe.destroy()
