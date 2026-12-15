from collections import defaultdict

import frappe
from erpnext.controllers.budget_controller import BudgetValidation
from frappe.model.mapper import map_child_doc, map_doc
from frappe.utils import flt, getdate, today

from component_trade import audit
from component_trade.approval import department_for, matched_rule
from component_trade.master_data import field

ARRIVAL = "Component Goods Arrival"


def purchasing_fields():
	return {
		"Company": [field("receiving", "Check", "元器件采购先验收后入库", "custom_component_document_codes")],
		"Purchase Receipt": [
			field(
				"arrival",
				"Link",
				"贸易到货验收单",
				"supplier",
				options=ARRIVAL,
				read_only=1,
				unique=1,
				no_copy=1,
			)
		],
		"Purchase Receipt Item": [
			field("arrival_line", "Data", "到货验收来源行", "purchase_order_item", read_only=1, no_copy=1)
		],
		"Supplier Quotation Item": [field("price_break", "Float", "此价格起订量", "qty")],
		"Purchase Order Item": [
			field(
				"adopted_rate",
				"Currency",
				"来源报价单价",
				"supplier_quotation_item",
				read_only=1,
				options="currency",
			),
			field(
				"pending_qty",
				"Float",
				"未到货数量",
				"received_qty",
				read_only=1,
				no_copy=1,
				in_list_view=1,
				columns=1,
				default="0",
			)
		],
		"Purchase Order": [
			field("breach", "Small Text", "违约或关闭说明", "custom_component_change_reason"),
			field("liable_party", "Data", "责任方", "custom_component_breach"),
			field(
				"po_state",
				"Select",
				"采购业务状态",
				"status",
				options="草稿\n待审核\n已审核\n部分到货\n已到货\n已关闭\n已作废\n已取消",
				default="草稿",
				read_only=1,
				no_copy=1,
				in_list_view=1,
				search_index=1,
			),
		],
		"Batch": [
			field("original_lot", "Data", "原厂批号", "batch_id", search_index=1),
			field("date_code", "Data", "原厂日期码", "custom_component_original_lot"),
			field("arrived_on", "Date", "到货日期", "manufacturing_date"),
		],
	}


def pending_quantity(row):
	precision_fn = getattr(row, "precision", None)
	precision = precision_fn("qty") if callable(precision_fn) else None
	return flt(max(0, flt(row.get("qty")) - flt(row.get("received_qty"))), precision)


def set_pending_quantities(doc, method=None):
	for row in doc.get("items") or []:
		row.custom_component_pending_qty = pending_quantity(row)


def sync_pending_quantities(receipt, method=None):
	item_names = {row.purchase_order_item for row in receipt.items if row.purchase_order_item}
	for name in item_names:
		row = frappe.db.get_value(
			"Purchase Order Item", name, ["qty", "received_qty"], as_dict=True
		)
		if row:
			frappe.db.set_value(
				"Purchase Order Item",
				name,
				"custom_component_pending_qty",
				pending_quantity(row),
				update_modified=False,
			)
			frappe.clear_document_cache("Purchase Order Item", name)


def quantities(order, exclude=None, lock=False):
	values = defaultdict(
		lambda: frappe._dict(
			notified=0, arrived=0, qualified=0, rejected=0, putaway=0, returned=0, committed=0
		)
	)
	suffix = " FOR UPDATE" if lock else ""
	arrivals = frappe.db.sql(
		"""SELECT l.order_line,l.notified,l.arrived,l.qualified,l.rejected,a.docstatus
		FROM `tabComponent Goods Arrival` a JOIN `tabComponent Arrival Item` l ON l.parent=a.name
		WHERE a.purchase_order=%s AND a.docstatus<2 AND a.name!=%s"""
		+ suffix,
		(order, exclude or ""),
		as_dict=True,
	)
	for row in arrivals:
		v = values[row.order_line]
		v.notified += row.notified
		v.arrived += row.arrived
		v.committed += row.arrived if row.docstatus == 1 else max(row.notified, row.arrived)
		if row.docstatus == 1:
			v.qualified += row.qualified
			v.rejected += row.rejected
	receipts = frappe.db.sql(
		"""SELECT i.purchase_order_item,i.qty,i.rejected_qty,p.custom_component_arrival,p.is_return
		FROM `tabPurchase Receipt` p JOIN `tabPurchase Receipt Item` i ON i.parent=p.name
		WHERE i.purchase_order=%s AND p.docstatus=1"""
		+ suffix,
		order,
		as_dict=True,
	)
	for row in receipts:
		v = values[row.purchase_order_item]
		if row.is_return:
			v.returned += abs(row.qty)
			continue
		v.putaway += row.qty
		if not row.custom_component_arrival:
			v.arrived += row.qty + row.rejected_qty
			v.qualified += row.qty
			v.rejected += row.rejected_qty
			v.committed += row.qty + row.rejected_qty
	return values


@frappe.whitelist()
def prepare_notice(order):
	frappe.has_permission(ARRIVAL, "create", throw=True)
	po = frappe.get_doc("Purchase Order", order, check_permission="read")
	if po.docstatus != 1 or po.status in ("Closed", "On Hold", "Cancelled"):
		frappe.throw("需要已审核且可履约的采购订单。")
	tallies = quantities(order)
	doc = frappe.new_doc(ARRIVAL)
	doc.purchase_order, doc.company, doc.supplier = po.name, po.company, po.supplier
	for row in po.items:
		remaining = flt(row.qty - tallies[row.name].committed, row.precision("qty"))
		if remaining > 0:
			doc.append(
				"lines",
				{
					"order_line": row.name,
					"item_code": row.item_code,
					"uom": row.uom,
					"stock_uom": row.stock_uom,
					"conversion_factor": row.conversion_factor,
					"notified": remaining,
					"warehouse": row.warehouse,
				},
			)
	if not doc.lines:
		frappe.throw("订单行均已到货或已发出到货通知。")
	return doc


def validate_arrival(doc):
	po = frappe.get_doc("Purchase Order", doc.purchase_order, for_update=True)
	if po.docstatus != 1 or po.status in ("Closed", "On Hold", "Cancelled"):
		frappe.throw("订单尚未审核或已经停止履约。")
	doc.company, doc.supplier = po.company, po.supplier
	rows = {r.name: r for r in po.items}
	existing = quantities(po.name, doc.name, lock=True)
	new = defaultdict(float)
	seen_arrival = False
	for line in doc.lines:
		src = rows.get(line.order_line)
		if not src:
			frappe.throw(f"第 {line.idx} 行没有对应的采购订单行。")
		line.item_code, line.uom, line.stock_uom, line.conversion_factor = (
			src.item_code,
			src.uom,
			src.stock_uom,
			src.conversion_factor,
		)
		precision = src.precision("qty")
		for quantity in ("notified", "arrived", "qualified", "rejected"):
			line.set(quantity, flt(line.get(quantity), precision))
		if frappe.get_cached_value("UOM", src.uom, "must_be_whole_number") and any(
			flt(line.get(key)) % 1 for key in ("notified", "arrived", "qualified", "rejected")
		):
			frappe.throw(f"第 {line.idx} 行 {src.uom} 的数量须为整数。")
		if (
			line.notified <= 0
			or min(line.arrived, line.qualified, line.rejected) < 0
			or flt(line.qualified + line.rejected - line.arrived, precision) > 0
		):
			frappe.throw(f"第 {line.idx} 行通知量须为正数。合格及不合格合计不能超过实到数量。")
		if doc.docstatus == 1 and (
			line.arrived <= 0 or flt(line.qualified + line.rejected - line.arrived, precision) != 0
		):
			frappe.throw(f"第 {line.idx} 行需完成全部实到数量的检验。")
		if line.rejected and (not line.disposition or not line.reason):
			frappe.throw(f"第 {line.idx} 行需要不合格处置及原因。")
		if line.arrived:
			seen_arrival = True
			if frappe.get_cached_value("Item", src.item_code, "has_batch_no") and not line.original_lot:
				frappe.throw(f"第 {line.idx} 行请记录原厂批号。")
			if line.manufactured_on and getdate(line.manufactured_on) > getdate(doc.arrival_on or today()):
				frappe.throw(f"第 {line.idx} 行生产日期晚于到货日期。")
		new[src.name] += line.arrived if doc.docstatus == 1 else max(line.notified, line.arrived)
		tolerance = (
			frappe.get_cached_value("Item", src.item_code, "over_delivery_receipt_allowance")
			or frappe.get_single_value("Stock Settings", "over_delivery_receipt_allowance")
			or 0
		)
		limit = flt(src.qty * (1 + flt(tolerance) / 100) - existing[src.name].committed, precision)
		if flt(new[src.name] - limit, precision) > 0:
			frappe.throw(f"采购单第 {src.idx} 行最多还可通知或接收 {limit:g} {src.uom}。")
	if seen_arrival and not doc.arrival_on:
		doc.arrival_on = today()
	doc.status = "已验收" if doc.docstatus == 1 else "待检验" if seen_arrival else "已通知"


def accept(notice):
	if not any(l.qualified for l in notice.lines):
		audit.record(notice, "到货验收", notice.remarks or "本批全部不合格")
		return
	po = frappe.get_doc("Purchase Order", notice.purchase_order)
	rows = {r.name: r for r in po.items}
	receipt = frappe.new_doc("Purchase Receipt")
	map_doc(
		po,
		receipt,
		{"field_no_map": ["status", "naming_series", "amended_from", "custom_component_change_reason"]},
	)
	receipt.posting_date = notice.arrival_on
	receipt.rejected_warehouse = None
	receipt.custom_component_arrival = notice.name
	receipt.set("items", [])
	receipt.set("taxes", [])
	for tax in po.taxes:
		map_child_doc(tax, receipt, {"doctype": "Purchase Taxes and Charges"}, po)
	accepted = [r for r in notice.lines if r.qualified > 0]
	for line in accepted:
		item = map_child_doc(
			rows[line.order_line],
			receipt,
			{
				"doctype": "Purchase Receipt Item",
				"field_map": {"name": "purchase_order_item", "parent": "purchase_order"},
			},
			po,
		)
		item.qty = item.received_qty = line.qualified
		item.rejected_qty = 0
		item.rejected_warehouse = None
		item.warehouse = line.warehouse
		item.custom_component_arrival_line = line.name
		item.quality_inspection = line.quality_inspection
	receipt.insert(ignore_permissions=True)
	for row, line in zip(receipt.items, accepted, strict=True):
		if frappe.get_cached_value("Item", row.item_code, "has_batch_no"):
			item = frappe.get_cached_doc("Item", row.item_code)
			batch = frappe.get_doc(
				{
					"doctype": "Batch",
					"batch_id": f"{receipt.name}-{row.idx}",
					"item": row.item_code,
					"reference_doctype": receipt.doctype,
					"reference_name": receipt.name,
					"custom_component_receipt_line": row.idx,
					"custom_component_original_lot": line.original_lot,
					"custom_component_date_code": line.date_code,
					"custom_component_arrived_on": notice.arrival_on,
					"manufacturing_date": line.manufactured_on or notice.arrival_on,
				}
			)
			if item.shelf_life_in_days:
				from frappe.utils import add_days

				batch.expiry_date = add_days(notice.arrival_on, item.shelf_life_in_days)
			batch.insert(ignore_permissions=True)
			row.use_serial_batch_fields = 1
			row.batch_no = batch.name
	receipt.save(ignore_permissions=True)
	notice.db_set("receipt", receipt.name, update_modified=False)
	needs_inspection = any(
		frappe.get_cached_value("Item", r.item_code, "inspection_required_before_purchase")
		and not r.quality_inspection
		for r in receipt.items
	)
	if not needs_inspection and not matched_rule(receipt, department_for(receipt)):
		receipt.submit()
	from component_trade.draft_alerts import notify_generated_draft

	notify_generated_draft(receipt)
	audit.record(notice, "到货验收", notice.remarks, {"合格入库单": receipt.name})


def clear_unused_rejection_warehouse(doc, method=None):
	# The Desk defaults a sole authorized warehouse into both warehouse links.
	if doc.custom_component_arrival and not doc.is_return and not any(row.rejected_qty for row in doc.items):
		doc.rejected_warehouse = None
		for row in doc.items:
			row.rejected_warehouse = None


def validate_bound_receipt(doc, method=None):
	if doc.is_return:
		return
	if doc.custom_component_arrival:
		ref = frappe.get_doc(ARRIVAL, doc.custom_component_arrival)
		order = frappe.get_doc("Purchase Order", ref.purchase_order)
		source_rows = {r.name: r for r in order.items}
		for row in doc.items:
			source = source_rows.get(row.purchase_order_item)
			if row.quality_inspection:
				qi = frappe.get_doc("Quality Inspection", row.quality_inspection)
				if (
					qi.item_code != row.item_code
					or qi.reference_type != doc.doctype
					or qi.reference_name != doc.name
					or qi.docstatus != 1
					or qi.status != "Accepted"
				):
					frappe.throw(f"第 {row.idx} 行质检单须为本张入库单、本物料的合格记录。")
			if (
				not source
				or row.purchase_order != order.name
				or row.uom != source.uom
				or flt(row.rate - source.rate, row.precision("rate"))
				or flt(row.conversion_factor - source.conversion_factor, row.precision("conversion_factor"))
			):
				frappe.throw("入库的结算单位、单价和数量换算必须与采用的采购行一致。")
		expected = {
			r.name: (r.item_code, r.qualified, r.warehouse, r.order_line)
			for r in ref.lines
			if r.qualified > 0
		}
		actual = {
			r.custom_component_arrival_line: (r.item_code, r.qty, r.warehouse, r.purchase_order_item)
			for r in doc.items
		}
		if (
			ref.docstatus != 1
			or ref.supplier != doc.supplier
			or ref.company != doc.company
			or len(actual) != len(doc.items)
			or actual != expected
		):
			frappe.throw("入库明细须与已审核的合格数量、物料、仓库和采购行一致。")
	elif (
		doc.docstatus == 1
		and any(r.purchase_order for r in doc.items)
		and frappe.get_cached_value("Company", doc.company, "custom_component_receiving")
		and frappe.get_cached_value("Supplier", doc.supplier, "custom_component_party")
	):
		frappe.throw("请从采购订单开立贸易到货验收单再入库。")


class TradeOrderBudget(BudgetValidation):
	def get_ordered_amount(self, key):
		# Native PO validation runs after submit. At review time the new
		# commitment is still a draft; include it once and in company currency.
		v = self.to_validate[key]
		frappe.db.get_value("Budget", v.budget_doc.name, "name", for_update=True)
		po = frappe.qb.DocType("Purchase Order")
		line = frappe.qb.DocType("Purchase Order Item")
		rows = (
			frappe.qb.from_(po)
			.join(line)
			.on(line.parent == po.name)
			.select(line.base_net_amount, line.billed_amt, po.conversion_rate)
			.where(
				(po.company == self.company)
				& (po.docstatus == 1)
				& (po.status != "Closed")
				& (po.name != self.doc.name)
				& (po.transaction_date[self.fy_start_date : self.fy_end_date])
				& (line[key[0]] == key[1])
				& (line.expense_account == key[2])
			)
			.for_update()
			.run(as_dict=True)
		)
		v.ordered_amount = sum(
			max(0, flt(row.base_net_amount) - flt(row.billed_amt) * flt(row.conversion_rate)) for row in rows
		)
		v.current_ordered_amount = sum(flt(row.base_net_amount) for row in v.items_to_process)


def validate_invoice_receipts(doc, method=None):
	if not frappe.get_cached_value(
		"Company", doc.company, "custom_component_receiving"
	) or not frappe.get_cached_value("Supplier", doc.supplier, "custom_component_party"):
		return
	for row in doc.items:
		if not (row.purchase_order or row.purchase_receipt) or not frappe.get_cached_value(
			"Item", row.item_code, "is_stock_item"
		):
			continue
		source = frappe.db.get_value(
			"Purchase Receipt Item",
			row.pr_detail or "",
			["parent", "item_code", "purchase_order_item", "docstatus"],
			as_dict=True,
		)
		if (
			not source
			or source.docstatus != 1
			or source.parent != row.purchase_receipt
			or source.item_code != row.item_code
			or (row.po_detail and source.purchase_order_item != row.po_detail)
		):
			frappe.throw(f"采购发票第 {row.idx} 行请关联有效的合格入库或退库明细。")


def validate_order_review(doc, method=None):
	if doc.doctype == "Purchase Order" and frappe.get_cached_value(
		"Supplier", doc.supplier, "custom_component_party"
	):
		if flt(doc.base_grand_total) <= 0:
			frappe.throw("采购订单送审金额须大于零。")
		if frappe.get_single_value("Accounts Settings", "use_legacy_budget_controller"):
			doc.validate_budget()
		else:
			TradeOrderBudget(doc=doc).validate()


def check_order_cancel(doc, method=None):
	arrived = any(v.arrived > 0 for v in quantities(doc.name).values())
	paid = frappe.db.exists(
		"Payment Entry Reference",
		{"reference_doctype": doc.doctype, "reference_name": doc.name, "docstatus": 1},
	)
	if arrived or paid:
		frappe.throw("订单已有到货或付款。请完成退回、冲销或关闭剩余数量。")


def apply_quotation(doc, method=None):
	for row in doc.items:
		if not row.supplier_quotation_item:
			continue
		quote = frappe.get_doc("Supplier Quotation Item", row.supplier_quotation_item)
		parent = frappe.get_doc("Supplier Quotation", quote.parent, check_permission="read")
		min_qty = flt(quote.get("custom_component_price_break"))
		if (
			parent.docstatus != 1
			or parent.supplier != doc.supplier
			or parent.company != doc.company
			or quote.parent != row.supplier_quotation
			or quote.item_code != row.item_code
			or (min_qty and flt(row.stock_qty) < min_qty * flt(quote.conversion_factor))
		):
			frappe.throw(f"采购单第 {row.idx} 行与报价来源或阶梯起订量不符。")
		row.custom_component_adopted_rate = quote.rate


class PurchaseInvoiceReceiptRow:
	@property
	def purchase_receipt_item(self):
		# The ajiERP finance reconciliation looks up the native ERPNext pr_detail by this name.
		return self.pr_detail


class TradePurchaseOrder:
	def update_status(self, status):
		if status == "Closed" and frappe.get_cached_value(
			"Supplier", self.supplier, "custom_component_party"
		):
			if not audit.action_reason.get():
				frappe.throw("请使用“关闭剩余数量”填写处置说明。")
			self.check_permission("write")
		return super().update_status(status)


@frappe.whitelist(methods=["POST"])
def close_remaining(name, reason, responsible):
	po = frappe.get_doc("Purchase Order", name, for_update=True)
	po.check_permission("write")
	if not (reason or "").strip() or not (responsible or "").strip() or po.docstatus != 1:
		frappe.throw("请选择已审核的订单并填写责任方和关闭原因。")
	if po.status != "Closed":
		with audit.action_reason.set(reason):
			po.db_set(
				{"custom_component_breach": reason, "custom_component_liable_party": responsible},
				update_modified=False,
			)
			po.update_status("Closed")
			audit.record(po, "关闭采购余量", reason, {"责任方": responsible})
			from component_trade.purchase_order_state import sync_po_business_state

			sync_po_business_state(name, event="close", reason=reason, responsible=responsible)
	return po.name


@frappe.whitelist(methods=["POST"])
def void_draft(name, reason):
	from component_trade.purchase_order_state import void_draft as void_po_draft

	return void_po_draft(name, reason)
