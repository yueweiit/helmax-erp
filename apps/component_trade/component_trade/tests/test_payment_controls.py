from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from component_trade.payment_notice import get_payment_posting_stage
from component_trade.payment_reversal import approve_payment_reversal, permission
from component_trade.settlement import _invoice_posting_state


class TestPaymentControls(IntegrationTestCase):
	def test_invoice_requires_formal_voucher_and_gl(self):
		invoice = frappe._dict(
			doctype="Sales Invoice", name="SINV-TEST", custom_component_defer_gl=1
		)
		voucher = frappe._dict(name="CNV-TEST", docstatus=1, custom_component_review_state="已过账")
		with (
			patch("component_trade.settlement.frappe.db.get_value", return_value=voucher),
			patch("component_trade.settlement.frappe.db.exists", return_value=None),
		):
			self.assertEqual(_invoice_posting_state(invoice)["code"], "INVOICE_VOUCHER_PENDING_REVIEW")
		with (
			patch("component_trade.settlement.frappe.db.get_value", return_value=voucher),
			patch("component_trade.settlement.frappe.db.exists", return_value="GLE-TEST"),
		):
			self.assertTrue(_invoice_posting_state(invoice)["ready"])

	def test_payment_stage_waits_for_voucher_and_gl(self):
		payment = frappe._dict(name="PAY-TEST", company="Test", docstatus=1)
		voucher = frappe._dict(name="CNV-TEST", docstatus=0, custom_component_review_state="已复核")
		with (
			patch("component_trade.payment_notice.frappe.db.get_value", side_effect=[payment, voucher]),
			patch("component_trade.payment_notice.frappe.get_cached_value", return_value=1),
			patch("component_trade.payment_notice.frappe.db.exists", return_value=None),
		):
			self.assertEqual(get_payment_posting_stage("PAY-TEST")["code"], "PENDING_POST")

	def test_reversal_request_is_private_to_initiator(self):
		doc = frappe._dict(initiator="finance@example.com")
		with patch("component_trade.payment_reversal.frappe.get_roles", return_value=[]):
			self.assertTrue(permission(doc, user="finance@example.com"))
			self.assertFalse(permission(doc, user="other@example.com"))
			self.assertFalse(permission(doc, user="finance@example.com", ptype="write"))

	def test_reversal_initiator_cannot_approve_own_request(self):
		request = frappe._dict(status="待审批", initiator="manager@example.com")
		request.check_permission = lambda *args, **kwargs: None
		current_user = frappe.session.user
		try:
			frappe.session.user = "manager@example.com"
			with (
				patch("component_trade.payment_reversal.frappe.get_roles", return_value=["China Finance Manager"]),
				patch("component_trade.payment_reversal.frappe.get_doc", return_value=request),
				self.assertRaises(frappe.PermissionError),
			):
				approve_payment_reversal("PRV-TEST", "批准", "同意")
		finally:
			frappe.session.user = current_user
