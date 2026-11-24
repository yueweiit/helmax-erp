import json
from contextvars import ContextVar

import frappe
from frappe.utils import now_datetime

AMOUNTS = ("base_grand_total", "base_paid_amount", "total_debit", "total", "grand_total")
SECURITY_FIELDS = {
	"Component Approval Delegation": (
		"delegator",
		"delegate",
		"company",
		"department",
		"source_type",
		"starts_at",
		"ends_at",
		"active",
		"reason",
	),
	"User": ("enabled", "roles", "role_profiles"),
	"User Permission": ("user", "allow", "for_value", "applicable_for"),
	"Role Profile": ("roles",),
	"Stock Settings": ("allow_negative_stock", "allow_negative_stock_for_batch"),
	"Item": ("allow_negative_stock",),
	"Customer": ("custom_component_owner", "custom_component_department"),
	"Supplier": ("custom_component_owner", "custom_component_department"),
	"Custom DocPerm": (
		"parent",
		"role",
		"permlevel",
		"read",
		"write",
		"create",
		"delete",
		"submit",
		"cancel",
		"amend",
		"report",
		"export",
		"print",
	),
}
ACTIONS = {
	"on_submit": "审核提交",
	"on_cancel": "撤销审核",
	"on_update_after_submit": "审核后更正",
	"on_trash": "移除授权",
}
writing_audit = ContextVar("writing_component_audit", default=False)
action_reason = ContextVar("component_action_reason", default=None)


def snapshot(doc, key):
	value = doc.get(key) if doc else None
	if key in ("roles", "role_profiles"):
		field = "role" if key == "roles" else "role_profile"
		return sorted(row.get(field) for row in value or [])
	return value


def record(doc, action, reason=None, changes=None, previous=None):
	amount = next((f for f in AMOUNTS if doc.meta.has_field(f)), None)
	row = frappe.get_doc(
		{
			"doctype": "Component Audit Event",
			"reference_type": doc.doctype,
			"reference_name": doc.name,
			"action": action,
			"actor": frappe.session.user,
			"occurred_at": now_datetime(),
			"amount_before": previous.get(amount) if amount and previous else None,
			"amount_after": doc.get(amount) if amount else None,
			"currency": (
				frappe.get_cached_value("Company", doc.company, "default_currency")
				if doc.get("company")
				else doc.get("currency")
			),
			"reason": reason,
			"changes": json.dumps(changes, ensure_ascii=False, indent=2, default=str) if changes else None,
		}
	)
	with writing_audit.set(True):
		row.insert(ignore_permissions=True)
	return row.name


def money_changes(before, doc):
	changes = {}
	for df in doc.meta.fields:
		field = df.fieldname
		if df.fieldtype == "Currency":
			old, new = before.get(field), doc.get(field)
			if old != new:
				changes[field] = [old, new]
		elif df.fieldtype == "Table":
			keys = [
				child.fieldname
				for child in frappe.get_meta(df.options).fields
				if child.fieldtype == "Currency"
			]
			if not keys:
				continue
			old_rows = {row.name: row for row in before.get(field) or []}
			new_rows = {row.name: row for row in doc.get(field) or []}
			for row_name in sorted(old_rows.keys() | new_rows.keys()):
				for key in keys:
					old = old_rows[row_name].get(key) if row_name in old_rows else None
					new = new_rows[row_name].get(key) if row_name in new_rows else None
					if old != new:
						changes[f"{field}/{row_name}/{key}"] = [old, new]
	return changes


def observe(doc, method):
	if frappe.flags.in_install or frappe.flags.in_migrate or frappe.flags.in_uninstall:
		return
	before = doc.get_doc_before_save()
	action = ACTIONS.get(method)
	keys = SECURITY_FIELDS.get(doc.doctype, ())
	if method == "on_update":
		# Frappe calls on_update on submission as well. on_submit records that operation.
		if before and before.docstatus != doc.docstatus:
			return
		keys = (*keys, *(f for f in AMOUNTS if before and doc.meta.has_field(f)))
	changes = {}
	for k in keys:
		old, new = snapshot(before, k), snapshot(doc, k)
		if method == "on_trash":
			old, new = new, None
		if old != new:
			changes[k] = [old, new]
	if before and method != "on_trash":
		changes.update(money_changes(before, doc))
	if not action and not changes:
		return
	record(
		doc,
		action
		or ("授权变更" if any(k in SECURITY_FIELDS.get(doc.doctype, ()) for k in changes) else "金额更正"),
		action_reason.get()
		or doc.get("custom_component_change_reason")
		or doc.get("remarks")
		or doc.get("reason"),
		changes,
		before,
	)


@frappe.whitelist(methods=["POST"])
def cancel_with_reason(doctype, name, reason):
	if not reason or not reason.strip():
		frappe.throw("请填写撤销审核的原因。")
	doc = frappe.get_doc(doctype, name, for_update=True)
	doc.check_permission("cancel")
	with action_reason.set(reason.strip()):
		doc.cancel()
	return doc.name


def require_cancel_reason(doc, method=None):
	if not action_reason.get():
		frappe.throw("请使用“撤销并说明”填写原因后取消单据。")


def check_stock_exception(doc, method=None):
	for key in SECURITY_FIELDS[doc.doctype]:
		if (
			doc.get(key)
			and (doc.is_new() or doc.has_value_changed(key))
			and not doc.get("custom_component_change_reason")
		):
			frappe.throw("启用负库存例外须填写本次操作说明。")
