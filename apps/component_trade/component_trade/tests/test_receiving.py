import frappe
from erpnext.accounts.doctype.budget.budget import BudgetError
from frappe.tests import IntegrationTestCase
from frappe.utils import today

from component_trade import approval, audit, finance, receiving
from component_trade.component_trade.report.component_purchase_comparison.component_purchase_comparison import (
	execute,
)
from component_trade.list_view import rfq_details


class TestProcurement(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		frappe.db.savepoint("procurement_case")
		self.addCleanup(self.restore)
		for rule in ("采购部常规订单", "采购部大额订单"):
			frappe.db.set_value("Component Approval Rule", rule, "notify_email", 0)

	def restore(self):
		frappe.set_user("Administrator")
		frappe.db.rollback(save_point="procurement_case")
		frappe.clear_cache(doctype="Item")

	def order(self, qty=100, budget=False):
		frappe.set_user("buyer@ct.example")
		po = frappe.copy_doc(
			frappe.get_doc("Purchase Order", {"custom_component_change_reason": "M03 低于门槛"})
		)
		po.docstatus = 0
		po.custom_component_change_reason = "采购回归测试"
		po.items[0].qty = qty
		if budget:
			po.items[0].cost_center = "采购预算验收 - CTL"
			po.items[0].expense_account = "Cost of Goods Sold - CTL"
		return po.insert()

	def approve(self, po):
		frappe.set_user("buyer@ct.example")
		request = approval.start(po.doctype, po.name)
		steps = [("finance", 1)]
		if po.base_grand_total >= 1130:
			steps += [("finance-b", 1), ("admin", 2)]
		for user, step in steps:
			frappe.set_user(user + "@ct.example")
			approval.decide(request, "同意", "核对采购行", step)
		return po.reload()

	def receive(self, po, actual, accepted):
		frappe.set_user("buyer@ct.example")
		doc = receiving.prepare_notice(po.name)
		doc.lines[0].notified = actual
		doc.insert()
		frappe.set_user("stock@ct.example")
		doc = frappe.get_doc(doc.doctype, doc.name)
		doc.arrival_on = today()
		line = doc.lines[0]
		line.arrived, line.qualified, line.rejected = actual, accepted, actual - accepted
		line.original_lot, line.date_code = "回归同原批", "2646"
		if line.rejected:
			line.disposition, line.reason = "已退供应商", "外包装损坏"
		doc.submit()
		return doc

	def test_purchase_order_core_fields_and_pending_quantity(self):
		meta = frappe.get_meta("Purchase Order Item")
		self.assertTrue(meta.get_field("custom_component_pending_qty").read_only)
		self.assertTrue(meta.get_field("custom_component_pending_qty").in_list_view)
		self.assertEqual(receiving.pending_quantity(frappe._dict(qty=12, received_qty=5)), 7)
		self.assertEqual(receiving.pending_quantity(frappe._dict(qty=12, received_qty=15)), 0)

	def test_split_receipts_and_financial_review(self):
		po = self.approve(self.order())
		first = self.receive(po, 60, 55)
		row = po.reload().items[0]
		self.assertEqual((row.received_qty, row.custom_component_pending_qty), (55, 45))
		s = receiving.quantities(po.name)[po.items[0].name]
		self.assertEqual(
			(s.notified, s.arrived, s.qualified, s.rejected, s.putaway, s.committed), (60, 60, 55, 5, 55, 60)
		)
		second = self.receive(po, 40, 40)
		row = po.reload().items[0]
		self.assertEqual((row.received_qty, row.custom_component_pending_qty), (95, 5))
		self.assertNotEqual(first.receipt, second.receipt)
		s = receiving.quantities(po.name)[po.items[0].name]
		self.assertEqual(
			(s.notified, s.arrived, s.qualified, s.rejected, s.putaway, s.committed),
			(100, 100, 95, 5, 95, 100),
		)
		frappe.set_user("Administrator")
		for notice, value in [(first, 550), (second, 400)]:
			receipt = frappe.get_doc("Purchase Receipt", notice.receipt)
			batch = frappe.get_doc("Batch", receipt.items[0].batch_no)
			self.assertEqual(batch.custom_component_original_lot, "回归同原批")
			criteria = {"voucher_type": receipt.doctype, "voucher_no": receipt.name, "is_cancelled": 0}
			self.assertEqual(
				sum(frappe.get_all("Stock Ledger Entry", filters=criteria, pluck="stock_value_difference")),
				value,
			)
			self.assertEqual(frappe.db.count("GL Entry", criteria), 0)
			key = {"source_key": f"Posting|Purchase Receipt|{receipt.name}"}
			v = frappe.db.get_value(finance.VOUCHER, key)
			frappe.set_user("finance@ct.example")
			finance.review(v, "核对原批与暂估")
			self.assertEqual(frappe.db.count("GL Entry", criteria), 0)
			frappe.set_user("finance-b@ct.example")
			finance.post(v)
			finance.post(v)
			rows = frappe.get_all("GL Entry", filters=criteria, fields=["account", "debit", "credit"])
			self.assertEqual(
				[(r.account, r.debit, r.credit) for r in sorted(rows, key=lambda r: -r.debit)],
				[("Stock In Hand - CTL", value, 0), ("Stock Received But Not Billed - CTL", 0, value)],
			)
			self.assertTrue(frappe.db.get_value(finance.VOUCHER, v, "statutory_number"))
			self.assertEqual(frappe.db.count(finance.VOUCHER, key), 1)
			frappe.set_user("Administrator")
		with self.assertRaises(frappe.ValidationError):
			receiving.prepare_notice(po.name)

	def test_tolerance_integral_units_and_duplicate_notices(self):
		po = self.approve(self.order())
		frappe.set_user("Administrator")
		frappe.db.set_value("Item", po.items[0].item_code, "over_delivery_receipt_allowance", 5)
		frappe.clear_document_cache("Item", po.items[0].item_code)
		doc = receiving.prepare_notice(po.name)
		for qty in (106, 100.5):
			doc.lines[0].notified = qty
			with self.assertRaises(frappe.ValidationError):
				doc.insert()
		doc.lines[0].notified = 105
		doc.insert()
		self.assertEqual(receiving.quantities(po.name)[po.items[0].name].committed, 105)
		with self.assertRaises(frappe.ValidationError):
			receiving.prepare_notice(po.name)

	def test_rejected_goods_and_closed_partial_order(self):
		po = self.approve(self.order(10))
		notice = self.receive(po, 3, 0)
		self.assertFalse(notice.receipt)
		frappe.set_user("Administrator")
		with self.assertRaises(frappe.ValidationError):
			audit.cancel_with_reason(po.doctype, po.name, "采购取消")
		receiving.close_remaining(po.name, "供应商无法补交", "供方")
		self.assertEqual(po.reload().status, "Closed")
		self.assertEqual(po.custom_component_liable_party, "供方")
		with self.assertRaises(frappe.ValidationError):
			receiving.prepare_notice(po.name)

	def test_budget_exhaust_release_on_cancel_and_reuse(self):
		po = self.approve(self.order(100, budget=True))
		other = self.order(1, budget=True)
		with self.assertRaises(BudgetError):
			approval.start(other.doctype, other.name)
		frappe.set_user("Administrator")
		audit.cancel_with_reason(po.doctype, po.name, "未收未付释放预算")
		self.assertEqual(self.approve(other).docstatus, 1)

	def test_native_rfq_comparison_and_tier_source(self):
		frappe.set_user("buyer@ct.example")
		po = frappe.get_doc("Purchase Order", {"custom_component_change_reason": "M04 采用百件报价"})
		row = po.items[0]
		quote = frappe.get_doc("Supplier Quotation", row.supplier_quotation)
		day = quote.transaction_date
		data = execute({"company": po.company, "from_date": day, "to_date": day, "item_code": row.item_code})[
			1
		]
		prices = {(r["qty"], r["price_per_unit"]) for r in data}
		self.assertTrue({(50, 11), (100, 10), (100, 10.5)} <= prices)
		rfq = quote.items[0].request_for_quotation
		detail = rfq_details([rfq])[rfq]
		item, = detail["items"]
		self.assertEqual((item.model, item.qty, item.uom), ("JX-LDO33-A", 100, "PCS"))
		first, second = detail["suppliers"]
		self.assertEqual((first.supplier, second.supplier_name), (quote.supplier, "远芯备选供应商（测试）"))
		self.assertEqual([s.reply_status for s in (first, second)], ["已回价", "已回价"])
		self.assertEqual(
			[(q.price_break, q.rate, q.amount, q.currency, q.uom, q.line) for q in first.offers + second.offers],
			[(50, 11, 550, "CNY", "PCS", item.line), (100, 10, 1000, "CNY", "PCS", item.line),
			 (100, 10.5, 1050, "CNY", "PCS", item.line)],
		)
		self.assertIn(quote.name, [q.name for q in first.offers])
		self.assertEqual((row.custom_component_adopted_rate, row.rate), (10, 10))
		row.qty = 99
		with self.assertRaises(frappe.ValidationError):
			po.save()

	def test_rfq_list_tracks_partial_reply_and_withdrawal(self):
		from erpnext.buying.doctype.request_for_quotation.request_for_quotation import (
			make_supplier_quotation_from_rfq,
		)

		frappe.set_user("buyer@ct.example")
		source = frappe.get_doc("Request for Quotation", {"subject": "M04 双供应商询价"})
		request = frappe.copy_doc(source)
		request.docstatus = 0
		request.subject = "回归测试：同一型号分两行询价"
		for supplier in request.suppliers:
			supplier.send_email = 0
		request.append("items", {
			"item_code": source.items[0].item_code, "qty": 75, "uom": source.items[0].uom,
			"schedule_date": source.items[0].schedule_date, "warehouse": source.items[0].warehouse,
			"conversion_factor": 1,
		})
		request.insert().submit()
		supplier = request.suppliers[0]
		quote = make_supplier_quotation_from_rfq(request.name, for_supplier=supplier.supplier)
		quote.remove(quote.items[0])
		quote.items[0].rate = 8.75
		quote.insert()
		draft = rfq_details([request.name])[request.name]["suppliers"][0]
		self.assertEqual((draft.reply_status, draft.offers[0].docstatus, draft.offers[0].rate), ("报价草稿", 0, 8.75))

		quote.submit()
		rows = rfq_details([source.name, request.name])
		partial, pending = rows[request.name]["suppliers"]
		self.assertEqual([i.qty for i in rows[request.name]["items"]], [100, 75])
		self.assertEqual((partial.reply_status, pending.reply_status, pending.offers), ("部分回价", "待回价", []))
		self.assertFalse(partial.email_sent)
		offer, = partial.offers
		self.assertEqual((offer.line, offer.rate, offer.qty), (request.items[1].name, 8.75, 75))
		self.assertNotIn(quote.name, [q.name for s in rows[source.name]["suppliers"] for q in s.offers])

		# Imported quotations may retain only the source line link.
		quote_line = quote.items[0]
		quote_line.db_set("request_for_quotation", None, update_modified=False)
		legacy = rfq_details([request.name])[request.name]["suppliers"][0]
		self.assertEqual((legacy.reply_status, legacy.offers[0].name), ("部分回价", quote.name))
		quote_line.db_set("request_for_quotation", request.name, update_modified=False)

		frappe.set_user("cross@ct.example")
		restricted = rfq_details([source.name])[source.name]
		self.assertEqual((restricted["items"], restricted["suppliers"]), ([], []))
		frappe.set_user("Administrator")
		audit.cancel_with_reason(quote.doctype, quote.name, "供应商撤回报价")
		first = rfq_details([request.name])[request.name]["suppliers"][0]
		self.assertEqual((first.reply_status, first.offers), ("待回价", []))

	def test_billing_and_owned_return_link_to_accepted_line(self):
		from erpnext.stock.doctype.purchase_receipt.purchase_receipt import (
			make_purchase_invoice,
			make_purchase_return,
		)

		po = self.approve(self.order(10))
		notice = self.receive(po, 10, 10)
		frappe.set_user("Administrator")
		receipt = frappe.get_doc("Purchase Receipt", notice.receipt)
		invoice = make_purchase_invoice(receipt.name)
		invoice.items[0].qty = 4
		invoice.insert()
		self.assertEqual(invoice.items[0].pr_detail, receipt.items[0].name)
		self.assertEqual(invoice.grand_total, 45.2)
		invoice.items[0].pr_detail = ""
		with self.assertRaisesRegex(frappe.ValidationError, "入库或退库"):
			invoice.save()
		ret = make_purchase_return(receipt.name)
		ret.items[0].qty = ret.items[0].received_qty = -2
		ret.items[0].serial_and_batch_bundle = None
		ret.items[0].use_serial_batch_fields = 1
		ret.items[0].batch_no = receipt.items[0].batch_no
		ret.insert().submit()
		tally = receiving.quantities(po.name)[po.items[0].name]
		self.assertEqual((tally.putaway, tally.returned), (10, 2))
