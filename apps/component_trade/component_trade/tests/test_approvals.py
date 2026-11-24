import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from component_trade.approval import (
	APPROVED,
	PENDING,
	REJECTED,
	REQUEST,
	available_actions,
	decide,
	remind_overdue,
	start,
)


class TestTradeApprovals(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("approval_case")
		self.addCleanup(self.restore)
		for rule in ("采购部常规订单", "采购部大额订单"):
			frappe.db.set_value("Component Approval Rule", rule, "notify_email", 0)

	def restore(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="approval_case")

	def order(self, qty):
		frappe.set_user("Administrator")
		base = frappe.get_doc("Purchase Order", {"custom_component_change_reason": "M03 低于门槛"})
		doc = frappe.copy_doc(base)
		doc.docstatus = 0
		doc.custom_component_change_reason = "审批集成回归"
		doc.items[0].qty = qty
		return doc.insert()

	def submit_for_review(self, doc):
		frappe.set_user("buyer@ct.example")
		return start(doc.doctype, doc.name)

	def sign(self, req, user="finance", step=1, action="同意", principal=None):
		frappe.set_user(user + "@ct.example")
		return decide(req, action, "已核对样单", step, principal)

	def test_amount_boundary_and_repeat_submission(self):
		for qty, title in ((99, "采购部常规订单"), (100, "采购部大额订单"), (101, "采购部大额订单")):
			with self.subTest(qty=qty):
				doc = self.order(qty)
				request = self.submit_for_review(doc)
				self.assertEqual(self.submit_for_review(doc), request)
				req = frappe.get_doc(REQUEST, request)
				self.assertEqual(req.rule, title)
				self.assertTrue(req.rule_version)
				self.assertEqual(frappe.db.count("ToDo", {"reference_name": request, "status": "Open"}), 2)

	def test_countersign_replay_and_one_business_submission(self):
		doc = self.order(100)
		req = self.submit_for_review(doc)
		self.assertEqual(self.sign(req), PENDING)
		self.assertEqual(self.sign(req), PENDING)
		self.assertEqual(doc.reload().docstatus, 0)
		self.assertEqual(self.sign(req, user="finance-b"), PENDING)
		self.assertEqual(self.sign(req, user="finance-b", step=1), PENDING)
		self.assertEqual(frappe.get_doc(REQUEST, req).step, 2)
		self.assertEqual(self.sign(req, "admin", 2), APPROVED)
		self.assertEqual(self.sign(req, "admin", 2), APPROVED)
		self.assertEqual(doc.reload().docstatus, 1)
		self.assertEqual(
			frappe.db.count("Component Audit Event", {"reference_name": doc.name, "action": "审核提交"}), 1
		)
		self.assertFalse(frappe.db.exists("ToDo", {"reference_name": req, "status": "Open"}))

	def test_reject_modify_resubmit_and_snapshot(self):
		doc = self.order(99)
		req = self.submit_for_review(doc)
		frappe.set_user("Administrator")
		doc.items[0].qty = 150
		with self.assertRaisesRegex(frappe.ValidationError, "正在审批"):
			doc.save()
		self.assertEqual(self.sign(req, action="驳回"), REJECTED)
		frappe.set_user("buyer@ct.example")
		doc.reload()
		doc.items[0].qty = 150
		doc.save()
		second = self.submit_for_review(doc)
		self.assertNotEqual(second, req)
		frappe.set_user("Administrator")
		frappe.db.set_value("Component Approval Rule", "采购部大额订单", "workflow", "贸易采购常规审批")
		self.assertEqual(self.sign(second), PENDING)
		self.assertEqual(frappe.get_doc(REQUEST, second).workflow, "贸易采购双人会签")

	def test_delegated_approval_respects_duration_and_principal(self):
		doc = self.order(50)
		req = self.submit_for_review(doc)
		frappe.set_user("Administrator")
		now = now_datetime()
		delegation = frappe.get_doc(
			{
				"doctype": "Component Approval Delegation",
				"delegator": "finance@ct.example",
				"delegate": "admin@ct.example",
				"source_type": "Purchase Order",
				"company": doc.company,
				"department": frappe.get_doc(REQUEST, req).department,
				"starts_at": add_to_date(now, hours=-2),
				"ends_at": add_to_date(now, hours=-1),
				"active": 1,
				"reason": "值班交接",
			}
		).insert()
		with self.assertRaises(frappe.PermissionError):
			self.sign(req, "admin", principal="finance@ct.example")
		frappe.set_user("Administrator")
		delegation.ends_at = add_to_date(now, hours=1)
		delegation.save()
		self.assertEqual(self.sign(req, "admin", principal="finance@ct.example"), APPROVED)
		row = next(p for p in frappe.get_doc(REQUEST, req).participants if p.decision == "同意")
		self.assertEqual((row.principal, row.actor), ("finance@ct.example", "admin@ct.example"))

	def test_direct_submit_and_out_of_scope_users(self):
		doc = self.order(101)
		with self.assertRaisesRegex(frappe.ValidationError, "发起审批"):
			doc.submit()
		req = self.submit_for_review(doc.reload())
		frappe.set_user("sales-n@ct.example")
		self.assertFalse(frappe.get_list(REQUEST, filters={"name": req}, pluck="name"))
		with self.assertRaises(frappe.PermissionError):
			available_actions(req)
		frappe.set_user("buyer@ct.example")
		self.assertIn(req, frappe.get_list(REQUEST, filters={"name": req}, pluck="name"))
		self.assertEqual(available_actions(req), [])

	def test_reminder_is_sent_once_to_outstanding_principals(self):
		doc = self.order(101)
		req = self.submit_for_review(doc)
		self.sign(req)
		frappe.set_user("Administrator")
		frappe.db.set_value(REQUEST, req, "due_at", add_to_date(now_datetime(), hours=-1))
		remind_overdue()
		remind_overdue()
		users = frappe.get_all(
			"Notification Log",
			filters={"document_type": REQUEST, "document_name": req, "subject": ["like", "审批超时提醒%"]},
			pluck="for_user",
		)
		self.assertEqual(users, ["finance-b@ct.example"])
