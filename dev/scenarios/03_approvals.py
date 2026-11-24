"""Set up local procurement approval examples and a loopback-only email capture."""

import os
from pathlib import Path

import frappe
from frappe.utils.password import update_password
from component_trade.access import ADMIN, FINANCE
from frappe.utils import add_days, today


def seed():
	company = "Component Trade Lab"
	if not frappe.db.exists("User", "finance-b@ct.example"):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": "finance-b@ct.example",
				"first_name": "财务乙",
				"language": "zh",
				"send_welcome_email": 0,
				"role_profiles": [{"role_profile": FINANCE}],
			}
		).insert()
		update_password("finance-b@ct.example", Path("../config/lab-password").read_text().strip())
	if not frappe.db.exists("Employee", {"user_id": "finance-b@ct.example"}):
		dept = frappe.db.get_value("Employee", {"user_id": "finance@ct.example"}, "department")
		frappe.get_doc(
			{
				"doctype": "Employee",
				"first_name": "财务乙",
				"gender": "Other",
				"date_of_birth": "1990-05-01",
				"date_of_joining": "2025-01-01",
				"status": "Active",
				"company": company,
				"department": dept,
				"user_id": "finance-b@ct.example",
				"create_user_permission": 0,
			}
		).insert()
	for dt, key, names in (
		("Workflow State", "workflow_state_name", ("财务初审", "管理复核", "已通过", "已驳回")),
		("Workflow Action Master", "workflow_action_name", ("同意", "驳回")),
	):
		for name in names:
			if not frappe.db.exists(dt, name):
				frappe.get_doc({"doctype": dt, key: name}).insert()
	for title, mode, two in (("贸易采购常规审批", "或签", False), ("贸易采购双人会签", "会签", True)):
		if frappe.db.exists("Workflow", title):
			continue
		states = [("财务初审", FINANCE, mode)]
		if two:
			states.append(("管理复核", ADMIN, "或签"))
		transitions = []
		for i, (stage, role, _) in enumerate(states):
			next_state = states[i + 1][0] if i + 1 < len(states) else "已通过"
			transitions.extend(
				[
					{"state": stage, "action": "同意", "next_state": next_state, "allowed": role},
					{"state": stage, "action": "驳回", "next_state": "已驳回", "allowed": role},
				]
			)
		frappe.get_doc(
			{
				"doctype": "Workflow",
				"workflow_name": title,
				"document_type": "Component Approval Request",
				"workflow_state_field": "current_node",
				"is_active": 0,
				"states": [
					{
						"state": s,
						"doc_status": "0",
						"allow_edit": r,
						"custom_component_scope": "同公司",
						"custom_component_mode": m,
						"custom_component_hours": 8,
					}
					for s, r, m in [*states, ("已通过", ADMIN, "或签"), ("已驳回", ADMIN, "或签")]
				],
				"transitions": transitions,
			}
		).insert()
	dept = frappe.db.get_value("Employee", {"user_id": "buyer@ct.example"}, "department")
	for name, workflow, low, high in (
		("采购部常规订单", "贸易采购常规审批", 0, 1130),
		("采购部大额订单", "贸易采购双人会签", 1130, 0),
	):
		if not frappe.db.exists("Component Approval Rule", name):
			frappe.get_doc(
				{
					"doctype": "Component Approval Rule",
					"title": name,
					"source_type": "Purchase Order",
					"company": company,
					"department": dept,
					"workflow": workflow,
					"active": 1,
					"min_amount": low,
					"max_amount": high,
					"priority": 10,
					"notify_email": 1,
				}
			).insert()
	if not frappe.db.exists("Email Account", {"email_id": "approval@ct.example"}):
		frappe.get_doc(
			{
				"doctype": "Email Account",
				"email_account_name": "本地邮件验收",
				"email_id": "approval@ct.example",
				"enable_incoming": 0,
				"enable_outgoing": 1,
				"default_outgoing": 1,
				"smtp_server": "mail",
				"smtp_port": 1025,
				"use_tls": 0,
				"use_ssl_for_outgoing": 0,
				"no_smtp_authentication": 1,
				"always_use_account_email_id_as_sender": 1,
			}
		).insert()
	for suffix, qty in (
		("低于门槛", 99),
		("等于门槛", 100),
		("高于门槛", 101),
		("驳回重提", 30),
		("超时提醒", 20),
	):
		label = "M03 " + suffix
		if not frappe.db.exists("Purchase Order", {"custom_component_change_reason": label}):
			due = add_days(today(), 7)
			frappe.get_doc(
				{
					"doctype": "Purchase Order",
					"company": company,
					"supplier": "SGD00001",
					"transaction_date": today(),
					"schedule_date": due,
					"custom_component_change_reason": label,
					"items": [
						{
							"item_code": "ICJX000001",
							"uom": "PCS",
							"conversion_factor": 1,
							"qty": qty,
							"rate": 10,
							"schedule_date": due,
							"warehouse": "Stores - CTL",
						}
					],
				}
			).insert()
	return frappe.get_all(
		"Purchase Order",
		filters={"custom_component_change_reason": ["like", "M03 %"]},
		fields=["name", "custom_component_change_reason", "grand_total"],
		order_by="name",
	)


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	try:
		frappe.set_user("Administrator")
		print(seed())
		frappe.db.commit()
	finally:
		frappe.destroy()
