"""Use synthetic local invoice numbers and reference evidence on the isolated site."""

import os

import frappe
from china_finance.services import input_tax_deduction as deduction
from china_finance.services import tax_invoice_request as native
from component_trade import tax
from component_trade.tests.ledger_fixtures import approve_voucher
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from frappe.utils import get_first_day, today
from frappe.utils.file_manager import save_file

CO = "Component Trade Lab"


def issue(request, number):
	native.submit_request(request)
	native.approve_request(request)
	name = native.create_tax_invoice_draft(request)["name"]
	doc = frappe.get_doc(tax.TAX, name)
	proof = save_file(
		number + ".txt",
		("本机联调专用样单，仅用于校验附件关联。\n" + number).encode(),
		doc.doctype,
		doc.name,
		is_private=1,
	)
	native.feedback_tax_invoice(name, number, today(), original_file=proof.file_url)
	return frappe.get_doc(tax.TAX, name)


def sample_bank(party, label, number):
	filters = {"party_type": party.doctype, "party": party.name, "account_name": label}
	return (
		frappe.db.get_value("Bank Account", filters)
		or frappe.get_doc(
			{"doctype": "Bank Account", "bank": "本地验收银行", "bank_account_no": number, **filters}
		)
		.insert()
		.name
	)


def seed(prefix="M08", sale_order="M05 Moving Average", settlement="M07"):
	frappe.db.set_value("Company", CO, {"custom_component_tax_control": 1, "tax_id": "CT-LAB-SELLER"})
	customer = frappe.get_doc("Customer", "CGD00001")
	customer.tax_id = "CT-LAB-BUYER"
	customer.custom_component_tax_kind = "数电专用发票"
	customer.custom_component_tax_bank = sample_bank(customer, "联调客户开票专户", "CT-LAB-BUYER-01")
	customer.save()
	order = frappe.db.get_value("Sales Order", {"po_no": sale_order})
	delivery = frappe.db.get_value(
		"Delivery Note Item", {"against_sales_order": order, "docstatus": 1}, "parent"
	)
	source = frappe.db.get_value(
		"Sales Invoice Item", {"delivery_note": delivery, "docstatus": 1, "qty": [">", 0]}, "parent"
	)
	si = frappe.get_doc("Sales Invoice", source)

	blues = []
	for i, ratio in [(1, 50), (2, 100)]:
		number = f"{prefix}-LAB-S-{i}"
		name = frappe.db.get_value(tax.TAX, {"invoice_number": number})
		blue = frappe.get_doc(tax.TAX, name) if name else issue(tax.part_request(si.name, ratio), number)
		blues.append(blue)
		assert blue.gross_amount == 1017
	red_name = frappe.db.get_value(tax.TAX, {"invoice_number": f"{prefix}-LAB-RED-1"})
	if not red_name:
		credit = make_sales_return(si.name)
		credit.items[0].qty = -10
		credit.update_stock = 0
		credit.insert().submit()
		approve_voucher(credit)
		req = native.create_red_request(blues[0].name, credit.name)["name"]
		red_name = issue(req, f"{prefix}-LAB-RED-1").name
	red = frappe.get_doc(tax.TAX, red_name)
	print(
		"销项",
		[(b.name, b.gross_amount, b.reload().remaining_red_amount) for b in blues],
		"红票",
		red.name,
		red.gross_amount,
	)
	pi = frappe.get_doc(
		"Purchase Invoice", {"bill_no": ["like", f"{settlement} 部分到票 %"], "net_total": 250}
	)
	supplier = frappe.get_doc("Supplier", pi.supplier)
	supplier.tax_id = "CT-LAB-SUPPLIER"
	supplier.custom_component_tax_bank = sample_bank(supplier, "联调供应商开票专户", "CT-LAB-SUPPLIER-01")
	supplier.save()
	purchases = []
	for i in (1, 2):
		number = f"{prefix}-LAB-IN-{i}"
		existing = frappe.db.get_value(tax.TAX, {"invoice_number": number})
		if not existing:
			doc = frappe.get_doc(
				{
					"doctype": tax.TAX,
					"company": CO,
					"direction": "进项",
					"invoice_status": "蓝票",
					"invoice_type": "数电专用发票",
					"invoice_number": number,
					"invoice_date": today(),
					"seller_name": pi.supplier_name,
					"seller_tax_id": "CT-LAB-SUPPLIER",
					"buyer_name": CO,
					"buyer_tax_id": "CT-LAB-SELLER",
					"items": [
						{
							"item_name": pi.items[0].item_name,
							"quantity": 12.5,
							"unit": "PCS",
							"net_amount": 125,
							"tax_rate": 13,
							"tax_amount": 16.25,
						}
					],
					"allocations": [
						{
							"reference_doctype": pi.doctype,
							"reference_name": pi.name,
							"custom_component_source_line": pi.items[0].name,
							"allocated_net_amount": 125,
							"allocated_tax_amount": 16.25,
						}
					],
				}
			).insert()
			doc.submit()
			existing = doc.name
		purchases.append(existing)
	for n in purchases:
		tax.confirm_usage(n, today(), "隔离站点用途凭据 M08")
	if not frappe.db.exists(
		"China Input Tax Deduction Item",
		{"tax_invoice": purchases[0], "parenttype": "China Input Tax Deduction Batch"},
	):
		deduction.verify_input_invoices(purchases)
		result = deduction.create_input_tax_deduction_batch(CO, get_first_day(today()), purchases)
		batch = result["name"]
		deduction.select_input_tax_deduction_batch(batch)
		deduction.deduct_input_tax_batch(batch)
	print(
		"进项",
		purchases,
		[
			(
				frappe.get_doc(tax.TAX, n).deduction_status,
				frappe.get_doc(tax.TAX, n).allocations[0].custom_component_receipt,
			)
			for n in purchases
		],
	)


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	try:
		frappe.set_user("Administrator")
		seed()
		frappe.db.commit()
	finally:
		frappe.destroy()
