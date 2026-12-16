"""Apply order advances through ERPNext's native allocation and reconciliation."""

import frappe
from frappe.utils import flt


def prepare_order_advances(doc, method=None):
	# Preserve explicit allocations and never consume unrelated supplier credit.
	if (
		doc.docstatus != 0
		or doc.is_return
		or doc.get("is_paid")
		or doc.get("advances")
		or not any(row.get("purchase_order" if doc.doctype == "Purchase Invoice" else "sales_order") for row in doc.items)
	):
		return
	doc.only_include_allocated_payments = 1
	doc.allocate_advances_automatically = 1


def allocate_order_advances(doc):
	"""Prepare native advance rows for an already submitted, unpaid invoice."""
	if doc.is_return or doc.is_paid or flt(doc.outstanding_amount) <= 0:
		return []
	doc.only_include_allocated_payments = 1
	doc.set_advances()
	remaining = flt(doc.outstanding_amount)
	for row in doc.advances:
		row.allocated_amount = min(max(remaining, 0), flt(row.advance_amount))
		remaining -= row.allocated_amount
	return [row for row in doc.advances if row.allocated_amount > 0]


def sync_deferred_purchase_invoice_status(doc, method=None):
	"""Compatibility entry point for the original purchase-only hook."""
	sync_deferred_invoice_status(doc, method)


INVOICES = {"Purchase Invoice", "Sales Invoice"}


def _invoice_balance(invoice):
	"""Project native party GL in account currency until the invoice is posted."""
	sign = 1 if invoice.doctype == "Sales Invoice" else -1
	account = invoice.debit_to if sign == 1 else invoice.credit_to
	party = invoice.customer if sign == 1 else invoice.supplier
	party_type = "Customer" if sign == 1 else "Supplier"

	def balance(entries):
		return sum(
			sign * (flt(row.get("debit_in_account_currency")) - flt(row.get("credit_in_account_currency")))
			for row in entries
			if row.get("account") == account
			and row.get("party") == party
			and row.get("against_voucher_type") == invoice.doctype
			and row.get("against_voucher") == invoice.name
		)

	# Native GL includes rounding, write-offs, POS and account currency.
	outstanding = balance(invoice.get_gl_entries())
	allocated = frappe.db.sql(
		"""select coalesce(sum(ref.allocated_amount), 0)
		from `tabPayment Entry Reference` ref
		inner join `tabPayment Entry` payment on payment.name=ref.parent
		where payment.docstatus=1 and ref.reference_doctype=%s
		and ref.reference_name=%s and payment.company=%s
		and payment.party_type=%s and payment.party=%s
		and (payment.paid_from=%s or payment.paid_to=%s)""",
		(invoice.doctype, invoice.name, invoice.company, party_type, party, account, account),
	)[0][0]
	outstanding -= flt(allocated)
	journals = frappe.db.sql(
		"""select row.debit_in_account_currency, row.credit_in_account_currency
		from `tabJournal Entry Account` row
		inner join `tabJournal Entry` journal on journal.name=row.parent
		where journal.docstatus=1 and journal.company=%s and row.account=%s
		and row.party_type=%s and row.party=%s
		and row.reference_type=%s and row.reference_name=%s""",
		(invoice.company, account, party_type, party, invoice.doctype, invoice.name),
		as_dict=True,
	)
	outstanding += sum(
		sign * (flt(row.debit_in_account_currency) - flt(row.credit_in_account_currency))
		for row in journals
	)
	for name in frappe.get_all(
		invoice.doctype,
		filters={"docstatus": 1, "is_return": 1, "return_against": invoice.name},
		pluck="name",
	):
		outstanding += balance(frappe.get_doc(invoice.doctype, name).get_gl_entries())
	return flt(outstanding, invoice.precision("outstanding_amount"))


def sync_deferred_invoice_status(doc, method=None):
	"""Sync business settlement while financial posting awaits review."""
	if doc.doctype == "Payment Entry":
		targets = {(row.reference_doctype, row.reference_name) for row in doc.references}
		previous = doc.get_doc_before_save()
		if previous:
			targets.update((row.reference_doctype, row.reference_name) for row in previous.references)
	elif doc.doctype == "Journal Entry":
		targets = {(row.reference_type, row.reference_name) for row in doc.accounts}
		previous = doc.get_doc_before_save()
		if previous:
			targets.update((row.reference_type, row.reference_name) for row in previous.accounts)
	else:
		targets = {(doc.doctype, doc.name)}
		if doc.get("return_against"):
			targets.add((doc.doctype, doc.return_against))
	for doctype, name in targets:
		if doctype not in INVOICES or not name:
			continue
		invoice = frappe.get_doc(doctype, name, for_update=True)
		if invoice.docstatus != 1 or not invoice.get("custom_component_defer_gl"):
			continue
		# Once posted, ERPNext's payment ledger remains authoritative.
		if frappe.db.exists("GL Entry", {"voucher_type": doctype, "voucher_no": name, "is_cancelled": 0}):
			continue
		outstanding = _invoice_balance(invoice)
		frappe.db.set_value(doctype, name, "outstanding_amount", outstanding)
		invoice.outstanding_amount = outstanding
		invoice.set_status(update=True)
		invoice.notify_update()
