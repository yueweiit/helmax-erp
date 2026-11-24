"""Shared development-site helpers for exercising the real finance review and posting actions."""

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from frappe.utils import getdate, today

from component_trade import finance


def current_cash_mapping(company, account):
	from china_finance.services.financial_statement import get_mappings, get_template

	date = getdate()
	template = get_template(company, "Cash Flow", date)
	row = next(row for row in get_mappings(company, template, date) if row.account == account)
	return frappe.get_doc("China Financial Statement Mapping", row.name)


def approve_voucher(source):
	name = frappe.db.get_value(finance.VOUCHER, {"source_key": f"Posting|{source.doctype}|{source.name}"})
	if not name:
		raise AssertionError(f"缺少来源凭证 {source.name}")
	try:
		frappe.set_user("finance@ct.example")
		finance.review(name, "核对业务明细、税额和科目")
		frappe.set_user("finance-b@ct.example")
		finance.post(name)
	finally:
		frappe.set_user("Administrator")
	return name


def payment(invoices, amounts, reference, bank, post=True):
	found = frappe.db.get_value("Payment Entry", {"reference_no": reference, "docstatus": 1})
	if found:
		return frappe.get_doc("Payment Entry", found)
	pe = get_payment_entry(invoices[0].doctype, invoices[0].name, bank_account=bank)
	pe.reference_no = reference
	pe.reference_date = today()
	pe.set("references", [])
	for inv, value in zip(invoices, amounts, strict=True):
		pe.append(
			"references",
			{
				"reference_doctype": inv.doctype,
				"reference_name": inv.name,
				"allocated_amount": value,
				"due_date": inv.due_date,
				"total_amount": inv.grand_total,
				"outstanding_amount": inv.outstanding_amount,
			},
		)
	pe.paid_amount = pe.received_amount = sum(amounts)
	pe.insert().submit()
	if post:
		approve_voucher(pe)
	return pe


def ensure_bank(company):
	account = frappe.db.get_value("Account", {"account_name": "联调结算银行", "company": company})
	if not account:
		account = (
			frappe.get_doc(
				{
					"doctype": "Account",
					"account_name": "联调结算银行",
					"parent_account": "Bank Accounts - CTL",
					"company": company,
					"account_type": "Bank",
				}
			)
			.insert()
			.name
		)
	frappe.db.set_value("Company", company, "default_bank_account", account)
	bank = "本地验收银行"
	if not frappe.db.exists("Bank", bank):
		frappe.get_doc({"doctype": "Bank", "bank_name": bank}).insert()
	bank_account = frappe.db.get_value("Bank Account", {"account": account, "company": company})
	if not bank_account:
		bank_account = (
			frappe.get_doc(
				{
					"doctype": "Bank Account",
					"bank": bank,
					"account_name": "联调基本户",
					"account": account,
					"is_company_account": 1,
					"is_default": 1,
					"bank_account_no": "CT-LAB-0001",
					"company": company,
				}
			)
			.insert()
			.name
		)
	return account, bank_account
