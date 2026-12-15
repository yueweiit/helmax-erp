import frappe

from component_trade.access import BUYING, FINANCE, STOCK

RULE_NAME = "自动生成会计凭证待处理"
RESPONSIBLE_ROLES = {
	"China Accounting Voucher": (FINANCE, "China Finance Auditor"),
	"Material Request": (BUYING, "Purchase Manager", "Purchase User"),
	"Purchase Receipt": (STOCK, "Stock Manager", "Stock User"),
	"Journal Entry": (FINANCE, "Accounts Manager", "Accounts User"),
	"China Tax Invoice Request": (FINANCE, "China Tax Specialist"),
	"Stock Entry": (STOCK, "Stock Manager", "Stock User"),
	"Payment Request": (FINANCE, "Accounts Manager", "Accounts User"),
}


def notify_generated_draft(doc):
	"""Create one Desk alert for each responsible user when automation leaves a draft."""
	if doc.docstatus != 0 or not doc.meta.is_submittable:
		return []
	roles = RESPONSIBLE_ROLES.get(doc.doctype, ())
	role_users = frappe.get_all(
		"Has Role",
		filters={"role": ["in", roles], "parenttype": "User"},
		pluck="parent",
	) if roles else []
	candidates = set(role_users)
	if doc.owner not in (None, "", "Administrator", "Guest"):
		candidates.add(doc.owner)
	users = frappe.get_all(
		"User",
		filters={"name": ["in", list(candidates)], "enabled": 1, "user_type": "System User"},
		pluck="name",
	) if candidates else []
	document_label = frappe._(doc.doctype)
	subject = f"系统已生成{document_label}草稿：{doc.name}"
	created = []
	for user in users:
		if not frappe.has_permission(doc.doctype, "read", doc=doc, user=user):
			continue
		if frappe.db.exists(
			"Notification Log",
			{"for_user": user, "document_type": doc.doctype, "document_name": doc.name, "subject": subject},
		):
			continue
		created.append(
			frappe.get_doc({
				"doctype": "Notification Log",
				"type": "Alert",
				"for_user": user,
				"from_user": doc.owner,
				"document_type": doc.doctype,
				"document_name": doc.name,
				"subject": subject,
				"email_content": f"系统已自动生成{document_label}草稿 {doc.name}，请及时核对并处理。",
			}).insert(ignore_permissions=True).name
		)
	return created


def notify_payment_request(doc, method=None):
	if doc.reference_doctype and doc.reference_name:
		notify_generated_draft(doc)


def voucher_reviewers(doc):
	"""Return the draft owner and any independent enabled voucher reviewers."""
	users = frappe.get_all(
		"Has Role",
		filters={"role": ["in", [FINANCE, "China Finance Auditor"]], "parenttype": "User"},
		pluck="parent",
	)
	prepared_by = doc.prepared_by or doc.owner
	candidates = set(users)
	candidates.add(prepared_by)
	return [
		user
		for user in frappe.get_all(
		"User",
		filters={
			"name": ["in", list(candidates)],
			"enabled": 1,
			"user_type": "System User",
		},
		pluck="name",
		)
	]


def install_rules():
	if not frappe.db.exists("DocType", "Draft Notification Rule"):
		return
	values = {
		"enabled": 1,
		"document_type": "China Accounting Voucher",
		"trigger_type": "Document Event",
		"trigger_event": "After Insert",
		"recipient_type": "Custom Method",
		"custom_method": "component_trade.draft_alerts.voucher_reviewers",
		"respect_permissions": 1,
		"include_owner": 0,
		"deduplicate": 1,
		"notification_channel": "Desk",
		"subject_zh": "系统已生成会计凭证草稿：{{ doc.name }}",
		"message_zh": '<p>系统已自动生成会计凭证草稿 <a href="{{ doc_url }}">{{ doc.name }}</a>，当前待财务复核处理。</p>',
		"subject": "Accounting voucher draft generated: {{ doc.name }}",
		"message": '<p>An accounting voucher was generated automatically: <a href="{{ doc_url }}">{{ doc.name }}</a>.</p>',
	}
	if frappe.db.exists("Draft Notification Rule", RULE_NAME):
		doc = frappe.get_doc("Draft Notification Rule", RULE_NAME)
		doc.update(values)
		doc.save(ignore_permissions=True)
	else:
		frappe.get_doc({"doctype": "Draft Notification Rule", "rule_name": RULE_NAME, **values}).insert(
			ignore_permissions=True
		)
