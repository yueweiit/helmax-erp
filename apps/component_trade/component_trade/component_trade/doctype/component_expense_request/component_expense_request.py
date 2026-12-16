import frappe
from frappe.model.document import Document

from component_trade import approval
from component_trade.access import ADMIN, FINANCE


class ComponentExpenseRequest(Document):
	def validate(self):
		if self.amount <= 0:
			frappe.throw("报销金额须大于零。")
		if (
			frappe.db.get_value("Department", self.department, "company") != self.company
			or frappe.db.get_value("Cost Center", self.cost_center, "company") != self.company
		):
			frappe.throw("部门、成本中心须归属本公司。")
		if self.employee and not frappe.db.exists(
			"Employee", {"name": self.employee, "company": self.company, "department": self.department}
		):
			frappe.throw("报销员工与承担部门不一致。")
		if (
			frappe.session.user != "Administrator"
			and not set(frappe.get_roles()) & {ADMIN, FINANCE, "System Manager", "Accounts Manager"}
			and not frappe.db.exists(
				"Employee",
				{"user_id": frappe.session.user, "department": self.department, "status": "Active"},
			)
		):
			frappe.throw("只能填报本部门费用。", frappe.PermissionError)
		for name in (self.expense_account, self.payment_account):
			if not frappe.db.exists(
				"Account", {"name": name, "company": self.company, "is_group": 0, "disabled": 0}
			):
				frappe.throw("请选择本公司的明细科目。")
		if frappe.db.get_value("Account", self.expense_account, "root_type") != "Expense":
			frappe.throw("借方须选择费用科目。")
		kind = frappe.db.get_value("Account", self.payment_account, "account_type")
		if kind not in ("Bank", "Cash", "Payable") or (kind == "Payable" and not self.employee):
			frappe.throw("请选择银行或现金科目，员工应付科目须指定报销员工。")

	def on_submit(self):
		credit = {
			"account": self.payment_account,
			"credit_in_account_currency": self.amount,
			"cost_center": self.cost_center,
		}
		if frappe.db.get_value("Account", self.payment_account, "account_type") == "Payable":
			credit.update(party_type="Employee", party=self.employee)
		doc = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"voucher_type": "Journal Entry",
				"company": self.company,
				"posting_date": self.posting_date,
				"user_remark": self.remarks,
				"custom_component_expense": self.name,
				"accounts": [
					{
						"account": self.expense_account,
						"debit_in_account_currency": self.amount,
						"cost_center": self.cost_center,
					},
					credit,
				],
			}
		)
		doc.insert(ignore_permissions=True)
		if not approval.matched_rule(doc, approval.department_for(doc)):
			doc.flags.ignore_permissions = True
			doc.submit()
		from component_trade.draft_alerts import notify_generated_draft

		notify_generated_draft(doc)
		self.db_set("journal_entry", doc.name, update_modified=False)

	def before_cancel(self):
		if self.journal_entry and frappe.db.get_value("Journal Entry", self.journal_entry, "docstatus") != 2:
			frappe.throw("请先处理关联会计分录的撤销。")
