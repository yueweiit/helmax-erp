from contextvars import ContextVar
from hashlib import sha256

import frappe
from frappe.model.workflow import is_transition_condition_satisfied
from frappe.utils import add_to_date, cint, flt, get_datetime, now_datetime
from frappe.utils.user import get_users_with_role

from component_trade import audit
from component_trade.access import SCOPED, active_roles, query_condition
from component_trade.component_trade.doctype.component_approval_delegation.component_approval_delegation import (
	can_administer,
	valid_principals,
)

SUPPORTED = {
	"Purchase Order",
	"Quotation",
	"Sales Order",
	"Purchase Receipt",
	"Delivery Note",
	"Stock Entry",
	"Stock Reconciliation",
	"Pick List",
	"Payment Entry",
	"Journal Entry",
	"Component Expense Request",
}
REQUEST = "Component Approval Request"
RULE = "Component Approval Rule"
PENDING = "待审"
APPROVED = "已通过"
REJECTED = "已驳回"
processing = ContextVar("component_processing_approval", default=None)


def department_for(doc):
	if doc.get("department"):
		return doc.department
	for party in ("Customer", "Supplier"):
		name = doc.get(party.lower()) or (
			doc.get("party_name") if party == "Customer" and doc.get("quotation_to") == "Customer" else None
		)
		if name and (dept := frappe.db.get_value(party, name, "custom_component_department")):
			return dept
	for user in dict.fromkeys((doc.owner, frappe.session.user)):
		if dept := frappe.db.get_value(
			"Employee", {"user_id": user, "company": doc.company, "status": "Active"}, "department"
		):
			return dept


def base_amount(doc):
	for key in (
		"base_grand_total",
		"base_paid_amount",
		"total_debit",
		"total_outgoing_value",
		"total_incoming_value",
		"difference_amount",
		"amount",
	):
		if doc.get(key):
			return abs(flt(doc.get(key)))
	return 0


def matched_rule(doc, department):
	amount = base_amount(doc)
	rules = frappe.get_all(
		RULE,
		filters={
			"source_type": doc.doctype,
			"company": doc.company,
			"active": 1,
			"min_amount": ["<=", amount],
		},
		fields=[
			"name",
			"min_amount",
			"max_amount",
			"department",
			"priority",
			"custom_component_sales_exception",
		],
		order_by="priority asc, name asc",
	)
	applicable = [
		r
		for r in rules
		if (not r.max_amount or amount < r.max_amount)
		and (not r.department or r.department == department)
		and bool(r.custom_component_sales_exception)
		== bool(doc.get("custom_component_sales_exception") and doc.doctype in ("Sales Order", "Quotation"))
	]
	if not applicable:
		return
	best = min(applicable, key=lambda r: (r.priority, not bool(r.department), -r.min_amount, r.name))
	return frappe.get_doc(RULE, best.name)


def source_digest(dt, name):
	return sha256(f"{dt}\0{name}".encode()).hexdigest()


def active_request(doc):
	return frappe.db.get_value(REQUEST, {"open_source": source_digest(doc.doctype, doc.name)}, "name")


def lock_source(doctype, name, request_name=None):
	# MariaDB snapshot isolation can reject a locking read after another reviewer
	# commits. Retry only the top-level RPC's initial reads, before any action.
	for attempt in range(2):
		try:
			doc = frappe.get_doc(doctype, name, for_update=True)
			if request_name:
				approval = frappe.get_doc(REQUEST, request_name, for_update=True)
			else:
				approval = frappe.db.get_value(
					REQUEST, {"open_source": source_digest(doctype, name)}, "name", for_update=True
				)
			return doc, approval
		except frappe.QueryDeadlockError:
			if (
				attempt
				or not frappe.request
				or frappe.form_dict.cmd
				not in ("component_trade.approval.start", "component_trade.approval.decide")
			):
				raise
			frappe.db.rollback()


@frappe.whitelist()
def status_for(doctype, name):
	if doctype not in SUPPORTED:
		return {}
	doc = frappe.get_doc(doctype, name)
	doc.check_permission("read")
	if not frappe.has_permission(REQUEST, "read"):
		return {}
	last = frappe.get_list(
		REQUEST,
		filters={"source_type": doctype, "source_name": name},
		fields=["name", "status"],
		order_by="creation desc",
		limit=1,
	)
	return {
		"request": last[0] if last else None,
		"can_start": bool(
			doc.docstatus == 0
			and doc.has_permission("write")
			and matched_rule(doc, department_for(doc))
			and not active_request(doc)
		),
	}


def check_source_write(doc, method=None):
	if doc.is_new() or processing.get() == (doc.doctype, doc.name) or frappe.flags.in_migrate:
		return
	if doc.docstatus == 0 and active_request(doc):
		frappe.throw("单据正在审批。驳回修改后可重新送审。")


def require_approval(doc, method=None):
	if processing.get() == (doc.doctype, doc.name):
		return
	if active_request(doc) or matched_rule(doc, department_for(doc)):
		frappe.throw("请先从本单发起审批并完成全部节点。")


def stage_plan(workflow, source, department, initiator):
	state_map = {s.state: s for s in workflow.states}
	stage = workflow.states[0].state
	seen = set()
	rows = []
	while stage not in (APPROVED, REJECTED):
		if stage in seen or stage not in state_map:
			frappe.throw("流程包含循环或缺少节点。")
		seen.add(stage)
		state = state_map[stage]
		transitions = [
			t
			for t in workflow.transitions
			if t.state == stage and is_transition_condition_satisfied(t, source)
		]
		positive = [t for t in transitions if t.action == "同意"]
		negative = [t for t in transitions if t.action == "驳回" and t.next_state == REJECTED]
		if len(positive) != 1 or not any(t.allowed == positive[0].allowed for t in negative):
			frappe.throw(f"节点 {stage} 需要同一岗位的一条同意流转和一条驳回流转。")
		transition = positive[0]
		employees = {"company": source.company, "status": "Active"}
		if state.get("custom_component_scope") == "同部门":
			if not department:
				frappe.throw(f"节点 {stage} 需要发起部门。")
			employees["department"] = department
		users = set(get_users_with_role(transition.allowed)) & set(
			frappe.get_all("Employee", filters=employees, pluck="user_id")
		)
		if not transition.allow_self_approval:
			users.discard(initiator)
		users = sorted(u for u in users if frappe.has_permission(source.doctype, "read", doc=source, user=u))
		if not users:
			frappe.throw(f"审批节点 {stage} 没有能读取本单的有效岗位人员。")
		for u in users:
			rows.append(
				{
					"step": len(seen),
					"stage": stage,
					"role": transition.allowed,
					"mode": state.get("custom_component_mode") or "或签",
					"due_hours": flt(state.get("custom_component_hours")) or 24,
					"principal": u,
					"allow_self": transition.allow_self_approval,
				}
			)
		stage = transition.next_state
	if not rows or stage != APPROVED:
		frappe.throw("同意路径必须在审批通过节点结束。")
	return rows


@frappe.whitelist(methods=["POST"])
def start(doctype, name):
	if doctype not in SUPPORTED:
		frappe.throw("此类单据未接入审批。")
	doc, existing = lock_source(doctype, name)
	doc.check_permission("write")
	if existing:
		return existing
	if doc.docstatus != 0:
		frappe.throw("只有已保存的草稿可以送审。")
	doc.run_method("validate")
	if doc.doctype == "Purchase Order":
		from component_trade.receiving import validate_order_review

		validate_order_review(doc)
	department = department_for(doc)
	rule = matched_rule(doc, department)
	if not rule:
		frappe.throw("当前公司、部门和金额未匹配已启用的审批规则。")
	template = frappe.get_doc("Workflow", rule.workflow)
	rows = stage_plan(template, doc, department, frappe.session.user)
	req = frappe.get_doc(
		{
			"doctype": REQUEST,
			"source_type": doctype,
			"source_name": name,
			"company": doc.company,
			"department": department,
			"initiator": frappe.session.user,
			"amount": base_amount(doc),
			"currency": frappe.get_cached_value("Company", doc.company, "default_currency"),
			"status": PENDING,
			"rule": rule.name,
			"workflow": template.name,
			"rule_version": f"{rule.modified} / {template.modified}",
			"min_amount": rule.min_amount,
			"max_amount": rule.max_amount,
			"priority": rule.priority,
			"source_modified": doc.modified,
			"notify_email": rule.notify_email,
			"open_source": source_digest(doctype, name),
			"participants": rows,
		}
	)
	set_stage(req, 1)
	with processing.set((doctype, name)):
		req.insert(ignore_permissions=True)
		if doctype == "Purchase Order":
			from component_trade.purchase_order_state import sync_po_business_state

			sync_po_business_state(name, event="approval_start")
		notify_stage(req)
	return req.name


def set_stage(req, step):
	row = next(p for p in req.participants if p.step == step)
	req.step = step
	req.current_node = row.stage
	req.due_at = add_to_date(now_datetime(), hours=row.due_hours)


def eligible(req, user):
	if req.status != PENDING:
		return []
	delegated = valid_principals(user, req.source_type, req.company, req.department)
	rows = []
	for p in req.participants:
		if p.step != req.step or p.decision or (p.principal != user and p.principal not in delegated):
			continue
		if (not p.allow_self and user == req.initiator) or p.role not in frappe.get_roles(p.principal):
			continue
		if frappe.db.get_value("User", p.principal, "enabled"):
			rows.append(p)
	return rows


@frappe.whitelist()
def available_actions(name):
	req = frappe.get_doc(REQUEST, name)
	req.check_permission("read")
	return [r.principal for r in eligible(req, frappe.session.user)]


@frappe.whitelist(methods=["POST"])
def decide(name, action, comment, step, principal=None):
	if action not in ("同意", "驳回") or not (comment or "").strip():
		frappe.throw("请选择同意或驳回并填写审批意见。")
	source_type, source_name = frappe.db.get_value(REQUEST, name, ["source_type", "source_name"])
	source, req = lock_source(source_type, source_name, name)
	source.check_permission("read")
	req.check_permission("read")
	user = frappe.session.user
	if cint(step) != req.step or req.status != PENDING:
		if (
			action == "同意"
			and req.status == APPROVED
			and any(
				p.step == cint(step) and p.principal == user and p.decision == "已由同组处理"
				for p in req.participants
			)
		):
			return req.status
		if any(
			p.step == cint(step)
			and p.actor == user
			and p.decision == action
			and (not principal or p.principal == principal)
			for p in req.participants
		):
			return req.status
		frappe.throw("本节点已处理。请刷新审批记录。")
	choices = eligible(req, user)
	row = next((p for p in choices if p.principal == (principal or user)), None)
	if not row and not principal and len(choices) == 1:
		row = choices[0]
	if not row:
		if any(
			p.actor == user
			and p.step == req.step
			and p.decision == action
			and (not principal or p.principal == principal)
			for p in req.participants
		):
			return req.status
		frappe.throw("当前账号没有此节点的有效审批授权。", frappe.PermissionError)
	if get_datetime(source.modified) != get_datetime(req.source_modified) or source.docstatus != 0:
		if action != "驳回":
			frappe.throw("来源单据版本已变化。请驳回后重新送审。")
	row.decision, row.actor, row.acted_at, row.comment = action, user, now_datetime(), comment.strip()
	audit.record(
		source,
		"审批" + action,
		row.comment,
		{"审批单": req.name, "节点": row.stage, "应处理人": row.principal, "实际处理人": user},
	)
	current = [p for p in req.participants if p.step == req.step]
	with processing.set((source_type, source_name)):
		if action == "驳回":
			req.status = REJECTED
		elif row.mode == "或签" or all(p.decision == "同意" for p in current):
			for other in current:
				if not other.decision:
					other.decision = "已由同组处理"
			if any(p.step > req.step for p in req.participants):
				close_tasks(req)
				set_stage(req, req.step + 1)
				req.save(ignore_permissions=True)
				notify_stage(req)
				return req.status
			source.flags.ignore_permissions = True
			with audit.action_reason.set(row.comment):
				source.submit()
			req.status = APPROVED
		if req.status != PENDING:
			req.open_source = None
			req.current_node = req.status
			close_tasks(req)
		else:
			close_tasks(req, users={user, row.principal} - {p.principal for p in current if not p.decision})
		req.save(ignore_permissions=True)
		if source_type == "Purchase Order" and req.status == REJECTED:
			from component_trade.purchase_order_state import sync_po_business_state

			sync_po_business_state(source_name, event="approval_rejected", reason=row.comment)
	return req.status


def close_tasks(req, users=None):
	filters = {"reference_type": REQUEST, "reference_name": req.name, "status": "Open"}
	if users is not None:
		if not users:
			return
		filters["allocated_to"] = ["in", list(users)]
	for name in frappe.get_all("ToDo", filters=filters, pluck="name"):
		todo = frappe.get_doc("ToDo", name)
		todo.status = "Closed"
		todo.save(ignore_permissions=True)


def notify_stage(req, reminder=False):
	from frappe.utils import escape_html

	recipients = {p.principal for p in req.participants if p.step == req.step and not p.decision}
	delegates = frappe.get_all(
		"Component Approval Delegation",
		filters={
			"delegator": ["in", list(recipients)],
			"active": 1,
			"source_type": req.source_type,
			"company": req.company,
		},
		pluck="delegate",
	)
	for user in delegates:
		if recipients & valid_principals(
			user, req.source_type, req.company, req.department
		) and frappe.has_permission(req.source_type, "read", doc=req.source_name, user=user):
			recipients.add(user)
	subject = f"{'审批超时提醒' if reminder else '待审批'} · {req.source_name} · {req.current_node}"
	for user in sorted(recipients):
		if not reminder:
			frappe.get_doc(
				{
					"doctype": "ToDo",
					"allocated_to": user,
					"assigned_by": req.initiator,
					"reference_type": REQUEST,
					"reference_name": req.name,
					"description": escape_html(subject),
					"date": req.due_at,
				}
			).insert(ignore_permissions=True)
		frappe.get_doc(
			{
				"doctype": "Notification Log",
				"for_user": user,
				"from_user": req.initiator,
				"type": "Alert",
				"subject": escape_html(subject),
				"document_type": REQUEST,
				"document_name": req.name,
			}
		).insert(ignore_permissions=True)
	if req.notify_email and recipients:
		frappe.sendmail(
			recipients=sorted(recipients),
			subject=subject,
			message=escape_html(subject),
			reference_doctype=REQUEST,
			reference_name=req.name,
			now=False,
		)


def remind_overdue():
	for name in frappe.get_all(
		REQUEST, filters={"status": PENDING, "due_at": ["<=", now_datetime()]}, pluck="name"
	):
		req = frappe.get_doc(REQUEST, name, for_update=True)
		if (
			req.status == PENDING
			and req.reminded_step != req.step
			and get_datetime(req.due_at) <= now_datetime()
		):
			notify_stage(req, reminder=True)
			req.db_set("reminded_step", req.step, update_modified=False)


def query(user=None, doctype=None):
	user = user or frappe.session.user
	if can_administer(user):
		return ""
	u = frappe.db.escape(user)
	table = "`tabComponent Approval Request`"
	t = frappe.db.escape(str(now_datetime()))
	assignment = f"""({table}.initiator={u} OR EXISTS (SELECT 1 FROM `tabComponent Approval Participant` p WHERE p.parent={table}.name AND
	(p.principal={u} OR p.actor={u} OR ({table}.status='待审' AND p.step={table}.step AND EXISTS
	(SELECT 1 FROM `tabComponent Approval Delegation` d WHERE d.delegate={u} AND d.delegator=p.principal AND d.active=1 AND d.company={table}.company
	AND d.source_type={table}.source_type AND (COALESCE(d.department,'')='' OR d.department={table}.department) AND d.starts_at<={t} AND d.ends_at>{t})))))"""
	if not active_roles(user):
		return assignment
	visible_sources = []
	for dt in sorted(SUPPORTED):
		if not frappe.db.exists("DocType", dt) or not frappe.has_permission(dt, "read", user=user):
			continue
		condition = query_condition(user, dt) if dt in SCOPED else ""
		access = f"{table}.source_type={frappe.db.escape(dt)}"
		if condition:
			access += f" AND {table}.source_name IN (SELECT name FROM `tab{dt}` WHERE {condition})"
		visible_sources.append("(" + access + ")")
	return assignment + " AND (" + (" OR ".join(visible_sources) or "0=1") + ")"


def permission(doc, user=None, ptype="read", **kwargs):
	user = user or frappe.session.user
	if processing.get() == (doc.source_type, doc.source_name) or can_administer(user):
		return True
	if ptype not in ("read", "select", "report", "print"):
		return False
	clause = query(user)
	return bool(
		frappe.db.sql(f"SELECT 1 FROM `tabComponent Approval Request` WHERE name=%s AND {clause}", doc.name)
	) and frappe.has_permission(doc.source_type, "read", doc=doc.source_name, user=user)
