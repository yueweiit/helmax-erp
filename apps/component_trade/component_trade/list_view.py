import frappe
from frappe.desk import reportview


def list_with_details(fetch_details):
	"""Enrich only the current page of Desk's permission-filtered, sorted list."""
	args = reportview.get_form_params()
	rows = reportview.execute(**args)
	names = [row.name for row in rows if row.get("name")]
	if names:
		details = fetch_details(names)
		for row in rows:
			row["_trade_details"] = details.get(row.name, {})
	return reportview.compress(rows, args)


@frappe.whitelist()
@frappe.read_only()
def get_rfq_list():
	if frappe.form_dict.doctype != "Request for Quotation":
		frappe.throw("请选择采购询价。", frappe.ValidationError)
	return list_with_details(rfq_details)


def rfq_details(names):
	can_read_quotes = bool(frappe.has_permission("Supplier Quotation", "read"))
	result = {name: {"items": [], "suppliers": [], "can_read_quotes": can_read_quotes} for name in names}
	filters = {"name": ["in", names]}
	items = frappe.get_list(
		"Request for Quotation",
		fields=[
			"name", "items.name as line", "items.item_code as item_code", "items.item_name as item_name",
			"items.qty as qty", "items.uom as uom",
		],
		filters=filters, order_by="name, `tabRequest for Quotation Item`.idx", limit=0,
	)
	by_line = {item.line: item.name for item in items if item.line}
	by_supplier = {}
	for row in frappe.get_list(
		"Request for Quotation",
		fields=[
			"name", "suppliers.supplier as supplier", "suppliers.supplier_name as supplier_name",
			"suppliers.email_sent as email_sent", "suppliers.quote_status as quote_status",
		],
		filters=filters, order_by="name, `tabRequest for Quotation Supplier`.idx", limit=0,
	):
		if row.supplier:
			row.offers = []
			by_supplier[row.name, row.supplier] = row
			result[row.name]["suppliers"].append(row)

	quotes = []
	if can_read_quotes:
		# Native quotation lines normally store both links. Older imports can have just one.
		links = {"items.request_for_quotation": ["in", names]}
		if by_line:
			links["items.request_for_quotation_item"] = ["in", list(by_line)]
		quotes = frappe.get_list(
			"Supplier Quotation",
			fields=[
				"name", "supplier", "currency", "docstatus", "items.request_for_quotation as rfq",
				"items.request_for_quotation_item as line", "items.item_code as item_code",
				"items.manufacturer_part_no as manufacturer_part_no", "items.qty as qty", "items.uom as uom",
				"items.rate as rate", "items.amount as amount", "items.custom_component_price_break as price_break",
			],
			filters={"docstatus": ["in", [0, 1]]}, or_filters=links,
			order_by="docstatus desc, transaction_date, name, `tabSupplier Quotation Item`.idx", limit=0,
		)

	codes = {row.item_code for row in [*items, *quotes] if row.item_code}
	models = {}
	if codes and frappe.has_permission("Item", "read"):
		materials = frappe.get_list(
			"Item", fields=["name", "default_manufacturer_part_no", "item_name"],
			filters={"name": ["in", list(codes)]}, limit=0,
		)
		models = {row.name: row.default_manufacturer_part_no or row.item_name for row in materials}
	for item in items:
		if item.line:
			item.model = models.get(item.item_code) or item.item_name or item.item_code
			result[item.name]["items"].append(item)
	for quote in quotes:
		rfq = quote.rfq or by_line.get(quote.line)
		supplier = by_supplier.get((rfq, quote.supplier))
		if supplier:
			quote.model = quote.manufacturer_part_no or models.get(quote.item_code) or quote.item_code
			supplier.offers.append(quote)
	for request in result.values():
		requested = {item.line for item in request["items"]}
		for supplier in request["suppliers"]:
			# The supplier portal saves an incoming response as a draft until purchasing confirms it.
			quoted = {offer.line for offer in supplier.offers if offer.docstatus == 1}
			if not can_read_quotes:
				recorded = supplier.quote_status in ("Received", frappe._("Received"))
				supplier.reply_status = "已登记回价" if recorded else "回价未确认"
			elif quoted and quoted < requested:
				supplier.reply_status = "部分回价"
			elif quoted:
				supplier.reply_status = "已回价"
			elif supplier.offers:
				supplier.reply_status = "报价草稿"
			else:
				supplier.reply_status = "待回价"
	return result
