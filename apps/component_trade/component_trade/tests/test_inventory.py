import frappe
from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, add_to_date, getdate, now_datetime, today

from component_trade import finance, inventory
from component_trade.component_trade.report.component_inventory_valuation.component_inventory_valuation import (
	execute as valuation,
)


class TestTradeInventory(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("inventory_case")
		self.addCleanup(self.restore)

	def restore(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="inventory_case")
		for dt in ("Item", "Batch", "Warehouse"):
			frappe.clear_cache(doctype=dt)

	def item(self, kind):
		return frappe.get_doc("Item", {"default_manufacturer_part_no": "CT05-" + kind})

	def filters(self, kind):
		return frappe._dict(company="Component Trade Lab", item_code=self.item(kind).name)

	def test_actual_stock_ledger_cost_and_lock_in_both_directions(self):
		for kind, cost, remaining, new in [
			("AVG", 1440, 960, "FIFO"),
			("FIFO", 1280, 1120, "Moving Average"),
		]:
			f = self.filters(kind)
			row = valuation({**f, "voucher_type": "Delivery Note"})[1][0]
			self.assertEqual(
				(row.actual_qty, row.stock_value_difference, row.qty_after_transaction, row.stock_value),
				(-120, -cost, 80, remaining),
			)
			doc = self.item(kind)
			doc.valuation_method = new
			with self.assertRaises(frappe.ValidationError):
				doc.save()
		frappe.set_user("sales-a@ct.example")
		with self.assertRaises(frappe.PermissionError):
			valuation({"company": "Component Trade Lab"})

	def test_stock_states_release_and_role_scope(self):
		f = self.filters("STATE")
		rows = inventory.batch_status(f)
		self.assertEqual({r.location for r in rows}, {"A01"})
		self.assertEqual(
			tuple(sum(r[k] for r in rows) for k in ("qty", "frozen", "rejected", "locked", "available")),
			(100, 20, 5, 15, 60),
		)
		source = frappe.get_doc("Sales Order", {"po_no": "M05 锁单15"})
		additional = frappe.copy_doc(source)
		additional.docstatus = 0
		additional.po_no = None
		additional.items[0].qty = 61
		additional.items[0].stock_reserved_qty = 0
		additional.insert().submit()
		additional.create_stock_reservation_entries(
			items_details=[
				{
					"sales_order_item": additional.items[0].name,
					"warehouse": additional.items[0].warehouse,
					"qty_to_reserve": 61,
				}
			],
			notify=False,
		)
		sre = frappe.get_doc("Stock Reservation Entry", {"voucher_no": additional.name, "docstatus": 1})
		self.assertEqual(sre.reserved_qty, 60)
		sre.cancel()
		frappe.get_doc("Stock Reservation Entry", {"voucher_no": source.name, "docstatus": 1}).cancel()
		self.assertEqual(sum(r.available for r in inventory.batch_status(f)), 75)
		frappe.set_user("stock@ct.example")
		self.assertEqual(inventory.batch_status(f), [])

	def test_repack_actual_amount_and_idempotence(self):
		doc = frappe.get_doc("Stock Entry", {"custom_component_split_to": "M05-散件-250", "docstatus": 1})
		self.assertEqual(
			inventory.split_reel(
				doc.custom_component_split_from, "Stores - CTL", 250, doc.custom_component_split_to
			),
			doc.name,
		)
		with self.assertRaises(frappe.ValidationError):
			inventory.split_reel(
				doc.custom_component_split_from, "Stores - CTL", 251, doc.custom_component_split_to
			)
		self.assertEqual(
			frappe.db.get_value("Batch", doc.custom_component_split_to, "parent_batch"),
			doc.custom_component_split_from,
		)
		rows = inventory.batch_status(self.filters("REEL"))
		self.assertEqual(sorted((r.qty, r.available) for r in rows), [(250, 250), (750, 750)])
		self.assertEqual([abs(r.basic_amount) for r in doc.items], [500, 500])
		self.assertEqual(
			frappe.db.get_value(
				"Bin", {"item_code": doc.items[0].item_code, "warehouse": "Stores - CTL"}, "stock_value"
			),
			2000,
		)

	def test_shelf_life_idle_and_exposure_boundaries(self):
		f = self.filters("STATE")
		r = inventory.batch_status(f)[0]
		b = frappe.get_doc("Batch", r.batch)
		self.assertEqual(
			getdate(b.expiry_date),
			getdate(add_days(b.custom_component_arrived_on, self.item("STATE").shelf_life_in_days)),
		)
		self.assertLess(getdate(b.manufacturing_date), getdate(b.custom_component_arrived_on))
		b.custom_component_opened_at = now_datetime()
		b.save()

		def reasons(time):
			return {a["warning"] for a in inventory.warnings(f, time)}

		self.assertNotIn("开封超时", reasons(add_to_date(b.custom_component_opened_at, hours=168)))
		self.assertIn("开封超时", reasons(add_to_date(b.custom_component_opened_at, hours=168, seconds=1)))
		self.assertNotIn("呆滞库存", reasons(add_days(b.custom_component_arrived_on, 179)))
		self.assertIn("呆滞库存", reasons(add_days(b.custom_component_arrived_on, 180)))
		self.assertNotIn("已超保质期", reasons(b.expiry_date))
		self.assertIn("已超保质期", reasons(add_days(b.expiry_date, 1)))
		self.assertIn("低于安全库存", reasons(today()))
		criteria = {"for_user": "admin@ct.example", "subject": f"低于安全库存 · {f.item_code} · {today()}"}
		inventory.notify_warnings()
		inventory.notify_warnings()
		self.assertEqual(frappe.db.count("Notification Log", criteria), 1)

	def test_only_real_consumption_resets_idle_age(self):
		for voucher_type, purpose, is_return, expected in (
			("Delivery Note", None, 0, True),
			("Sales Invoice", None, 0, True),
			("Sales Invoice", None, 1, False),
			("Stock Entry", "Material Issue", 0, True),
			("Stock Entry", "Material Transfer", 0, False),
			("Stock Entry", "Material Receipt", 0, False),
		):
			with self.subTest(voucher_type=voucher_type, purpose=purpose, is_return=is_return):
				self.assertEqual(
					bool(inventory.effective_issue_date(today(), voucher_type, purpose, is_return)), expected
				)

	def test_safety_stock_creates_only_uncovered_purchase_request(self):
		item = self.item("STATE")
		filters = frappe._dict(company="Component Trade Lab", item_code=item.name)
		total_qty = sum(r.qty for r in inventory.batch_status(filters))
		item.safety_stock = total_qty + 25
		item.save()

		created = inventory.create_safety_stock_requests()
		requests = [frappe.get_doc("Material Request", name) for name in created]
		request = next(doc for doc in requests if any(row.item_code == item.name for row in doc.items))
		self.assertEqual((request.docstatus, request.material_request_type), (0, "Purchase"))
		row = next(row for row in request.items if row.item_code == item.name)
		self.assertEqual(row.stock_qty, 25)
		second_run = inventory.create_safety_stock_requests()
		self.assertFalse(
			any(
				frappe.db.exists(
					"Material Request Item", {"parent": name, "item_code": item.name}
				)
				for name in second_run
			)
		)

	def test_count_and_issue_hit_the_correct_ledger(self):
		rows = valuation(self.filters("COUNT"))[1]
		# Native batch reconciliation reverses the old bundle and books the
		# counted bundle. Both entries belong to the same adjustment.
		adjustment = [r for r in rows if r.voucher_type == "Stock Reconciliation"]
		self.assertEqual(
			(sum(r.actual_qty for r in adjustment), sum(r.stock_value_difference for r in adjustment)),
			(-2, -10),
		)
		self.assertEqual((rows[-1].actual_qty, rows[-1].stock_value_difference), (-3, -15))
		self.assertEqual(rows[-1].stock_value, 25)

	def test_delivery_updates_stock_before_financial_review(self):
		so = frappe.copy_doc(frappe.get_doc("Sales Order", {"po_no": "M05 Moving Average"}))
		so.docstatus = 0
		so.po_no = None
		so.items[0].qty = 4
		so.insert().submit()
		dn = make_delivery_note(so.name)
		dn.items[0].use_serial_batch_fields = 1
		dn.items[0].batch_no = inventory.batch_status(self.filters("AVG"))[0].batch
		dn.insert().submit()
		key = {"voucher_type": dn.doctype, "voucher_no": dn.name, "is_cancelled": 0}
		self.assertEqual(frappe.db.get_value("Stock Ledger Entry", key, "stock_value_difference"), -48)
		self.assertEqual(frappe.db.count("GL Entry", key), 0)
		v = frappe.db.get_value(finance.VOUCHER, {"source_key": "Posting|Delivery Note|" + dn.name})
		frappe.set_user("finance@ct.example")
		finance.review(v, "核对出库成本")
		self.assertEqual(frappe.db.count("GL Entry", key), 0)
		frappe.set_user("finance-b@ct.example")
		finance.post(v)
		finance.post(v)
		self.assertEqual(sorted(frappe.get_all("GL Entry", filters=key, pluck="debit")), [0, 48])
