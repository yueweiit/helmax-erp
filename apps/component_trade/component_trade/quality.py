"""Track a quality issue from the sold reel through return, loss and factory compensation."""

import frappe
from frappe.utils import flt, today

from component_trade import access, audit, closing
from component_trade.access_setup import grant
from component_trade.master_data import field

CLAIM = "Component Factory Claim"
SETTLE = "Component Claim Settlement"


def quality_fields():
	out = {"Issue": []}
	previous = "subject"
	for key, kind, label, opts, ro in (
		("complaint", "Check", "元器件质量客诉", None, 0),
		("delivery", "Link", "原销售出库", "Delivery Note", 0),
		("delivery_row", "Data", "原出库明细编号", None, 0),
		("lot", "Link", "售出批次", "Batch", 0),
		("return_qty", "Float", "投诉数量（库存单位）", None, 0),
		("policy", "Select", "处理要求", "退货退款\n等量换货", 0),
		("liability", "Select", "责任方", "待判定\n原厂\n供应商\n本公司\n客户", 0),
		("stage", "Data", "质量处理进度", None, 1),
		("original_lot", "Data", "原厂批次／日期码", None, 1),
		("receipt", "Link", "原采购入库", "Purchase Receipt", 1),
		("order", "Link", "原采购订单", "Purchase Order", 1),
		("trace", "Small Text", "拆盘追溯", None, 1),
		("return_delivery", "Link", "实物退库", "Delivery Note", 1),
		("credit", "Link", "贷项发票", "Sales Invoice", 1),
		("red_request", "Link", "红字申请", "China Tax Invoice Request", 1),
		("replacement", "Link", "换出出库", "Delivery Note", 1),
		("disposal", "Link", "隔离品处置", "Stock Entry", 1),
	):
		props = {"read_only": ro}
		if opts:
			props["options"] = opts
		if key != "complaint":
			props["depends_on"] = "eval:doc.custom_component_complaint"
		out["Issue"].append(field(key, kind, label, previous, **props))
		previous = "custom_component_" + key
	for dt in ("Delivery Note", "Sales Invoice", "Stock Entry"):
		out[dt] = [
			field("quality_issue", "Link", "客诉来源", "company", options="Issue", read_only=1, no_copy=1)
		]
	out["Journal Entry"] = [
		field("claim", "Link", "原厂索赔", "company", options=CLAIM, read_only=1, no_copy=1),
		field(
			"claim_settlement",
			"Link",
			"赔付结算",
			"custom_component_claim",
			options=SETTLE,
			read_only=1,
			no_copy=1,
		),
	]
	return out


def install_roles():
	for role in (
		access.SALES,
		access.SALES_MANAGER,
		access.STOCK,
		access.BUYING,
		access.FINANCE,
		"Quality Manager",
	):
		grant("Issue", role, "read write create report print")


def issue_query(user=None, doctype=None):
	user = user or frappe.session.user
	roles = access.active_roles(user)
	if not roles:
		return ""
	if roles & {access.SALES, access.SALES_MANAGER}:
		where = access.owner_condition("Customer", roles, user)
		return (
			"`tabIssue`.custom_component_complaint=1 AND EXISTS(SELECT 1 FROM tabCustomer WHERE name=`tabIssue`.customer AND ("
			+ (where or "0=1")
			+ "))"
		)
	if access.BUYING in roles:
		return (
			"`tabIssue`.custom_component_complaint=1 AND EXISTS(SELECT 1 FROM `tabPurchase Receipt` p JOIN tabSupplier s ON s.name=p.supplier WHERE p.name=`tabIssue`.custom_component_receipt AND s.custom_component_owner="
			+ frappe.db.escape(user)
			+ ")"
		)
	if access.STOCK in roles:
		wh = access.allowed_warehouses(user, "Delivery Note")
		return (
			"`tabIssue`.custom_component_complaint=1 AND EXISTS(SELECT 1 FROM `tabDelivery Note Item` i WHERE i.name=`tabIssue`.custom_component_delivery_row AND i.warehouse IN ("
			+ ",".join(map(frappe.db.escape, wh or {""}))
			+ "))"
		)
	return ""


def issue_perm(doc, user=None, ptype="read", **kwargs):
	user = user or frappe.session.user
	if not access.active_roles(user):
		return None
	if not doc.get("custom_component_complaint"):
		return False
	if access.BUYING in access.active_roles(user) and doc.get("custom_component_receipt"):
		return frappe.has_permission("Purchase Receipt", "read", doc.custom_component_receipt, user=user)
	if doc.get("custom_component_delivery"):
		return frappe.has_permission("Delivery Note", "read", doc.custom_component_delivery, user=user)
	return None


def batch_qty(row, lot):
	if row.serial_and_batch_bundle:
		return abs(
			sum(
				frappe.get_all(
					"Serial and Batch Entry",
					filters={"parent": row.serial_and_batch_bundle, "batch_no": lot},
					pluck="qty",
				)
			)
		)
	return abs(row.stock_qty) if row.batch_no == lot else 0


def validate_issue(doc, method=None):
	old = doc.get_doc_before_save()
	if old and old.get("custom_component_complaint") and not doc.custom_component_complaint:
		frappe.throw("客诉受理后须保留原关联。")
	if not doc.custom_component_complaint:
		return
	if doc.status == "Closed" and doc.get("custom_component_stage") not in ("已驳回", "已结案"):
		frappe.throw("请办结客诉的实物、财务及索赔后结案。")
	if old and any(
		doc.get(k) != old.get(k)
		for k in (
			"customer",
			"company",
			"custom_component_delivery",
			"custom_component_delivery_row",
			"custom_component_lot",
			"custom_component_return_qty",
			"custom_component_policy",
			"custom_component_stage",
			"custom_component_liability",
			"custom_component_credit",
			"custom_component_disposal",
			"custom_component_replacement",
			"custom_component_return_delivery",
		)
	):
		frappe.throw("已受理客诉的原交易与处理状态须通过质量操作变更。")
	dn = frappe.get_doc("Delivery Note", doc.custom_component_delivery, for_update=True)
	dn.check_permission("read")
	row = next((r for r in dn.items if r.name == doc.custom_component_delivery_row), None)
	lot = doc.custom_component_lot
	if (
		dn.docstatus != 1
		or dn.is_return
		or not row
		or doc.custom_component_return_qty <= 0
		or doc.customer != dn.customer
		or doc.company != dn.company
		or not batch_qty(row, lot)
	):
		frappe.throw("客户、公司、出库明细及批次须与原交易一致。")
	if doc.is_new():
		used = frappe.db.sql(
			"""SELECT COALESCE(SUM(custom_component_return_qty),0) FROM tabIssue WHERE custom_component_delivery_row=%s AND custom_component_lot=%s AND custom_component_stage!='已驳回'""",
			(row.name, lot),
		)[0][0]
		unlinked = frappe.db.sql(
			"""SELECT i.name FROM `tabDelivery Note Item` i JOIN `tabDelivery Note` d ON d.name=i.parent WHERE d.return_against=%s AND d.docstatus=1 AND d.is_return=1 AND i.dn_detail=%s AND COALESCE(d.custom_component_quality_issue,'')=''""",
			(dn.name, row.name),
		)
		external = sum(batch_qty(frappe.get_doc("Delivery Note Item", n[0]), lot) for n in unlinked)
		if used + external + doc.custom_component_return_qty > batch_qty(row, lot) + 0.000001:
			frappe.throw("投诉数量超过该出库行和批次的剩余可退量。")
		doc.custom_component_stage = "待质检"
		doc.custom_component_liability = "待判定"
		for k in ("return_delivery", "credit", "red_request", "replacement", "disposal"):
			doc.set("custom_component_" + k, None)
	batch = frappe.get_doc("Batch", lot)
	path = [lot]
	while batch.parent_batch:
		if batch.parent_batch in path:
			frappe.throw("批次父子链有循环。")
		path.append(batch.parent_batch)
		batch = frappe.get_doc("Batch", batch.parent_batch)
	receipt = frappe.db.get_value(
		"Purchase Receipt Item", {"batch_no": batch.name, "docstatus": 1}, ["parent", "purchase_order"]
	)
	if not receipt and batch.reference_doctype == "Purchase Receipt":
		receipt = (
			batch.reference_name,
			frappe.db.get_value(
				"Purchase Receipt Item",
				{"parent": batch.reference_name, "item_code": row.item_code},
				"purchase_order",
			),
		)
	doc.custom_component_trace = " → ".join(path)
	doc.custom_component_original_lot = " / ".join(
		filter(None, [batch.get("custom_component_original_lot"), batch.get("custom_component_date_code")])
	)
	if receipt:
		doc.custom_component_receipt, doc.custom_component_order = receipt


def action_issue(name, roles):
	frappe.only_for(roles)
	doc = frappe.get_doc("Issue", name, for_update=True)
	doc.check_permission("read")
	if not doc.custom_component_complaint:
		frappe.throw("请选择元器件质量客诉。")
	return doc


def mark(issue, stage, reason, **values):
	issue.db_set({"custom_component_stage": stage, **{"custom_component_" + k: v for k, v in values.items()}})
	audit.record(issue, stage, reason, values)


@frappe.whitelist(methods=["POST"])
def inspect(name, liability, decision, reason):
	doc = action_issue(name, ("Quality Manager", "System Manager"))
	if doc.custom_component_stage != "待质检":
		return doc.custom_component_stage
	if (
		liability not in ("原厂", "供应商", "本公司", "客户")
		or decision not in ("接受", "驳回")
		or not (reason or "").strip()
	):
		frappe.throw("请填写责任方、质检结论及依据。")
	mark(doc, "同意退回" if decision == "接受" else "已驳回", reason, liability=liability)
	return doc.custom_component_stage


def check_warehouse(doc, name, states):
	wh = frappe.get_doc("Warehouse", name)
	wh.check_permission("read")
	if wh.company != doc.company or (wh.get("custom_component_stock_state") or "可用") not in states:
		frappe.throw("请选择本公司符合处置状态的库位。")


def submit_generated(doc):
	doc.insert(ignore_permissions=True)
	doc.flags.ignore_permissions = True
	doc.submit()
	return doc


@frappe.whitelist(methods=["POST"])
def receive(name, warehouse):
	doc = action_issue(name, (access.STOCK, "Stock Manager", "System Manager"))
	if doc.custom_component_return_delivery:
		return doc.custom_component_return_delivery
	if doc.custom_component_stage != "同意退回":
		frappe.throw("收货前须取得质检受理结论。")
	check_warehouse(doc, warehouse, {"待检冻结", "不合格"})
	from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return

	ret = make_sales_return(doc.custom_component_delivery)
	row = next(r for r in ret.items if r.dn_detail == doc.custom_component_delivery_row)
	ret.set("items", [row])
	row.idx = 1
	row.qty = -doc.custom_component_return_qty / (row.conversion_factor or 1)
	row.warehouse = warehouse
	row.serial_and_batch_bundle = None
	row.batch_no = doc.custom_component_lot
	row.use_serial_batch_fields = 1
	ret.set_warehouse = warehouse
	ret.custom_component_quality_issue = name
	submit_generated(ret)
	mark(doc, "已隔离收货", "按原批次退回", return_delivery=ret.name)
	return ret.name


@frappe.whitelist(methods=["POST"])
def credit(name, invoice, blue=None):
	doc = action_issue(name, (access.FINANCE, "Accounts Manager", "System Manager"))
	if doc.custom_component_credit:
		return doc.custom_component_credit
	if doc.custom_component_policy != "退货退款" or not doc.custom_component_return_delivery:
		frappe.throw("须在退款客诉完成实物退回后办理贷项。")
	from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

	si = frappe.get_doc("Sales Invoice", invoice)
	si.check_permission("read")
	orig = [r for r in si.items if r.dn_detail == doc.custom_component_delivery_row]
	if si.docstatus != 1 or si.is_return or si.customer != doc.customer or len(orig) != 1:
		frappe.throw("请选择包含该原出库明细的已审核销售发票。")
	ret = make_sales_return(invoice)
	r = next(x for x in ret.items if x.sales_invoice_item == orig[0].name)
	ret.set("items", [r])
	r.idx = 1
	r.qty = -doc.custom_component_return_qty / (r.conversion_factor or 1)
	ret.update_stock = 0
	# The credit links to the original invoice line for its return ceiling and the physical return for actual COGS.
	ret.custom_component_quality_issue = name
	ret.set("payment_schedule", [])
	submit_generated(ret)
	req = None
	if blue:
		from china_finance.services.tax_invoice_request import create_red_request

		req = create_red_request(blue, ret.name)["name"]
	mark(doc, "已办贷项", "按原单价及适用税率", credit=ret.name, red_request=req)
	return ret.name


@frappe.whitelist(methods=["POST"])
def replace(name, warehouse, batch):
	doc = action_issue(name, (access.STOCK, "Stock Manager", "System Manager"))
	if doc.custom_component_replacement:
		return doc.custom_component_replacement
	if doc.custom_component_policy != "等量换货" or not doc.custom_component_return_delivery:
		frappe.throw("等量换货须先完成实物退回。")
	check_warehouse(doc, warehouse, {"可用"})
	source = frappe.get_doc("Delivery Note Item", doc.custom_component_delivery_row)
	if frappe.db.get_value("Batch", batch, "item") != source.item_code:
		frappe.throw("换出批次须属于原物料。")
	dn = frappe.get_doc(
		{
			"doctype": "Delivery Note",
			"company": doc.company,
			"customer": doc.customer,
			"posting_date": today(),
			"custom_component_quality_issue": name,
			"items": [
				{
					"item_code": source.item_code,
					"qty": doc.custom_component_return_qty,
					"uom": source.stock_uom,
					"conversion_factor": 1,
					"warehouse": warehouse,
					"rate": 0,
					"is_free_item": 1,
					"batch_no": batch,
					"use_serial_batch_fields": 1,
				}
			],
		}
	)
	submit_generated(dn)
	mark(doc, "已换出", "等量换货保留原应收", replacement=dn.name)
	return dn.name


@frappe.whitelist(methods=["POST"])
def dispose(name, decision, account=None, warehouse=None):
	doc = action_issue(name, (access.STOCK, "Stock Manager", "Quality Manager", "System Manager"))
	if doc.custom_component_disposal:
		return doc.custom_component_disposal
	if not doc.custom_component_return_delivery or decision not in ("报损", "放行"):
		frappe.throw("须先办理退货隔离。")
	original = frappe.get_doc("Delivery Note", doc.custom_component_return_delivery).items[0]
	check_warehouse(doc, original.warehouse, {"不合格", "待检冻结"})
	r = {
		"item_code": original.item_code,
		"qty": doc.custom_component_return_qty,
		"uom": original.stock_uom,
		"conversion_factor": 1,
		"s_warehouse": original.warehouse,
		"batch_no": doc.custom_component_lot,
		"use_serial_batch_fields": 1,
		"cost_center": original.cost_center,
	}
	if decision == "报损":
		if not frappe.db.exists(
			"Account", {"name": account, "company": doc.company, "root_type": "Expense", "is_group": 0}
		):
			frappe.throw("请选择质量损失费用科目。")
		r["expense_account"] = account
	else:
		check_warehouse(doc, warehouse, {"可用"})
		r["t_warehouse"] = warehouse
	purpose = "Material Issue" if decision == "报损" else "Material Transfer"
	m = submit_generated(
		frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"company": doc.company,
				"stock_entry_type": purpose,
				"custom_component_quality_issue": name,
				"items": [r],
			}
		)
	)
	mark(doc, "隔离品已" + decision, decision, disposal=m.name)
	return m.name


def validate_claim(doc):
	issue = frappe.get_doc("Issue", doc.issue, for_update=True)
	issue.check_permission("read")
	if (
		not issue.custom_component_disposal
		or issue.custom_component_liability not in ("原厂", "供应商")
		or issue.company != doc.company
	):
		frappe.throw("索赔须关联已完成隔离处置且责任在原厂或供应商的本公司客诉。")
	if frappe.db.get_value("Purchase Receipt", issue.custom_component_receipt, "supplier") != doc.supplier:
		frappe.throw("责任供应商与原进货记录不符。")
	st = frappe.get_doc("Stock Entry", issue.custom_component_disposal)
	actual = -sum(
		frappe.get_all(
			"Stock Ledger Entry",
			filters={"voucher_no": st.name, "is_cancelled": 0},
			pluck="stock_value_difference",
		)
	)
	if (
		st.purpose != "Material Issue"
		or not 0 < doc.qty <= issue.custom_component_return_qty
		or not 0 < doc.loss <= actual + 0.005
		or not 0 <= doc.confirmed <= min(doc.requested, doc.loss)
		or st.items[0].expense_account != doc.loss_account
	):
		frappe.throw("请按实际报损数量、损失科目及金额核对本次确认额。")
	if not frappe.db.exists(
		"Account", {"name": doc.asset_account, "company": doc.company, "root_type": "Asset", "is_group": 0}
	):
		frappe.throw("请选择本公司其他应收类明细科目。")
	doc.settled = 0
	doc.open_amount = doc.confirmed
	doc.uncovered = doc.loss - doc.confirmed
	doc.state = "待赔付" if doc.confirmed else "拒赔结案"


def claim_journal(doc, claim, debit, credit, amount, party=None):
	rows = [
		{"account": debit, "debit_in_account_currency": amount, "cost_center": claim.cost_center},
		{"account": credit, "credit_in_account_currency": amount, "cost_center": claim.cost_center},
	]
	if party:
		rows[0].update(party_type="Supplier", party=party)
	j = submit_generated(
		frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"company": claim.company,
				"posting_date": doc.posting_date,
				"custom_component_claim": claim.name,
				"custom_component_claim_settlement": doc.name if doc.doctype == SETTLE else None,
				"user_remark": doc.name,
				"accounts": rows,
			}
		)
	)
	doc.db_set("journal", j.name, update_modified=False)


def confirm_claim(doc):
	if doc.confirmed:
		claim_journal(doc, doc, doc.asset_account, doc.loss_account, doc.confirmed)
	audit.record(doc, doc.state, doc.basis)


def validate_settlement(doc):
	claim = frappe.get_doc(CLAIM, doc.claim, for_update=True)
	doc.company = claim.company
	if claim.docstatus != 1 or doc.amount <= 0 or doc.amount > claim.open_amount + 0.001:
		frappe.throw("赔付金额超过该索赔已确认待结算余额。")
	doc.reference_key = claim.company + "|" + doc.reference.strip()
	account = frappe.db.get_value(
		"Account", doc.account, ["company", "account_type", "is_group"], as_dict=True
	)
	if not account or account.company != claim.company or account.is_group:
		frappe.throw("赔付科目公司或类型有误。")
	if doc.method == "收款" and account.account_type not in ("Bank", "Cash"):
		frappe.throw("实际收款须选择银行或现金科目。")
	if doc.method == "抵应付" and account.account_type != "Payable":
		frappe.throw("抵款须选择供应商应付科目。")
	if doc.method == "原厂补货":
		pr = frappe.get_doc("Purchase Receipt", doc.receipt, for_update=True)
		if pr.name == frappe.db.get_value("Issue", claim.issue, "custom_component_receipt"):
			frappe.throw("请选原厂实际补货的入库单，原交易入库不能用于抵赔。")
		code = frappe.db.get_value(
			"Delivery Note Item",
			frappe.db.get_value("Issue", claim.issue, "custom_component_delivery_row"),
			"item_code",
		)
		if (
			pr.docstatus != 1
			or pr.is_return
			or pr.company != claim.company
			or pr.supplier != claim.supplier
			or not any(r.item_code == code for r in pr.items)
		):
			frappe.throw("补货入库须与索赔来源相符。")
		applied = frappe.db.sql(
			"""SELECT COALESCE(SUM(amount),0) FROM `tabComponent Claim Settlement` WHERE receipt=%s AND docstatus=1 AND name!=%s""",
			(pr.name, doc.name or ""),
		)[0][0]
		if (
			doc.account != frappe.get_cached_value("Company", claim.company, "stock_received_but_not_billed")
			or applied + doc.amount > sum(r.base_net_amount for r in pr.items if r.item_code == code) + 0.005
		):
			frappe.throw("请按原厂补货对应的暂估价值及科目抵扣。")
	closing.guard_period(doc)


def balances(claim):
	settled = frappe.db.sql(
		"""SELECT COALESCE(SUM(amount),0) FROM `tabComponent Claim Settlement` WHERE claim=%s AND docstatus=1""",
		claim.name,
	)[0][0]
	claim.db_set(
		{
			"settled": settled,
			"open_amount": claim.confirmed - settled,
			"state": "已结案" if settled == claim.confirmed else "部分获赔" if settled else "待赔付",
		}
	)


def settle(doc):
	claim = frappe.get_doc(CLAIM, doc.claim, for_update=True)
	claim_journal(
		doc,
		claim,
		doc.account,
		claim.asset_account,
		doc.amount,
		claim.supplier if doc.method == "抵应付" else None,
	)
	balances(claim)
	audit.record(doc, "赔付结算", doc.reference)


def reverse_journal(doc):
	if doc.journal and frappe.db.get_value("Journal Entry", doc.journal, "docstatus") == 1:
		audit.cancel_with_reason("Journal Entry", doc.journal, audit.action_reason.get() or "按赔付来源撤销")


def cancel_claim(doc):
	if frappe.db.exists(SETTLE, {"claim": doc.name, "docstatus": 1}):
		frappe.throw("请先撤销实际赔付。")


def reopen_claim_issue(name, reason):
	issue = frappe.get_doc("Issue", name, for_update=True)
	if issue.custom_component_stage == "已结案":
		mark(issue, "待核对索赔", reason)
		issue.db_set("status", "Open")


def refresh_claim(doc, method=None):
	claim = frappe.get_doc(CLAIM, doc.claim, for_update=True)
	balances(claim)
	if claim.open_amount:
		reopen_claim_issue(claim.issue, audit.action_reason.get() or "赔付结算已撤销")


@frappe.whitelist(methods=["POST"])
def complete(name):
	doc = action_issue(name, ("Quality Manager", "System Manager", access.SALES_MANAGER))
	if doc.custom_component_stage == "已结案":
		return name
	if not doc.custom_component_disposal or not (
		doc.custom_component_credit or doc.custom_component_replacement
	):
		frappe.throw("请完成隔离品处置及退款或换货。")
	if doc.custom_component_liability in ("供应商", "原厂") and not frappe.db.exists(
		CLAIM, {"issue": name, "docstatus": 1, "open_amount": 0}
	):
		frappe.throw("请先登记索赔答复并核对赔付余额。")
	mark(doc, "已结案", "实物、财务及索赔已核对")
	doc.db_set("status", "Closed")
	return name
