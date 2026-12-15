from collections import defaultdict

import frappe
from china_finance.services import tax_invoice_request as native
from frappe.utils import flt, getdate, today

from component_trade import audit
from component_trade.master_data import field

TAX = "China Tax Invoice"
REQUEST = "China Tax Invoice Request"


def tax_fields():
	return {
		"Company": [field("tax_control", "Check", "贸易税票按业务行核对", "custom_component_defer_gl")],
		"Customer": [
			field(
				"tax_kind",
				"Select",
				"默认销项票种",
				"tax_id",
				options="\n数电普通发票\n数电专用发票\n增值税普通发票\n增值税专用发票",
			),
			field("tax_bank", "Link", "开票银行账户", "custom_component_tax_kind", options="Bank Account"),
		],
		"Supplier": [field("tax_bank", "Link", "开票银行账户", "tax_id", options="Bank Account")],
		REQUEST: [
			field("tax_kind", "Data", "客户票种", "buyer_tax_id", read_only=1),
			field("buyer_bank", "Data", "购买方开户行", "custom_component_tax_kind", read_only=1),
			field("buyer_account", "Data", "购买方银行账号", "custom_component_buyer_bank", read_only=1),
		],
		"China Tax Invoice Allocation": [
			field("source_line", "Data", "业务发票行", "reference_name"),
			field(
				"receipt",
				"Link",
				"原采购收货单",
				"custom_component_source_line",
				options="Purchase Receipt",
				read_only=1,
			),
			field("receipt_line", "Data", "原收货行", "custom_component_receipt", read_only=1),
		],
		TAX: [
			field("usage_on", "Date", "实际用途确认日", "usage_status", read_only=1, allow_on_submit=1),
			field(
				"usage_evidence",
				"Small Text",
				"用途确认依据",
				"custom_component_usage_on",
				read_only=1,
				allow_on_submit=1,
			),
		],
	}


def enabled(doc):
	return frappe.get_cached_value("Company", doc.company, "custom_component_tax_control")


def request_amounts(line, skip_name):
	items = frappe.db.sql(
		"""SELECT i.net_amount,i.tax_amount FROM `tabChina Tax Invoice Request Item` i
	JOIN `tabChina Tax Invoice Request` r ON r.name=i.parent WHERE i.sales_invoice_item=%s AND r.name!=%s
	AND r.status IN ('Draft','Pending Approval','Approved','Invoiced') FOR UPDATE""",
		(line, skip_name or ""),
		as_dict=True,
	)
	return sum(flt(r.net_amount) for r in items), sum(flt(r.tax_amount) for r in items)


def party_invoice_bank(party, tax_id):
	if not party.tax_id or (tax_id or "").strip() != party.tax_id.strip():
		frappe.throw("税票上的往来单位税号必须与档案中的税号一致。")
	account = frappe.db.get_value(
		"Bank Account",
		{
			"name": party.custom_component_tax_bank or "",
			"party_type": party.doctype,
			"party": party.name,
			"disabled": 0,
			"is_company_account": 0,
		},
		["bank", "bank_account_no"],
		as_dict=True,
	)
	if not account or not account.bank or not (account.bank_account_no or "").strip():
		frappe.throw("往来单位缺少开户行或银行账号，请在档案的开票资料中选择该单位的有效账户。")
	return account


def prepare_request(doc, method=None):
	if not enabled(doc):
		return
	customer = frappe.get_cached_doc("Customer", doc.customer)
	doc.custom_component_tax_kind = customer.get("custom_component_tax_kind") or "数电普通发票"
	if not doc.seller_tax_id:
		frappe.throw("请补全公司税号。")
	if customer.custom_component_party or "专用" in doc.custom_component_tax_kind:
		account = party_invoice_bank(customer, doc.buyer_tax_id)
		doc.custom_component_buyer_bank, doc.custom_component_buyer_account = (
			account.bank,
			account.bank_account_no,
		)
	totals = defaultdict(lambda: [0, 0])
	sources = {}
	for name in sorted({r.sales_invoice for r in doc.items}):
		inv = frappe.get_doc("Sales Invoice", name, for_update=True)
		if (
			inv.docstatus != 1
			or inv.company != doc.company
			or inv.customer != doc.customer
			or bool(inv.is_return) != (doc.request_type == "Red")
		):
			frappe.throw("开票申请来源须为同一客户及公司的有效蓝单或贷项单。")
		sources.update({r["sales_invoice_item"]: r for r in native._request_rows_from_invoice(inv)})
	for r in doc.items:
		src = sources.get(r.sales_invoice_item)
		if not src or r.sales_invoice != src["sales_invoice"] or r.item_code != src["item_code"]:
			frappe.throw(f"第 {r.idx} 行的业务发票行与物料不符。")
		totals[r.sales_invoice_item][0] += flt(r.net_amount)
		totals[r.sales_invoice_item][1] += flt(r.tax_amount)
	for line, (net, tax) in totals.items():
		src = sources[line]
		used_n, used_t = request_amounts(line, doc.name)
		sign = -1 if doc.request_type == "Red" else 1
		if (
			sign * net <= 0
			or sign * tax < 0
			or flt(sign * (net + used_n - src["net_amount"]), 2) > 0
			or flt(sign * (tax + used_t - src["tax_amount"]), 2) > 0
		):
			frappe.throw("本次申请超过该业务行尚可开票的未税额或税额。")
	if doc.request_type == "Red":
		blue = frappe.get_doc(TAX, doc.original_invoice, for_update=True)
		credit = frappe.get_doc("Sales Invoice", doc.credit_note)
		originals = {a.reference_name for a in blue.allocations}
		if blue.company != doc.company or blue.direction != "销项" or credit.return_against not in originals:
			frappe.throw("贷项与原蓝票须来自同一笔销售。")


@frappe.whitelist(methods=["POST"])
def part_request(sales_invoice, ratio=100):
	"""Allocate the requested percentage of each line's remaining net and tax."""
	native._only_for(native.TAX_USERS)
	inv = frappe.get_doc("Sales Invoice", sales_invoice, check_permission="read", for_update=True)
	ratio = flt(ratio)
	if inv.docstatus != 1 or inv.is_return or not 0 < ratio <= 100:
		frappe.throw("请选择已审核销售发票和大于零且不超过 100% 的比例。")
	details = native._get_request_party_details(inv)
	lines = []
	for r in native._request_rows_from_invoice(inv):
		used_net, used_tax = request_amounts(r["sales_invoice_item"], None)
		remaining_net = flt(r["net_amount"] - used_net, 2)
		net = flt(remaining_net * ratio / 100, 2)
		if net <= 0:
			continue
		r["quantity"] = flt(r["quantity"] * net / r["net_amount"], 6)
		r["net_amount"] = net
		r["tax_amount"] = flt((r["tax_amount"] - used_tax) * ratio / 100, 2)
		lines.append(r)
	if not lines:
		frappe.throw("业务行已全部申请开票。")
	doc = frappe.get_doc(
		{
			"doctype": REQUEST,
			"company": inv.company,
			"customer": inv.customer,
			"request_type": "Blue",
			"requirement": native.get_invoice_requirement(
				inv.company, inv.customer, inv.posting_date, inv.name
			)["requirement"],
			**details,
			"items": lines,
		}
	).insert()
	from component_trade.draft_alerts import notify_generated_draft

	notify_generated_draft(doc)
	return doc.name


def map_tax_rows(doc, method=None):
	if not enabled(doc):
		return
	if doc.invoice_request:
		r = frappe.get_doc(REQUEST, doc.invoice_request)
		currencies = {frappe.db.get_value("Sales Invoice", i.sales_invoice, "currency") for i in r.items}
		if len(currencies) != 1:
			frappe.throw("合并销项开票须使用同一币种。")
		doc.currency = next(iter(currencies))
		doc.invoice_type = r.get("custom_component_tax_kind") or doc.invoice_type
		doc.set(
			"allocations",
			[
				{
					"reference_doctype": "Sales Invoice",
					"reference_name": i.sales_invoice,
					"custom_component_source_line": i.sales_invoice_item,
					"allocated_net_amount": i.net_amount,
					"allocated_tax_amount": i.tax_amount,
				}
				for i in r.items
			],
		)
	if doc.direction == "进项":
		for a in doc.allocations:
			if a.reference_doctype != "Purchase Invoice":
				frappe.throw("进项税票须分摊至采购业务发票。")
			inv = frappe.get_doc(a.reference_doctype, a.reference_name)
			if not a.custom_component_source_line and len(inv.items) == 1:
				a.custom_component_source_line = inv.items[0].name
			src = next((i for i in inv.items if i.name == a.custom_component_source_line), None)
			if not src:
				frappe.throw(f"分摊第 {a.idx} 行请选择有效的采购发票行。")
			a.custom_component_receipt, a.custom_component_receipt_line = src.purchase_receipt, src.pr_detail


def check_tax(doc, method=None):
	if not enabled(doc):
		return
	if doc.docstatus == 1 and (not doc.invoice_number or doc.invoice_number.startswith("DRAFT-")):
		frappe.throw("提交前须登记实际取得的税务发票号码。")
	if doc.invoice_status == "作废":
		return
	if not doc.allocations:
		frappe.throw("贸易税票须有业务分摊行。")
	blue = frappe.get_doc(TAX, doc.original_invoice, for_update=True) if doc.original_invoice else None
	sums = defaultdict(lambda: [0, 0])
	for a in doc.allocations:
		sums[(a.reference_doctype, a.reference_name, a.custom_component_source_line)][0] += flt(
			a.allocated_net_amount
		)
		sums[(a.reference_doctype, a.reference_name, a.custom_component_source_line)][1] += flt(
			a.allocated_tax_amount
		)
	if flt(sum(x[0] for x in sums.values()) - doc.net_amount, 2) or flt(
		sum(x[1] for x in sums.values()) - doc.tax_amount, 2
	):
		frappe.throw("分摊未税额和税额须分别与票面一致。")
	checked_parties = set()
	for (dt, name, line), (net, tax) in sorted(sums.items()):
		target = "Purchase Invoice" if doc.direction == "进项" else "Sales Invoice"
		if dt != target:
			frappe.throw("税务发票与业务方向不一致。")
		inv = frappe.get_doc(dt, name, for_update=True)
		src = next((r for r in inv.items if r.name == line), None)
		if (
			not src
			or inv.company != doc.company
			or inv.docstatus != 1
			or bool(inv.is_return) != (doc.invoice_status == "红票")
		):
			frappe.throw("业务发票行、方向或公司不匹配。")
		# Drafts and historical issued invoices stay readable even when master data is incomplete.
		if doc.docstatus == 1:
			party_type, name_field, tax_id = (
				("Supplier", "supplier", doc.seller_tax_id)
				if dt == "Purchase Invoice"
				else ("Customer", "customer", doc.buyer_tax_id)
			)
			party_name = inv.get(name_field)
			if party_name not in checked_parties:
				party = frappe.get_cached_doc(party_type, party_name)
				if party.custom_component_party:
					party_invoice_bank(party, tax_id)
				checked_parties.add(party_name)
		base = frappe.get_cached_value("Company", inv.company, "default_currency")
		if doc.currency not in (inv.currency, base):
			frappe.throw("税票分摊币种须为业务原币或公司本位币。")
		factor = flt(inv.conversion_rate) if doc.currency != inv.currency else 1
		if blue and (
			blue.direction != doc.direction
			or blue.company != doc.company
			or inv.return_against not in {a.reference_name for a in blue.allocations}
		):
			frappe.throw("红票与原蓝票、退货或贷项来源不一致。")
		rows = native._request_rows_from_invoice(inv)
		amount = next(r for r in rows if r["sales_invoice_item"] == line)
		existing = frappe.db.sql(
			"""SELECT a.allocated_net_amount,a.allocated_tax_amount,t.currency FROM `tabChina Tax Invoice Allocation` a JOIN `tabChina Tax Invoice` t ON t.name=a.parent WHERE a.reference_name=%s AND a.custom_component_source_line=%s AND t.name!=%s AND t.docstatus=1 AND t.invoice_status!='作废' FOR UPDATE""",
			(name, line, doc.name or ""),
			as_dict=True,
		)
		sign = -1 if inv.is_return else 1
		prior_net = sum(
			flt(e.allocated_net_amount) / (flt(inv.conversion_rate) if e.currency != inv.currency else 1)
			for e in existing
		)
		prior_tax = sum(
			flt(e.allocated_tax_amount) / (flt(inv.conversion_rate) if e.currency != inv.currency else 1)
			for e in existing
		)
		if (
			sign * net <= 0
			or sign * tax < 0
			or flt(sign * (net / factor + prior_net - amount["net_amount"]), 2) > 0
			or flt(sign * (tax / factor + prior_tax - amount["tax_amount"]), 2) > 0
		):
			frappe.throw("累计税票分摊超过业务发票行未税额或税额。")
	if blue and abs(flt(doc.gross_amount)) > flt(blue.remaining_red_amount) + 0.001:
		frappe.throw("红票超过原蓝票尚可红冲金额。")


@frappe.whitelist(methods=["POST"])
def confirm_usage(name, confirmation_date, evidence):
	native._only_for(native.TAX_USERS)
	doc = frappe.get_doc(TAX, name, check_permission="read", for_update=True)
	if (
		doc.direction != "进项"
		or doc.docstatus != 1
		or not (evidence or "").strip()
		or not confirmation_date
		or getdate(confirmation_date) > getdate(today())
	):
		frappe.throw("请选择已取得的进项票，并填写有效确认日和用途凭据。")
	if doc.custom_component_usage_on:
		return doc.name
	doc.db_set(
		{
			"usage_status": "已确认",
			"custom_component_usage_on": confirmation_date,
			"custom_component_usage_evidence": evidence,
		}
	)
	audit.record(doc, "税票用途确认", evidence)
	return doc.name


def void_check(doc, method=None):
	if enabled(doc):
		if doc.deduction_status in ("已勾选", "已抵扣"):
			frappe.throw("请先处理关联抵扣批次，再作废税票。")
		if doc.invoice_status == "蓝票" and frappe.db.exists(
			TAX, {"original_invoice": doc.name, "docstatus": 1}
		):
			frappe.throw("原蓝票已有有效红票，请先处理红冲关系。")
