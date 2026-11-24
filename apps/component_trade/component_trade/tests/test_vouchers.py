import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import today

from component_trade import audit, finance


class TestVouchers(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("voucher_case")
		self.addCleanup(self.restore)
		self.doc = (
			frappe.get_doc(
				{
					"doctype": "Journal Entry",
					"company": "Component Trade Lab",
					"posting_date": today(),
					"user_remark": "复核控制回归",
					"accounts": [
						{
							"account": "Print and Stationery - CTL",
							"debit_in_account_currency": 37,
							"cost_center": "Main - CTL",
						},
						{
							"account": "Stock Adjustment - CTL",
							"credit_in_account_currency": 37,
							"cost_center": "Main - CTL",
						},
					],
				}
			)
			.insert()
			.submit()
		)
		self.v = frappe.db.get_value(
			finance.VOUCHER, {"source_key": f"Posting|Journal Entry|{self.doc.name}"}
		)

	def restore(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="voucher_case")

	def test_review_withdraw_and_separate_post(self):
		frappe.set_user("sales-a@ct.example")
		with self.assertRaises(frappe.PermissionError):
			finance.review(self.v, "无权复核")
		frappe.set_user("finance@ct.example")
		finance.review(self.v, "核对明细")
		with self.assertRaises(frappe.PermissionError):
			finance.post(self.v)
		finance.withdraw_review(self.v, "补明细")
		self.assertEqual(finance.cn.get_gl_entries(self.doc.doctype, self.doc.name), [])
		frappe.set_user("finance@ct.example")
		finance.review(self.v, "补齐")
		frappe.set_user("finance-b@ct.example")
		finance.post(self.v)
		finance.post(self.v)
		self.assertEqual(len(finance.cn.get_gl_entries(self.doc.doctype, self.doc.name)), 2)

	def test_posting_manager_cannot_review_a_preparers_voucher(self):
		frappe.set_user("finance-b@ct.example")
		self.assertFalse(finance.can_review_vouchers())
		with self.assertRaises(frappe.PermissionError):
			finance.review(self.v, "主管不能代替复核员")
		self.assertEqual(frappe.get_value(finance.VOUCHER, self.v, "custom_component_review_state"), "待复核")
		frappe.set_user("finance@ct.example")
		self.assertTrue(finance.can_review_vouchers())
		finance.review(self.v, "原单与金额已核对")
		frappe.set_user("finance-b@ct.example")
		finance.post(self.v)
		self.assertEqual(len(finance.cn.get_gl_entries(self.doc.doctype, self.doc.name)), 2)

	def test_void_before_and_reverse_after_post(self):
		frappe.set_user("finance-b@ct.example")
		audit.cancel_with_reason(self.doc.doctype, self.doc.name, "测试撤回")
		result = finance.cn.process_cancellation_snapshot(self.doc.doctype, self.doc.name)
		self.assertEqual(result["status"], "resolved")
		v = frappe.get_doc(finance.VOUCHER, result["voucher"])
		self.assertEqual(v.docstatus, 0)
		self.assertEqual(v.reversal_of, self.v)
		self.assertFalse(finance.cn.get_gl_entries(self.doc.doctype, self.doc.name, cancelled=True))

	def test_posted_cancellation_preserves_exact_reverse(self):
		from component_trade.tests.ledger_fixtures import approve_voucher

		approve_voucher(self.doc)
		frappe.set_user("finance-b@ct.example")
		audit.cancel_with_reason(self.doc.doctype, self.doc.name, "原始凭据更正")
		first = finance.cn.process_cancellation_snapshot(self.doc.doctype, self.doc.name)
		self.assertEqual(first["status"], "resolved", first)
		second = finance.cn.process_cancellation_snapshot(self.doc.doctype, self.doc.name)
		self.assertEqual(first["voucher"], second["voucher"])
		v = frappe.get_doc(finance.VOUCHER, first["voucher"])
		self.assertEqual(v.reversal_of, self.v)
		self.assertEqual(v.total_debit, 37)
		self.assertEqual(
			finance.entry_totals(v.entries), finance.entry_totals(finance.cn.reverse_voucher_entries(self.v))
		)
