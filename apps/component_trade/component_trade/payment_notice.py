"""Sales-side presentation helpers for ERPNext Payment Requests.

Payment Request and Payment Entry remain the source of truth.  This module only
projects their standard state into unambiguous sales-facing wording.
"""

import frappe
from frappe import _
from frappe.utils import flt


SALES_REFERENCES = {"Sales Invoice", "Sales Order"}

STATUS_LABELS = {
	"Draft": "通知草稿",
	"Requested": "已发送，等待收款",
	"Initiated": "支付处理中",
	"Partially Paid": "部分收款",
	"Paid": "已收款",
	"Cancelled": "已取消",
}

STATUS_INDICATORS = {
	"Draft": "gray",
	"Requested": "orange",
	"Initiated": "blue",
	"Partially Paid": "yellow",
	"Paid": "green",
	"Cancelled": "gray",
}


def get_payment_posting_stage(payment_entry_name):
	"""Return the deferred voucher stage without changing accounting state."""
	payment = frappe.db.get_value(
		"Payment Entry", payment_entry_name, ["name", "company", "docstatus"], as_dict=True
	)
	if not payment:
		frappe.throw(_("收款凭证不存在。"))
	if payment.docstatus == 2:
		return {"code": "CANCELLED", "stage": _("已冲销"), "posted": False}
	if payment.docstatus == 0:
		return {"code": "DRAFT", "stage": _("草稿"), "posted": False}
	if not frappe.get_cached_value("Company", payment.company, "custom_component_defer_gl"):
		return {"code": "POSTED", "stage": _("正式到账"), "posted": True}
	voucher = frappe.db.get_value(
		"China Accounting Voucher",
		{"source_key": f"Posting|Payment Entry|{payment_entry_name}"},
		["name", "docstatus", "custom_component_review_state"],
		as_dict=True,
	)
	posted = bool(
		voucher
		and voucher.docstatus == 1
		and frappe.db.exists(
			"GL Entry",
			{"voucher_type": "Payment Entry", "voucher_no": payment_entry_name, "is_cancelled": 0},
		)
	)
	if posted:
		return {"code": "POSTED", "stage": _("正式到账"), "posted": True, "voucher": voucher.name}
	if voucher and voucher.custom_component_review_state == "已复核":
		return {"code": "PENDING_POST", "stage": _("待记账"), "posted": False, "voucher": voucher.name}
	return {
		"code": "PENDING_REVIEW",
		"stage": _("待财务复核"),
		"posted": False,
		"voucher": voucher.name if voucher else None,
	}


@frappe.whitelist()
def get_receipt_business_status(payment_entry_name):
	frappe.has_permission("Payment Entry", "read", payment_entry_name, throw=True)
	return get_payment_posting_stage(payment_entry_name)


def project_notice_status(status=None, docstatus=0):
	"""Return stable UI wording without changing the stored ERPNext status."""
	if int(docstatus or 0) == 2:
		status = "Cancelled"
	elif int(docstatus or 0) == 0:
		status = "Draft"
	status = status or "Draft"
	return {
		"status": status,
		"label": _(STATUS_LABELS.get(status, status)),
		"indicator": STATUS_INDICATORS.get(status, "gray"),
	}


def _validate_reference(reference_doctype, reference_name):
	if reference_doctype not in SALES_REFERENCES:
		frappe.throw(_("收款通知仅支持销售订单和销售发票。"))
	frappe.has_permission(reference_doctype, "read", reference_name, throw=True)


def get_effective_payment_requests(reference_doctype, reference_name):
	"""Return readable inward requests for a sales document, newest first."""
	_validate_reference(reference_doctype, reference_name)
	rows = frappe.get_list(
		"Payment Request",
		filters={
			"reference_doctype": reference_doctype,
			"reference_name": reference_name,
			"payment_request_type": "Inward",
		},
		fields=[
			"name",
			"docstatus",
			"status",
			"grand_total",
			"outstanding_amount",
			"currency",
			"company",
			"creation",
			"modified",
		],
		order_by="creation desc",
		limit_page_length=100,
	)
	result = []
	for row in rows:
		status, outstanding = _posted_status(row)
		projection = project_notice_status(status, row.docstatus)
		row.outstanding_amount = outstanding
		result.append({**dict(row), **projection})
	return result


def _posted_status(payment_request):
	"""Defer receipt recognition until its Payment Entry is formally posted."""
	status = payment_request.status
	outstanding = flt(payment_request.outstanding_amount)
	company = payment_request.get("company")
	if (
		payment_request.docstatus != 1
		or not company
		or not frappe.get_cached_value("Company", company, "custom_component_defer_gl")
	):
		return status, outstanding

	references = frappe.get_all(
		"Payment Entry Reference",
		filters={"payment_request": payment_request.name, "docstatus": 1},
		fields=["parent", "allocated_amount"],
	)
	parents = list({row.parent for row in references})
	gl_posted = (
		set(
			frappe.get_all(
				"GL Entry",
				filters={
					"voucher_type": "Payment Entry",
					"voucher_no": ["in", parents],
					"is_cancelled": 0,
				},
				pluck="voucher_no",
			)
		)
		if parents
		else set()
	)
	voucher_posted = (
		set(
			frappe.get_all(
				"China Accounting Voucher",
				filters={
					"source_doctype": "Payment Entry",
					"source_name": ["in", parents],
					"source_event": "Posting",
					"docstatus": 1,
				},
				pluck="source_name",
			)
		)
		if parents
		else set()
	)
	posted = gl_posted & voucher_posted
	settled = sum(flt(row.allocated_amount) for row in references if row.parent in posted)
	outstanding = max(flt(payment_request.grand_total) - settled, 0)
	if not settled:
		status = "Initiated" if payment_request.status == "Initiated" else "Requested"
	elif outstanding:
		status = "Partially Paid"
	else:
		status = "Paid"
	return status, outstanding


@frappe.whitelist()
def get_sales_notice_summary(reference_doctype, reference_name):
	"""Return a read-only summary; no request or accounting state is mutated."""
	requests = get_effective_payment_requests(reference_doctype, reference_name)
	active = [row for row in requests if row["status"] != "Cancelled"]
	priority = {
		"Partially Paid": 5,
		"Requested": 4,
		"Initiated": 3,
		"Draft": 2,
		"Paid": 1,
	}
	current = max(active, key=lambda row: (priority.get(row["status"], 0), row["creation"])) if active else None
	return {
		"count": len(requests),
		"active_count": len(active),
		"current": current,
		"requests": requests,
		"requested_amount": sum(flt(row.get("grand_total")) for row in active),
		"outstanding_amount": sum(flt(row.get("outstanding_amount")) for row in active),
		"message": _("发送收款通知不会改变发票付款状态；实际到账以收款会计凭证正式过账后的核销结果为准。"),
	}


def sync_notice_projection_from_payment_entry(doc, method=None):
	"""Hook boundary for Payment Entry changes.

	The projection is calculated on read, so no database write is required.  The
	function deliberately only validates the affected references and stays
	idempotent for submit/cancel/update-after-submit events.
	"""
	if doc.doctype != "Payment Entry":
		return []
	return sorted(
		{
			(row.reference_doctype, row.reference_name)
			for row in doc.get("references", [])
			if row.reference_doctype in SALES_REFERENCES and row.reference_name
		}
	)


def sync_notice_projection_from_request(doc, method=None):
	"""Hook boundary for Payment Request changes; intentionally write-free."""
	if (
		doc.doctype == "Payment Request"
		and doc.get("payment_request_type") == "Inward"
		and doc.get("reference_doctype") in SALES_REFERENCES
	):
		return [(doc.reference_doctype, doc.reference_name)]
	return []
