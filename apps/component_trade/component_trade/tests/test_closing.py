import json

import frappe
from frappe.tests import IntegrationTestCase

from component_trade import closing


class TestClosing(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("closing_case")
		self.addCleanup(self.restore)

	def restore(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="closing_case")

	def test_versions_and_receipt_rollforward(self):
		co = "CT Closing Lab"
		run = frappe.get_doc(closing.RUN, {"company": co, "state": "已结账"})
		self.assertEqual(len(json.loads(run.results)), 7)
		self.assertEqual(sum(r.remaining for r in closing.accrual_balance(co, run.to_date)), 400)
		v = frappe.get_doc(
			"China Report Snapshot", {"closing_run": run.native_run, "statement_type": "Profit and Loss"}
		)
		profit = next(r["amount"] for r in json.loads(v.data_json)["rows"] if r["row_code"] == "NET_PROFIT")
		self.assertEqual(profit, -30 if run.previous else -25)

	def test_closed_period_blocks_new_draft_and_unauthorized_reopen(self):
		run = frappe.get_doc(closing.RUN, {"company": "CT Closing Lab", "state": "已结账"})
		invoice = frappe.copy_doc(
			frappe.get_doc("Purchase Receipt", {"company": run.company, "docstatus": 1})
		)
		invoice.posting_date = run.to_date
		invoice.set_posting_time = 1
		with self.assertRaisesRegex(frappe.ValidationError, "期间已锁定"):
			invoice.insert()
		frappe.set_user("sales-a@ct.example")
		with self.assertRaises(frappe.PermissionError):
			closing.reopen(run.name, "岗位越权测试")

	def test_unapproved_draft_prevents_lock_and_duplicate_step_is_safe(self):
		co = "CT Closing Lab"
		source = frappe.copy_doc(frappe.get_doc("Purchase Receipt", {"company": co, "docstatus": 1}))
		source.docstatus = 0
		source.posting_date = "2026-11-02"
		source.set_posting_time = 1
		source.insert()
		run = frappe.get_doc({"doctype": closing.RUN, "company": co, "from_date": "2026-11-01"}).insert()
		result = closing.advance(run.name, 0)
		self.assertEqual(result["step"], 0)
		self.assertIn(source.name, [r["单号"] for r in result["pending"]])
		source.submit()
		self.assertEqual(closing.advance(run.name, 0)["step"], 1)
		self.assertEqual(closing.advance(run.name, 0)["step"], 1)
