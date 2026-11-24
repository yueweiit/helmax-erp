import frappe
from frappe.model.document import Document
from frappe.utils import get_datetime, now_datetime

from component_trade.access import ADMIN


class ComponentApprovalDelegation(Document):
	def validate(self):
		if self.delegator == self.delegate or get_datetime(self.ends_at) <= get_datetime(self.starts_at):
			frappe.throw("委托双方须为不同账号且到期时间须晚于开始时间。")
		if not can_administer() and self.delegator != frappe.session.user:
			frappe.throw("只能维护本人发起的委托。", frappe.PermissionError)
		if self.active:
			for u in (self.delegator, self.delegate):
				if not frappe.db.get_value("User", u, "enabled"):
					frappe.throw("委托双方均需为启用账号。")
		if self.department and frappe.db.get_value("Department", self.department, "company") != self.company:
			frappe.throw("委托部门须属于授权公司。")


def can_administer(user=None):
	return bool(set(frappe.get_roles(user)) & {ADMIN, "System Manager"})


def query(user=None, doctype=None):
	user = user or frappe.session.user
	if can_administer(user):
		return ""
	escaped = frappe.db.escape(user)
	return f"(`tabComponent Approval Delegation`.delegator={escaped} OR `tabComponent Approval Delegation`.delegate={escaped})"


def permission(doc, user=None, ptype="read", **kwargs):
	user = user or frappe.session.user
	return (
		can_administer(user)
		or user == doc.delegator
		or (ptype in ("read", "select", "report") and user == doc.delegate)
	)


def valid_principals(delegate, source_type, company, department=None, at=None):
	if not frappe.db.get_value("User", delegate, "enabled"):
		return set()
	at = get_datetime(at) if at else now_datetime()
	rows = frappe.get_all(
		"Component Approval Delegation",
		filters={
			"delegate": delegate,
			"source_type": source_type,
			"company": company,
			"active": 1,
			"starts_at": ["<=", at],
			"ends_at": [">", at],
		},
		fields=["delegator", "department"],
	)
	return {
		row.delegator
		for row in rows
		if (not row.department or row.department == department)
		and frappe.db.get_value("User", row.delegator, "enabled")
	}
