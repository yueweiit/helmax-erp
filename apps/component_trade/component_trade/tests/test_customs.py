import json

import frappe
from frappe.tests import IntegrationTestCase

from component_trade import customs, finance
from component_trade.tests.ledger_fixtures import approve_voucher


class TestCustoms(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("customs_case")
		self.addCleanup(self.restore)
		self.doc = frappe.get_doc(
			customs.DT, {"declaration_no": "CT-LAB-IMP-40", "revision": 1, "docstatus": 1}
		)

	def restore(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="customs_case")

	def test_sold_stock_separate_duty_and_input_tax(self):
		je = frappe.get_doc("Journal Entry", self.doc.journal)
		nets = {a.account: a.debit - a.credit for a in je.accounts if a.debit != a.credit}
		self.assertEqual(nets[self.doc.input_account], 143)
		self.assertEqual(nets[self.doc.payable_account], -243)
		self.assertEqual(nets["Cost of Goods Sold - CTL"], 40)
		self.assertEqual(nets["Stock In Hand - CTL"], 60)
		self.assertTrue(all(row["来源"] for row in json.loads(self.doc.allocation)))

	def test_correction_posts_delta_and_retains_original(self):
		d = frappe.copy_doc(self.doc)
		d.docstatus = 0
		d.revises = self.doc.name
		d.reason = "海关核定税金调整"
		d.duty_total = 110
		d.vat_total = 144.3
		d.landed_cost = d.journal = d.allocation = None
		d.insert().submit()
		self.assertEqual(d.lines[0].duty_delta, 10)
		self.assertAlmostEqual(d.lines[0].vat_delta, 1.3)
		je = frappe.get_doc("Journal Entry", d.journal)
		approve_voucher(je)
		self.assertTrue(finance.cn.get_gl_entries(je.doctype, je.name))
		self.assertEqual(
			frappe.db.get_value(
				"Bin", {"item_code": d.lines[0].item_code, "warehouse": "Stores - CTL"}, "stock_value"
			),
			666,
		)
		self.assertEqual(frappe.db.get_value(customs.DT, self.doc.name, "duty_total"), 100)

	def test_duplicate_quantity_and_currency_rounding(self):
		d = frappe.copy_doc(self.doc)
		d.docstatus = 0
		d.declaration_no = "重复使用已申报数量"
		with self.assertRaisesRegex(frappe.ValidationError, "未申报余额"):
			d.insert()
		d.lines = []
		d.declaration_no = "分摊尾差"
		d.duty_total = 1.01
		d.vat_total = 2.03
		for key in ("M05 Moving Average 10", "M05 FIFO 10"):
			po = frappe.db.get_value("Purchase Order", {"custom_component_change_reason": key})
			receipt = frappe.db.get_value("Purchase Receipt Item", {"purchase_order": po}, ["parent", "name"])
			d.append(
				"lines",
				{
					"receipt": receipt[0],
					"receipt_row": receipt[1],
					"qty": 1,
					"cif": 1,
					"origin": "China",
					"hs_code": "854239",
					"duty_rate": 10,
					"vat_rate": 13,
				},
			)
		d.insert()
		self.assertEqual(sum(r.duty for r in d.lines), 1.01)
		self.assertAlmostEqual(sum(r.vat for r in d.lines), 2.03)

	def test_native_repost_retains_original_and_adjusted_gl(self):
		issue = frappe.get_doc("Journal Entry", self.doc.journal)
		keys = [tuple(r["来源"]) for r in json.loads(self.doc.allocation)]
		before = {k: [r["gl_entry"] for r in finance.cn.get_gl_entries(*k)] for k in keys}
		customs.repost_ledgers(keys, self.doc.posting_date, self.doc.company)
		self.assertEqual(before, {k: [r["gl_entry"] for r in finance.cn.get_gl_entries(*k)] for k in keys})
		self.assertTrue(finance.cn.get_gl_entries(issue.doctype, issue.name))
