"""Allocate declared import duties through ERPNext's landed-cost and stock valuation engines."""

import json
from collections import defaultdict
from contextvars import ContextVar

import frappe
from frappe.utils import flt, getdate

from component_trade import closing, finance
from component_trade.master_data import field

DT = "Component Customs Declaration"
active = ContextVar("component_customs_receipts", default=())


def customs_fields():
	fields = {
		dt: [field("customs", "Link", "贸易报关单", "company", options=DT, read_only=1, no_copy=1)]
		for dt in ("Landed Cost Voucher", "Journal Entry")
	}
	fields["Journal Entry"] += [
		field(
			"revalue_source",
			"Data",
			"重算业务来源",
			"custom_component_customs",
			read_only=1,
			no_copy=1,
			search_index=1,
		),
		field(
			"revalue_delta",
			"Long Text",
			"重算分录差额",
			"custom_component_revalue_source",
			read_only=1,
			no_copy=1,
		),
	]
	return fields


def validate(doc):
	if not frappe.get_cached_value("Company", doc.company, "custom_component_defer_gl"):
		frappe.throw("报关业务须使用公司贸易凭证复核流程。")
	if not doc.lines or doc.exchange_rate <= 0 or min(flt(doc.duty_total), flt(doc.vat_total)) < 0:
		frappe.throw("请填写申报明细、正数汇率与非负税额。")
	if (
		doc.currency == frappe.get_cached_value("Company", doc.company, "default_currency")
		and doc.exchange_rate != 1
	):
		frappe.throw("本位币申报汇率须为 1。")
	for account in (doc.clearing_account, doc.input_account, doc.payable_account):
		if not frappe.db.exists(
			"Account", {"name": account, "company": doc.company, "is_group": 0, "disabled": 0}
		):
			frappe.throw("税费科目须为本公司有效明细科目。")
	if frappe.db.get_value("Account", doc.payable_account, "root_type") != "Liability":
		frappe.throw("海关应缴款须使用负债类明细科目。")
	if not frappe.db.exists("Cost Center", {"name": doc.cost_center, "company": doc.company, "is_group": 0}):
		frappe.throw("请选择本公司成本中心。")
	doc.declaration_no = doc.declaration_no.strip()
	old = frappe.get_doc(DT, doc.revises, for_update=doc.docstatus == 1) if doc.revises else None
	if old and (
		old.docstatus != 1
		or old.company != doc.company
		or old.declaration_no != doc.declaration_no
		or not doc.reason
		or getdate(doc.posting_date) < getdate(old.posting_date)
	):
		frappe.throw("更正须引用同公司同报关编号的已审核原单，填写原因并核对日期。")
	if old and any(
		old.get(k) != doc.get(k) for k in ("clearing_account", "input_account", "payable_account")
	):
		frappe.throw("更正沿用原科目，以便按差额核对。")
	prior = {r.receipt_row: r for r in old.lines} if old else {}
	doc.revision = old.revision + 1 if old else 1
	doc.declaration_key = f"{doc.company}|{doc.declaration_no}|{doc.revision}"
	keys = [r.receipt_row for r in doc.lines]
	if len(keys) != len(set(keys)) or (old and set(keys) != set(prior)):
		frappe.throw("入库行不得重复，更正须保留原申报的入库行。")
	duty_weights = []
	vat_weights = []
	for r in sorted(doc.lines, key=lambda r: r.receipt_row or ""):
		line = frappe.db.get_value(
			"Purchase Receipt Item",
			{"name": r.receipt_row, "parent": r.receipt},
			["item_code", "stock_qty", "parent"],
			as_dict=True,
			for_update=doc.docstatus == 1,
		)
		pr = frappe.get_doc("Purchase Receipt", r.receipt)
		pr.check_permission("read")
		if (
			not line
			or pr.company != doc.company
			or pr.docstatus != 1
			or pr.is_return
			or not 0 < r.qty <= line.stock_qty
			or getdate(pr.posting_date) > getdate(doc.posting_date)
		):
			frappe.throw(f"第 {r.idx} 行须关联本公司有效合格入库行并核对数量、日期。")
		if old and r.qty != prior[r.receipt_row].qty:
			frappe.throw("更正申报数量须与原分摊行一致。")
		if not old:
			used = frappe.db.sql(
				"""SELECT i.qty FROM `tabComponent Customs Item` i JOIN `tabComponent Customs Declaration` d ON d.name=i.parent WHERE i.receipt_row=%s AND d.docstatus=1 AND IFNULL(d.revises,'')='' AND d.name!=%s FOR UPDATE""",
				(r.receipt_row, doc.name or ""),
			)
			if r.qty + sum(flt(x[0]) for x in used) > line.stock_qty + 0.000001:
				frappe.throw("申报数量超过入库行的未申报余额。")
		r.item_code = line.item_code
		r.origin = r.origin or frappe.get_cached_value("Item", line.item_code, "country_of_origin")
		r.hs_code = r.hs_code or frappe.get_cached_value("Item", line.item_code, "customs_tariff_number")
		if not r.origin or not r.hs_code or r.cif < 0 or min(flt(r.duty_rate), flt(r.vat_rate)) < 0:
			frappe.throw(f"请核对第 {r.idx} 行的原产国、HS 编码、CIF 和税率。")
		r.base_cif = flt(r.cif * doc.exchange_rate, 2)
	for r in doc.lines:
		duty_weights.append(r.base_cif * flt(r.duty_rate) / 100)

	def distribute(fieldname, total, weights):
		if total and not sum(weights):
			frappe.throw("申报税额非零时，须提供对应 CIF 和税率。")
		remainder = flt(total, 2)
		last = next((i for i in reversed(range(len(weights))) if weights[i]), None)
		for i, r in enumerate(doc.lines):
			value = (
				remainder if i == last else (flt(total * weights[i] / sum(weights), 2) if weights[i] else 0)
			)
			r.set(fieldname, value)
			remainder = flt(remainder - value, 2)
			r.set(fieldname + "_delta", flt(value - (prior[r.receipt_row].get(fieldname) if old else 0), 2))

	distribute("duty", flt(doc.duty_total), duty_weights)
	vat_weights = [(r.base_cif + r.duty) * flt(r.vat_rate) / 100 for r in doc.lines]
	distribute("vat", flt(doc.vat_total), vat_weights)


def synchronous_revalue(receipt):
	from erpnext.stock.stock_ledger import get_items_to_be_repost, update_entries_after

	items = get_items_to_be_repost(voucher_type=receipt.doctype, voucher_no=receipt.name)
	affected = set()
	for index, item in enumerate(items):
		# ERPNext adds dependent item/warehouse pairs (including outbound transfers)
		# to this same list. The synchronous form keeps stock and the reviewed delta atomic.
		worker = update_entries_after(
			{
				**item,
				"current_idx": index,
				"items_to_be_repost": items,
				"repost_affected_transaction": affected,
				"item_wh_wise_last_posted_sle": {},
			},
			allow_negative_stock=False,
			via_landed_cost_voucher=True,
		)
		affected.update(worker.repost_affected_transaction)


def apply(doc):
	receipts = sorted({r.receipt for r in doc.lines})
	start = min(getdate(frappe.db.get_value("Purchase Receipt", n, "posting_date")) for n in receipts)
	frozen = frappe.db.get_value("Company", doc.company, "accounts_frozen_till_date")
	if frozen and start <= getdate(frozen):
		frappe.throw("入库所在期间已冻结，须经财务主管处理账期。")
	for n in receipts:
		closing.guard_period(frappe.get_doc("Purchase Receipt", n))
	duty = sum(r.duty_delta for r in doc.lines)
	vat = sum(r.vat_delta for r in doc.lines)
	values = defaultdict(float)
	changes = []
	lcv = None
	if any(r.duty_delta for r in doc.lines):
		keys = frappe.db.sql(
			"""SELECT DISTINCT voucher_type,voucher_no FROM `tabStock Ledger Entry` WHERE company=%s AND posting_date>=%s AND is_cancelled=0 ORDER BY voucher_type,voucher_no""",
			(doc.company, start),
		)
		before = {
			key: finance.entry_totals(finance.expected_entries(frappe.get_doc(*key)))
			for key in keys
			if key[0] in finance.SOURCES
		}
		lcv = frappe.get_doc(
			{
				"doctype": "Landed Cost Voucher",
				"company": doc.company,
				"posting_date": doc.posting_date,
				"custom_component_customs": doc.name,
				"distribute_charges_based_on": "Distribute Manually",
				"purchase_receipts": [
					{"receipt_document_type": "Purchase Receipt", "receipt_document": n} for n in receipts
				],
				"taxes": [
					{
						"expense_account": doc.clearing_account,
						"description": doc.declaration_no,
						"amount": duty,
						"exchange_rate": 1,
					}
				],
			}
		)
		lcv.get_items_from_purchase_receipts()
		byrow = {r.receipt_row: r.duty_delta for r in doc.lines}
		for l in lcv.items:
			l.applicable_charges = byrow.get(l.purchase_receipt_item, 0)
		with active.set(tuple(receipts)):
			lcv.insert(ignore_permissions=True)
			lcv.flags.ignore_permissions = True
			lcv.submit()
		for key, formerly in before.items():
			src = frappe.get_doc(*key)
			entries = finance.entry_totals(finance.expected_entries(src))
			if formerly == entries:
				continue
			closing.guard_period(src)
			v = frappe.db.get_value(
				finance.VOUCHER,
				{"source_key": "Posting|" + "|".join(key)},
				["name", "docstatus"],
				as_dict=True,
			)
			if src.get("custom_component_defer_gl") and (not v or not v.docstatus):
				src.make_gl_entries()
				changes.append({"来源": key, "处理": "重新生成待复核草稿"})
				continue
			for k in set(entries) | set(formerly):
				delta = flt(entries.get(k, (0, 0))[0] - formerly.get(k, (0, 0))[0], 2)
				if delta:
					values[k] += delta
					changes.append({"来源": key, "科目": k[0], "维度": list(k), "借方净变动": delta})
	doc.db_set("landed_cost", lcv.name if lcv else None, update_modified=False)
	currency = frappe.get_cached_value("Company", doc.company, "default_currency")
	for account, amount in (
		(doc.clearing_account, duty),
		(doc.input_account, vat),
		(doc.payable_account, -duty - vat),
	):
		values[(account, "", "", doc.cost_center, "", "", currency)] += amount
	rows = []
	for (account, ptype, party, cc, project, _book, cur), value in sorted(values.items()):
		if flt(value, 2):
			if cur != currency:
				frappe.throw("进口税费调整科目须使用本位币。")
			rows.append(
				{
					"account": account,
					"party_type": ptype or None,
					"party": party or None,
					"cost_center": cc or doc.cost_center,
					"project": project or None,
					"debit_in_account_currency": max(0, value),
					"credit_in_account_currency": max(0, -value),
				}
			)
	if rows:
		je = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"company": doc.company,
				"posting_date": doc.posting_date,
				"custom_component_customs": doc.name,
				"user_remark": "报关税费 " + doc.declaration_no,
				"accounts": rows,
			}
		)
		je.insert(ignore_permissions=True)
		je.flags.ignore_permissions = True
		je.submit()
		doc.db_set("journal", je.name, update_modified=False)
	doc.db_set("allocation", json.dumps(changes, ensure_ascii=False, indent=2), update_modified=False)


def protect_child(doc, method=None):
	if doc.get("custom_component_customs") and not active.get():
		frappe.throw("关联报关的原始成本或财务单据请从报关更正办理。")


class TradeLandedCost:
	def validate_applicable_charges_for_item(self):
		if (
			self.get("custom_component_customs")
			and active.get()
			and self.distribute_charges_based_on == "Distribute Manually"
			and not flt(self.total_taxes_and_charges, 2)
			and not flt(sum(r.applicable_charges for r in self.items), 2)
		):
			# A manual correction may move duty between lines with no net additional charge.
			return
		return super().validate_applicable_charges_for_item()


class TradeRepostItemValuation:
	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		# ERPNext v16 imports this function in the worker; its native implementation
		# deletes a voucher's GL before recalculating. Trade vouchers retain the reviewed original.
		from erpnext.stock.doctype.repost_item_valuation import repost_item_valuation as worker

		worker.repost_gle_for_stock_vouchers = repost_ledgers


def repost_ledgers(stock_vouchers, posting_date, company=None, warehouse_account=None, repost_doc=None):
	from erpnext.accounts.utils import repost_gle_for_stock_vouchers as native_repost

	if not company or not frappe.get_cached_value("Company", company, "custom_component_defer_gl"):
		return native_repost(stock_vouchers, posting_date, company, warehouse_account, repost_doc)
	trade = []
	legacy = []
	for dt, name in sorted(set(stock_vouchers)):
		if dt in finance.SOURCES and frappe.db.get_value(dt, name, "custom_component_defer_gl"):
			trade.append((dt, name))
		else:
			legacy.append((dt, name))
	if legacy:
		native_repost(legacy, posting_date, company, warehouse_account)
	declarations = frappe.get_all(DT, filters={"company": company, "docstatus": 1}, pluck="allocation")
	changes = [r for text in declarations for r in json.loads(text or "[]") if "借方净变动" in r]
	for dt, name in trade:
		src = frappe.get_doc(dt, name, for_update=True)
		if src.docstatus != 1:
			continue
		v = frappe.db.get_value(finance.VOUCHER, {"source_key": f"Posting|{dt}|{name}", "docstatus": 1})
		if not v:
			src.make_gl_entries()
			continue
		base = finance.entry_totals(frappe.get_doc(finance.VOUCHER, v).entries)
		history = {k: val[0] for k, val in base.items()}
		expected = finance.entry_totals(finance.expected_entries(src))
		for row in changes:
			if row["来源"] != [dt, name]:
				continue
			key = tuple(
				row.get("维度") or next((k for k in set(base) | set(expected) if k[0] == row["科目"]), ())
			)
			if not key:
				frappe.throw("历史成本分摊缺少科目维度，请财务核对。")
			history[key] = history.get(key, 0) + row["借方净变动"]
		ref = f"{dt}|{name}"
		for text in frappe.get_all(
			"Journal Entry",
			filters={"custom_component_revalue_source": ref, "docstatus": 1},
			pluck="custom_component_revalue_delta",
		):
			for key, amount in json.loads(text):
				history[tuple(key)] = history.get(tuple(key), 0) + amount
		deltas = [
			(k, flt(expected.get(k, (0, 0))[0] - history.get(k, 0), 2)) for k in set(expected) | set(history)
		]
		deltas = [(k, v) for k, v in deltas if v]
		if not deltas:
			continue
		closing.guard_period(src)
		cc = frappe.get_cached_value("Company", company, "cost_center")
		accounts = [
			{
				"account": k[0],
				"party_type": k[1] or None,
				"party": k[2] or None,
				"cost_center": k[3] or cc,
				"project": k[4] or None,
				"debit_in_account_currency": max(0, amt),
				"credit_in_account_currency": max(0, -amt),
			}
			for k, amt in deltas
		]
		j = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"company": company,
				"posting_date": src.posting_date,
				"custom_component_revalue_source": ref,
				"custom_component_revalue_delta": json.dumps(deltas, ensure_ascii=False),
				"user_remark": "库存重算差额 " + ref,
				"accounts": accounts,
			}
		).insert(ignore_permissions=True)
		j.flags.ignore_permissions = True
		j.submit()
