import frappe
from frappe.tests import IntegrationTestCase

from component_trade.purchase_advances import sync_deferred_invoice_status


class TestDeferredInvoicePayments(IntegrationTestCase):
	def setUp(self):
		frappe.db.savepoint("invoice_payment_status")
		self.addCleanup(frappe.db.rollback, save_point="invoice_payment_status")

	def test_sales_receipt_partial_full_and_cancellation(self):
		invoice = frappe.get_doc("Sales Invoice", "ACC-SINV-2026-00003")
		# Insert a receipt fixture without creating real bank movements or GL.
		payment = frappe.copy_doc(frappe.get_doc("Payment Entry", "ACC-PAY-2026-00002"))
		payment.name = frappe.generate_hash(length=20)
		payment.docstatus = 1
		payment.party = invoice.customer
		payment.company = invoice.company
		payment.paid_from = invoice.debit_to
		payment.set("references", [])
		payment.append("references", {
			"reference_doctype": invoice.doctype,
			"reference_name": invoice.name,
			"allocated_amount": 50,
		})
		payment.db_insert()
		for row in payment.references:
			row.docstatus = 1
			row.db_insert()

		sync_deferred_invoice_status(payment)
		invoice.reload()
		self.assertEqual(invoice.outstanding_amount, 119.5)
		self.assertIn(invoice.status, ("Partly Paid", "Overdue"))

		payment.references[0].db_set("allocated_amount", 169.5)
		sync_deferred_invoice_status(payment)
		invoice.reload()
		self.assertEqual((invoice.outstanding_amount, invoice.status), (0, "Paid"))

		payment.db_set("docstatus", 2)
		sync_deferred_invoice_status(payment)
		invoice.reload()
		self.assertEqual(invoice.outstanding_amount, 169.5)
		self.assertIn(invoice.status, ("Unpaid", "Overdue"))

	def test_no_receipt_does_not_mark_invoice_paid(self):
		invoice = frappe.get_doc("Sales Invoice", "ACC-SINV-2026-00004")
		sync_deferred_invoice_status(invoice)
		invoice.reload()
		self.assertEqual(invoice.outstanding_amount, 11.3)
		self.assertNotEqual(invoice.status, "Paid")

	def test_purchase_payment_remains_paid(self):
		invoice = frappe.get_doc("Purchase Invoice", "ACC-PINV-2026-00003")
		sync_deferred_invoice_status(invoice)
		invoice.reload()
		self.assertEqual((invoice.outstanding_amount, invoice.status), (0, "Paid"))

	def test_native_posted_invoices_are_not_overridden(self):
		from unittest.mock import patch

		invoice = frappe.get_doc("Sales Invoice", "ACC-SINV-2026-00003")
		with patch("component_trade.purchase_advances.frappe.db.exists", return_value=True):
			with patch("component_trade.purchase_advances._invoice_balance") as balance:
				sync_deferred_invoice_status(invoice)
				balance.assert_not_called()
