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
	}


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
