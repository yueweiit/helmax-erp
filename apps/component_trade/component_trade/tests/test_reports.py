import frappe
from frappe.tests import IntegrationTestCase

from component_trade import reporting


class TestReports(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		self.f = {"company": "Component Trade Lab", "from_date": "2026-11-01", "to_date": "2026-11-30"}

	def test_sales_order_revenue_margin_and_credit_without_stock(self):
		frappe.set_user("finance@ct.example")
		rows = reporting.execute({**self.f, "view": "毛利分析表", "item_code": "ICJX000003"})[1]
		row = next(r for r in rows if r["source"] == "SI2026110001")
		self.assertEqual((row["amount"], row["cost"], row["gross"]), (1800, 1440, 360))
		row = next(r for r in rows if r["source"] == "SI2026110002")
		self.assertEqual((row["amount"], row["cost"]), (-150, 0))

	def test_stock_scope_and_raw_cost_projection(self):
		frappe.set_user("stock@ct.example")
		_, rows, _, _ = reporting.execute({**self.f, "view": "库存台账"})
		self.assertTrue(rows)
		self.assertEqual({r["warehouse"] for r in rows}, {"Stores - CTL"})
		self.assertNotIn("end_value", rows[0])
		frappe.set_user("sales-a@ct.example")
		with self.assertRaises(frappe.PermissionError):
			reporting.execute({**self.f, "view": "毛利分析表"})

	def test_closed_statements_and_dimensions(self):
		frappe.set_user("finance@ct.example")
		f = {
			"company": "CT Closing Lab",
			"from_date": "2026-10-01",
			"to_date": "2026-10-31",
			"view": "利润表",
		}
		rows = reporting.execute(f)[1]
		self.assertTrue(all(r["version"] for r in rows))
		with self.assertRaises(frappe.ValidationError):
			reporting.execute({**f, "warehouse": "Stores - CCL"})

	def test_visible_reports_and_direct_calls_use_same_scope(self):
		for user, view in (
			("buyer@ct.example", "采购明细表"),
			("sales-a@ct.example", "销售明细表"),
			("stock@ct.example", "库存台账"),
		):
			frappe.set_user(user)
			defaults = reporting.report_defaults("Component Trade Reports")
			self.assertEqual(defaults.company, "Component Trade Lab")
			self.assertEqual(defaults.view, view)
			self.assertNotIn("利润表", defaults.dimensions)
			with self.assertRaises(frappe.PermissionError):
				reporting.execute({**self.f, "view": "利润表"})
		with self.assertRaises(frappe.PermissionError):
			reporting.export_inventory({**self.f, "company": "Unknown Company", "view": "库存台账"})

	def test_statement_period_and_explicit_company(self):
		frappe.set_user("finance@ct.example")
		closed = reporting.report_defaults("Component Trade Reports", company="CT Closing Lab", view="利润表")
		self.assertEqual((closed.from_date, closed.to_date), ("2026-10-01", "2026-10-31"))
		result = reporting.execute(dict(closed))
		self.assertIn("已结账", result[2])
		current = reporting.report_defaults(
			"Component Trade Reports",
			company="Component Trade Lab",
			view="利润表",
			from_date="2026-11-01",
			to_date="2026-11-30",
		)
		self.assertEqual(current.from_date, "2026-11-01")
		self.assertIn("未结账", reporting.execute(dict(current))[2])
		with self.assertRaises(frappe.ValidationError):
			reporting.execute({**self.f, "from_date": "2026-11-02", "view": "利润表"})

	def test_export_respects_warehouse_and_cost_visibility(self):
		from io import BytesIO

		from openpyxl import load_workbook

		frappe.set_user("stock@ct.example")
		filters = {**self.f, "view": "库存台账"}
		cols, rows, _, _ = reporting.execute(filters)
		reporting.export_inventory(filters)
		workbook = load_workbook(BytesIO(frappe.response.filecontent), read_only=True, data_only=True)
		self.addCleanup(workbook.close)
		header, *values = workbook.active.values
		self.assertEqual(tuple(c["label"] for c in cols), header)
		self.assertEqual(len(values), len(rows))
		self.assertEqual({r[header.index("仓库")] for r in values}, {"Stores - CTL"})
		self.assertNotIn("期末库存金额", header)
		frappe.set_user("sales-a@ct.example")
		with self.assertRaises(frappe.PermissionError):
			reporting.export_inventory(filters)
