"""Defer the first native GL posting while preserving the physical stock transaction."""

import json
from collections import defaultdict
from contextvars import ContextVar

import frappe
from china_finance.services import voucher as cn
from frappe.utils import flt, now_datetime

from component_trade import audit
from component_trade.access import FINANCE
from component_trade.master_data import field

STOCK_DOCS = {"Purchase Receipt", "Delivery Note", "Stock Entry", "Stock Reconciliation"}
INVOICES = {"Purchase Invoice", "Sales Invoice"}
SOURCES = STOCK_DOCS | INVOICES | {"Journal Entry", "Payment Entry"}
VOUCHER = "China Accounting Voucher"
posting = ContextVar("component_voucher_posting", default=None)


def finance_fields():
	fields = {
		dt: [field("defer_gl", "Check", "财务复核后记账", "company", read_only=1, no_copy=1, hidden=1)]
		for dt in SOURCES
	}
	fields["Company"] = [
		field("defer_gl", "Check", "贸易业务由财务复核后首次过账", "custom_component_receiving")
	]
	fields[VOUCHER] = [
		field("event", "Data", "贸易会计事件", "source_event", read_only=1),
		field(
			"review_state",
			"Select",
			"贸易复核状态",
			"status",
			options="\n待复核\n已复核\n已过账\n已作废",
			read_only=1,
		),
		field("review_time", "Datetime", "复核时间", "reviewed_by", read_only=1),
		field("post_time", "Datetime", "正式过账时间", "posted_by", read_only=1),
		field("context", "Code", "业务来源明细", "entries", options="JSON", read_only=1, hidden=1),
		field("integrity_panel", "HTML", "分录校验", "source_hash"),
	]
	return fields


def stamp(doc, method=None):
	doc.custom_component_defer_gl = int(
		bool(frappe.get_cached_value("Company", doc.company, "custom_component_defer_gl"))
	)
	if doc.custom_component_defer_gl and not cn.get_company_settings(doc.company):
		frappe.throw("启用复核后过账的公司须配置中国财务参数。")


def expected_entries(doc, via_landed_cost=False):
	if doc.doctype in STOCK_DOCS:
		inventory = doc.get_inventory_account_map()
		rows = (
			doc.get_gl_entries(inventory, via_landed_cost)
			if doc.doctype == "Purchase Receipt"
			else doc.get_gl_entries(inventory)
		)
	elif doc.doctype in INVOICES:
		rows = doc.get_gl_entries()
	else:
		rows = doc.build_gl_map()
	return [cn.to_voucher_entry(frappe._dict(json.loads(frappe.as_json(r)))) for r in rows or []]


def source_context(doc):
	fields = (
		"name",
		"item_code",
		"qty",
		"stock_qty",
		"warehouse",
		"s_warehouse",
		"t_warehouse",
		"batch_no",
		"serial_and_batch_bundle",
		"rate",
		"base_amount",
		"item_tax_rate",
		"purchase_order",
		"purchase_order_item",
		"sales_order",
		"so_detail",
		"cost_center",
		"reference_doctype",
		"reference_name",
		"allocated_amount",
		"account",
		"debit",
		"credit",
		"source_exchange_rate",
		"debit_in_account_currency",
		"credit_in_account_currency",
		"expense_account",
		"income_account",
		"po_detail",
		"pr_detail",
		"dn_detail",
		"parent",
		"reference_type",
	)
	rows = doc.get("items") or doc.get("references") or doc.get("accounts") or []
	from component_trade.approval import department_for

	expense = (
		frappe.db.get_value(
			"Component Expense Request",
			doc.get("custom_component_expense") or "",
			["department", "expense_type", "bearer"],
			as_dict=True,
		)
		if doc.doctype == "Journal Entry"
		else None
	)
	return frappe.as_json(
		{
			"公司": doc.company,
			"业务日期": doc.posting_date,
			"客户": doc.get("customer"),
			"供应商": doc.get("supplier"),
			"币种": doc.get("currency")
			or doc.get("paid_from_account_currency")
			or frappe.get_cached_value("Company", doc.company, "default_currency"),
			"汇率": doc.get("conversion_rate") or doc.get("source_exchange_rate") or 1,
			"会计期间": str(doc.posting_date)[:7],
			"事件": event(doc),
			"部门": expense.department if expense else department_for(doc),
			"报销": expense,
			"业务员": [r.sales_person for r in (doc.get("sales_team") or [])],
			"到期日": doc.get("due_date"),
			"原业务单": doc.get("return_against") or doc.get("amended_from"),
			"税额": [
				{"科目": r.account_head, "税率": r.rate, "税额": r.tax_amount, "本币税额": r.base_tax_amount}
				for r in (doc.get("taxes") or [])
				if r.get("account_head")
			],
			"成本流水": frappe.get_all(
				"Stock Ledger Entry",
				filters={"voucher_type": doc.doctype, "voucher_no": doc.name, "is_cancelled": 0},
				fields=[
					"name",
					"voucher_detail_no",
					"item_code",
					"warehouse",
					"actual_qty",
					"stock_value_difference",
					"serial_and_batch_bundle",
				],
			)
			if doc.doctype in STOCK_DOCS or doc.get("update_stock")
			else [],
			"明细": [{k: r.get(k) for k in fields if r.get(k) is not None} for r in rows],
		}
	)


def event(doc):
	if doc.get("custom_component_claim_settlement"):
		return "原厂赔付结算"
	if doc.get("custom_component_claim"):
		return "原厂确认赔款"
	if doc.get("custom_component_customs"):
		return "进口报关税费调整"
	if doc.get("custom_component_revalue_source"):
		return "库存重算差额"
	if doc.get("custom_component_close_run"):
		return "月末费用税金计提"
	events = {
		"Purchase Receipt": "合格入库暂估",
		"Purchase Invoice": "采购到票转应付",
		"Delivery Note": "销售出库结转成本",
		"Sales Invoice": "销售开票确认应收",
		"Stock Reconciliation": "盘盈盘亏",
		"Journal Entry": "费用报销" if doc.get("custom_component_expense") else "会计调整",
		"Stock Entry": "库存调整",
	}
	label = events.get(doc.doctype) or {
		"Receive": "收款",
		"Pay": "付款",
		"Internal Transfer": "资金划转",
	}.get(doc.get("payment_type"), doc.doctype)
	return label + "退回" if doc.get("is_return") else label


def entry_totals(rows):
	totals = defaultdict(lambda: [0, 0])
	for row in rows:
		key = tuple(
			row.get(k) or ""
			for k in (
				"account",
				"party_type",
				"party",
				"cost_center",
				"project",
				"finance_book",
				"account_currency",
			)
		)
		totals[key][0] += flt(row.get("debit")) - flt(row.get("credit"))
		totals[key][1] += flt(row.get("debit_in_account_currency")) - flt(
			row.get("credit_in_account_currency")
		)
	return {
		k: (flt(vals[0], 2), flt(vals[1], 2))
		for k, vals in totals.items()
		if flt(vals[0], 2) or flt(vals[1], 2)
	}


class DeferredPosting:
	def validate_allocated_amount_with_latest_data(self):
		deferred_company = self.doctype == "Payment Entry" and frappe.get_cached_value(
			"Company", self.company, "custom_component_defer_gl"
		)
		if deferred_company:
			for row in self.get("references") or []:
				if row.reference_doctype not in INVOICES or not row.reference_name:
					continue
				deferred = frappe.db.get_value(
					row.reference_doctype, row.reference_name, "custom_component_defer_gl"
				)
				posted = frappe.db.exists(
					"GL Entry",
					{
						"voucher_type": row.reference_doctype,
						"voucher_no": row.reference_name,
						"is_cancelled": 0,
					},
				)
				if deferred and not posted:
					frappe.throw(f"{row.reference_name} 的财务凭证尚待记账，请先完成发票记账。")
		return super().validate_allocated_amount_with_latest_data()

	def repost_future_sle_and_gle(self, *args, **kwargs):
		from component_trade.customs import active, synchronous_revalue

		if (
			self.doctype == "Purchase Receipt"
			and self.name in active.get()
			and kwargs.get("via_landed_cost_voucher")
		):
			return synchronous_revalue(self)
		return super().repost_future_sle_and_gle(*args, **kwargs)

	def make_gl_entries(self, *args, **kwargs):
		from component_trade.customs import active

		if self.doctype == "Purchase Receipt" and self.name in active.get():
			return
		key = (self.doctype, self.name)
		if (
			self.get("custom_component_defer_gl")
			and self.docstatus == 2
			and not cn.get_gl_entries(self.doctype, self.name)
		):
			return
		if not self.get("custom_component_defer_gl") or posting.get() == key or self.docstatus == 2:
			return super().make_gl_entries(*args, **kwargs)
		if self.docstatus != 1:
			return
		source_key = f"Posting|{self.doctype}|{self.name}"
		name = frappe.db.get_value(VOUCHER, {"source_key": source_key}, "name", for_update=True)
		entries = expected_entries(self, kwargs.get("via_landed_cost_voucher", False))
		if not entries:
			if name:
				frappe.throw("来源金额已变化。请先检查原凭证。")
			return
		if name:
			v = frappe.get_doc(VOUCHER, name)
			if cn.calculate_entries_hash(entries) == v.source_hash:
				return
			if v.docstatus == 1:
				frappe.throw("已过账来源的价值发生变化。请通过成本调整或授权冲销办理。")
		else:
			v = frappe.get_doc(
				{
					"doctype": VOUCHER,
					"company": self.company,
					"posting_date": self.posting_date,
					"source_doctype": self.doctype,
					"source_name": self.name,
					"source_event": "Posting",
					"source_key": source_key,
					"voucher_word": cn.classify_voucher_word(entries, cn.get_company_settings(self.company)),
					"prepared_by": self.owner,
					"currency": frappe.get_cached_value("Company", self.company, "default_currency"),
					"status": "Draft",
				}
			)
		v.set("entries", entries)
		v.custom_component_event = event(self)
		v.custom_component_context = source_context(self)
		v.custom_component_review_state = "待复核"
		v.reviewed_by = None
		v.custom_component_review_time = None
		with posting.set(key):
			v.save(ignore_permissions=True)
		from component_trade.draft_alerts import notify_generated_draft

		notify_generated_draft(v)


def protect_draft(doc, method=None):
	old = doc.get_doc_before_save()
	if (
		doc.get("custom_component_review_state") or (old and old.get("custom_component_review_state"))
	) and posting.get() != (doc.source_doctype, doc.source_name):
		frappe.throw("请从贸易凭证的复核或过账操作处理。", frappe.PermissionError)


def can_review_vouchers():
	roles = set(frappe.get_roles())
	return "China Finance Manager" not in roles and bool(roles & {FINANCE, "China Finance Auditor"})


def financial_action(name, permitted):
	if not permitted:
		frappe.throw("当前岗位未获授权。", frappe.PermissionError)
	for attempt in range(2):
		try:
			doc = frappe.get_doc(VOUCHER, name, for_update=True)
			break
		except frappe.QueryDeadlockError:
			if (
				attempt
				or not frappe.request
				or frappe.form_dict.cmd
				not in {
					"component_trade.finance.review",
					"component_trade.finance.post",
					"component_trade.finance.withdraw_review",
				}
			):
				raise
			frappe.db.rollback()
	doc.check_permission("read")
	if not doc.custom_component_review_state or doc.custom_component_review_state == "已作废":
		frappe.throw("该凭证不在贸易复核流程中。")
	return doc


def assert_voucher_integrity(doc):
	if not doc.source_hash or cn.calculate_entries_hash(doc.entries) != doc.source_hash:
		frappe.throw("凭证分录完整性校验失败，禁止复核或过账。请联系财务管理员核查。")


@frappe.whitelist()
@frappe.read_only()
def get_voucher_integrity(name):
	doc = frappe.get_doc(VOUCHER, name)
	doc.check_permission("read")
	digest = doc.source_hash or ""
	valid = bool(digest) and cn.calculate_entries_hash(doc.entries) == digest
	return {
		"valid": valid,
		"fingerprint": f"{digest[:8]}...{digest[-8:]}" if len(digest) > 16 else digest,
		"hash": digest,
		"show_details": bool(set(frappe.get_roles()) & {"System Manager", "China Finance Manager"}),
	}


def assign_trade_number(doc):
	# The native allocator reserves this same sequence for journal and payment
	# entries. Reviewed stock and invoice vouchers join it at formal posting.
	if doc.source_doctype in cn.FORMAL_VOUCHER_SOURCES or doc.voucher_key:
		return
	if hasattr(cn, "get_voucher_sequence_scope"):
		scope = cn.get_voucher_sequence_scope(doc, cn.get_company_settings(doc.company))
		key, period = scope["sequence_key"], scope["accounting_period"]
	else:
		# Sites on the preceding finance revision only have monthly sequences.
		key = "|".join((doc.company, doc.fiscal_year, doc.accounting_period, doc.voucher_word, "formal"))
		scope, period = key, doc.accounting_period
	match = {"sequence_key": key}
	sequence = frappe.db.get_value(
		"China Voucher Sequence", match, ["name", "current_value"], as_dict=True, for_update=True
	)
	if not sequence:
		frappe.get_doc(
			{
				"doctype": "China Voucher Sequence",
				**match,
				"company": doc.company,
				"fiscal_year": doc.fiscal_year,
				"accounting_period": period,
				"voucher_word": doc.voucher_word,
				"current_value": cn.get_existing_formal_sequence(doc, scope),
			}
		).insert(ignore_permissions=True, ignore_if_duplicate=True)
		sequence = frappe.db.get_value(
			"China Voucher Sequence", match, ["name", "current_value"], as_dict=True, for_update=True
		)
	doc.sequence_number = sequence.current_value + 1
	frappe.db.set_value(
		"China Voucher Sequence", sequence.name, "current_value", doc.sequence_number, update_modified=False
	)
	doc.statutory_number = f"{doc.voucher_word}{doc.sequence_number}"
	doc.voucher_key = f"{key}|{doc.sequence_number:08d}"


@frappe.whitelist(methods=["POST"])
def review(name, reason):
	doc = financial_action(name, can_review_vouchers())
	assert_voucher_integrity(doc)
	if not (reason or "").strip():
		frappe.throw("请填写复核意见。")
	if doc.custom_component_review_state in ("已复核", "已过账"):
		return doc.name
	if frappe.session.user == doc.prepared_by:
		frappe.throw("凭证须由制单人以外的财务人员复核。", frappe.PermissionError)
	with posting.set((doc.source_doctype, doc.source_name)):
		doc.reviewed_by = frappe.session.user
		doc.custom_component_review_time = now_datetime()
		doc.custom_component_review_state = "已复核"
		doc.save(ignore_permissions=True)
		audit.record(doc, "财务复核", reason)
	return doc.name


@frappe.whitelist(methods=["POST"])
def post(name):
	doc = financial_action(name, "China Finance Manager" in frappe.get_roles())
	assert_voucher_integrity(doc)
	if doc.docstatus == 1 and doc.custom_component_review_state == "已过账":
		return doc.name
	if doc.custom_component_review_state != "已复核" or frappe.session.user in (
		doc.prepared_by,
		doc.reviewed_by,
	):
		frappe.throw("须在独立财务复核后由记账岗位过账。", frappe.PermissionError)
	source = frappe.get_doc(doc.source_doctype, doc.source_name, for_update=True)
	from component_trade.closing import guard_financial_post

	guard_financial_post(source)
	if source.docstatus != 1 or not source.custom_component_defer_gl:
		frappe.throw("业务单状态不支持过账。")
	if source.doctype == "Payment Entry":
		from component_trade.settlement import check_allocations

		check_allocations(source, at_post=True)
	if cn.calculate_entries_hash(expected_entries(source)) != doc.source_hash:
		frappe.throw("来源分录已变化。请重新生成并复核凭证。")
	if cn.get_gl_entries(source.doctype, source.name):
		frappe.throw("来源已存在有效总账分录。请核对原凭证。")
	with posting.set((source.doctype, source.name)):
		source.make_gl_entries()
		actual = cn.get_gl_entries(source.doctype, source.name)
		if not actual:
			frappe.throw("本次过账未生成有效总账分录。")
		if entry_totals(doc.entries) != entry_totals(actual):
			frappe.throw("实际总账的科目、金额或辅助维度与复核分录不符，本次过账回滚。")
		doc.set("entries", actual)
		doc.posted_by = frappe.session.user
		doc.custom_component_post_time = now_datetime()
		doc.custom_component_review_state = "已过账"
		doc.flags.ignore_permissions = True
		assign_trade_number(doc)
		from china_finance.services import cash_flow_assignment

		if cash_flow_assignment.is_direct_assignment_required(doc.company, doc.posting_date):
			missing = {
				row.counterpart_accounts
				for row in cash_flow_assignment.get_cash_legs_for_voucher(doc)
				if not row.cash_flow_row_code
			}
			if missing:
				frappe.throw(
					"请在本期现金流量表科目映射中填写收付项目后重试。对方科目：" + "、".join(sorted(missing))
				)
		doc.submit()
		if source.doctype in ("Journal Entry", "Payment Entry") and source.meta.has_field(
			"custom_china_voucher_number"
		):
			source.db_set("custom_china_voucher_number", doc.statutory_number, update_modified=False)
		cash_flow_assignment.create_assignment_if_required(doc.name)
		audit.record(doc, "财务过账", changes={"正式凭证号": doc.statutory_number, "分录数": len(actual)})
	return doc.name


@frappe.whitelist(methods=["POST"])
def withdraw_review(name, reason):
	doc = financial_action(
		name, bool(set(frappe.get_roles()) & {FINANCE, "China Finance Auditor", "China Finance Manager"})
	)
	if doc.docstatus != 0 or doc.custom_component_review_state != "已复核" or not (reason or "").strip():
		frappe.throw("仅可撤回复核尚未过账的凭证，并须填写原因。")
	with posting.set((doc.source_doctype, doc.source_name)):
		doc.custom_component_review_state = "待复核"
		doc.reviewed_by = None
		doc.custom_component_review_time = None
		doc.save(ignore_permissions=True)
		audit.record(doc, "撤回复核", reason)
	return doc.name


def check_cancel(doc, method=None):
	if doc.get("custom_component_defer_gl"):
		name = frappe.db.get_value(VOUCHER, {"source_key": f"Posting|{doc.doctype}|{doc.name}"}, "name")
		if not name:
			return
		v = frappe.get_doc(VOUCHER, name, for_update=True)
		if v.docstatus == 1:
			if "China Finance Manager" not in frappe.get_roles():
				frappe.throw("已过账业务的反审核须由记账岗位授权。", frappe.PermissionError)
		else:
			with posting.set((doc.doctype, doc.name)):
				v.custom_component_review_state = "已作废"
				v.status = "Void"
				v.save(ignore_permissions=True)
				audit.record(v, "来源撤销", audit.action_reason.get())


class TradeCancellationVoucher:
	def get_invalid_links(self, is_submittable=False):
		invalid, cancelled = super().get_invalid_links(is_submittable)
		if (
			self.source_event == "Cancellation"
			and self.reversal_of
			and frappe.db.exists(
				VOUCHER,
				{
					"name": self.reversal_of,
					"source_key": f"Posting|{self.source_doctype}|{self.source_name}",
					"custom_component_review_state": ["in", ["已过账", "已作废"]],
				},
			)
		):
			cancelled = [link for link in cancelled if link[:2] != ("source_name", self.source_name)]
		return invalid, cancelled

	def validate(self):
		if self.is_new() and self.source_event == "Cancellation" and self.reversal_of:
			original = frappe.get_doc(VOUCHER, self.reversal_of)
			if original.get("custom_component_review_state") == "已过账":
				# Immutable ledgers may mark both the original GL and its inverse cancelled.
				original_ids = {r.gl_entry for r in original.entries}
				reversed_rows = [
					r.as_dict() for r in self.entries if r.gl_entry and r.gl_entry not in original_ids
				]
				expected = cn.reverse_voucher_entries(original.name)
				if reversed_rows and entry_totals(reversed_rows) != entry_totals(expected):
					frappe.throw("实际冲销分录与原凭证的反向分录不符。")
				self.set("entries", reversed_rows or expected)
				self.custom_component_event = (original.custom_component_event or "业务") + "冲销"
				self.custom_component_context = original.custom_component_context
		return super().validate()

	def before_submit(self):
		if self.source_event == "Cancellation" and self.get("custom_component_event"):
			assign_trade_number(self)
		return super().before_submit()


def void_unposted_reversal(doc, method=None):
	if not doc.get("custom_component_defer_gl"):
		return
	original = frappe.db.get_value(
		VOUCHER,
		{"source_key": f"Posting|{doc.doctype}|{doc.name}", "custom_component_review_state": "已作废"},
	)
	if not original:
		return
	v = frappe.get_doc(VOUCHER, original)
	key = f"Cancellation|{doc.doctype}|{doc.name}"
	if frappe.db.exists(VOUCHER, {"source_key": key}):
		return
	reversal = frappe.get_doc(
		{
			"doctype": VOUCHER,
			"source_key": key,
			"source_event": "Cancellation",
			"source_doctype": doc.doctype,
			"source_name": doc.name,
			"company": doc.company,
			"posting_date": doc.posting_date,
			"voucher_word": v.voucher_word,
			"currency": v.currency,
			"reversal_of": original,
			"prepared_by": frappe.session.user,
			"status": "Void",
			"custom_component_review_state": "已作废",
			"custom_component_event": "未过账草稿撤销",
			"entries": cn.reverse_voucher_entries(original),
			"remarks": audit.action_reason.get(),
		}
	)
	with posting.set((doc.doctype, doc.name)):
		reversal.insert(ignore_permissions=True)
