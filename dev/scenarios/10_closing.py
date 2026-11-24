"""Stand-alone October period with real receipt, partial supplier invoice and accrual."""

import os

import frappe
from china_finance.services.cash_equivalent_scope import review_cash_equivalent_scope
from china_finance.services.disclosure import REQUIRED_POLICY_CATEGORIES
from china_finance.services.statement_mapping_review import set_mapping_reviewed
from china_finance.setup.templates import create_automatic_mappings
from component_trade import closing, finance
from component_trade.tests.ledger_fixtures import approve_voucher
from erpnext.stock.doctype.purchase_receipt.purchase_receipt import make_purchase_invoice
from frappe.utils import add_days, getdate

CO = "CT Closing Lab"
START = "2026-10-01"
END = "2026-10-31"
BASE = "2025-01-01"
SUP = "SGD00001"


def books():
	if not frappe.db.exists("Company", CO):
		frappe.get_doc(
			{
				"doctype": "Company",
				"company_name": CO,
				"abbr": "CCL",
				"default_currency": "CNY",
				"country": "China",
				"chart_of_accounts": "Standard",
				"custom_component_defer_gl": 1,
				"custom_component_month_close": 1,
			}
		).insert()
	if not frappe.db.exists("Fiscal Year", "2025"):
		frappe.get_doc(
			{
				"doctype": "Fiscal Year",
				"year": "2025",
				"year_start_date": "2025-01-01",
				"year_end_date": "2025-12-31",
				"companies": [{"company": CO}],
			}
		).insert()
	if not frappe.db.exists("China Finance Settings", CO):
		frappe.get_doc(
			{
				"doctype": "China Finance Settings",
				"company": CO,
				"enabled": 1,
				"activation_date": BASE,
				"statutory_reporting_activation_date": BASE,
				"accounting_standard": "企业会计准则",
				"enforce_role_separation": 0,
				"profit_loss_account": "Retained Earnings - CCL",
				"retained_earnings_account": "Retained Earnings - CCL",
				"require_customer_reconciliation": 0,
				"require_supplier_reconciliation": 1,
				"require_bank_reconciliation": 0,
				"freeze_on_close": 1,
			}
		).insert()
	statement_setup(CO, "CCL")


def statement_setup(company, abbr):
	create_automatic_mappings(company, "企业会计准则", BASE)
	# This synthetic company has zero balances in 2025. Install a comparison-period
	# layout on the isolated site so the statutory engine can calculate the prior year.
	for kind in ("Balance Sheet", "Profit and Loss", "Cash Flow", "Changes in Equity"):
		source = frappe.get_doc(
			"China Financial Statement Template",
			{"accounting_standard": "企业会计准则", "statement_type": kind, "version": "3.0"},
		)
		if kind == "Balance Sheet":
			stock_row = next(row for row in source.rows if row.row_code == "INVENTORIES")
			stock_target = "INVENTORIES" if stock_row.row_type == "Mapped Accounts" else "FINISHED_GOODS"
		key = f"企业会计准则|{kind}|LAB-2025"
		if not frappe.db.exists(source.doctype, key):
			hist = frappe.copy_doc(source)
			hist.version = "LAB-2025"
			hist.template_key = key
			hist.effective_from = BASE
			hist.effective_to = "2025-12-31"
			hist.insert()
		for name in frappe.get_all(
			"China Financial Statement Mapping",
			filters={"company": company, "template": source.name},
			pluck="name",
		):
			m = frappe.get_doc("China Financial Statement Mapping", name)
			if kind == "Balance Sheet" and m.account in {
				f"Stock In Hand - {abbr}",
				f"Creditors - {abbr}",
				f"Stock Received But Not Billed - {abbr}",
				f"Accrued Expenses - {abbr}",
			}:
				target = {
					f"Stock In Hand - {abbr}": stock_target,
					f"Creditors - {abbr}": "ACCOUNTS_PAYABLE",
					f"Stock Received But Not Billed - {abbr}": "ACCOUNTS_PAYABLE",
					f"Accrued Expenses - {abbr}": "OTHER_PAYABLES",
				}[m.account]
				if m.row_code != target:
					m.row_code = target
					m.save()
			if not frappe.db.exists(m.doctype, {"company": company, "template": key, "account": m.account}):
				h = frappe.copy_doc(m)
				h.template = key
				h.effective_from = BASE
				h.effective_to = "2025-12-31"
				h.reviewed = 0
				h.mapping_key = "|".join([company, key, h.account, BASE])
				h.insert()
	for name in frappe.get_all(
		"China Financial Statement Mapping", filters={"company": company, "reviewed": 0}, pluck="name"
	):
		set_mapping_reviewed(name, "本地合成科目表，按公司与财务报表模板复核")
	for direction in ("Input", "Output"):
		if not frappe.db.exists("China Tax Account Mapping", {"company": company, "direction": direction}):
			frappe.get_doc(
				{
					"doctype": "China Tax Account Mapping",
					"company": company,
					"direction": direction,
					"account": f"VAT - {abbr}",
					"effective_from": BASE,
					"enabled": 1,
				}
			).insert()
	for account in frappe.get_all(
		"Account",
		filters={"company": company, "is_group": 0, "account_type": ["in", ["Cash", "Bank"]]},
		pluck="name",
	):
		existing = frappe.get_all(
			"China Cash Equivalent Scope", filters={"company": company, "account": account},
			fields=["name", "effective_from", "effective_to"], order_by="effective_from asc",
		)
		scope = next((r.name for r in existing if r.effective_from <= getdate(END) and (not r.effective_to or r.effective_to >= getdate(END))), None)
		if not scope:
			later = next((r.effective_from for r in existing if r.effective_from > getdate(END)), None)
			scope = (
				frappe.get_doc(
					{
						"doctype": "China Cash Equivalent Scope",
						"company": company,
						"account": account,
						"classification": "库存现金",
						"included": 1,
						"policy_basis": "该联调账户可随时支取",
						"effective_from": BASE,
						"effective_to": add_days(later, -1) if later else None,
					}
				)
				.insert()
				.name
			)
		review_cash_equivalent_scope(scope, "本机测试公司现金范围")
	for cat in REQUIRED_POLICY_CATEGORIES:
		if not frappe.db.exists("China Accounting Policy", {"company": company, "category": cat, "docstatus": 1}):
			frappe.get_doc(
				{
					"doctype": "China Accounting Policy",
					"company": company,
					"accounting_standard": "企业会计准则",
					"category": cat,
					"effective_from": BASE,
					"title": cat + "（本地样例）",
					"policy_text": {
						"存货": "按物料采用移动平均或先进先出，合格入库暂估。",
						"收入确认": "销售业务开票确认收入和应收。",
						"财务报表编制基础": "本位币人民币，按权责发生制编制本地月结样例。",
					}.get(cat, "本期样例无该项特殊交易，按权责发生制及企业会计准则列示。"),
				}
			).insert().submit()
	frappe.db.commit()


def purchases():
	pr = frappe.db.get_value("Purchase Receipt", {"company": CO, "remarks": "M10 收到一百件"})
	if not pr:
		doc = (
			frappe.get_doc(
				{
					"doctype": "Purchase Receipt",
					"company": CO,
					"supplier": SUP,
					"posting_date": "2026-10-05",
					"set_posting_time": 1,
					"remarks": "M10 收到一百件",
					"items": [
						{"item_code": "CT-BASE-01", "qty": 100, "rate": 10, "warehouse": "Stores - CCL"}
					],
				}
			)
			.insert()
			.submit()
		)
		pr = doc.name
	doc = frappe.get_doc("Purchase Receipt", pr)
	approve_voucher(doc)
	pi = frappe.db.get_value("Purchase Invoice", {"company": CO, "bill_no": "M10 联调到票六十件"})
	if not pi:
		p = make_purchase_invoice(pr)
		p.set_posting_time = 1
		p.posting_date = "2026-10-12"
		p.bill_no = "M10 联调到票六十件"
		p.bill_date = p.posting_date
		p.due_date = "2026-10-31"
		p.set("payment_schedule", [])
		p.items[0].qty = 60
		p.insert().submit()
		pi = p.name
	approve_voucher(frappe.get_doc("Purchase Invoice", pi))
	print("收货、采购到票", pr, pi)
	scope = frappe.db.get_value(
		"China Reconciliation Scope", {"company": CO, "scope_type": "Supplier", "reference_name": SUP}
	)
	if not scope:
		scope = (
			frappe.get_doc(
				{
					"doctype": "China Reconciliation Scope",
					"scope_key": f"{CO}|Supplier|{SUP}",
					"company": CO,
					"scope_type": "Supplier",
					"reference_doctype": "Supplier",
					"reference_name": SUP,
					"effective_from": BASE,
					"enabled": 1,
					"required": 1,
					"confirmation_method": "Internal Review",
				}
			)
			.insert()
			.name
		)
	if not frappe.db.exists(
		"China Reconciliation Statement", {"company": CO, "scope": scope, "docstatus": 1}
	):
		from china_finance.services.reconciliation import generate_statement

		statement = generate_statement(CO, "Supplier", START, END, party=SUP, scope=scope)
		st = frappe.get_doc(
			"China Reconciliation Statement", statement["name"] if isinstance(statement, dict) else statement
		)
		st.scope = scope
		st.counterparty_balance = st.closing_balance
		st.internal_review_reason = "按收货100件、到票60件与供应商往来明细核对"
		st.save().submit()
	statement_notes(CO)


def statement_notes(company):
	if not frappe.db.exists(
		"China Financial Statement Notes", {"company": company, "from_date": START, "docstatus": 1}
	):
		frappe.get_doc(
			{
				"doctype": "China Financial Statement Notes",
				"company": company,
				"accounting_standard": "企业会计准则",
				"from_date": START,
				"to_date": END,
				"basis_of_preparation": "人民币本位币，权责发生制。",
				"significant_accounting_policies": "合格入库暂估，进项到票转应付。按本期费用计提。",
			}
		).insert().submit()
	frappe.db.commit()


def run():
	books()
	purchases()
	return finish(CO, "CCL")


def finish(company, abbr):
	name = frappe.db.get_value(closing.RUN, {"company": company, "from_date": START, "state": ["!=", "已重开"]})
	if not name:
		former = frappe.db.exists(closing.RUN, {"company": company, "from_date": START, "state": "已重开"})
		run = frappe.get_doc(
			{
				"doctype": closing.RUN,
				"company": company,
				"from_date": START,
				"accruals": [
					{
						"description": "十月仓储服务费差额" if former else "十月仓储服务费",
						"expense_account": f"Administrative Expenses - {abbr}"
						if frappe.db.exists(
							"Account", {"name": f"Administrative Expenses - {abbr}", "is_group": 0}
						)
						else f"Print and Stationery - {abbr}",
						"liability_account": f"Accrued Expenses - {abbr}",
						"amount": 5 if former else 25,
						"cost_center": f"Main - {abbr}",
					}
				],
			}
		).insert()
		name = run.name
		frappe.db.commit()
	for _ in range(10):
		frappe.set_user("finance-b@ct.example")
		result = closing.advance(name)
		print("步骤", name, str(result)[:750])
		frappe.db.commit()
		if not isinstance(result, dict) or result["step"] == 7:
			break
		if result["pending"]:
			if result["step"] == 4:
				frappe.set_user("Administrator")
				run = frappe.get_doc(closing.RUN, name)
				for r in run.accruals:
					v = frappe.db.get_value(
						finance.VOUCHER, {"source_key": "Posting|Journal Entry|" + r.journal}
					)
					frappe.set_user("finance@ct.example")
					finance.review(v, "核对计提期间与承担部门")
					frappe.set_user("admin@ct.example") if "China Finance Manager" in frappe.get_roles(
						"admin@ct.example"
					) else frappe.set_user("Administrator")
					finance.post(v)
				frappe.db.commit()
				continue
			break
	frappe.set_user("Administrator")
	return frappe.get_doc(closing.RUN, name)


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	frappe.set_user("Administrator")
	try:
		run()
	finally:
		frappe.destroy()
