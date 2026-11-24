import frappe
from frappe.tests import IntegrationTestCase

from component_trade.setup import check_existing_part_numbers


class TestComponentItems(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.group = (
			frappe.get_doc(
				doctype="Item Group",
				item_group_name="_CT Test Parts",
				parent_item_group="All Item Groups",
				is_group=0,
				custom_component_group=1,
			)
			.insert()
			.name
		)
		for suffix in ("A", "B"):
			maker = frappe.get_doc(doctype="Manufacturer", short_name=f"_CT Maker {suffix}").insert()
			frappe.get_doc(
				doctype="Brand", brand=f"_CT Brand {suffix}", custom_component_manufacturer=maker.name
			).insert()

	def setUp(self):
		super().setUp()
		frappe.db.savepoint("component_item_case")
		self.addCleanup(frappe.db.rollback, save_point="component_item_case")

	def item(self, code="CT-TEST", mpn="PN-1", brand="_CT Brand A", **fields):
		return frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": code,
				"item_group": self.group,
				"stock_uom": "Nos",
				"is_stock_item": 1,
				"brand": brand,
				"default_manufacturer_part_no": mpn,
				**fields,
			}
		)

	def test_item_corrects_primary_in_place(self):
		item = self.item(mpn=" PN-1 ").insert()
		filters = {"item_code": item.name, "is_default": 1}
		link = frappe.get_doc("Item Manufacturer", filters)
		self.assertEqual((link.manufacturer, link.manufacturer_part_no), ("_CT Maker A", "PN-1"))
		item.default_manufacturer_part_no = "PN-2"
		item.save()
		self.assertEqual(link.reload().manufacturer_part_no, "PN-2")
		item.default_manufacturer_part_no = "pn-2"
		item.save()
		self.assertEqual(item.reload().default_manufacturer_part_no, link.manufacturer_part_no)
		self.assertEqual(frappe.db.count("Item Manufacturer", {"item_code": item.name}), 1)

	def test_pair_is_unique_across_items_and_entry_points(self):
		first = self.item().insert()
		with self.assertRaisesRegex(frappe.ValidationError, "已被其他物料使用"):
			self.item("CT-CONFLICT", mpn=" pn-1 ").insert()
		self.assertFalse(frappe.db.exists("Item", "CT-CONFLICT"))
		other = self.item("CT-OTHER", brand="_CT Brand B").insert()
		alt = frappe.get_doc(
			doctype="Item Manufacturer",
			item_code=other.name,
			manufacturer=first.default_item_manufacturer,
			manufacturer_part_no="PN-1",
		)
		with self.assertRaisesRegex(frappe.ValidationError, "已有关联"):
			alt.insert()
		alt.manufacturer_part_no = "PN-2"
		alt.insert()
		alt.manufacturer_part_no = " PN-1 "
		with self.assertRaisesRegex(frappe.ValidationError, "已有关联"):
			alt.save()
		self.assertEqual(alt.reload().manufacturer_part_no, "PN-2")

	def test_alternate_becomes_primary_from_either_form(self):
		item = self.item().insert()
		alt = frappe.get_doc(
			doctype="Item Manufacturer",
			item_code=item.name,
			manufacturer="_CT Maker B",
			manufacturer_part_no="B-1",
			is_default=0,
		).insert()
		alt.is_default = 1
		alt.save()
		item.reload()
		self.assertEqual((item.brand, item.default_manufacturer_part_no), ("_CT Brand B", "B-1"))
		item.brand, item.default_manufacturer_part_no = "_CT Brand A", "PN-1"
		item.save()
		self.assertFalse(alt.reload().is_default)
		self.assertEqual(frappe.db.count("Item Manufacturer", {"item_code": item.name}), 2)
		self.assertEqual(frappe.db.count("Item Manufacturer", {"item_code": item.name, "is_default": 1}), 1)

	def test_required_fields_and_lengths(self):
		item = self.item("X" * 20, "P" * 40, custom_component_package="封" * 20).insert()
		self.assertEqual(item.reload().custom_component_package, "封" * 20)
		for doc, message in (
			(self.item(code="Y" * 21), "20"),
			(self.item(mpn="P" * 41), "40"),
			(self.item(mpn="  "), "必填"),
			(self.item(brand=""), "品牌"),
			(self.item(custom_component_package="封" * 21), "20"),
		):
			with self.subTest(message=message), self.assertRaisesRegex(frappe.ValidationError, message):
				doc.insert()
		with self.assertRaisesRegex(frappe.ValidationError, "20"):
			frappe.rename_doc("Item", item.name, "Z" * 21)

	def test_origin_specification_and_hs(self):
		for code in ("8542390000", "854239000X"):
			if not frappe.db.exists("Customs Tariff Number", code):
				frappe.get_doc(doctype="Customs Tariff Number", tariff_number=code).insert()
		item = self.item(
			country_of_origin="China", customs_tariff_number="8542390000", description="3.3 V"
		).insert()
		item.reload()
		self.assertEqual((item.country_of_origin, item.customs_tariff_number), ("China", "8542390000"))
		self.assertIn("3.3 V", item.description)
		item.customs_tariff_number = "854239000X"
		with self.assertRaisesRegex(frappe.ValidationError, "10 位数字"):
			item.save()

	def test_active_part_and_brand_mapping_are_protected(self):
		item = self.item().insert()
		primary = frappe.get_doc("Item Manufacturer", {"item_code": item.name})
		primary.is_default = 0
		with self.assertRaisesRegex(frappe.ValidationError, "默认"):
			primary.save()
		brand = frappe.get_doc("Brand", item.brand)
		brand.custom_component_manufacturer = None
		with self.assertRaisesRegex(frappe.ValidationError, "原厂"):
			brand.save()
		item.disabled = 1
		item.save()
		self.assertEqual(primary.reload().is_default, 1)

	def test_unmarked_group_keeps_standard_item_behavior(self):
		item = self.item(brand=None, mpn=None, item_group="Products").insert()
		self.assertFalse(frappe.db.exists("Item Manufacturer", {"item_code": item.name}))

	def test_database_rejects_a_conflict_after_the_application_check(self):
		item = self.item().insert()
		existing = frappe.get_doc("Item Manufacturer", {"item_code": item.name})
		competing = frappe.copy_doc(existing)
		competing.name = "ct-competing-part"
		with self.assertRaisesRegex(frappe.UniqueValidationError, "已有关联"):
			competing.db_insert()
		self.assertEqual(frappe.db.count("Item Manufacturer", {"item_code": item.name}), 1)

	def test_brand_of_an_alternate_cannot_be_deleted(self):
		item = self.item().insert()
		frappe.get_doc(
			doctype="Item Manufacturer",
			item_code=item.name,
			manufacturer="_CT Maker B",
			manufacturer_part_no="ALT",
		).insert()
		with self.assertRaisesRegex(frappe.ValidationError, "原厂已有料号"):
			frappe.delete_doc("Brand", "_CT Brand B")

	def test_install_detects_legacy_whitespace(self):
		item = self.item().insert()
		primary = frappe.get_doc("Item Manufacturer", {"item_code": item.name})
		primary.db_set("manufacturer_part_no", "\tLEGACY")
		with self.assertRaisesRegex(frappe.ValidationError, "核对"):
			check_existing_part_numbers()

	def test_pack_quantity_uses_standard_conversion_and_compliance_is_independent(self):
		unit = frappe.get_doc(doctype="UOM", uom_name="_CT Test Reel").insert().name
		item = self.item(
			custom_component_pack_uom=unit,
			custom_component_reach="不合规",
			uoms=[{"uom": "Nos", "conversion_factor": 1}, {"uom": unit, "conversion_factor": 1000}],
		).insert()
		self.assertEqual(item.custom_component_mpq, 1000)
		self.assertEqual((item.custom_component_rohs, item.custom_component_reach), ("未知", "不合规"))
		item.custom_component_mpq = 9
		item.save()
		self.assertEqual(item.reload().custom_component_mpq, 1000)
		item.custom_component_pack_uom = "Nos"
		with self.assertRaisesRegex(frappe.ValidationError, "换算"):
			item.save()

	def test_generated_codes_share_a_native_counter(self):
		group = frappe.get_doc("Item Group", self.group)
		group.custom_component_code = "XG"
		group.save()
		brand = frappe.get_doc("Brand", "_CT Brand A")
		brand.custom_component_code = "XB"
		brand.save()
		first = self.item(code="").insert()
		second = self.item(code="", mpn="PN-2").insert()
		self.assertRegex(first.name, r"^XGXB\d{6}$")
		self.assertEqual(int(first.name[-6:]) + 1, int(second.name[-6:]))

	def test_enabled_valuation_method_stays_locked_after_disabling(self):
		item = self.item(disabled=1, valuation_method="Moving Average").insert()
		item.valuation_method = "FIFO"
		item.save()
		item.disabled = 0
		item.save()
		item.disabled = 1
		item.save()
		item.valuation_method = "Moving Average"
		with self.assertRaisesRegex(frappe.ValidationError, "已启用"):
			item.save()

	def test_effective_directional_tax_rates_include_zero_and_reject_missing_template(self):
		from component_trade.items import item_list_details, trading_defaults
		from component_trade.report_context import active_company

		company = active_company()
		sales = frappe.get_doc("Sales Taxes and Charges Template", {"company": company, "is_default": 1})
		line = sales.taxes[0]
		frappe.db.set_value(line.doctype, line.name, "rate", 0)
		doc = self.item().insert()
		defaults = trading_defaults(doc, company)
		self.assertEqual(defaults["Sales"], [0])
		self.assertEqual(defaults["Purchase"], [13])
		self.assertTrue(defaults["account"])
		listed = item_list_details([doc.name])[doc.name]
		self.assertEqual((listed["trade_sales_tax"], listed["trade_purchase_tax"]), ("0%", "13%"))
		self.assertEqual(listed["trade_stock_account"], defaults["account"])
		sales.db_set("is_default", 0)
		with self.assertRaisesRegex(frappe.ValidationError, "进销税率"):
			self.item(code="CT-MISSING-TAX", mpn="NO-TAX").insert()

	def test_missing_inventory_account_blocks_activation(self):
		from component_trade.report_context import active_company

		company = active_company()
		frappe.db.set_value("Company", company, "default_inventory_account", None)
		try:
			with self.assertRaisesRegex(frappe.ValidationError, "存货科目"):
				self.item().insert()
			draft = self.item(disabled=1).insert()
			draft.disabled = 0
			with self.assertRaisesRegex(frappe.ValidationError, "存货科目"):
				draft.save()
		finally:
			frappe.clear_document_cache("Company", company)

	def test_list_finance_columns_follow_available_companies_without_a_default(self):
		from component_trade.items import item_list_details

		try:
			frappe.defaults.set_user_default("company", "")
			companies = frappe.get_list("Company", pluck="name", order_by="name", limit=0)
			self.assertGreater(len(companies), 1)
			listed = item_list_details(["ICJX000001"])["ICJX000001"]
			for field in ("trade_stock_account", "trade_sales_tax", "trade_purchase_tax"):
				self.assertEqual([line.split(" · ")[0] for line in listed[field].splitlines()], companies)
			self.assertIn("Component Trade Lab · 13%", listed["trade_sales_tax"])
			self.assertIn("Component Trade Lab · Stock In Hand - CTL", listed["trade_stock_account"])
		finally:
			frappe.defaults.clear_user_default("company")
			frappe.defaults.clear_defaults_cache("Administrator")

		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": "ct-item-no-ledger@example.test",
				"first_name": "物料专员",
				"send_welcome_email": 0,
				"roles": [{"role": "Item Manager"}],
			}
		).insert()
		frappe.set_user(user.name)
		try:
			self.assertFalse(frappe.has_permission("Company"))
			result = item_list_details(["ICJX000001"])["ICJX000001"]
			self.assertTrue(result["trade_valuation_method"])
			for field in ("trade_stock_account", "trade_sales_tax", "trade_purchase_tax"):
				self.assertEqual(result[field], "无授权账套")
		finally:
			frappe.set_user("Administrator")

	def test_buyer_can_read_the_item_without_a_financial_permission_popup(self):
		from component_trade.items import item_list_details, item_trade_details

		frappe.set_user("buyer@ct.example")
		try:
			before = list(frappe.local.message_log)
			listed = item_list_details(["ICJX000001"])["ICJX000001"]
			brand = frappe.db.get_value("Item", "ICJX000001", "brand")
			form = item_trade_details("集成电路", "ICJX000001", brand)
			self.assertEqual(listed["trade_stock_account"], "当前岗位无权查看")
			self.assertEqual(form["account"], "当前岗位无权查看")
			self.assertEqual(listed["trade_sales_tax"], "13%")
			self.assertEqual(frappe.local.message_log, before)
		finally:
			frappe.set_user("Administrator")
