import json

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today

from component_trade import inventory
from component_trade.component_trade.report.component_sales_fulfilment.component_sales_fulfilment import (
	execute,
)


class TestAcceptanceControls(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("acceptance_controls")
		self.addCleanup(self.restore)

	def restore(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="acceptance_controls")
		for dt in ("Company", "Item", "Item Group", "Customer"):
			frappe.clear_cache(doctype=dt)

	def order(self, lines):
		parent = frappe.get_doc("Sales Order", {"po_no": "M05 Moving Average"})
		so = frappe.copy_doc(parent)
		so.docstatus = 0
		so.po_no = None
		so.delivery_date = add_days(today(), 2)
		so.set("items", [])
		for item, qty, rate in lines:
			so.append(
				"items",
				{
					"item_code": item,
					"qty": qty,
					"rate": rate,
					"warehouse": "Stores - CTL",
					"delivery_date": so.delivery_date,
				},
			)
		return so.insert()

	def test_offsetting_line_amounts_have_before_and_after_values(self):
		order = self.order([("ICJX000003", 2, 15), ("ICJX000003", 2, 15)])
		before = order.base_grand_total
		order.items[0].rate = 16
		order.items[1].rate = 14
		order.custom_component_change_reason = "两行分别加减一元"
		order.save()
		self.assertEqual(order.base_grand_total, before)
		event = frappe.get_doc("Component Audit Event", {"reference_name": order.name, "action": "金额更正"})
		changes = json.loads(event.changes)
		self.assertEqual(changes[f"items/{order.items[0].name}/amount"], [30, 32])
		self.assertEqual(changes[f"items/{order.items[1].name}/amount"], [30, 28])

	def test_alternative_is_in_stock_in_order_warehouse_and_compliant(self):
		original = frappe.db.get_value("Item", {"default_manufacturer_part_no": "CT05-AVG"})
		candidate = frappe.db.get_value("Item", {"default_manufacturer_part_no": "CT05-FIFO"})
		item = frappe.get_doc("Item", original)
		item.allow_alternative_item = 1
		item.save()
		frappe.get_doc(
			{"doctype": "Item Alternative", "item_code": original, "alternative_item_code": candidate}
		).insert()
		order = self.order([(original, 10000, 15)])
		frappe.set_user("sales-a@ct.example")
		self.assertIn(candidate, execute({"sales_order": order.name})[1][0]["alternatives"])
		frappe.set_user("Administrator")
		alt = frappe.get_doc("Item", candidate)
		alt.custom_component_rohs = "不合规"
		alt.save()
		self.assertNotIn(candidate, execute({"sales_order": order.name})[1][0]["alternatives"])
		self.assertEqual(order.reload().items[0].item_code, original)

	def test_named_alternative_group_recommends_compliant_stock_without_changing_directional_links(self):
		original = frappe.get_doc("Item", {"default_manufacturer_part_no": "CT05-AVG"})
		candidate = frappe.get_doc("Item", {"default_manufacturer_part_no": "CT05-FIFO"})
		group = frappe.get_doc(
			{"doctype": "Component Alternative Group", "group_name": "_CT 可替代芯片"}
		).insert()
		for item in (original, candidate):
			item.custom_component_alternative_group = group.name
			item.allow_alternative_item = 0
			item.save()
		order = self.order([(original.name, 10000, 15)])
		frappe.set_user("sales-a@ct.example")
		self.assertIn(candidate.name, execute({"sales_order": order.name})[1][0]["alternatives"])
		frappe.set_user("Administrator")
		candidate.custom_component_rohs = "不合规"
		candidate.save()
		self.assertNotIn(candidate.name, execute({"sales_order": order.name})[1][0]["alternatives"])
		self.assertFalse(
			frappe.db.exists(
				"Item Alternative", {"item_code": original.name, "alternative_item_code": candidate.name}
			)
		)

	def test_configuration_changes_apply_only_to_new_numbers_and_current_warning(self):
		company = frappe.get_doc("Company", "Component Trade Lab")
		old = frappe.get_doc("Sales Order", {"po_no": "M05 Moving Average"})
		next(
			r for r in company.custom_component_document_codes if r.document_type == "Sales Order"
		).prefix = "XZ"
		company.save()
		self.assertTrue(self.order([("ICJX000003", 1, 15)]).name.startswith("XZ"))
		self.assertEqual(old.reload().name[:2], "SO")
		item = frappe.get_doc("Item", {"default_manufacturer_part_no": "CT05-STATE"})
		filters = frappe._dict(company=company.name, item_code=item.name)
		free = sum(r.available for r in inventory.batch_status(filters))
		for threshold, expected in ((free, False), (free + 1, True)):
			item.safety_stock = threshold
			item.save()
			self.assertEqual(any("安全库存" in r["warning"] for r in inventory.warnings(filters)), expected)

	def test_seller_hands_own_dispatch_request_to_warehouse(self):
		from erpnext.selling.doctype.sales_order.sales_order import create_pick_list

		frappe.set_user("sales-a@ct.example")
		order = self.order([("ICJX000003", 2, 15)])
		frappe.set_user("manager@ct.example")
		order.submit()
		frappe.set_user("sales-a@ct.example")
		pick = create_pick_list(order.name).insert()
		self.assertEqual(pick.customer, order.customer)
		self.assertFalse(frappe.has_permission("Pick List", "submit", doc=pick))
		frappe.set_user("sales-n@ct.example")
		self.assertFalse(frappe.has_permission("Pick List", "read", doc=pick))
		frappe.set_user("stock@ct.example")
		pick = frappe.get_doc("Pick List", pick.name)
		for row in pick.locations:
			row.picked_qty = row.stock_qty
		pick.submit()
		self.assertEqual(pick.docstatus, 1)
		from erpnext.stock.doctype.pick_list.pick_list import create_delivery_note

		delivery = create_delivery_note(pick.name)
		delivery.submit()
		self.assertTrue(all(r.against_pick_list == pick.name for r in delivery.items))
		self.assertEqual(pick.reload().status, "Completed")
		self.assertEqual(order.reload().per_delivered, 100)

	def test_threshold_change_selects_new_flow_and_preserves_the_existing_request(self):
		from component_trade import approval

		def request():
			frappe.set_user("Administrator")
			doc = frappe.copy_doc(
				frappe.get_doc("Purchase Order", {"custom_component_change_reason": "M03 低于门槛"})
			)
			doc.docstatus = 0
			doc.items[0].qty = 100
			doc.insert()
			frappe.set_user("buyer@ct.example")
			return frappe.get_doc(approval.REQUEST, approval.start(doc.doctype, doc.name))

		before = request()
		frappe.set_user("Administrator")
		for title, field in (("采购部常规订单", "max_amount"), ("采购部大额订单", "min_amount")):
			rule = frappe.get_doc(approval.RULE, title)
			rule.set(field, 1200)
			rule.save()
		after = request()
		self.assertEqual(before.reload().rule, "采购部大额订单")
		self.assertEqual(after.rule, "采购部常规订单")

	def test_mapped_account_recovers_cash_post_and_preserves_prior_voucher(self):
		from component_trade import finance
		from component_trade.tests.ledger_fixtures import current_cash_mapping

		company = "Component Trade Lab"
		asset = frappe.db.get_value("Account", {"company": company, "account_name": "原厂索赔应收款"})
		mapping = current_cash_mapping(company, asset)
		original_end = mapping.effective_to
		mapping.effective_to = add_days(today(), -1)
		mapping.save()
		bank = frappe.get_cached_value("Company", company, "default_bank_account")
		journal = (
			frappe.get_doc(
				{
					"doctype": "Journal Entry",
					"company": company,
					"posting_date": today(),
					"user_remark": "复测索赔款科目映射",
					"accounts": [
						{"account": bank, "debit_in_account_currency": 7, "cost_center": "Main - CTL"},
						{"account": asset, "credit_in_account_currency": 7, "cost_center": "Main - CTL"},
					],
				}
			)
			.insert()
			.submit()
		)
		name = frappe.db.get_value(finance.VOUCHER, {"source_key": f"Posting|Journal Entry|{journal.name}"})
		frappe.set_user("finance@ct.example")
		finance.review(name, "复核七元收款")
		frappe.set_user("finance-b@ct.example")
		frappe.db.savepoint("before_cash_post")
		with self.assertRaisesRegex(frappe.ValidationError, "现金流量表科目映射"):
			finance.post(name)
		frappe.db.rollback(save_point="before_cash_post")
		self.assertFalse(finance.cn.get_gl_entries(journal.doctype, journal.name))
		frappe.set_user("Administrator")
		mapping.effective_to = original_end
		mapping.cash_inflow_row_code = "OTHER_OPERATING_RECEIPTS"
		mapping.save()
		frappe.set_user("finance-b@ct.example")
		finance.post(name)
		assignment = frappe.get_doc("China Cash Flow Assignment", {"china_accounting_voucher": name})
		self.assertEqual(assignment.items[0].cash_flow_row_code, "OTHER_OPERATING_RECEIPTS")
		self.assertEqual(assignment.items[0].assigned_amount, 7)

	def test_surplus_and_disallowed_batch_overissue(self):
		from component_trade.tests.ledger_fixtures import approve_voucher

		item = frappe.get_doc("Item", {"default_manufacturer_part_no": "CT05-COUNT"})
		warehouse, company = "Stores - CTL", "Component Trade Lab"
		batch = frappe.db.get_value("Batch", {"item": item.name})
		qty = frappe.db.get_value("Bin", {"warehouse": warehouse, "item_code": item.name}, "actual_qty")
		self.assertEqual(qty, 5)
		frappe.set_user("stock@ct.example")
		doc = frappe.get_doc(
			{
				"doctype": "Stock Reconciliation",
				"company": company,
				"purpose": "Stock Reconciliation",
				"expense_account": "Stock Adjustment - CTL",
				"cost_center": "Main - CTL",
				"items": [
					{
						"item_code": item.name,
						"warehouse": warehouse,
						"qty": qty + 2,
						"valuation_rate": 5,
						"use_serial_batch_fields": 1,
						"batch_no": batch,
					}
				],
			}
		).insert()
		doc.submit()
		approve_voucher(doc)
		value = sum(
			frappe.get_all(
				"Stock Ledger Entry",
				filters={"voucher_no": doc.name, "is_cancelled": 0},
				pluck="stock_value_difference",
			)
		)
		self.assertEqual(value, 10)
		self.assertEqual(
			frappe.db.get_value("Bin", {"warehouse": warehouse, "item_code": item.name}, "actual_qty"), 7
		)
		frappe.set_user("stock@ct.example")
		with self.assertRaises(frappe.ValidationError):
			frappe.get_doc(
				{
					"doctype": "Stock Entry",
					"company": company,
					"stock_entry_type": "Material Issue",
					"items": [
						{
							"item_code": item.name,
							"qty": 8,
							"s_warehouse": warehouse,
							"batch_no": batch,
							"use_serial_batch_fields": 1,
							"cost_center": "Main - CTL",
							"expense_account": "Stock Adjustment - CTL",
						}
					],
				}
			).insert().submit()

	def test_authorized_item_negative_exception_with_global_stock_reservations(self):
		item = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": "UAT-NEGATIVE-LOCAL",
				"item_name": "单物料授权例外验收",
				"item_group": "Products",
				"stock_uom": "Nos",
				"is_stock_item": 1,
				"valuation_rate": 4,
				"allow_negative_stock": 1,
			}
		)
		with self.assertRaisesRegex(frappe.ValidationError, "启用负库存例外"):
			item.insert()
		reason = "先行领用一件非批次辅料"
		item.custom_component_change_reason = reason
		item.insert()
		self.assertTrue(
			frappe.db.exists("Component Audit Event", {"reference_name": item.name, "reason": reason})
		)
		doc = frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"company": "Component Trade Lab",
				"stock_entry_type": "Material Issue",
				"items": [
					{
						"item_code": item.name,
						"qty": 1,
						"s_warehouse": "Stores - CTL",
						"basic_rate": 4,
						"set_basic_rate_manually": 1,
						"expense_account": "Stock Adjustment - CTL",
						"cost_center": "Main - CTL",
					}
				],
			}
		).insert()
		doc.submit()
		self.assertEqual(
			frappe.db.get_value("Bin", {"item_code": item.name, "warehouse": "Stores - CTL"}, "actual_qty"),
			-1,
		)
