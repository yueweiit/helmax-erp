import frappe
from frappe.model import get_permitted_fields
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today

from component_trade import approval, inventory, sales
from component_trade.component_trade.report.component_sales_fulfilment.component_sales_fulfilment import (
	execute,
)


class TestTradeSales(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("trade_sales")
		self.addCleanup(self.restore)

	def restore(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="trade_sales")
		for dt in ("Item", "Company", "Customer"):
			frappe.clear_cache(doctype=dt)

	def new_order(self, qty=10, rate=15):
		so = frappe.copy_doc(frappe.get_doc("Sales Order", {"po_no": "M05 Moving Average"}))
		so.docstatus = 0
		so.po_no = None
		so.items[0].qty, so.items[0].rate = qty, rate
		so.delivery_date = so.items[0].delivery_date = add_days(today(), 2)
		return so

	def test_compliance_then_low_price_and_protected_fields(self):
		doc = self.new_order(rate=14)
		customer = frappe.get_doc("Customer", doc.customer)
		customer.custom_component_require_reach = 1
		customer.save()
		with self.assertRaisesRegex(frappe.ValidationError, "第 1 行.*REACH"):
			doc.insert()
		customer.custom_component_require_reach = 0
		customer.save()
		frappe.set_user("sales-a@ct.example")
		doc.insert()
		self.assertEqual(
			(
				doc.items[0].custom_component_unit_cost,
				doc.items[0].custom_component_floor,
				doc.items[0].custom_component_margin,
			),
			(12, 15, 20),
		)
		self.assertNotIn(
			"custom_component_unit_cost", get_permitted_fields("Sales Order Item", parenttype="Sales Order")
		)
		frappe.set_user("manager@ct.example")
		with self.assertRaisesRegex(frappe.ValidationError, "审批"):
			doc.submit()
		frappe.set_user("sales-a@ct.example")
		req = approval.start(doc.doctype, doc.name)
		frappe.set_user("finance@ct.example")
		with self.assertRaises(frappe.PermissionError):
			approval.decide(req, "同意", "财务已阅", 1)
		frappe.set_user("manager@ct.example")
		self.assertEqual(approval.decide(req, "同意", "销售经理放行", 1), approval.APPROVED)
		self.assertEqual(doc.reload().docstatus, 1)

	def test_credit_tolerance_is_enforced(self):
		from erpnext.selling.doctype.customer.customer import get_customer_outstanding

		doc = self.new_order(qty=1)
		customer = frappe.get_doc("Customer", doc.customer)
		exposure = get_customer_outstanding(doc.customer, doc.company)
		customer.credit_limits[0].credit_limit = max(1, exposure)
		customer.custom_component_credit_tolerance = 1
		customer.save()
		doc.items[0].qty = int(exposure * 0.01 / 15) + 100
		doc.insert()
		self.assertIn("超信用容差", doc.custom_component_sales_exception)
		with self.assertRaisesRegex(frappe.ValidationError, "审批"):
			doc.submit()
		frappe.set_user("sales-a@ct.example")
		req = approval.start(doc.doctype, doc.name)
		frappe.set_user("manager@ct.example")
		self.assertEqual(approval.decide(req, "同意", "确认本次信用例外", 1), approval.APPROVED)

	def test_original_quote_and_40_piece_procurement_chain(self):
		frappe.set_user("sales-a@ct.example")
		so = frappe.get_doc("Sales Order", {"po_no": "M06 报价转订单"})
		self.assertTrue(so.items[0].quotation_item)
		self.assertEqual(so.custom_component_inquiry_ref, "M06 客户询价例外")
		so = frappe.get_doc("Sales Order", {"po_no": "M06 订单100件"})
		r = execute({"sales_order": so.name})[1][0]
		self.assertEqual((r["qty"], r["delivered"], r["shortage"], r["incoming"]), (100, 100, 0, 0))
		self.assertEqual(sales.shortage_request(so.name), r["mr"])
		self.assertEqual(
			frappe.db.get_value("Material Request Item", {"sales_order_item": so.items[0].name}, "stock_qty"),
			40,
		)
		delivery = frappe.get_all(
			"Delivery Note Item", filters={"so_detail": so.items[0].name, "docstatus": 1}, pluck="qty"
		)
		self.assertEqual(sorted(delivery), [40, 60])
		frappe.set_user("sales-n@ct.example")
		with self.assertRaises(frappe.PermissionError):
			execute({"sales_order": so.name})

	def test_close_releases_native_reservation(self):
		so = frappe.get_doc("Sales Order", {"po_no": "M05 锁单15"})
		f = frappe._dict(company=so.company, item_code=so.items[0].item_code)
		self.assertEqual(sum(r.locked for r in inventory.batch_status(f)), 15)
		so.update_status("Closed")
		self.assertEqual(sum(r.locked for r in inventory.batch_status(f)), 0)

	def test_designated_batch_and_quarantine_protect_dispatch(self):
		from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note

		doc = self.new_order(qty=1)
		batches = frappe.get_all(
			"Batch", filters={"item": doc.items[0].item_code}, pluck="name", order_by="creation desc"
		)
		doc.items[0].custom_component_selected_batch = batches[0]
		doc.insert().submit()
		dn = make_delivery_note(doc.name)
		dn.items[0].batch_no = batches[1]
		with self.assertRaisesRegex(frappe.ValidationError, "指定的批次"):
			sales.check_selected_batch(dn)
		dn.items[0].warehouse = "A01 待检 - CTL"
		with self.assertRaisesRegex(frappe.ValidationError, "不能发货"):
			inventory.protect_movement(dn)
