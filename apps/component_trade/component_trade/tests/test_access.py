"""Integration cases run against the two-department fixture in dev/scenarios/02_access.py."""

import frappe
from frappe.model import get_permitted_fields
from frappe.tests import IntegrationTestCase
from frappe.www.printview import validate_print_permission

from component_trade import access_api
from component_trade.audit import cancel_with_reason


class TestTradeAccess(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("scope_case")
		self.addCleanup(self.restore)

	def restore(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="scope_case")
		frappe.clear_cache(user="stock@ct.example")

	def login(self, key):
		frappe.set_user(key + "@ct.example")

	def orders(self):
		return set(frappe.get_list("Sales Order", filters={"po_no": ["like", "M02-%"]}, pluck="po_no"))

	def test_party_list_shows_all_linked_addresses_and_contacts_within_scope(self):
		from component_trade.master_data import party_list_details

		links = [{"link_doctype": "Customer", "link_name": "CGD00001"}]
		for n in (1, 2):
			frappe.get_doc(
				{
					"doctype": "Address",
					"address_title": f"回归仓库{n}",
					"address_type": "Shipping",
					"address_line1": f"测试路{n}号",
					"city": "深圳",
					"country": "China",
					"is_shipping_address": int(n == 1),
					"links": links,
				}
			).insert()
		primary = frappe.get_doc(
			{
				"doctype": "Contact",
				"first_name": "回归联系人",
				"links": links,
				"email_ids": [
					{"email_id": "test-a@example.test", "is_primary": 1},
					{"email_id": "test-b@example.test"},
				],
				"phone_nos": [{"phone": "075500001", "is_primary_phone": 1}, {"phone": "075500002"}],
			}
		).insert()
		frappe.get_doc(
			{
				"doctype": "Contact",
				"first_name": "回归备用联系人",
				"links": links,
				"email_ids": [{"email_id": "extra@example.test", "is_primary": 1}],
			}
		).insert()
		supplier_links = [{"link_doctype": "Supplier", "link_name": "SGD00001"}]
		frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": "回归供应商总部",
				"address_type": "Billing",
				"address_line1": "制造路88号",
				"city": "深圳",
				"country": "China",
				"links": supplier_links,
			}
		).insert()
		frappe.get_doc(
			{
				"doctype": "Contact",
				"first_name": "回归供应商联系人",
				"links": supplier_links,
				"email_ids": [{"email_id": "supplier@example.test", "is_primary": 1}],
			}
		).insert()
		frappe.db.set_value("Customer", "CGD00001", "customer_primary_contact", primary.name)
		values = party_list_details("Customer", ["CGD00001"])["CGD00001"]
		self.assertIn("默认收货", values["trade_addresses"])
		for n in (1, 2):
			self.assertIn(f"测试路{n}号", values["trade_addresses"])
		contacts = values["trade_contacts"].splitlines()
		phones = values["trade_phones"].splitlines()
		emails = values["trade_emails"].splitlines()
		self.assertEqual(len(contacts), len(phones))
		self.assertEqual(len(contacts), len(emails))
		primary_index = contacts.index("首选　回归联系人")
		other_index = next(i for i, name in enumerate(contacts) if name.endswith("回归备用联系人"))
		self.assertEqual(phones[primary_index], "075500001、075500002")
		self.assertEqual(emails[primary_index], "test-a@example.test、test-b@example.test")
		self.assertEqual(phones[other_index], "待补录")
		self.assertEqual(emails[other_index], "extra@example.test")
		self.assertNotIn("supplier@example.test", values["trade_emails"])
		self.assertNotIn("制造路", values["trade_addresses"])
		vendor_values = party_list_details("Supplier", ["SGD00001"])["SGD00001"]
		self.assertIn("回归供应商联系人", vendor_values["trade_contacts"])
		self.assertIn("supplier@example.test", vendor_values["trade_emails"])
		self.assertIn("制造路", vendor_values["trade_addresses"])
		self.assertNotIn("test-a@example.test", vendor_values["trade_emails"])
		self.assertNotIn("测试路", vendor_values["trade_addresses"])
		self.assertIn("30 天", values["trade_terms_days"])
		self.assertEqual(values["trade_price_grade"], "A")
		self.assertEqual(values["trade_bank_number"], "CT-LAB-BUYER-01")
		self.login("sales-a")
		scoped = party_list_details("Customer", ["CGD00001", "CGD00002"])
		self.assertEqual(list(scoped), ["CGD00001"])
		self.assertEqual(scoped["CGD00001"]["trade_bank_number"], "无查看权限")

	def test_seller_and_manager_see_different_orders(self):
		self.login("sales-a")
		self.assertEqual(self.orders(), {"M02-sales-a"})
		self.login("manager")
		self.assertEqual(self.orders(), {"M02-sales-a", "M02-sales-b"})
		self.assertFalse(frappe.has_permission("Purchase Order", "create"))

	def test_transfer_changes_historical_access_and_link_search(self):
		from frappe.desk.search import search_link

		party = frappe.get_doc("Customer", "CGD00001")
		party.custom_component_owner = "sales-n@ct.example"
		party.save()
		self.login("sales-a")
		self.assertFalse(self.orders())
		self.assertFalse(search_link("Customer", "CGD00001"))
		self.login("sales-n")
		self.assertEqual(self.orders(), {"M02-sales-n", "M02-sales-a"})
		self.assertTrue(search_link("Customer", "CGD00001"))

	def test_saved_scope_and_new_content_share_a_boundary(self):
		ref = frappe.db.get_value("Sales Order", {"po_no": "M02-sales-a"})
		other = frappe.db.get_value("Sales Order", {"po_no": "M02-sales-n"})
		self.login("sales-a")
		doc = frappe.get_doc("Sales Order", ref)
		doc.check_permission("write")
		doc.customer = "CGD00003"
		with self.assertRaises(frappe.PermissionError):
			doc.save()
		with self.assertRaises(frappe.PermissionError):
			frappe.get_doc("Sales Order", other).check_permission("read")
		with self.assertRaises(frappe.PermissionError):
			validate_print_permission(frappe.get_doc("Sales Order", other))

	def test_cost_fields_and_export(self):
		ref = frappe.db.get_value("Sales Order", {"po_no": "M02-sales-a"})
		self.login("sales-a")
		doc = frappe.get_doc("Sales Order", ref)
		doc.items[0].gross_profit = 56
		doc.apply_fieldlevel_read_permissions()
		self.assertIsNone(doc.items[0].get("gross_profit"))
		self.assertNotIn("valuation_rate", get_permitted_fields("Sales Order Item", parenttype="Sales Order"))
		with self.assertRaises(frappe.PermissionError):
			access_api.download_template(
				"Sales Order", {"Sales Order": ["name"], "items": ["gross_profit"]}, "all"
			)
		with self.assertRaises(frappe.PermissionError):
			access_api.valuation_rate("ICJX000001", "Component Trade Lab")
		self.login("manager")
		self.assertIn("valuation_rate", get_permitted_fields("Sales Order Item", parenttype="Sales Order"))
		self.assertIn(
			"valuation_rate", access_api.valuation_rate("ICJX000001", "Component Trade Lab", "Stores - CTL")
		)

	def test_operating_staff_are_limited_to_their_company(self):
		from component_trade.report_context import active_company

		for name in ("sales-a", "sales-b", "sales-n", "manager", "buyer", "stock", "cross"):
			self.login(name)
			self.assertEqual(frappe.get_list("Company", pluck="name"), ["Component Trade Lab"])
			self.assertEqual(active_company(), "Component Trade Lab")
			with self.assertRaises(frappe.PermissionError):
				active_company("CT Performance Lab")
		for user in ("finance@ct.example", "finance-b@ct.example", "Administrator"):
			frappe.set_user(user)
			self.assertEqual(active_company("CT Closing Lab"), "CT Closing Lab")

	def test_warehouse_revoke_and_multi_role(self):
		u = "stock@ct.example"
		grant = frappe.db.get_value(
			"User Permission", {"user": u, "allow": "Warehouse", "for_value": "Stores - CTL"}
		)
		self.login("stock")
		self.assertEqual(frappe.get_list("Warehouse", pluck="name"), ["Stores - CTL"])
		frappe.get_doc("Purchase Receipt", "PR2026110001").check_permission("read")
		frappe.set_user("Administrator")
		frappe.delete_doc("User Permission", grant)
		frappe.clear_cache(user=u)
		self.login("stock")
		self.assertFalse(frappe.get_list("Warehouse", pluck="name"))
		self.assertFalse(
			frappe.has_permission(
				"Purchase Receipt", "read", frappe.get_doc("Purchase Receipt", "PR2026110001")
			)
		)
		self.login("cross")
		self.assertEqual(frappe.get_list("Warehouse", pluck="name"), ["Stores - CTL"])
		self.assertFalse(frappe.get_list("Purchase Receipt", pluck="name"))

	def test_stock_form_setting_reads_preserve_role_permissions(self):
		from frappe import client

		get_value = frappe.get_attr(frappe.override_whitelisted_method("frappe.client.get_value"))
		get_single = frappe.get_attr(frappe.override_whitelisted_method("frappe.client.get_single_value"))
		self.assertIn(get_value, frappe.whitelisted)
		self.assertIn(get_single, frappe.whitelisted)
		settings = "Stock Settings"
		sample = "sample_retention_warehouse"
		selector = "disable_serial_no_and_batch_selector"
		filters = {"name": settings}
		batch_default = client.get_single_value(settings, selector)
		warehouse = client.get_single_value(settings, sample)
		for field in (sample, "allow_negative_stock"):
			self.assertEqual(get_value(settings, field, filters), client.get_value(settings, field, filters))
		self.assertEqual(get_value(settings, sample, settings), client.get_value(settings, sample, settings))
		self.assertEqual(get_single(settings, selector), batch_default)
		for user in ("Administrator", "stock@ct.example", "sales-a@ct.example"):
			frappe.set_user(user)
			self.assertEqual(
				get_value("Item", "item_name", "ICJX000001"),
				client.get_value("Item", "item_name", "ICJX000001"),
			)
		self.login("sales-a")
		with self.assertRaises(frappe.PermissionError):
			get_value(settings, sample, filters)
		with self.assertRaises(frappe.PermissionError):
			get_single(settings, selector)
		for role in ("sales-a", "stock"):
			self.login(role)
			with self.assertRaises(frappe.PermissionError):
				get_single(settings, "allow_negative_stock")
			with self.assertRaises(frappe.PermissionError):
				get_value(settings, "allow_negative_stock", filters)
		self.login("stock")
		self.assertEqual(get_single(settings, selector), batch_default)
		# The acceptance warehouse user is assigned only Stores - CTL.
		expected_warehouse = warehouse if warehouse == "Stores - CTL" else None
		self.assertEqual(get_value(settings, sample, filters), {sample: expected_warehouse})
		with self.assertRaises(frappe.PermissionError):
			get_value(settings, sample, settings)
		with self.assertRaises(frappe.PermissionError):
			get_value(settings, [sample, "allow_negative_stock"], filters)
		self.assertEqual(
			get_value("Stock Entry Type", "purpose", "Material Transfer"), {"purpose": "Material Transfer"}
		)
		for action in ("create", "write", "delete"):
			self.assertFalse(frappe.has_permission("Stock Entry Type", action))

	def test_supplier_owner_and_unapproved_receipt_line(self):
		self.login("buyer")
		owned = set(
			frappe.get_all("Supplier", filters={"custom_component_owner": frappe.session.user}, pluck="name")
		)
		self.assertIn("SGD00001", owned)
		self.assertEqual(set(frappe.get_list("Supplier", pluck="name")), owned)
		self.assertFalse(
			frappe.has_permission("Supplier", "read", frappe.get_doc("Supplier", "CT Baseline Supplier"))
		)
		self.login("stock")
		receipt = frappe.copy_doc(frappe.get_doc("Purchase Receipt", "PR2026110001"))
		receipt.items[0].warehouse = "Finished Goods - CTL"
		with self.assertRaises(frappe.PermissionError):
			receipt.insert()

	def test_cancel_reason_and_immutable_audit(self):
		ref = frappe.db.get_value("Sales Order", {"po_no": "M02-sales-a"})
		doc = frappe.get_doc("Sales Order", ref)
		doc.submit()
		with self.assertRaisesRegex(frappe.ValidationError, "撤销并说明"):
			doc.cancel()
		cancel_with_reason("Sales Order", ref, "客户调整交期并要求取消原单")
		row = frappe.get_doc(
			"Component Audit Event",
			{"reference_type": "Sales Order", "reference_name": ref, "action": "撤销审核"},
		)
		self.assertEqual(row.reason, "客户调整交期并要求取消原单")
		self.assertEqual(row.actor, "Administrator")
		self.assertGreater(row.amount_after, 0)
		row.reason = "替换"
		with self.assertRaises(frappe.PermissionError):
			row.save()
		with self.assertRaises(frappe.PermissionError):
			row.delete()

	def test_correction_has_before_and_after_amounts(self):
		ref = frappe.db.get_value("Sales Order", {"po_no": "M02-sales-a"})
		doc = frappe.get_doc("Sales Order", ref)
		old = doc.base_grand_total
		doc.items[0].qty = 12
		doc.custom_component_change_reason = "按客户确认数量调整"
		doc.save()
		event = frappe.get_doc("Component Audit Event", {"reference_name": ref, "action": "金额更正"})
		self.assertEqual((event.amount_before, event.amount_after), (old, doc.base_grand_total))
		self.assertEqual(event.reason, doc.custom_component_change_reason)

	def test_delegation_expires_at_the_boundary_and_can_be_revoked(self):
		from component_trade.component_trade.doctype.component_approval_delegation.component_approval_delegation import (
			valid_principals,
		)

		manager = "manager@ct.example"
		delegate = "sales-b@ct.example"
		company = "Component Trade Lab"
		department = frappe.db.get_value("Employee", {"user_id": manager}, "department")
		doc = frappe.get_doc(
			{
				"doctype": "Component Approval Delegation",
				"delegator": manager,
				"delegate": delegate,
				"source_type": "Sales Order",
				"company": company,
				"department": department,
				"starts_at": "2026-11-23 09:00",
				"ends_at": "2026-11-23 12:00",
				"active": 1,
				"reason": "处理外出期间的销售订单",
			}
		).insert()
		for moment, permitted in (("08:59", False), ("09:00", True), ("11:59", True), ("12:00", False)):
			with self.subTest(moment=moment):
				self.assertEqual(
					manager
					in valid_principals(delegate, "Sales Order", company, department, "2026-11-23 " + moment),
					permitted,
				)
		self.assertFalse(
			valid_principals(delegate, "Purchase Order", company, department, "2026-11-23 11:00")
		)
		doc.active = 0
		doc.save()
		self.assertFalse(valid_principals(delegate, "Sales Order", company, department, "2026-11-23 11:00"))

	def test_negative_stock_exception_records_authorization(self):
		settings = frappe.get_single("Stock Settings")
		settings.allow_negative_stock = 1
		settings.custom_component_change_reason = ""
		with self.assertRaisesRegex(frappe.ValidationError, "启用负库存例外"):
			settings.save()
		settings = frappe.get_single("Stock Settings")
		settings.allow_negative_stock = 1
		settings.custom_component_change_reason = "库存主管授权校验样例"
		settings.save()
		event = frappe.get_doc(
			"Component Audit Event",
			{"reference_type": "Stock Settings", "reason": settings.custom_component_change_reason},
		)
		self.assertIn("allow_negative_stock", event.changes)

	def test_item_negative_stock_exception_requires_reason_and_is_audited(self):
		item_name = frappe.db.get_value("Item", {"is_stock_item": 1}, "name")
		item = frappe.get_doc("Item", item_name)
		item.allow_negative_stock = 1
		item.custom_component_change_reason = ""
		with self.assertRaisesRegex(frappe.ValidationError, "启用负库存例外"):
			item.save()
		item = frappe.get_doc("Item", item_name)
		item.allow_negative_stock = 1
		item.custom_component_change_reason = "库存主管批准的临时例外"
		item.save()
		event = frappe.get_doc(
			"Component Audit Event",
			{
				"reference_type": "Item",
				"reference_name": item_name,
				"reason": item.custom_component_change_reason,
			},
		)
		self.assertIn("allow_negative_stock", event.changes)
