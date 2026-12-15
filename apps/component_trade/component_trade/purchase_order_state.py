"""Business state projection for Component Trade purchase orders.

ERPNext's docstatus/status remain authoritative for document and receiving/billing
semantics. This module maintains a separate, read-only business status projection.
"""

import frappe
from frappe.utils import flt

from component_trade import audit

FIELD = "custom_component_po_state"


def _enabled():
	return frappe.db.exists("Custom Field", {"dt": "Purchase Order", "fieldname": FIELD})


def _state_for(po):
	if po.docstatus == 2:
		return "已取消"
	if po.docstatus == 0:
		if po.get(FIELD) == "已作废":
			return "已作废"
		from component_trade.approval import PENDING, active_request, REQUEST

		last = frappe.db.get_value(
			REQUEST,
			{"source_type": "Purchase Order", "source_name": po.name},
			["status", "creation"],
			as_dict=True,
			order_by="creation desc",
		)
		if active_request(po) or (last and last.status == PENDING):
			return "待审核"
		return "草稿"
	if po.status == "Closed":
		return "已关闭"

	quantities = frappe.db.sql(
		"""SELECT i.name, i.qty, i.received_qty FROM `tabPurchase Order Item` i
		WHERE i.parent=%s AND i.parenttype='Purchase Order' AND i.parentfield='items'""",
		po.name,
		as_dict=True,
	)
	if quantities and all(flt(row.received_qty) >= flt(row.qty) for row in quantities):
		return "已到货"
	if any(flt(row.received_qty) > 0 for row in quantities):
		return "部分到货"
	return "已审核"


def sync_po_business_state(name, event=None, reason=None, responsible=None, record_change=True):
	"""Recompute and persist PO business state; safe to call repeatedly."""
	if not _enabled() or not frappe.db.exists("Purchase Order", name):
		return None
	po = frappe.get_doc("Purchase Order", name, for_update=True)
	previous = po.get(FIELD)
	state = _state_for(po)
	if previous == state:
		return state
	po.db_set(FIELD, state, update_modified=False)
	po.set(FIELD, state)
	if not record_change:
		return state
	changes = {"采购业务状态": [previous, state]}
	if event:
		changes["触发事件"] = event
	if responsible:
		changes["责任方"] = responsible
	audit.record(po, "采购业务状态变更", reason, changes)
	return state


def backfill_po_business_states():
	"""Initialize the projection for existing orders after the custom field is installed."""
	if not _enabled():
		return 0
	names = frappe.db.sql(
		f"SELECT name FROM `tabPurchase Order` WHERE IFNULL(`{FIELD}`, '')='' ORDER BY name",
		pluck=True,
	)
	for name in names:
		sync_po_business_state(name, event="migration", record_change=False)
	return len(names)


def on_po_validate(doc, method=None):
	if not _enabled():
		return
	previous = doc.get_doc_before_save()
	if previous and previous.get(FIELD) != doc.get(FIELD):
		frappe.throw("采购业务状态由系统根据审批、收货和关闭操作维护。")
	if doc.is_new() and doc.get(FIELD) not in (None, "", "草稿"):
		frappe.throw("新建采购订单的业务状态必须为草稿。")
	doc.set(FIELD, _state_for(doc))


def on_po_submit(doc, method=None):
	if _enabled():
		sync_po_business_state(doc.name, event="submit")


def on_po_cancel(doc, method=None):
	if _enabled():
		sync_po_business_state(doc.name, event="cancel", reason=audit.action_reason.get())


def on_receipt_change(receipt, method=None):
	if not _enabled():
		return
	orders = {row.purchase_order for row in receipt.get("items") or [] if row.get("purchase_order")}
	for name in sorted(orders):
		sync_po_business_state(name, event="purchase_receipt")


@frappe.whitelist(methods=["POST"])
def void_draft(name, reason):
	if not _enabled():
		frappe.throw("采购业务状态字段尚未安装。")
	if not (reason or "").strip():
		frappe.throw("请填写作废原因。")
	po = frappe.get_doc("Purchase Order", name, for_update=True)
	po.check_permission("write")
	if po.docstatus != 0 or po.get(FIELD) != "草稿":
		frappe.throw("只有未送审的采购订单草稿可以作废。")
	from component_trade.approval import active_request

	if active_request(po):
		frappe.throw("订单正在审批，不能作废。")
	if frappe.db.exists("Component Goods Arrival", {"purchase_order": name, "docstatus": ["<", 2]}):
		frappe.throw("订单已有到货通知，不能作废。")
	if frappe.db.sql(
		"""SELECT pr.name FROM `tabPurchase Receipt` pr
		JOIN `tabPurchase Receipt Item` pri ON pri.parent=pr.name
		WHERE pri.purchase_order=%s AND pr.docstatus<2 LIMIT 1""",
		name,
	):
		frappe.throw("订单已有采购收货记录，不能作废。")
	previous = po.get(FIELD)
	po.db_set(FIELD, "已作废", update_modified=False)
	po.set(FIELD, "已作废")
	audit.record(po, "作废采购草稿", reason.strip(), {"采购业务状态": [previous, "已作废"]})
	return po.name
