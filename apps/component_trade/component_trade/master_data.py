import re
from functools import partial

import frappe
from frappe.model.naming import getseries
from frappe.utils import flt, getdate


@frappe.whitelist()
@frappe.read_only()
def get_master_list():
	from component_trade.items import item_list_details
	from component_trade.list_view import list_with_details

	doctype = frappe.form_dict.doctype
	if doctype not in ("Item", "Customer", "Supplier"):
		frappe.throw("请选择物料、客户或供应商档案。", frappe.ValidationError)
	return list_with_details(item_list_details if doctype == "Item" else partial(party_list_details, doctype))


def field(name, kind, label, after, **properties):
	return dict(
		fieldname="custom_component_" + name,
		fieldtype=kind,
		label=label,
		insert_after=after,
		module="Component Trade",
		**properties,
	)


def master_fields():
	checks = dict(options="未知\n合规\n不合规", default="未知")
	party_required = dict(depends_on=None, mandatory_depends_on="eval:doc.custom_component_party")
	dictionary = dict(length=2, unique=1, description="两位大写字母或数字")
	records = {
		"Item Group": [field("code", "Data", "类别编码前缀", "custom_component_group", **dictionary)],
		"Brand": [field("code", "Data", "品牌编码前缀", "custom_component_manufacturer", **dictionary)],
		"Territory": [field("code", "Data", "区域编码前缀", "territory_name", **dictionary)],
		"Price List": [field("grade", "Select", "贸易价格等级", "price_list_name", options="\nA\nB\nC")],
		"Item": [
			field("units_column", "Column Break", "", "default_manufacturer_part_no"),
			field("stock_column", "Column Break", "", "custom_component_reach"),
			field("spec_section", "Section Break", "规格、替代料与财务", "disabled"),
			field(
				"alternative_group",
				"Link",
				"替代料组",
				"description",
				options="Component Alternative Group",
				search_index=1,
			),
			field("trade_defaults", "HTML", "贸易档案关联", "allow_alternative_item"),
			field("standard_section", "Section Break", "其他物料属性", "custom_component_trade_defaults"),
			field(
				"valuation_locked",
				"Check",
				"计价方式已启用",
				"valuation_method",
				hidden=1,
				read_only=1,
				no_copy=1,
			),
			field("rohs", "Select", "RoHS 合规状态", "custom_component_package", **checks),
			field("reach", "Select", "REACH 合规状态", "custom_component_rohs", **checks),
			field("pack_uom", "Link", "包装单位", "uoms", options="UOM"),
			field("mpq", "Float", "每包装数量 MPQ", "custom_component_pack_uom", read_only=1),
		],
		"Company": [
			field("numbering_section", "Section Break", "元器件贸易编号", "abbr", collapsible=1),
			field(
				"customer_prefix",
				"Data",
				"客户类型前缀",
				"custom_component_numbering_section",
				length=1,
				default="C",
			),
			field(
				"supplier_prefix",
				"Data",
				"供应商类型前缀",
				"custom_component_customer_prefix",
				length=1,
				default="S",
			),
			field(
				"document_codes",
				"Table",
				"业务单据类型前缀",
				"custom_component_supplier_prefix",
				options="Component Document Code",
			),
			field("company_details", "Section Break", "", "custom_component_document_codes"),
		],
		"Batch": [field("receipt_line", "Int", "入库单行号", "reference_name")],
	}
	for dt in ("Customer", "Supplier"):
		records[dt] = [
			field("party", "Check", "元器件贸易档案", dt.lower() + "_name"),
			field("short_name", "Data", "简称", "custom_component_party", **party_required),
			field(
				"company",
				"Link",
				"贸易归属公司",
				"custom_component_short_name",
				options="Company",
				**party_required,
			),
			field(
				"settlement",
				"Select",
				"结算方式",
				"payment_terms",
				options="\n电汇\n承兑\n现结\n信用证",
				**party_required,
			),
			field("exchange_type", "Data", "汇率类型", "default_currency", depends_on=None),
		]
	records["Customer"].append(
		field(
			"buyer_type",
			"Select",
			"客户类型",
			"customer_type",
			options="\n贸易商\n终端工厂\n分销商",
			**party_required,
		)
	)
	records["Supplier"].extend(
		[
			field(
				"territory",
				"Link",
				"贸易区域",
				"custom_component_company",
				options="Territory",
				**party_required,
			),
			field(
				"credit",
				"Currency",
				"授信额度",
				"custom_component_settlement",
				options="default_currency",
				depends_on=None,
			),
		]
	)
	return records


def validate_attributes(doc):
	doc.custom_component_rohs = doc.custom_component_rohs or "未知"
	doc.custom_component_reach = doc.custom_component_reach or "未知"
	for value in (doc.custom_component_rohs, doc.custom_component_reach):
		if value not in ("未知", "合规", "不合规"):
			frappe.throw("RoHS 和 REACH 需分别选择合规状态。")
	if doc.valuation_method and doc.valuation_method not in ("FIFO", "Moving Average"):
		frappe.throw("元器件支持移动加权平均或先进先出计价。")
	if not doc.valuation_method:
		doc.valuation_method = frappe.db.get_single_value("Stock Settings", "valuation_method") or "FIFO"
		if doc.valuation_method not in ("FIFO", "Moving Average"):
			frappe.throw("请为元器件选择移动加权平均或先进先出计价。")
	unit = doc.custom_component_pack_uom
	doc.custom_component_mpq = 0
	if unit:
		factor = next((flt(row.conversion_factor) for row in doc.uoms if row.uom == unit), 0)
		if unit == doc.stock_uom or factor <= 0:
			frappe.throw("请在单位换算表设置包装单位与库存单位之间的正数换算系数。")
		doc.custom_component_mpq = factor


def validate_dictionary(doc, method=None):
	code = doc.get("custom_component_code")
	if code:
		doc.custom_component_code = checked_prefix(code, 2)


def checked_prefix(code, width):
	code = (code or "").strip().upper()
	if not re.fullmatch(rf"[A-Z0-9]{{{width}}}", code):
		frappe.throw(f"请配置 {width} 位字母或数字的编码前缀。")
	return code


def next_code(prefix, digits):
	number = getseries(prefix, digits)
	if len(number) > digits:
		frappe.throw(f"编号前缀 {prefix} 的流水号已用完。")
	return prefix + number


class TradeItemNaming:
	def autoname(self):
		group_code = self.item_group and frappe.get_cached_value(
			"Item Group", self.item_group, "custom_component_code"
		)
		if not group_code or not frappe.get_cached_value(
			"Item Group", self.item_group, "custom_component_group"
		):
			return super().autoname()
		if not self.item_code:
			brand_code = self.brand and frappe.db.get_value("Brand", self.brand, "custom_component_code")
			self.item_code = next_code(group_code + checked_prefix(brand_code, 2), 6)
		self.name = self.item_code


class TradePartyNaming:
	def autoname(self):
		if not self.get("custom_component_party"):
			return super().autoname()
		company = self.custom_component_company
		territory = self.territory if self.doctype == "Customer" else self.custom_component_territory
		if not company or not territory:
			frappe.throw("贸易档案需要归属公司及区域才能生成编号。")
		prefix = frappe.db.get_value("Company", company, f"custom_component_{self.doctype.lower()}_prefix")
		region = frappe.db.get_value("Territory", territory, "custom_component_code")
		self.name = next_code(checked_prefix(prefix, 1) + checked_prefix(region, 2), 5)


def validate_party(doc, method=None):
	name_field = doc.doctype.lower() + "_name"
	label = (doc.get(name_field) or "").strip()
	doc.set(name_field, label)
	if label and frappe.db.exists(doc.doctype, {name_field: label, "name": ["!=", doc.name]}):
		frappe.throw("该往来单位名称已存在。")
	if not doc.get("custom_component_party"):
		return
	if doc.custom_component_tax_bank and doc.has_value_changed("custom_component_tax_bank"):
		if not frappe.db.exists(
			"Bank Account",
			{
				"name": doc.custom_component_tax_bank,
				"party_type": doc.doctype,
				"party": doc.name,
				"disabled": 0,
				"is_company_account": 0,
			},
		):
			frappe.throw("开票银行账户必须属于当前往来单位并已启用。")
	customer = doc.doctype == "Customer"
	required = [
		"custom_component_short_name",
		"custom_component_company",
		"custom_component_settlement",
		"payment_terms",
		"default_price_list",
		"default_currency",
	]
	required += ["territory", "custom_component_buyer_type"] if customer else ["custom_component_territory"]
	for key in required:
		if not doc.get(key):
			frappe.throw(f"贸易档案必填项尚未填写。请核对 {frappe._(doc.meta.get_label(key))}。")
		df = doc.meta.get_field(key)
		if df.fieldtype == "Select" and doc.get(key) not in df.options.splitlines():
			frappe.throw(f"请从 {frappe._(df.label)} 的选项中选择有效值。")
	company = frappe.get_cached_doc("Company", doc.custom_component_company)
	if company.default_currency != doc.default_currency and not doc.custom_component_exchange_type:
		frappe.throw("外币往来单位须填写汇率类型。")
	grade, applicable = frappe.db.get_value(
		"Price List", doc.default_price_list, ["custom_component_grade", "selling" if customer else "buying"]
	)
	if not applicable or grade not in ("A", "B", "C"):
		frappe.throw("请选择具有相应购销用途及 A/B/C 等级的价格表。")
	account = next((row.account for row in doc.accounts if row.company == company.name), None)
	if not (account or (company.default_receivable_account if customer else company.default_payable_account)):
		frappe.throw("请配置该公司的往来科目。")
	if customer and not any(row.company == company.name for row in doc.credit_limits):
		frappe.throw("请在信用额度表中填写归属公司的额度。")
	if customer and any(flt(row.credit_limit) < 0 for row in doc.credit_limits):
		frappe.throw("客户信用额度必须大于或等于零。")
	if not customer and flt(doc.custom_component_credit) < 0:
		frappe.throw("供应商授信额度必须大于或等于零。")


def validate_company_codes(doc, method=None):
	rows = doc.get("custom_component_document_codes") or []
	for row in rows:
		row.prefix = checked_prefix(row.prefix, 2)
		if not frappe.get_meta(row.document_type).has_field("naming_series"):
			frappe.throw(f"{row.document_type} 没有标准编号序列。")
	if len({r.document_type for r in rows}) != len(rows) or len({r.prefix for r in rows}) != len(rows):
		frappe.throw("同一公司的单据类型和编号前缀均须唯一。")
	for key in ("custom_component_customer_prefix", "custom_component_supplier_prefix"):
		if doc.get(key):
			doc.set(key, checked_prefix(doc.get(key), 1))


def set_transaction_series(doc, method=None):
	if not doc.get("company") or not doc.meta.has_field("naming_series"):
		return
	company = frappe.get_cached_doc("Company", doc.company)
	for row in company.get("custom_component_document_codes") or []:
		if row.document_type == doc.doctype:
			day = getdate(doc.get("transaction_date") or doc.get("posting_date"))
			doc.naming_series = f"{row.prefix}{day:%Y%m}.####"
			return


def set_receipt_batch(doc, method=None):
	if doc.batch_id or not doc.get("custom_component_receipt_line"):
		return
	if doc.reference_doctype != "Purchase Receipt" or not doc.reference_name:
		frappe.throw("请在批次中选择采购入库单及对应行号。")
	filters = {"parent": doc.reference_name, "idx": doc.custom_component_receipt_line, "item_code": doc.item}
	if not frappe.db.exists("Purchase Receipt Item", filters):
		frappe.throw("入库单行号与批次物料不匹配。")
	doc.batch_id = f"{doc.reference_name}-{doc.custom_component_receipt_line}"


def set_trade_taxes(doc, method=None):
	if not doc.is_new() or doc.get("taxes") or doc.get("taxes_and_charges"):
		return
	party_type = "Supplier" if doc.meta.has_field("supplier") else "Customer"
	party = doc.get(party_type.lower()) or (
		doc.get("party_name") if doc.get("quotation_to") == "Customer" else None
	)
	if party and frappe.get_cached_value(party_type, party, "custom_component_party"):
		doc.set_taxes()


def party_list_details(dt, names):
	"""Resolve displayed list values from the linked masters, for this user's page only."""
	from collections import defaultdict

	if dt not in ("Customer", "Supplier") or not names:
		return {}
	customer = dt == "Customer"
	party = dt.lower()
	rows = frappe.get_list(
		dt,
		filters={"name": ["in", names]},
		fields=[
			"name",
			"custom_component_company",
			"default_price_list",
			"payment_terms",
			"custom_component_tax_bank",
			party + "_group",
			party + "_primary_address",
			party + "_primary_contact",
			*([] if customer else ["custom_component_credit"]),
		],
		limit_page_length=0,
	)
	if not rows:
		return {}
	missing, restricted = "待补录", "无查看权限"

	def readable_records(doctype, field, fields, extra=None):
		keys = {r.get(field) for r in rows if r.get(field)}
		if not keys or not frappe.has_permission(doctype, "read"):
			return {}
		return {
			r.name: r
			for r in frappe.get_list(
				doctype,
				filters={"name": ["in", list(keys)], **(extra or {})},
				fields=["name", *fields],
				limit_page_length=0,
			)
		}

	terms = readable_records("Payment Terms Template", "payment_terms", [])
	schedules = defaultdict(list)
	if terms:
		for term in frappe.get_all(
			"Payment Terms Template Detail",
			filters={"parent": ["in", list(terms)]},
			fields=["parent", "due_date_based_on", "credit_days", "credit_months", "invoice_portion"],
			order_by="parent, idx",
		):
			unit = "个月" if term.due_date_based_on.startswith("Month(s)") else "天"
			number = term.credit_months if unit == "个月" else term.credit_days
			start = "发票日" if term.due_date_based_on.endswith("invoice date") else "发票月末"
			schedules[term.parent].append(f"{start}后 {number or 0} {unit}（{term.invoice_portion:g}%）")
	prices = readable_records("Price List", "default_price_list", ["custom_component_grade"])
	banks = readable_records(
		"Bank Account",
		"custom_component_tax_bank",
		["bank", "bank_account_no", "party"],
		{"party_type": dt, "is_company_account": 0, "disabled": 0},
	)
	by_name = {r.name: r for r in rows}
	credits = {}
	if customer:
		credits = {
			(r.parent, r.company): r.credit_limit
			for r in frappe.get_all(
				"Customer Credit Limit",
				filters={"parent": ["in", list(by_name)]},
				fields=["parent", "company", "credit_limit"],
			)
		}
	accounts = _list_party_accounts(dt, rows)
	addresses = _linked_party_columns(dt, by_name, "Address")
	contacts = _linked_party_columns(dt, by_name, "Contact")
	result = {}
	for row in rows:
		bank = banks.get(row.custom_component_tax_bank)
		bank = bank if bank and bank.party == row.name else None
		bank_missing = (
			restricted
			if row.custom_component_tax_bank and not frappe.has_permission("Bank Account", "read")
			else missing
		)
		price = prices.get(row.default_price_list)
		credit = (
			credits.get((row.name, row.custom_component_company)) if customer else row.custom_component_credit
		)
		result[row.name] = {
			"trade_terms_days": "\n".join(schedules[row.payment_terms]) or missing,
			"trade_price_grade": price.custom_component_grade
			if price and price.custom_component_grade
			else missing,
			"trade_credit": f"{credit:,.2f}" if credit is not None else missing,
			"trade_account": accounts.get(row.name) or missing,
			"trade_bank": (bank.bank if bank else None) or bank_missing,
			"trade_bank_number": (bank.bank_account_no if bank else None) or bank_missing,
			**addresses[row.name],
			**contacts[row.name],
		}
	return result


def _list_party_accounts(dt, rows):
	from erpnext.accounts.party import get_party_account

	group_type = dt + " Group"
	group_field = dt.lower() + "_group"
	company_field = "default_receivable_account" if dt == "Customer" else "default_payable_account"
	companies = list({r.custom_component_company for r in rows if r.custom_component_company})
	if not companies:
		return {}
	company_accounts = dict(
		frappe.get_list(
			"Company",
			filters={"name": ["in", companies]},
			fields=["name", company_field],
			as_list=True,
			limit_page_length=0,
		)
	)
	names = [r.name for r in rows]
	groups = [r.get(group_field) for r in rows if r.get(group_field)]
	settings = {
		(a.parenttype, a.parent, a.company): a.account
		for a in frappe.get_all(
			"Party Account",
			filters={
				"parenttype": ["in", [dt, group_type]],
				"parent": ["in", names + groups],
				"company": ["in", list(company_accounts)],
			},
			fields=["parenttype", "parent", "company", "account"],
		)
	}
	accounts = {}
	for r in rows:
		company = r.custom_component_company
		if company not in company_accounts:
			continue
		accounts[r.name] = (
			settings.get((dt, r.name, company))
			or settings.get((group_type, r.get(group_field), company))
			or company_accounts[company]
		)
	party_companies = {r.name: r.custom_component_company for r in rows}
	# ERPNext honours prior ledger currency when a default account later changes.
	currencies = dict(
		frappe.get_all(
			"Account",
			filters={"name": ["in", list({a for a in accounts.values() if a})]},
			fields=["name", "account_currency"],
			as_list=True,
		)
	)
	for r in frappe.get_all(
		"GL Entry",
		filters={
			"docstatus": 1,
			"is_cancelled": 0,
			"party_type": dt,
			"party": ["in", names],
			"company": ["in", list(company_accounts)],
		},
		fields=["party", "company", "account_currency"],
		distinct=True,
	):
		if r.company == party_companies.get(r.party) and r.account_currency != currencies.get(
			accounts.get(r.party)
		):
			accounts[r.party] = get_party_account(dt, r.party, r.company)
	return accounts


def _linked_party_columns(dt, parties, doctype):
	from collections import defaultdict

	address = doctype == "Address"
	keys = ("trade_addresses",) if address else ("trade_contacts", "trade_phones", "trade_emails")
	can_read = frappe.has_permission(doctype, "read")
	columns = {party: dict.fromkeys(keys, "待补录" if can_read else "无查看权限") for party in parties}
	if not can_read:
		return columns
	primary_field = dt.lower() + "_primary_" + doctype.lower()
	links = defaultdict(set)
	for r in frappe.get_all(
		"Dynamic Link",
		filters={
			"link_doctype": dt,
			"link_name": ["in", list(parties)],
			"parenttype": doctype,
			"parentfield": "links",
		},
		fields=["parent", "link_name"],
	):
		links[r.parent].add(r.link_name)
	for p in parties.values():
		if p.get(primary_field):
			links[p.get(primary_field)].add(p.name)
	if not links:
		return columns
	fields = (
		[
			"name",
			"is_shipping_address",
			"address_line1",
			"address_line2",
			"city",
			"county",
			"state",
			"country",
			"pincode",
		]
		if address
		else ["name", "full_name", "mobile_no", "phone", "email_id"]
	)
	docs = frappe.get_list(
		doctype,
		filters={"name": ["in", list(links)], **({"disabled": 0} if address else {})},
		fields=fields,
		order_by="name",
		limit_page_length=0,
	)
	extras = defaultdict(list)
	if docs and not address:
		for child, key in [("Contact Phone", "phone"), ("Contact Email", "email_id")]:
			for r in frappe.get_all(
				child,
				filters={"parenttype": "Contact", "parent": ["in", [d.name for d in docs]]},
				fields=["parent", key],
				order_by="parent, idx",
			):
				extras[(r.parent, key)].append(r.get(key))
	out = defaultdict(list)
	for d in docs:
		if address:
			parts = [d.country, d.state, d.city, d.county, d.address_line1, d.address_line2, d.pincode]
			values = (" ".join(dict.fromkeys(str(s) for s in parts if s)),)
		else:
			phones = [d.mobile_no, d.phone, *extras[(d.name, "phone")]]
			emails = [d.email_id, *extras[(d.name, "email_id")]]
			values = (
				d.full_name or d.name,
				"、".join(dict.fromkeys(filter(None, phones))) or "待补录",
				"、".join(dict.fromkeys(filter(None, emails))) or "待补录",
			)
		for name in links[d.name]:
			prefix = ""
			if address and d.is_shipping_address:
				prefix = "默认收货　"
			elif parties[name].get(primary_field) == d.name:
				prefix = "首选　"
			out[name].append((prefix + values[0], *values[1:]))
	# Preserve each contact's position across name, phone and email columns.
	for name, lines in out.items():
		for idx, key in enumerate(keys):
			columns[name][key] = "\n".join(line[idx] for line in lines)
	return columns
