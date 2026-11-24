"""Create the M01 acceptance data on the isolated development site."""

import os

import frappe


def ensure(doctype, match, **values):
	name = frappe.db.exists(doctype, match)
	return (
		frappe.get_doc(doctype, name)
		if name
		else frappe.get_doc({"doctype": doctype, **match, **values}).insert()
	)


def seed():
	company = frappe.get_doc("Company", "Component Trade Lab")
	for dt, prefix in {
		"Purchase Order": "PO",
		"Purchase Receipt": "PR",
		"Purchase Invoice": "PI",
		"Sales Order": "SO",
		"Delivery Note": "DN",
		"Sales Invoice": "SI",
		"Payment Entry": "PE",
		"Quotation": "QT",
		"Stock Entry": "ST",
		"Stock Reconciliation": "SR",
	}.items():
		if not any(row.document_type == dt for row in company.custom_component_document_codes):
			company.append("custom_component_document_codes", {"document_type": dt, "prefix": prefix})
	company.custom_component_customer_prefix = company.custom_component_customer_prefix or "C"
	company.custom_component_supplier_prefix = company.custom_component_supplier_prefix or "S"
	company.save()
	for unit in ("PCS", "REEL"):
		ensure("UOM", {"uom_name": unit}, must_be_whole_number=int(unit == "PCS"))

	accounts = [
		ensure(
			"Account",
			{"account_name": label, "company": company.name},
			account_type="Tax",
			parent_account=frappe.db.get_value("Account", "VAT - CTL", "parent_account"),
		).name
		for label in ("元器件进项税", "元器件销项税")
	]
	tax = ensure(
		"Item Tax Template",
		{"title": "元器件税率 13%", "company": company.name},
		taxes=[{"tax_type": account, "tax_rate": 13} for account in accounts],
	)
	for direction, label, account in zip(("Purchase", "Sales"), ("采购", "销售"), accounts, strict=True):
		template = ensure(
			direction + " Taxes and Charges Template",
			{"title": "元器件" + label + "税", "company": company.name},
			taxes=[
				{
					"charge_type": "On Net Total",
					"account_head": account,
					"description": label + "增值税",
					"rate": 13,
				}
			],
		)
		if not template.is_default:
			template.is_default = 1
			template.save()
	settings = frappe.get_single("Accounts Settings")
	settings.add_taxes_from_item_tax_template = 0
	settings.add_taxes_from_taxes_and_charges_template = 1
	settings.save()
	ensure("Item Group", {"item_group_name": "电子元器件"}, parent_item_group="All Item Groups", is_group=1)
	for name, code in (("集成电路", "IC"), ("被动器件", "PS"), ("连接器", "CN"), ("分立器件", "DS")):
		ensure(
			"Item Group",
			{"item_group_name": name},
			parent_item_group="电子元器件",
			is_group=0,
			custom_component_group=1,
			custom_component_code=code,
			taxes=[{"item_tax_template": tax.name}],
			item_group_defaults=[
				{"company": company.name, "default_inventory_account": company.default_inventory_account}
			],
		)
	for label, code in (("晶芯", "JX"), ("元芯", "YX")):
		maker = ensure("Manufacturer", {"short_name": label + "原厂（测试）"})
		ensure(
			"Brand",
			{"brand": label + "（测试）"},
			custom_component_code=code,
			custom_component_manufacturer=maker.name,
		)

	items = []
	for suffix, method in (("A", "Moving Average"), ("B", "FIFO")):
		item = ensure(
			"Item",
			{"default_manufacturer_part_no": "JX-LDO33-" + suffix, "brand": "晶芯（测试）"},
			item_name="低压差稳压器 " + suffix,
			item_group="集成电路",
			stock_uom="PCS",
			purchase_uom="REEL",
			sales_uom="PCS",
			custom_component_pack_uom="REEL",
			uoms=[{"uom": "PCS", "conversion_factor": 1}, {"uom": "REEL", "conversion_factor": 1000}],
			allow_alternative_item=1,
			custom_component_package="SOT-23",
			country_of_origin="China",
			description="3.3 V / 300 mA，工作温度 −40 至 85 °C",
			custom_component_rohs="合规",
			custom_component_reach="未知",
			shelf_life_in_days=730,
			safety_stock=250,
			valuation_method=method,
			has_batch_no=1,
			create_new_batch=1,
		)
		items.append(item.name)
	ensure("Item Alternative", {"item_code": items[0], "alternative_item_code": items[1]}, two_way=1)
	ensure(
		"Item Manufacturer",
		{"item_code": items[0], "manufacturer": "元芯原厂（测试）", "manufacturer_part_no": "YX-LDO33-A"},
	)
	ensure(
		"Territory",
		{"territory_name": "华南（测试）"},
		parent_territory="All Territories",
		custom_component_code="GD",
	)
	term = ensure(
		"Payment Term",
		{"payment_term_name": "元器件月结 30 天"},
		invoice_portion=100,
		due_date_based_on="Day(s) after invoice date",
		credit_days=30,
	)
	terms = ensure(
		"Payment Terms Template",
		{"template_name": "贸易账期 30 天"},
		terms=[
			{
				"payment_term": term.name,
				"invoice_portion": 100,
				"due_date_based_on": term.due_date_based_on,
				"credit_days": 30,
			}
		],
	)
	for grade in "ABC":
		for direction, label in (("buying", "采购"), ("selling", "销售")):
			ensure(
				"Price List",
				{"price_list_name": f"元器件{label} {grade}"},
				currency="CNY",
				custom_component_grade=grade,
				**{direction: 1},
			)
	parties = []
	for dt, title, short in (
		("Customer", "华南器件贸易（测试）", "华南器贸"),
		("Supplier", "华南晶芯科技（测试）", "华南晶芯"),
	):
		extra = (
			{
				"customer_type": "Company",
				"customer_group": "Commercial",
				"territory": "华南（测试）",
				"custom_component_buyer_type": "分销商",
				"credit_limits": [{"company": company.name, "credit_limit": 200000}],
				"default_price_list": "元器件销售 A",
			}
			if dt == "Customer"
			else {
				"supplier_group": "Local",
				"supplier_type": "Company",
				"custom_component_territory": "华南（测试）",
				"custom_component_credit": 300000,
				"default_price_list": "元器件采购 A",
			}
		)
		party = ensure(
			dt,
			{dt.lower() + "_name": title},
			custom_component_party=1,
			custom_component_company=company.name,
			custom_component_short_name=short,
			custom_component_settlement="电汇",
			default_currency="CNY",
			payment_terms=terms.name,
			**extra,
		)
		parties.append(party.name)
	return {"items": items, "parties": parties}


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	try:
		frappe.set_user("Administrator")
		print(seed())
		frappe.db.commit()
	finally:
		frappe.destroy()
