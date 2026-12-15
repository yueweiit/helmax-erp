import frappe
from erpnext.accounts.report.accounts_payable import accounts_payable
from erpnext.accounts.report.accounts_receivable import accounts_receivable
from frappe.utils import date_diff, flt, today

from component_trade.access import ADMIN, FINANCE
from component_trade.master_data import field
from component_trade.report_context import company_filters


def settlement_fields():
	return {
		"Journal Entry": [
			field(
				"expense",
				"Link",
				"贸易报销单",
				"user_remark",
				options="Component Expense Request",
				unique=1,
				no_copy=1,
				read_only=1,
			)
		],
		"Bank Transaction": [
			field("unmatched_reason", "Small Text", "未达账原因", "description", allow_on_submit=1)
		],
		"Payment Request": [
			field(
				"send_email_notification",
				"Check",
				"发送邮件通知",
				"email_to",
				default="0",
				description="开启后，提交申请时向收件人发送付款通知；关闭时不发送邮件。",
			)
		],
	}


def configure_payment_request_email(doc, method=None):
	# ERPNext's hidden mute_email field defaults to sending. Trade requests opt in instead.
	doc.mute_email = 0 if doc.get("custom_component_send_email_notification") else 1


def finance_access():
	return frappe.session.user == "Administrator" or bool(
		set(frappe.get_roles())
		& {
			ADMIN,
			FINANCE,
			"Accounts Manager",
			"System Manager",
		}
	)


def require_finance():
	if not finance_access():
		frappe.throw("当前岗位无权查看财务往来。", frappe.PermissionError)


def check_allocations(doc, method=None, at_post=False):
	if not frappe.get_cached_value("Company", doc.company, "custom_component_defer_gl"):
		return
	grouped = {}
	for row in doc.references:
		if row.reference_doctype in ("Sales Invoice", "Purchase Invoice"):
			key = (row.reference_doctype, row.reference_name)
			grouped[key] = grouped.get(key, 0) + flt(row.allocated_amount)
	for (dt, name), amount in sorted(grouped.items()):
		inv = frappe.get_doc(dt, name, for_update=True)
		if inv.company != doc.company or inv.docstatus != 1:
			frappe.throw("结算来源须为同一公司有效的已审核发票。")
		if (
			at_post
			and inv.get("custom_component_defer_gl")
			and not frappe.db.exists(
				"China Accounting Voucher", {"source_key": f"Posting|{dt}|{name}", "docstatus": 1}
			)
		):
			frappe.throw(f"{name} 的财务凭证尚待记账，请先完成发票记账。")
		reservations = frappe.db.sql(
			"""SELECT r.allocated_amount FROM `tabPayment Entry Reference` r JOIN `tabPayment Entry` p ON p.name=r.parent
			JOIN `tabChina Accounting Voucher` v ON v.source_doctype='Payment Entry' AND v.source_name=p.name AND v.source_event='Posting'
			WHERE r.reference_doctype=%s AND r.reference_name=%s AND p.docstatus=1 AND p.name!=%s AND v.docstatus=0 AND v.custom_component_review_state IN ('待复核','已复核') FOR UPDATE""",
			(dt, name, doc.name or ""),
			as_list=True,
		)
		remaining = flt(
			inv.outstanding_amount - sum(r[0] for r in reservations), inv.precision("outstanding_amount")
		)
		if abs(amount) > abs(remaining) or amount * remaining < 0:
			frappe.throw(f"{name} 的待核销余额为 {remaining:g}，请核对已审核的收付款。")


def _invoice_posting_state(invoice):
	if not invoice.get("custom_component_defer_gl"):
		return {"ready": True, "code": "READY", "stage": "已记账"}
	voucher = frappe.db.get_value(
		"China Accounting Voucher",
		{"source_key": f"Posting|{invoice.doctype}|{invoice.name}"},
		["name", "docstatus", "custom_component_review_state"],
		as_dict=True,
	)
	posted = frappe.db.exists(
		"GL Entry",
		{"voucher_type": invoice.doctype, "voucher_no": invoice.name, "is_cancelled": 0},
	)
	if posted and voucher and voucher.docstatus == 1:
		return {"ready": True, "code": "READY", "stage": "已记账", "voucher": voucher.name}
	if not voucher:
		return {
			"ready": False,
			"code": "INVOICE_VOUCHER_MISSING",
			"stage": "凭证缺失",
			"next_action": "联系财务检查发票凭证",
		}
	stage = voucher.custom_component_review_state or "待复核"
	code = "INVOICE_VOUCHER_PENDING_POST" if stage == "已复核" else "INVOICE_VOUCHER_PENDING_REVIEW"
	return {
		"ready": False,
		"code": code,
		"stage": "待记账" if stage == "已复核" else "待复核",
		"next_action": "独立记账员过账" if stage == "已复核" else "财务复核",
		"voucher": voucher.name,
	}


@frappe.whitelist()
def check_invoice_receipt_readiness(invoice_name):
	invoice = frappe.get_doc("Sales Invoice", invoice_name)
	invoice.check_permission("read")
	if invoice.docstatus != 1 or invoice.is_return:
		frappe.throw("仅可为已提交的销售发票创建收款凭证。")
	result = _invoice_posting_state(invoice)
	if result.get("voucher") and not frappe.has_permission(
		"China Accounting Voucher", "read", result["voucher"]
	):
		result.pop("voucher", None)
	return result


def _default_receipt_account(invoice):
	bank_account = frappe.get_cached_value("Company", invoice.company, "default_bank_account")
	if bank_account:
		account = frappe.db.get_value("Bank Account", bank_account, "account")
		if account:
			return account
	return None


@frappe.whitelist()
def get_receipt_prerequisites(invoice_name, account=None):
	invoice = frappe.get_doc("Sales Invoice", invoice_name)
	invoice.check_permission("read")
	if invoice.docstatus != 1 or invoice.is_return:
		frappe.throw("仅可为已提交的销售发票创建收款凭证。")
	account = account or _default_receipt_account(invoice)
	account_type = frappe.get_cached_value("Account", account, "account_type") if account else None
	return {
		"account": account,
		"account_type": account_type,
		"requires_bank_reference": account_type == "Bank",
		"reference_date": today(),
	}


@frappe.whitelist()
def get_settleable_invoices(doctype, company, party=None):
	"""Return outstanding invoices whose receivable/payable entry is formally posted."""
	config = {
		"Sales Invoice": ("customer", "Customer"),
		"Purchase Invoice": ("supplier", "Supplier"),
	}
	if doctype not in config:
		frappe.throw("仅支持销售应收单和采购应付单。")
	party_field, party_type = config[doctype]
	filters = {"company": company, "docstatus": 1, "outstanding_amount": [">", 0]}
	if party:
		filters[party_field] = party
	rows = frappe.get_list(
		doctype,
		filters=filters,
		fields=["name", party_field, "custom_component_defer_gl"],
		limit_page_length=0,
	)
	posted = (
		set(
			frappe.get_all(
				"GL Entry",
				filters={
					"voucher_type": doctype,
					"voucher_no": ["in", [row.name for row in rows]],
					"party_type": party_type,
					"is_cancelled": 0,
				},
				pluck="voucher_no",
			)
		)
		if rows
		else set()
	)
	eligible = [row.name for row in rows if not row.custom_component_defer_gl or row.name in posted]
	pending = [row.name for row in rows if row.custom_component_defer_gl and row.name not in posted]
	return {"eligible": eligible, "pending": pending}


def age_bucket(days):
	if days <= 0:
		return "current"
	if days <= 30:
		return "days30"
	if days <= 60:
		return "days60"
	if days <= 90:
		return "days90"
	return "older"


def ageing(filters):
	require_finance()
	f = company_filters(filters)
	f.report_date = f.report_date or today()
	f.side = f.side or "应收"
	if f.side not in ("应收", "应付"):
		frappe.throw("请选择应收或应付。")
	report = accounts_receivable if f.side == "应收" else accounts_payable
	args = frappe._dict(
		company=f.company,
		report_date=f.report_date,
		ageing_based_on="Due Date",
		calculate_ageing_with="Report Date",
		range="30,60,90",
		based_on_payment_terms=1,
	)
	if f.party:
		args.party = [f.party]
	result = report.execute(args)
	rows = []
	for d in result[1]:
		if not d.get("voucher_no") or not d.get("outstanding"):
			continue
		r = frappe._dict(d)
		r.days = date_diff(f.report_date, r.due_date or r.posting_date)
		r[age_bucket(r.days)] = r.outstanding
		rows.append(r)
	return rows
