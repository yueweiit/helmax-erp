import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, today


class TestTradeTaxDefaults(IntegrationTestCase):
	def test_purchase_and_sale_use_only_their_own_tax_account(self):
		frappe.db.savepoint("tax_defaults")
		self.addCleanup(frappe.db.rollback, save_point="tax_defaults")
		for dt, party, account in (
			("Sales Order", {"customer": "CGD00001"}, "元器件销项税 - CTL"),
			("Purchase Order", {"supplier": "SGD00001"}, "元器件进项税 - CTL"),
		):
			with self.subTest(doctype=dt):
				due = add_days(today(), 7)
				doc = frappe.get_doc(
					{
						"doctype": dt,
						**party,
						"company": "Component Trade Lab",
						"transaction_date": today(),
						"schedule_date": due,
						"delivery_date": due,
						"items": [
							{
								"item_code": "ICJX000001",
								"uom": "PCS",
								"conversion_factor": 1,
								"rate": 15,
								"qty": 10,
								"schedule_date": due,
								"warehouse": "Stores - CTL",
							}
						],
					}
				).insert()
				self.assertEqual([(t.account_head, t.tax_amount) for t in doc.taxes], [(account, 19.5)])
				self.assertEqual((doc.base_net_total, doc.base_grand_total), (150, 169.5))

	def test_foreign_order_uses_transaction_and_company_currency(self):
		frappe.db.savepoint("foreign_order_currency")
		self.addCleanup(frappe.db.rollback, save_point="foreign_order_currency")
		due = add_days(today(), 3)
		for dt, party in (
			("Sales Order", {"customer": "CGD00001"}),
			("Purchase Order", {"supplier": "SGD00001"}),
		):
			with self.subTest(doctype=dt):
				doc = frappe.get_doc(
					{
						"doctype": dt,
						**party,
						"company": "Component Trade Lab",
						"currency": "USD",
						"conversion_rate": 5,
						"transaction_date": today(),
						"delivery_date": due,
						"schedule_date": due,
						"items": [
							{
								"item_code": "ICJX000001",
								"uom": "PCS",
								"conversion_factor": 1,
								"qty": 2,
								"rate": 10,
								"warehouse": "Stores - CTL",
								"schedule_date": due,
								"delivery_date": due,
							}
						],
					}
				).insert()
				self.assertEqual((doc.currency, doc.net_total, doc.grand_total), ("USD", 20, 22.60))
				self.assertEqual(
					(doc.base_net_total, doc.base_total_taxes_and_charges, doc.base_grand_total),
					(100, 13, 113),
				)
