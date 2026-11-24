import json

import frappe
from erpnext.accounts.doctype.bank_reconciliation_tool.bank_reconciliation_tool import reconcile_vouchers
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today

from component_trade import approval, audit, finance, settlement
from component_trade.component_trade.report.component_settlement_ledger.component_settlement_ledger import (
	execute,
)
from component_trade.tests.ledger_fixtures import approve_voucher, ensure_bank, payment


class TestSettlement(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("settlement_case")
		self.addCleanup(self.restore)
		self.company = "Component Trade Lab"
		self.bank = frappe.db.get_value("Company", self.company, "default_bank_account")

	def restore(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="settlement_case")

	def invoice(self):
		so = frappe.db.get_value("Sales Order", {"po_no": "M05 FIFO"})
		dn = frappe.db.get_value("Delivery Note Item", {"against_sales_order": so, "docstatus": 1}, "parent")
		doc = make_sales_invoice(dn).insert().submit()
		return doc

	def test_business_invoice_payment_twice_and_bank(self):
		so = frappe.db.get_value("Sales Order", {"po_no": "M05 Moving Average"})
		si = frappe.db.get_value(
			"Sales Invoice Item", {"sales_order": so, "docstatus": 1, "qty": [">", 0]}, "parent"
		)
		rows = execute({"source_type": "Sales Invoice", "source_name": si})[1]
		self.assertEqual(
			[(r.amount, r.balance, r.state) for r in rows],
			[(2034, 2034, "未核销"), (-1000, 1034, "部分核销"), (-1034, 0, "已核销")],
		)
		for r in rows[1:]:
			pe = frappe.get_doc("Payment Entry", r.voucher_no)
			self.assertEqual(
				frappe.db.get_value("Bank Transaction", {"transaction_id": pe.reference_no}, "status"),
				"Reconciled",
			)
			self.assertEqual(
				sum(
					frappe.get_all(
						"GL Entry",
						filters={"voucher_no": pe.name, "account": self.bank, "is_cancelled": 0},
						pluck="debit",
					)
				),
				pe.paid_amount,
			)
		merged = frappe.get_doc("Payment Entry", {"reference_no": "M07 合并付款"})
		self.assertEqual(sorted(r.allocated_amount for r in merged.references), [113, 282.5])
		self.assertTrue(
			all(
				frappe.get_value("Purchase Invoice", r.reference_name, "outstanding_amount") == 0
				for r in merged.references
			)
		)

	def test_ageing_report_date_boundaries_and_history(self):
		si = self.invoice()
		approve_voucher(si)
		op = {"company": self.company, "side": "应收", "party": si.customer}
		for days, bucket in [
			(0, "current"),
			(1, "days30"),
			(30, "days30"),
			(31, "days60"),
			(60, "days60"),
			(61, "days90"),
			(90, "days90"),
			(91, "older"),
		]:
			rows = settlement.ageing({**op, "report_date": add_days(si.due_date, days)})
			row = next(r for r in rows if r.voucher_no == si.name)
			self.assertEqual((row.days, row[bucket]), (days, 2034))
			self.assertEqual(
				sum(row.get(k) or 0 for k in ("current", "days30", "days60", "days90", "older")), 2034
			)
		self.assertFalse(
			any(
				r.voucher_no == si.name
				for r in settlement.ageing({**op, "report_date": add_days(si.posting_date, -1)})
			)
		)

	def test_unposted_payment_allocation_and_retry(self):
		si = self.invoice()
		self.assertEqual(si.outstanding_amount, 2034)
		approve_voucher(si)
		first = payment([si], [1500], "回归待审付款", self.bank, post=False)
		with self.assertRaisesRegex(frappe.ValidationError, "待核销余额"):
			payment([si], [535], "回归超分配", self.bank, post=False)
		self.assertEqual(si.reload().outstanding_amount, 2034)
		v = approve_voucher(first)
		frappe.set_user("finance-b@ct.example")
		finance.post(v)
		self.assertEqual(si.reload().outstanding_amount, 534)
		frappe.set_user("Administrator")
		second = payment([si], [534], "回归结清付款", self.bank, post=False)
		audit.cancel_with_reason(second.doctype, second.name, "撤回尚未记账的收款")
		self.assertEqual(si.reload().outstanding_amount, 534)

	def test_department_expense_and_bank_difference_clears(self):
		e = frappe.get_doc("Component Expense Request", {"expense_type": "M07 办公耗材"})
		j = frappe.get_doc("Journal Entry", e.journal_entry)
		self.assertEqual(
			(e.amount, j.total_debit, j.total_credit, j.custom_component_expense), (80, 80, 80, e.name)
		)
		tx = frappe.get_doc("Bank Transaction", {"transaction_id": "M07 在途手续费"})
		self.assertEqual((tx.unallocated_amount, tx.status), (12, "Unreconciled"))
		self.assertTrue(tx.custom_component_unmatched_reason)
		doc = frappe.copy_doc(e)
		doc.docstatus = 0
		doc.journal_entry = None
		doc.expense_type = "银行手续费"
		doc.amount = 12
		doc.insert().submit()
		je = frappe.get_doc("Journal Entry", doc.journal_entry)
		approve_voucher(je)
		reconcile_vouchers(
			tx.name, json.dumps([{"payment_doctype": "Journal Entry", "payment_name": je.name, "amount": 12}])
		)
		self.assertEqual((tx.reload().unallocated_amount, tx.status), (0, "Reconciled"))

	def test_customer_advance_against_order(self):
		order = frappe.get_doc("Sales Order", {"po_no": "M06 报价转订单"})
		pe = get_payment_entry(order.doctype, order.name, bank_account=self.bank)
		pe.reference_no = "预收回归"
		pe.reference_date = today()
		pe.paid_amount = pe.received_amount = pe.references[0].allocated_amount = 50
		pe.insert().submit()
		approve_voucher(pe)
		self.assertEqual(order.reload().advance_paid, 50)

	def test_payment_threshold_routes_to_finance_before_settlement(self):
		si = self.invoice()
		approve_voucher(si)
		frappe.get_doc(
			{
				"doctype": approval.RULE,
				"title": "回归收付一千元复核",
				"company": self.company,
				"source_type": "Payment Entry",
				"active": 1,
				"priority": 1,
				"min_amount": 1000,
				"workflow": "贸易采购常规审批",
			}
		).insert()
		p = get_payment_entry(si.doctype, si.name, bank_account=self.bank)
		p.reference_no = "回归收付审批"
		p.reference_date = today()
		p.paid_amount = p.received_amount = p.references[0].allocated_amount = 1000
		p.insert()
		with self.assertRaisesRegex(frappe.ValidationError, "审批"):
			p.submit()
		frappe.set_user("Administrator")
		req = approval.start(p.doctype, p.name)
		frappe.set_user("finance@ct.example")
		self.assertEqual(approval.decide(req, "同意", "核对收款及来源", 1), approval.APPROVED)
		self.assertEqual(p.reload().docstatus, 1)
		self.assertEqual(si.reload().outstanding_amount, 2034)
