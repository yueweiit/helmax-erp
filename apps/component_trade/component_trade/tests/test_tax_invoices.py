import frappe
from china_finance.services import tax_invoice_request as native
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice
from frappe.tests import IntegrationTestCase
from frappe.utils import today

from component_trade import tax


class TestTradeTax(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("tax_case")
		self.addCleanup(self.restore)

	def restore(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="tax_case")
		frappe.clear_cache(doctype="Customer")
		frappe.clear_cache(doctype="Supplier")

	def source(self):
		order = frappe.db.get_value("Sales Order", {"po_no": "M05 FIFO"})
		dn = frappe.db.get_value(
			"Delivery Note Item", {"against_sales_order": order, "docstatus": 1}, "parent"
		)
		return make_sales_invoice(dn).insert().submit()

	def ticket(self, number):
		return frappe.get_doc(tax.TAX, {"invoice_number": number})

	def test_required_customer_bank_and_remaining_capacity(self):
		inv = self.source()
		name = inv.customer
		customer = frappe.get_doc("Customer", name)
		bank = customer.custom_component_tax_bank
		customer.custom_component_tax_kind = "数电普通发票"
		customer.custom_component_tax_bank = None
		customer.save()
		with self.assertRaisesRegex(frappe.ValidationError, "开户行或银行账号"):
			tax.part_request(inv.name, 50)
		customer.custom_component_tax_bank = bank
		customer.save()
		first = frappe.get_doc(tax.REQUEST, tax.part_request(inv.name, 50))
		second = frappe.get_doc(tax.REQUEST, tax.part_request(inv.name, 100))
		self.assertEqual((first.gross_amount, second.gross_amount), (1017, 1017))
		self.assertTrue(first.custom_component_buyer_account)
		with self.assertRaisesRegex(frappe.ValidationError, "全部申请"):
			tax.part_request(inv.name, 1)
		first.items[0].net_amount += 1
		with self.assertRaisesRegex(frappe.ValidationError, "尚可开票"):
			first.save()

	def test_supplier_bank_and_tax_id_checked_on_issue(self):
		sample = self.ticket("M08-LAB-IN-1")
		inv = frappe.get_doc("Purchase Invoice", {"bill_no": ["like", "M07 部分到票 %"], "net_total": 100})
		supplier = frappe.get_doc("Supplier", inv.supplier)
		supplier.custom_component_tax_bank = None
		supplier.tax_id = None
		supplier.save()
		doc = frappe.copy_doc(sample)
		doc.update(
			{
				"docstatus": 0,
				"invoice_number": "M08-供应商开票档案回归",
				"invoice_type": "数电普通发票",
				"verification_status": "未查验",
				"deduction_status": "不适用",
				"usage_status": "未确认",
				"invoice_status": "蓝票",
			}
		)
		doc.items[0].net_amount, doc.items[0].tax_amount = 50, 6.5
		a = doc.allocations[0]
		a.reference_name, a.custom_component_source_line = inv.name, inv.items[0].name
		a.allocated_net_amount, a.allocated_tax_amount = 50, 6.5
		doc.insert()
		with self.assertRaisesRegex(frappe.ValidationError, "税号"):
			doc.submit()
		supplier.tax_id = doc.seller_tax_id
		supplier.save()
		with self.assertRaisesRegex(frappe.ValidationError, "开户行或银行账号"):
			doc.reload().submit()
		customer_account = frappe.db.get_value("Customer", "CGD00001", "custom_component_tax_bank")
		supplier.custom_component_tax_bank = customer_account
		with self.assertRaisesRegex(frappe.ValidationError, "必须属于当前往来单位"):
			supplier.save()
		supplier.reload()
		supplier.custom_component_tax_bank = (
			frappe.get_doc(
				{
					"doctype": "Bank Account",
					"bank": "本地验收银行",
					"bank_account_no": "CT-TEST-BANK-01",
					"account_name": "临时开户资料验证",
					"party_type": "Supplier",
					"party": supplier.name,
				}
			)
			.insert()
			.name
		)
		supplier.save()
		self.assertEqual(doc.reload().submit().docstatus, 1)

	def test_input_allocations_trace_to_same_receipt_and_guard_double_claim(self):
		a, b = self.ticket("M08-LAB-IN-1"), self.ticket("M08-LAB-IN-2")
		self.assertEqual((a.net_amount + b.net_amount, a.tax_amount + b.tax_amount), (250, 32.5))
		self.assertEqual(
			a.allocations[0].custom_component_receipt_line, b.allocations[0].custom_component_receipt_line
		)
		self.assertTrue(a.allocations[0].custom_component_receipt_line)
		self.assertEqual(
			(a.deduction_status, a.verification_status, a.usage_status), ("已抵扣", "查验通过", "已确认")
		)
		doc = frappe.copy_doc(a)
		doc.docstatus = 0
		doc.invoice_number = "M08-回归超额"
		doc.verification_status = "未查验"
		doc.deduction_status = "不适用"
		with self.assertRaisesRegex(frappe.ValidationError, "超过业务发票行"):
			doc.insert()
		with self.assertRaises(frappe.ValidationError):
			a.cancel()

	def test_red_credit_link_replay_and_cancel(self):
		blue = self.ticket("M08-LAB-S-1")
		red = self.ticket("M08-LAB-RED-1")
		self.assertEqual(
			(blue.gross_amount, blue.remaining_red_amount, red.gross_amount), (1017, 847.5, -169.5)
		)
		self.assertEqual(red.original_invoice, blue.name)
		self.assertEqual(
			frappe.get_value("Sales Invoice", red.credit_note, "return_against"),
			blue.allocations[0].reference_name,
		)
		posted = frappe.db.count("GL Entry", {"is_cancelled": 0})
		call = native.feedback_tax_invoice(red.name, red.invoice_number, today())
		self.assertEqual(call["name"], red.name)
		self.assertEqual(frappe.db.count("GL Entry", {"is_cancelled": 0}), posted)
		with self.assertRaises(frappe.ValidationError):
			blue.cancel()
		red.cancel()
		self.assertEqual(blue.reload().remaining_red_amount, 1017)
		self.assertEqual(frappe.db.count("GL Entry", {"is_cancelled": 0}), posted)

	def test_duplicate_invoice_identity_and_attachment(self):
		doc = self.ticket("M08-LAB-S-2")
		self.assertTrue(doc.file_hash)
		self.assertTrue(
			frappe.db.exists(
				"China Electronic Document", {"reference_name": doc.name, "sha256": doc.file_hash}
			)
		)
		self.assertEqual(frappe.db.count(tax.TAX, {"invoice_key": doc.invoice_key}), 1)
		frappe.db.savepoint("duplicate_tax")
		with self.assertRaises(
			(frappe.DuplicateEntryError, frappe.UniqueValidationError, frappe.ValidationError)
		):
			duplicate = frappe.copy_doc(doc)
			duplicate.docstatus = 0
			duplicate.insert()
		frappe.db.rollback(save_point="duplicate_tax")

	def test_merge_and_full_red_against_second_blue(self):
		from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

		order = frappe.db.get_value("Sales Order", {"po_no": "M05 FIFO"})
		dn = frappe.db.get_value(
			"Delivery Note Item", {"against_sales_order": order, "docstatus": 1}, "parent"
		)
		parts = []
		for qty in (30, 90):
			si = make_sales_invoice(dn)
			si.items[0].qty = qty
			parts.append(si.insert().submit().name)
		req = native.create_request_from_sales_invoices(parts)["name"]
		self.assertEqual(len(frappe.get_doc(tax.REQUEST, req).items), 2)
		blue = self.ticket("M08-LAB-S-2")
		credit = make_sales_return(blue.allocations[0].reference_name)
		credit.items[0].qty = -60
		credit.update_stock = 0
		credit.insert().submit()
		request = native.create_red_request(blue.name, credit.name)["name"]
		native.submit_request(request)
		native.approve_request(request)
		red = native.create_tax_invoice_draft(request)["name"]
		native.feedback_tax_invoice(red, "M08-全额红冲回归", today())
		self.assertEqual((blue.reload().red_status, blue.remaining_red_amount), ("Fully Red", 0))
