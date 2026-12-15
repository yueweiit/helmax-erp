from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from component_trade.payment_notice import (
	get_sales_notice_summary,
	project_notice_status,
	sync_notice_projection_from_payment_entry,
)


class TestPaymentNotice(IntegrationTestCase):
	def test_status_projection_does_not_change_standard_values(self):
		self.assertEqual(project_notice_status("Requested", 1)["label"], "已发送，等待收款")
		self.assertEqual(project_notice_status("Partially Paid", 1)["label"], "部分收款")
		self.assertEqual(project_notice_status("Paid", 1)["label"], "已收款")
		self.assertEqual(project_notice_status("Requested", 2)["status"], "Cancelled")

	def test_summary_is_read_only_and_inward_only(self):
		rows = [
			frappe._dict(
				name="ACC-PRQ-TEST",
				docstatus=1,
				status="Requested",
				grand_total=100,
				outstanding_amount=100,
				currency="CNY",
				company=None,
				creation="2026-12-14 10:00:00",
				modified="2026-12-14 10:00:00",
			)
		]
		with (
			patch("component_trade.payment_notice.frappe.has_permission"),
			patch("component_trade.payment_notice.frappe.get_list", return_value=rows) as get_list,
		):
			summary = get_sales_notice_summary("Sales Invoice", "ACC-SINV-TEST")
		self.assertEqual(summary["current"]["status"], "Requested")
		self.assertEqual(summary["outstanding_amount"], 100)
		self.assertEqual(get_list.call_args.kwargs["filters"]["payment_request_type"], "Inward")

	def test_payment_entry_hook_is_idempotent_and_sales_only(self):
		doc = frappe._dict(
			doctype="Payment Entry",
			references=[
				frappe._dict(reference_doctype="Sales Invoice", reference_name="SINV-1"),
				frappe._dict(reference_doctype="Sales Invoice", reference_name="SINV-1"),
				frappe._dict(reference_doctype="Purchase Invoice", reference_name="PINV-1"),
			],
		)
		expected = [("Sales Invoice", "SINV-1")]
		self.assertEqual(sync_notice_projection_from_payment_entry(doc), expected)
		self.assertEqual(sync_notice_projection_from_payment_entry(doc), expected)

	def test_deferred_receipt_is_not_shown_as_paid_before_posting(self):
		row = frappe._dict(
			name="ACC-PRQ-TEST",
			docstatus=1,
			status="Partially Paid",
			grand_total=100,
			outstanding_amount=60,
			currency="CNY",
			company="Helmax",
			creation="2026-12-14 10:00:00",
			modified="2026-12-14 10:00:00",
		)
		with (
			patch("component_trade.payment_notice.frappe.has_permission"),
			patch("component_trade.payment_notice.frappe.get_list", return_value=[row]),
			patch("component_trade.payment_notice.frappe.get_cached_value", return_value=1),
			patch("component_trade.payment_notice.frappe.get_all", side_effect=[
				[frappe._dict(parent="ACC-PAY-TEST", allocated_amount=40)],
				[],
				[],
			]),
		):
			summary = get_sales_notice_summary("Sales Invoice", "ACC-SINV-TEST")
		self.assertEqual(summary["current"]["status"], "Requested")
		self.assertEqual(summary["outstanding_amount"], 100)

	def test_purchase_reference_is_rejected(self):
		with self.assertRaises(frappe.ValidationError):
			get_sales_notice_summary("Purchase Invoice", "PINV-1")
