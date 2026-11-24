import frappe
from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note
from frappe.tests import IntegrationTestCase
from frappe.utils import today

from component_trade import finance, quality


class TestQuality(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("quality_case")
		self.addCleanup(self.restore)
		self.issue = frappe.get_doc("Issue", {"subject": "M13 拆盘来料批次不合格"})

	def restore(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="quality_case")

	def test_claim_repeat_role_and_evidence(self):
		doc = self.issue
		claim = frappe.get_doc(quality.CLAIM, {"issue": doc.name})
		self.assertEqual((claim.loss, claim.settled, claim.uncovered), (120, 90, 30))
		self.assertEqual(quality.receive(doc.name, "A01 不合格 - CTL"), doc.custom_component_return_delivery)
		self.assertEqual(quality.credit(doc.name, "来源已处理"), doc.custom_component_credit)
		frappe.set_user("sales-a@ct.example")
		with self.assertRaises(frappe.PermissionError):
			quality.inspect(doc.name, "原厂", "接受", "跨岗位")
		frappe.set_user("sales-n@ct.example")
		self.assertFalse(frappe.has_permission("Issue", "read", doc.name))

	def test_consumed_sale_and_overpayment_rejected(self):
		d = frappe.copy_doc(self.issue)
		d.subject = "重复受理"
		d.status = "Open"
		with self.assertRaisesRegex(frappe.ValidationError, "剩余可退量"):
			d.insert()
		claim = frappe.get_doc(quality.CLAIM, {"issue": self.issue.name})
		s = frappe.copy_doc(frappe.get_doc(quality.SETTLE, {"claim": claim.name}))
		s.docstatus = 0
		s.reference = "重复付款"
		with self.assertRaisesRegex(frappe.ValidationError, "待结算余额"):
			s.insert()

	def test_exchange_returns_to_quarantine_then_releases(self):
		from frappe.utils import add_days

		row = frappe.get_doc("Delivery Note Item", self.issue.custom_component_delivery_row)
		so = (
			frappe.get_doc(
				{
					"doctype": "Sales Order",
					"company": self.issue.company,
					"customer": self.issue.customer,
					"delivery_date": add_days(today(), 1),
					"items": [
						{
							"item_code": row.item_code,
							"qty": 2,
							"rate": 15,
							"warehouse": row.warehouse,
							"delivery_date": add_days(today(), 1),
						}
					],
				}
			)
			.insert()
			.submit()
		)
		dn = make_delivery_note(so.name)
		dn.items[0].batch_no = self.issue.custom_component_lot
		dn.items[0].use_serial_batch_fields = 1
		dn.insert().submit()
		d = frappe.get_doc(
			{
				"doctype": "Issue",
				"subject": "换货回归",
				"company": dn.company,
				"customer": dn.customer,
				"custom_component_complaint": 1,
				"custom_component_delivery": dn.name,
				"custom_component_delivery_row": dn.items[0].name,
				"custom_component_lot": self.issue.custom_component_lot,
				"custom_component_return_qty": 2,
				"custom_component_policy": "等量换货",
			}
		).insert()
		quality.inspect(d.name, "本公司", "接受", "换货")
		quality.receive(d.name, "A01 不合格 - CTL")
		replacement = quality.replace(d.name, row.warehouse, self.issue.custom_component_lot)
		self.assertEqual(quality.replace(d.name, row.warehouse, self.issue.custom_component_lot), replacement)
		quality.dispose(d.name, "放行", warehouse=row.warehouse)
		quality.complete(d.name)
		d.reload()
		self.assertFalse(d.custom_component_credit)
		self.assertEqual(d.status, "Closed")

	def test_supplier_offset_and_replacement_reconcile_to_confirmed_claim(self):
		from component_trade import audit
		from component_trade.tests.ledger_fixtures import approve_voucher

		claim = frappe.get_doc(quality.CLAIM, {"issue": self.issue.name})
		last = frappe.get_doc(quality.SETTLE, {"claim": claim.name, "amount": 30, "docstatus": 1})
		audit.cancel_with_reason(last.doctype, last.name, "联调复核赔付渠道")
		self.assertEqual(claim.reload().open_amount, 30)
		self.assertEqual(self.issue.reload().status, "Open")
		template = {
			"doctype": quality.SETTLE,
			"claim": claim.name,
			"company": claim.company,
			"amount": 15,
			"posting_date": today(),
		}
		offset = (
			frappe.get_doc(
				{**template, "method": "抵应付", "reference": "验收应付抵赔", "account": "Creditors - CTL"}
			)
			.insert()
			.submit()
		)
		approve_voucher(frappe.get_doc("Journal Entry", offset.journal))
		self.assertEqual(claim.reload().open_amount, 15)
		original = frappe.get_doc("Purchase Receipt", self.issue.custom_component_receipt)
		temporary = frappe.get_cached_value("Company", claim.company, "stock_received_but_not_billed")
		values = {
			**template,
			"method": "原厂补货",
			"reference": "验收补货抵赔",
			"account": temporary,
			"receipt": original.name,
		}
		with self.assertRaisesRegex(frappe.ValidationError, "原交易入库"):
			frappe.get_doc(values).insert()
		from frappe.utils import add_days

		from component_trade import approval, receiving

		order = frappe.copy_doc(frappe.get_doc("Purchase Order", original.items[0].purchase_order))
		order.docstatus = 0
		order.custom_component_change_reason = "原厂补货复验"
		order.items[0].qty = 2
		order.insert()
		frappe.set_user("buyer@ct.example")
		request = approval.start(order.doctype, order.name)
		frappe.set_user("finance@ct.example")
		approval.decide(request, "同意", "核对补货数量", 1)
		frappe.set_user("buyer@ct.example")
		arrival = receiving.prepare_notice(order.name).insert()
		frappe.set_user("stock@ct.example")
		arrival = frappe.get_doc(arrival.doctype, arrival.name)
		arrival.arrival_on = today()
		line = arrival.lines[0]
		line.original_lot = "验收原厂补货"
		line.manufactured_on = add_days(today(), -1)
		line.arrived = line.qualified = 2
		arrival.submit()
		rec = frappe.get_doc("Purchase Receipt", arrival.receipt)
		approve_voucher(rec)
		replacement = frappe.get_doc({**values, "receipt": rec.name}).insert().submit()
		approve_voucher(frappe.get_doc("Journal Entry", replacement.journal))
		self.assertEqual(claim.reload().open_amount, 0)
