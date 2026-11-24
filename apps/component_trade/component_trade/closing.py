"""Trade month-end checklist above native period closing and statutory statements."""

import json
from contextvars import ContextVar

import frappe
from china_finance.services import closing as native
from frappe.utils import flt, get_first_day, get_last_day, getdate, now_datetime

from component_trade import audit, finance
from component_trade.component_trade.report.component_voucher_reconciliation.component_voucher_reconciliation import (
	execute as reconcile,
)
from component_trade.master_data import field

RUN = "Component Month Close"
internal = ContextVar("trade_month_close", default=None)
STEPS = ("关账锁单", "成本重算核验", "暂估冲回", "费用与税金计提", "生成及复核凭证", "正式过账", "出具报表")
DATES = {
	**dict.fromkeys(
		finance.SOURCES
		| {
			"Component Expense Request",
			"Landed Cost Voucher",
			"Component Customs Declaration",
			"Component Factory Claim",
			"Component Claim Settlement",
		},
		"posting_date",
	),
	**dict.fromkeys(
		{
			"Purchase Order",
			"Sales Order",
			"Quotation",
			"Supplier Quotation",
			"Material Request",
			"Request for Quotation",
		},
		"transaction_date",
	),
	"Component Goods Arrival": "arrival_on",
	"China Tax Invoice": "invoice_date",
}


def closing_fields():
	return {
		"Company": [field("month_close", "Check", "启用贸易七步月结", "custom_component_defer_gl")],
		"Journal Entry": [
			field(
				"close_run",
				"Link",
				"贸易月结来源",
				"custom_component_expense",
				options=RUN,
				read_only=1,
				no_copy=1,
			)
		],
	}


def validate_run(doc):
	if not doc.from_date or getdate(doc.from_date) != get_first_day(doc.from_date):
		frappe.throw("起始日期须为月初。")
	doc.to_date = get_last_day(doc.from_date)
	if not frappe.get_cached_value("Company", doc.company, "custom_component_month_close"):
		frappe.throw("请先为该公司启用贸易七步月结。")
	old = doc.get_doc_before_save()
	if internal.get() != doc.name:
		if old and (old.step or old.state != "准备中"):
			frappe.throw("请通过结账步骤操作已启动的运行单。")
		if (
			any(
				doc.get(k) != (old.get(k) if old else None)
				for k in ("native_run", "period_voucher", "results", "checks")
			)
			or doc.step
			or doc.state != "准备中"
		):
			frappe.throw("结账结果只能由系统更新。")
	if doc.state != "已重开":
		doc.active_key = f"{doc.company}|{doc.from_date}"
	if not old:
		doc.previous = frappe.db.get_value(
			RUN,
			{"company": doc.company, "from_date": doc.from_date, "state": "已重开"},
			"name",
			order_by="creation desc",
		)
	if flt(doc.threshold) < 0:
		frappe.throw("预警比例须为非负数。")
	for r in doc.accruals:
		if r.amount <= 0 or r.expense_account == r.liability_account:
			frappe.throw(f"第 {r.idx} 行须给出正数和不同的借贷科目。")
		for account, root in ((r.expense_account, "Expense"), (r.liability_account, "Liability")):
			if not frappe.db.exists(
				"Account",
				{"name": account, "company": doc.company, "root_type": root, "is_group": 0, "disabled": 0},
			):
				frappe.throw(f"第 {r.idx} 行科目公司或类型不符。")
		if not frappe.db.exists(
			"Cost Center", {"name": r.cost_center, "company": doc.company, "is_group": 0}
		):
			frappe.throw("计提成本中心不属于本公司。")


def guard_period(doc, method=None):
	day = doc.get(DATES.get(doc.doctype, "posting_date"))
	if (
		not day
		or not doc.get("company")
		or not frappe.get_cached_value("Company", doc.company, "custom_component_month_close")
	):
		return
	# New postings take a shared lock. Starting/finishing/reopening the month takes the exclusive lock.
	frappe.db.sql("SELECT name FROM tabCompany WHERE name=%s LOCK IN SHARE MODE", doc.company)
	run = frappe.db.sql(
		"""SELECT name,state FROM `tabComponent Month Close` WHERE company=%s AND from_date<=%s AND to_date>=%s AND state IN ('关账中','已结账') LOCK IN SHARE MODE""",
		(doc.company, day, day),
		as_dict=True,
	)
	if run and internal.get() != run[0].name:
		frappe.throw(f"{day} 所属期间已锁定，见 {run[0].name}。")


def pending(run):
	result = []
	for dt, key in sorted(DATES.items()):
		if (
			not frappe.db.exists("DocType", dt)
			or not frappe.get_meta(dt).has_field("company")
			or not frappe.get_meta(dt).has_field(key)
		):
			continue
		result.extend(
			{"类型": dt, "单号": r.name, "责任人": r.owner}
			for r in frappe.get_all(
				dt,
				filters={
					"company": run.company,
					"docstatus": 0,
					key: ["between", [run.from_date, run.to_date]],
				},
				fields=["name", "owner"],
			)
		)
	return result


def cost_checks(run):
	values = frappe.db.sql(
		"""SELECT item_code,warehouse,voucher_no,actual_qty,qty_after_transaction,stock_value,valuation_rate,stock_value_difference,
	LAG(valuation_rate) OVER(PARTITION BY item_code,warehouse ORDER BY posting_datetime,creation,name) prev_rate, posting_date
	FROM `tabStock Ledger Entry` WHERE company=%s AND posting_date<=%s AND is_cancelled=0""",
		(run.company, run.to_date),
		as_dict=True,
	)
	rows = [r for r in values if getdate(r.posting_date) >= getdate(run.from_date)]
	issues = [r.voucher_no for r in rows if flt(r.qty_after_transaction) < 0 or flt(r.stock_value) < -0.01]
	reposts = frappe.get_all(
		"Repost Item Valuation",
		filters={
			"company": run.company,
			"posting_date": ["<=", run.to_date],
			"docstatus": 1,
			"status": ["not in", ["Completed", "Skipped"]],
		},
		pluck="name",
	)
	spikes = [
		r.voucher_no
		for r in rows
		if r.prev_rate and abs(r.valuation_rate / r.prev_rate - 1) * 100 > run.threshold
	]
	return {
		"库存流水数": len(rows),
		"变动价值": flt(sum(r.stock_value_difference for r in rows), 2),
		"成本突变": spikes,
		"负库存或负价值": issues,
		"待完成成本重算": reposts,
	}, issues + reposts


def accrual_balance(company, until):
	lines = frappe.db.sql(
		"""SELECT r.name AS receipt,i.name AS row_id,i.item_code,i.stock_qty AS received,i.base_net_rate,i.conversion_factor,
	COALESCE((SELECT SUM(pii.stock_qty) FROM `tabPurchase Invoice Item` pii JOIN `tabPurchase Invoice` pi ON pi.name=pii.parent
	WHERE pii.pr_detail=i.name AND pi.docstatus=1 AND pi.posting_date<=%s),0) AS billed
	FROM `tabPurchase Receipt` r JOIN `tabPurchase Receipt Item` i ON i.parent=r.name
	WHERE r.company=%s AND r.docstatus=1 AND r.posting_date<=%s AND r.custom_component_defer_gl=1 ORDER BY r.posting_date,r.name,i.idx""",
		(until, company, until),
		as_dict=True,
	)
	for r in lines:
		r.remaining = flt((r.received - r.billed) * r.base_net_rate / (r.conversion_factor or 1), 2)
	return lines


def close_accruals(run):
	for r in run.accruals:
		if r.journal:
			continue
		je = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"company": run.company,
				"posting_date": run.to_date,
				"custom_component_close_run": run.name,
				"user_remark": r.description,
				"accounts": [
					{
						"account": r.expense_account,
						"debit_in_account_currency": r.amount,
						"cost_center": r.cost_center,
					},
					{
						"account": r.liability_account,
						"credit_in_account_currency": r.amount,
						"cost_center": r.cost_center,
					},
				],
			}
		).insert(ignore_permissions=True)
		je.flags.ignore_permissions = True
		je.submit()
		r.journal = je.name
	return [{"计提": r.description, "分录": r.journal, "金额": r.amount} for r in run.accruals]


def trade_checks(company, start, end, pcv):
	checks = native.run_closing_checks(company, start, end, pcv)
	cfg = frappe.get_cached_doc("China Finance Settings", company)
	if (
		cfg.enforce_role_separation
		or not frappe.get_cached_value("Company", company, "custom_component_defer_gl")
		or not cfg.profit_loss_account
		or not cfg.retained_earnings_account
		or not cfg.reconciliation_tolerance
	):
		return checks
	# Deferred posting has its own mandatory three identities. Verify the actual register,
	# including historic normal GL sources that might predate that company configuration.
	valid = True
	for src in frappe.db.sql(
		"""SELECT DISTINCT voucher_type,voucher_no FROM `tabGL Entry` WHERE company=%s AND posting_date BETWEEN %s AND %s AND is_cancelled=0 AND voucher_type!='Period Closing Voucher'""",
		(company, start, end),
	):
		v = frappe.db.get_value(
			finance.VOUCHER,
			{"source_key": "Posting|" + "|".join(src), "docstatus": 1},
			["prepared_by", "reviewed_by", "posted_by", "custom_component_review_state"],
			as_dict=True,
		)
		if (
			not v
			or v.custom_component_review_state != "已过账"
			or not all([v.prepared_by, v.reviewed_by, v.posted_by])
			or len({v.prepared_by, v.reviewed_by, v.posted_by}) != 3
		):
			valid = False
			break
	if valid:
		for check in checks:
			if check["check_code"] == "CONFIGURATION_READINESS":
				check.update(passed=1, details="已核对贸易延期过账的制单、复核、记账三人分离及公司财务参数。")
	return checks


def finish(run):
	frappe.only_for("China Finance Manager")
	settings = frappe.get_cached_doc("China Finance Settings", run.company)
	pcv = run.period_voucher or frappe.db.get_value(
		"Period Closing Voucher", {"company": run.company, "period_end_date": run.to_date, "docstatus": 1}
	)
	if not pcv:
		from erpnext.accounts.doctype.period_closing_voucher.period_closing_voucher import (
			get_previous_closed_period_in_current_year,
		)
		from erpnext.accounts.utils import get_fiscal_year
		from frappe.utils import add_days

		fy, start, _ = get_fiscal_year(run.to_date, company=run.company)
		prev = get_previous_closed_period_in_current_year(fy, run.company)
		p = frappe.get_doc(
			{
				"doctype": "Period Closing Voucher",
				"company": run.company,
				"fiscal_year": fy,
				"period_start_date": add_days(prev, 1) if prev else start,
				"period_end_date": run.to_date,
				"closing_account_head": settings.profit_loss_account,
				"remarks": run.name,
			}
		).insert(ignore_permissions=True)
		p.flags.ignore_permissions = True
		p.submit()
		pcv = p.name
	run.period_voucher = pcv
	if frappe.db.get_value("Period Closing Voucher", pcv, "gle_processing_status") != "Completed":
		return {"损益结转": pcv}, ["等待原生损益结转完成"]
	if frappe.db.exists(
		"GL Entry", {"voucher_type": "Period Closing Voucher", "voucher_no": pcv, "is_cancelled": 0}
	):
		finance.cn.create_voucher_from_source(frappe.get_doc("Period Closing Voucher", pcv))
	checks = trade_checks(run.company, run.from_date, run.to_date, pcv)
	problems = [
		r["description"] + " " + r["details"]
		for r in checks
		if r["severity"] == "Blocking" and not r["passed"]
	]
	if problems:
		return checks, problems
	n = frappe.get_doc(
		{
			"doctype": "China Closing Run",
			"company": run.company,
			"closing_type": "Monthly",
			"from_date": run.from_date,
			"to_date": run.to_date,
			"period_closing_voucher": pcv,
			"checks": checks,
		}
	)
	n.insert(ignore_permissions=True)
	n.flags.ignore_permissions = True
	n.submit()
	run.native_run = n.name
	return {
		"正式运行": n.name,
		"报表": frappe.get_all("China Report Snapshot", filters={"closing_run": n.name}, pluck="name"),
	}, []


@frappe.whitelist(methods=["POST"])
def advance(name, expected_step=None):
	frappe.only_for(("元器件财务", "China Finance Manager"))
	company = frappe.db.get_value(RUN, name, "company")
	frappe.db.get_value("Company", company, "name", for_update=True)
	run = frappe.get_doc(RUN, name, for_update=True)
	run.check_permission("write")
	if run.state in ("已结账", "已重开"):
		return run.state
	if expected_step is not None and int(expected_step) != run.step:
		return {"step": run.step, "state": run.state, "pending": []}
	with internal.set(run.name):
		problems = []
		match run.step:
			case 0:
				problems = pending(run)
				result = {"待审核单": problems}
			case 1:
				result, problems = cost_checks(run)
			case 2:
				lines = accrual_balance(run.company, run.to_date)
				result = {"剩余暂估": sum(r.remaining for r in lines), "收货行": lines}
			case 3:
				result = close_accruals(run)
			case 4 | 5:
				rows = reconcile(
					{"company": run.company, "from_date": run.from_date, "to_date": run.to_date}
				)[1]
				stage = {"已过账", "已作废", "已冲销", "无金额分录"}
				if run.step == 4:
					stage.add("已复核")
				problems = [
					r["source"] + " " + str(r["voucher"] or "") + " " + r["status"]
					for r in rows
					if r["status"] not in stage
				]
				result = {
					"来源数": len(rows),
					"借方": sum(r["debit"] for r in rows),
					"贷方": sum(r["credit"] for r in rows),
					"待处理": problems,
				}
			case 6:
				result, problems = finish(run)
		run.checks = json.dumps(problems or result, ensure_ascii=False, default=str, indent=2)
		if not problems:
			log = json.loads(run.results or "[]")
			log.append(
				{
					"步骤": STEPS[run.step],
					"人员": frappe.session.user,
					"时间": str(now_datetime()),
					"结果": result,
				}
			)
			run.results = json.dumps(log, ensure_ascii=False, default=str, indent=2)
			run.step += 1
			run.state = "已结账" if run.step == 7 else "关账中"
		run.save(ignore_permissions=True)
		return {"step": run.step, "state": run.state, "pending": problems}


class TradeClosingRun:
	def validate(self):
		if not frappe.get_cached_value("Company", self.company, "custom_component_month_close"):
			return super().validate()
		if getdate(self.from_date) > getdate(self.to_date):
			frappe.throw("结账起始日期晚于截止日期。")
		if self.period_closing_voucher and not frappe.db.exists(
			"Period Closing Voucher",
			{
				"name": self.period_closing_voucher,
				"company": self.company,
				"period_end_date": self.to_date,
				"docstatus": 1,
			},
		):
			frappe.throw("损益结转单须与公司及截止日期相符。")

	def before_submit(self):
		if not frappe.get_cached_value("Company", self.company, "custom_component_month_close"):
			return super().before_submit()
		if not internal.get():
			frappe.throw("请从贸易七步月结出具报表。")
		checks = trade_checks(self.company, self.from_date, self.to_date, self.period_closing_voucher)
		failed = [c["description"] for c in checks if c["severity"] == "Blocking" and not c["passed"]]
		if failed:
			frappe.throw("结账检查未通过：" + "、".join(failed))
		self.set("checks", checks)
		self.previous_frozen_date = frappe.db.get_value("Company", self.company, "accounts_frozen_till_date")
		self.status = "Closed"
		self.closed_by = frappe.session.user
		self.closed_on = now_datetime()

	def on_submit(self):
		if not frappe.get_cached_value("Company", self.company, "custom_component_month_close"):
			return super().on_submit()
		s = frappe.get_cached_doc("China Finance Settings", self.company)
		checks = native.validate_statement_links(
			self.company, self.from_date, self.to_date, s.reconciliation_tolerance
		)
		notes = native.get_notes_payload(self.company, self.from_date, self.to_date)
		for kind in ("Balance Sheet", "Profit and Loss", "Cash Flow", "Changes in Equity"):
			native.snapshot_statement(self, kind, checks, notes)
		if s.freeze_on_close:
			frappe.db.set_value("Company", self.company, "accounts_frozen_till_date", self.to_date)


class TradeReconciliationStatement:
	def get_invalid_links(self, is_submittable=False):
		if self.statement_type in ("Supplier", "Customer") and frappe.get_cached_value(
			"Company", self.company, "custom_component_month_close"
		):
			self.party_type = self.statement_type
		return super().get_invalid_links(is_submittable)

	def validate(self):
		# china_finance 0.6.11 uses a removed Frappe role predicate in this one controller.
		# Keep its validation logic and the compatibility binding local to that module.
		from china_finance.china_finance.doctype.china_reconciliation_statement import (
			china_reconciliation_statement as cn_statement,
		)

		if not hasattr(cn_statement.frappe, "has_role"):
			cn_statement.frappe = _ReconciliationFrappe()
		return super().validate()


class _ReconciliationFrappe:
	def __getattr__(self, key):
		return getattr(frappe, key)

	def has_role(self, roles):
		return bool(set(frappe.get_roles()).intersection([roles] if isinstance(roles, str) else roles))


class TradeReconciliationScope:
	def get_invalid_links(self, is_submittable=False):
		if self.company and frappe.get_cached_value("Company", self.company, "custom_component_month_close"):
			self.before_validate()
		return super().get_invalid_links(is_submittable)


class TradePeriodClosing:
	def before_cancel(self):
		parent = getattr(super(), "before_cancel", None)
		if parent:
			parent()
		if not internal.get() and frappe.db.exists(
			RUN, {"period_voucher": self.name, "state": ["in", ["已结账", "关账中"]]}
		):
			frappe.throw("请通过贸易月结的反结账操作撤销损益结转。")

	def on_cancel(self):
		super().on_cancel()
		if internal.get():
			self.ignore_linked_doctypes = (
				*self.ignore_linked_doctypes,
				"China Closing Run",
				RUN,
				"China Accounting Voucher",
			)


@frappe.whitelist(methods=["POST"])
def reopen(name, reason):
	frappe.only_for("China Finance Manager")
	if not (reason or "").strip():
		frappe.throw("请填写反结账原因。")
	company = frappe.db.get_value(RUN, name, "company")
	frappe.db.get_value("Company", company, "name", for_update=True)
	run = frappe.get_doc(RUN, name, for_update=True)
	run.check_permission("write")
	if run.state not in ("已结账", "关账中"):
		frappe.throw("只可重开已锁定的期间。")
	with internal.set(run.name):
		if run.native_run:
			native.reopen_closing(run.native_run, reason)
		if run.period_voucher:
			p = frappe.get_doc("Period Closing Voucher", run.period_voucher)
			p.flags.ignore_permissions = True
			p.cancel()
		run.state = "已重开"
		run.active_key = None
		run.save(ignore_permissions=True)
		audit.record(run, "反结账", reason, {"旧报表": run.native_run})
	return run.name


@frappe.whitelist(methods=["POST"])
def reopen_native(name, reason):
	run = frappe.db.get_value(RUN, {"native_run": name, "state": "已结账"})
	if run:
		return reopen(run, reason)
	return native.reopen_closing(name, reason)


def guard_financial_post(source):
	if not frappe.get_cached_value("Company", source.company, "custom_component_month_close"):
		return
	frappe.db.sql("SELECT name FROM tabCompany WHERE name=%s LOCK IN SHARE MODE", source.company)
	if frappe.db.sql(
		"""SELECT name FROM `tabComponent Month Close` WHERE company=%s AND from_date<=%s AND to_date>=%s AND (state='已结账' OR (state='关账中' AND step>=6)) LOCK IN SHARE MODE""",
		(source.company, source.posting_date, source.posting_date),
	):
		frappe.throw("所属期间已完成过账检查，请先办理反结账。")
