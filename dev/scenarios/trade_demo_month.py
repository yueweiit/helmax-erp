"""Prepare the October statements in the same synthetic company employees use in November."""

import importlib
import os
import sys

import frappe
from china_finance.services.reconciliation import generate_statement
from component_trade import closing
from component_trade.tests.ledger_fixtures import approve_voucher
from frappe.utils.file_manager import save_file

sys.path.insert(0, "/workspace/scenarios")
month = importlib.import_module("10_closing")
COMPANY = "Component Trade Lab"


def advances(bank):
	# Two deposits and their refunds give all three reconciliations real source lines.
	bank_gl = frappe.get_value("Bank Account", bank, "account")
	for kind, party, account, direction, day in (
		("Customer", "CGD00001", "Debtors - CTL", "Receive", "12"),
		("Supplier", month.SUP, "Creditors - CTL", "Pay", "15"),
		("Customer", "CGD00001", "Debtors - CTL", "Pay", "28"),
		("Supplier", month.SUP, "Creditors - CTL", "Receive", "30"),
	):
		date = "2026-10-" + day
		ref = f"CTL-DEMO-202610-{kind}-{direction}"
		key = frappe.get_value("Payment Entry", {"company": COMPANY, "reference_no": ref, "docstatus": 1})
		if key:
			payment = frappe.get_doc("Payment Entry", key)
		else:
			payment = (
				frappe.get_doc(
					{
						"doctype": "Payment Entry",
						"company": COMPANY,
						"payment_type": direction,
						"party_type": kind,
						"party": party,
						"posting_date": date,
						"reference_date": date,
						"reference_no": ref,
						"paid_from": account if direction == "Receive" else bank_gl,
						"paid_to": bank_gl if direction == "Receive" else account,
						"paid_amount": 80,
						"received_amount": 80,
					}
				)
				.insert()
				.submit()
			)
		approve_voucher(payment)


def reconcile(kind, reference):
	scope = frappe.get_value(
		"China Reconciliation Scope", {"company": COMPANY, "scope_type": kind, "reference_name": reference}
	)
	if not scope:
		scope = (
			frappe.get_doc(
				{
					"doctype": "China Reconciliation Scope",
					"company": COMPANY,
					"scope_type": kind,
					"reference_name": reference,
					"effective_from": month.START,
					"effective_to": month.END,
					"enabled": 1,
					"required": 1,
					"confirmation_method": "Internal Review",
				}
			)
			.insert()
			.name
		)
	statement = frappe.get_value("China Reconciliation Statement", {"scope": scope, "from_date": month.START})
	if not statement:
		statement = generate_statement(COMPANY, kind, month.START, month.END, scope=scope)["name"]
	doc = frappe.get_doc("China Reconciliation Statement", statement)
	if doc.docstatus:
		return
	doc.counterparty_balance = 0
	if doc.closing_balance or (kind == "Bank" and doc.calculated_bank_balance):
		raise ValueError("请核对样例期内有余额的往来或银行流水。")
	if kind == "Bank":
		proof = save_file(
			"CTL-demo-bank-202610.txt",
			"2026 年 10 月演示流水。联调基本户期初和期末均为零。收押金 80、付押金 80、退还 80、收回 80。".encode(),
			doc.doctype,
			doc.name,
			is_private=1,
		)
		doc.confirmation_file = proof.file_url
	else:
		doc.internal_review_reason = "已按来源单核对演示押金 80 元及退款。期末余额为零。"
	doc.save().submit()


def run():
	if (
		frappe.local.site != "component-trade.localhost"
		or frappe.get_value("Company", COMPANY, "abbr") != "CTL"
	):
		raise ValueError("此场景仅适用于本地元器件演示账套。")
	completed = frappe.get_value(
		closing.RUN, {"company": COMPANY, "from_date": month.START, "state": "已结账"}
	)
	if completed:
		return frappe.get_doc(closing.RUN, completed)
	frappe.set_user("Administrator")
	settings = frappe.get_doc("China Finance Settings", COMPANY)
	settings.activation_date = month.BASE
	settings.statutory_reporting_activation_date = month.BASE
	settings.profit_loss_account = settings.retained_earnings_account = "Retained Earnings - CTL"
	settings.save()
	frappe.db.set_value("Company", COMPANY, "custom_component_month_close", 1)
	year = frappe.get_doc("Fiscal Year", "2025")
	if year.companies and COMPANY not in {r.company for r in year.companies}:
		year.append("companies", {"company": COMPANY})
		year.save()
	month.statement_setup(COMPANY, "CTL")
	month.statement_notes(COMPANY)
	bank = frappe.get_value("Bank Account", {"company": COMPANY, "bank_account_no": "CT-LAB-0001"})
	advances(bank)
	for kind, reference in (("Customer", "CGD00001"), ("Supplier", month.SUP), ("Bank", bank)):
		reconcile(kind, reference)
	doc = month.finish(COMPANY, "CTL")
	if doc.state != "已结账":
		raise ValueError(doc.checks)
	return doc


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	try:
		run_doc = run()
		print("业务账套历史月结", run_doc.name, run_doc.native_run, run_doc.state)
	finally:
		frappe.destroy()
