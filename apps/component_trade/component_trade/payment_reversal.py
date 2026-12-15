import frappe
from frappe.utils import flt, get_datetime, now_datetime

from component_trade import audit


REQUEST = "Component Payment Reversal Request"
PENDING = "待审批"
APPROVED = "已批准"
REJECTED = "已驳回"
EXECUTED = "已冲销"
REQUEST_ROLES = {"元器件财务", "Accounts User", "China Finance Auditor", "China Finance Manager"}


def _require_requester():
	if frappe.session.user != "Administrator" and not (set(frappe.get_roles()) & REQUEST_ROLES):
		frappe.throw("当前岗位无权发起收款冲销。", frappe.PermissionError)


def _require_manager():
	if frappe.session.user != "Administrator" and "China Finance Manager" not in frappe.get_roles():
		frappe.throw("仅 China Finance Manager 可审批和执行收款冲销。", frappe.PermissionError)


def _posted_payment(name, for_update=False):
	doc = frappe.get_doc("Payment Entry", name, for_update=for_update)
	if doc.docstatus != 1:
		frappe.throw("仅可冲销已提交且尚未取消的收款凭证。")
	if not frappe.db.exists(
		"GL Entry", {"voucher_type": "Payment Entry", "voucher_no": name, "is_cancelled": 0}
	):
		frappe.throw("收款尚未正式过账，无需发起冲销。")
	return doc


def _impact(payment):
	return [
		{
			"reference_doctype": row.reference_doctype,
			"reference_name": row.reference_name,
			"allocated_amount": flt(row.allocated_amount),
			"payment_request": row.get("payment_request"),
		}
		for row in payment.get("references", [])
		if row.reference_name and flt(row.allocated_amount)
	]


@frappe.whitelist(methods=["POST"])
def request_payment_reversal(payment_entry, reason):
	_require_requester()
	if not (reason or "").strip():
		frappe.throw("请填写冲销原因。")
	payment = _posted_payment(payment_entry, for_update=True)
	payment.check_permission("read")
	existing = frappe.db.get_value(
		REQUEST, {"payment_entry": payment_entry, "status": ["in", [PENDING, APPROVED]]}, "name"
	)
	if existing:
		return existing
	request = frappe.get_doc(
		{
			"doctype": REQUEST,
			"payment_entry": payment.name,
			"company": payment.company,
			"posting_date": payment.posting_date,
			"party_type": payment.party_type,
			"party": payment.party,
			"amount": abs(flt(payment.paid_amount or payment.received_amount)),
			"currency": payment.paid_from_account_currency or payment.paid_to_account_currency,
			"initiator": frappe.session.user,
			"reason": reason.strip(),
			"status": PENDING,
			"source_modified": payment.modified,
			"impact_snapshot": frappe.as_json(_impact(payment)),
			"open_payment": payment.name,
		}
	).insert(ignore_permissions=True)
	audit.record(payment, "发起收款冲销", reason.strip(), {"冲销申请": request.name})
	return request.name


@frappe.whitelist(methods=["POST"])
def approve_payment_reversal(request_name, action, comment):
	_require_manager()
	if action not in ("批准", "驳回") or not (comment or "").strip():
		frappe.throw("请选择批准或驳回并填写意见。")
	request = frappe.get_doc(REQUEST, request_name, for_update=True)
	request.check_permission("read")
	if request.status != PENDING:
		frappe.throw("该冲销申请已处理。")
	if request.initiator == frappe.session.user:
		frappe.throw("发起人不能审批自己的冲销申请。", frappe.PermissionError)
	payment = _posted_payment(request.payment_entry, for_update=True)
	request.status = APPROVED if action == "批准" else REJECTED
	if action == "驳回":
		request.open_payment = None
	request.approver = frappe.session.user
	request.approved_at = now_datetime()
	request.approval_comment = comment.strip()
	request.save(ignore_permissions=True)
	audit.record(payment, f"收款冲销{action}", comment.strip(), {"冲销申请": request.name})
	return request.status


@frappe.whitelist(methods=["POST"])
def execute_payment_reversal(request_name):
	_require_manager()
	request = frappe.get_doc(REQUEST, request_name, for_update=True)
	request.check_permission("read")
	if request.status == EXECUTED:
		return request.payment_entry
	if request.status != APPROVED:
		frappe.throw("冲销申请尚未批准。")
	if request.initiator == frappe.session.user:
		frappe.throw("发起人不能执行自己的冲销申请。", frappe.PermissionError)
	payment = _posted_payment(request.payment_entry, for_update=True)
	if get_datetime(payment.modified) != get_datetime(request.source_modified):
		frappe.throw("收款凭证在申请后发生变化，请重新发起冲销。")
	if payment.company != request.company or abs(flt(payment.paid_amount or payment.received_amount)) != flt(
		request.amount
	):
		frappe.throw("收款凭证的公司或金额与申请快照不一致。")
	payment.flags.ignore_permissions = True
	with audit.action_reason.set(request.reason):
		payment.cancel()
	request.status = EXECUTED
	request.open_payment = None
	request.executed_by = frappe.session.user
	request.executed_at = now_datetime()
	request.save(ignore_permissions=True)
	audit.record(payment, "执行收款冲销", request.reason, {"冲销申请": request.name})
	return payment.name


@frappe.whitelist()
def get_payment_reversal_status(payment_entry):
	payment = frappe.get_doc("Payment Entry", payment_entry)
	payment.check_permission("read")
	row = frappe.db.get_value(
		REQUEST,
		{"payment_entry": payment_entry},
		["name", "status", "initiator"],
		order_by="creation desc",
		as_dict=True,
	)
	return row or {}


def query(user=None, doctype=None):
	user = user or frappe.session.user
	if user == "Administrator" or "China Finance Manager" in frappe.get_roles(user):
		return ""
	return f"`tab{REQUEST}`.initiator={frappe.db.escape(user)}"


def permission(doc, user=None, ptype="read", **kwargs):
	user = user or frappe.session.user
	if user == "Administrator" or "China Finance Manager" in frappe.get_roles(user):
		return True
	if ptype not in ("read", "select", "report", "print"):
		return False
	return doc.initiator == user
