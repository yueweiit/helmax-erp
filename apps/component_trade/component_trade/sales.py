from collections import defaultdict

import frappe
from erpnext.selling.doctype.customer.customer import get_credit_limit, get_customer_outstanding
from erpnext.selling.doctype.sales_order.sales_order import make_material_request
from frappe.utils import flt

from component_trade import approval, audit, inventory
from component_trade.access import SALES_MANAGER
from component_trade.items import is_component_group
from component_trade.master_data import field


def sales_fields():
	data = {
		"Company": [
			field(
				"margin_method",
				"Select",
				"销售底价算法",
				"custom_component_receiving",
				options="\n目标毛利率\n成本乘比例",
			),
			field("margin_pct", "Percent", "最低毛利率", "custom_component_margin_method"),
		],
		"Customer": [
			field("require_rohs", "Check", "要求 RoHS 合规", "tax_id"),
			field("require_reach", "Check", "要求 REACH 合规", "custom_component_require_rohs"),
			field("credit_tolerance", "Percent", "信用额度容差", "credit_limits"),
		],
		"Component Approval Rule": [
			field("sales_exception", "Select", "销售触发条件", "priority", options="\n价格或信用例外")
		],
	}
	for dt in ("Quotation", "Sales Order"):
		data[dt] = [
			field("inquiry_ref", "Data", "客户询价编号", "customer_name"),
			field("sales_exception", "Data", "销售审批原因", "custom_component_inquiry_ref", read_only=1),
		]
		data[dt + " Item"] = [
			field("selected_batch", "Link", "指定原批次", "item_code", options="Batch"),
			field("unit_cost", "Currency", "每库存单位预计成本", "base_net_rate", permlevel=5, read_only=1),
			field(
				"floor",
				"Currency",
				"每销售单位未税底价",
				"custom_component_unit_cost",
				permlevel=5,
				read_only=1,
			),
			field("margin", "Currency", "预计毛利额", "custom_component_floor", permlevel=5, read_only=1),
		]
	return data


def party(doc):
	return doc.get("customer") or (doc.get("party_name") if doc.get("quotation_to") == "Customer" else None)


def trade_customer(doc):
	name = party(doc)
	if name and frappe.get_cached_value("Customer", name, "custom_component_party"):
		return frappe.get_cached_doc("Customer", name)


def credit_exceeded(doc, include_order):
	customer = trade_customer(doc)
	if not customer or doc.doctype != "Sales Order":
		return False
	limit = flt(get_credit_limit(customer.name, doc.company))
	if not limit:
		return False
	outstanding = get_customer_outstanding(customer.name, doc.company)
	# A submitted settlement invoice with a review-pending voucher may already
	# have reduced the order commitment while GL is still zero.
	pending = frappe.db.sql(
		"""SELECT COALESCE(SUM(si.base_grand_total),0) FROM `tabSales Invoice` si
		JOIN `tabChina Accounting Voucher` v ON v.source_doctype='Sales Invoice' AND v.source_name=si.name AND v.source_event='Posting'
		WHERE si.customer=%s AND si.company=%s AND si.docstatus=1 AND v.docstatus=0 AND v.custom_component_review_state IN ('待复核','已复核')""",
		(customer.name, doc.company),
	)[0][0]
	amount = flt(outstanding) + flt(pending) + (flt(doc.base_grand_total) if include_order else 0)
	return amount > limit * (1 + flt(customer.custom_component_credit_tolerance) / 100)


def check_sales(doc, method=None):
	customer = trade_customer(doc)
	if not customer:
		return
	company = frappe.get_cached_doc("Company", doc.company)
	margin = flt(company.get("custom_component_margin_pct")) / 100
	if margin < 0 or margin >= 1:
		frappe.throw("最低毛利率须大于等于零且小于百分之百。")
	reasons = set()
	for r in doc.items:
		item = frappe.get_cached_doc("Item", r.item_code)
		if not is_component_group(item.item_group):
			continue
		for code in ("rohs", "reach"):
			if (
				customer.get("custom_component_require_" + code)
				and item.get("custom_component_" + code) != "合规"
			):
				frappe.throw(f"第 {r.idx} 行 {item.name} 未满足客户的 {code.upper()} 合规要求。")
		if (
			r.custom_component_selected_batch
			and frappe.get_cached_value("Batch", r.custom_component_selected_batch, "item") != item.name
		):
			frappe.throw(f"第 {r.idx} 行指定批次与物料不符。")
		bin_rate = (
			frappe.db.get_value("Bin", {"item_code": item.name, "warehouse": r.warehouse}, "valuation_rate")
			if r.warehouse
			else 0
		)
		cost = flt(bin_rate) or flt(item.last_purchase_rate) or flt(item.standard_rate)
		unit_cost = cost * flt(r.conversion_factor or 1)
		r.custom_component_unit_cost = cost
		r.custom_component_margin = flt(
			flt(r.base_net_amount) - unit_cost * flt(r.qty), r.precision("base_net_amount")
		)
		r.custom_component_floor = 0
		if company.get("custom_component_margin_method") and margin:
			floor = (
				unit_cost / (1 - margin)
				if company.custom_component_margin_method == "目标毛利率"
				else unit_cost * margin
			)
			r.custom_component_floor = flt(floor, r.precision("base_net_rate"))
			if not cost or flt(r.base_net_rate, r.precision("base_net_rate")) < r.custom_component_floor:
				reasons.add("低价或缺少成本")
	if credit_exceeded(
		doc,
		not frappe.db.exists("Sales Order", {"name": doc.name, "docstatus": 1})
		if doc.doctype == "Sales Order"
		else False,
	):
		reasons.add("超信用容差")
	doc.custom_component_sales_exception = "、".join(sorted(reasons))


def require_exception(doc, method=None):
	if not doc.get("custom_component_sales_exception"):
		return
	request = approval.active_request(doc)
	if approval.processing.get() != (doc.doctype, doc.name) or not request:
		frappe.throw("本单存在价格或信用例外，请先取得销售经理审批。")
	req = frappe.get_doc(approval.REQUEST, request)
	if not frappe.db.get_value(approval.RULE, req.rule, "custom_component_sales_exception") or not any(
		p.role == SALES_MANAGER for p in req.participants
	):
		frappe.throw("本单需要包含销售经理节点的例外审批。")


class TradeSalesOrder:
	def check_credit_limit(self):
		customer = trade_customer(self)
		if customer and (
			customer.get("custom_component_credit_tolerance")
			or "超信用容差" in (self.get("custom_component_sales_exception") or "")
		):
			if credit_exceeded(self, False):
				self.custom_component_sales_exception = "超信用容差"
				require_exception(self)
			return
		return super().check_credit_limit()

	def update_status(self, status):
		res = super().update_status(status)
		if status == "Closed" and trade_customer(self):
			self.cancel_stock_reservation_entries(notify=False)
		return res


def check_selected_batch(doc, method=None):
	if doc.is_return:
		return
	for row in doc.items:
		if not row.so_detail:
			continue
		selected = frappe.db.get_value("Sales Order Item", row.so_detail, "custom_component_selected_batch")
		if not selected:
			continue
		actual = (
			set(
				frappe.get_all(
					"Serial and Batch Entry",
					filters={"parent": row.serial_and_batch_bundle},
					pluck="batch_no",
				)
			)
			if row.serial_and_batch_bundle
			else {row.batch_no}
		)
		if actual != {selected}:
			frappe.throw(f"发货第 {row.idx} 行须使用销售行指定的批次。")


def coverage(po):
	"""Calculate each order line's open requirement in stock units, using each incoming commitment once."""
	alloc = defaultdict(float)
	qty_by_location = {}
	result = []
	for line in po.items:
		key = (line.item_code, line.warehouse)
		if key not in qty_by_location:
			f = frappe._dict(company=po.company, warehouse=line.warehouse, item_code=line.item_code)
			qty_by_location[key] = inventory.batch_status(f)
		batches = qty_by_location[key]
		available = 0
		needed = max(0, flt(line.qty - line.delivered_qty) * flt(line.conversion_factor))
		own = frappe.db.sql(
			"""SELECT COALESCE(SUM(reserved_qty-delivered_qty),0) FROM `tabStock Reservation Entry` WHERE voucher_no=%s AND voucher_detail_no=%s AND docstatus=1 AND status NOT IN ('Closed','Cancelled','Delivered')""",
			(po.name, line.name),
		)[0][0]
		needed = max(0, needed - flt(own))
		for b in batches:
			if line.custom_component_selected_batch and b.batch != line.custom_component_selected_batch:
				continue
			id_ = (line.item_code, line.warehouse, b.batch)
			use = min(needed - available, max(0, b.available - alloc[id_]))
			alloc[id_] += use
			available += use
		pending = 0
		requests = frappe.db.sql(
			"""SELECT i.name,i.stock_qty,m.name request FROM `tabMaterial Request Item` i JOIN `tabMaterial Request` m ON m.name=i.parent WHERE i.sales_order_item=%s AND i.sales_order=%s AND m.docstatus<2 AND m.status NOT IN ('Stopped','Cancelled')""",
			(line.name, po.name),
			as_dict=True,
		)
		orders = frappe.db.sql(
			"""SELECT i.material_request_item,i.qty,i.received_qty,i.conversion_factor,p.status FROM `tabPurchase Order Item` i JOIN `tabPurchase Order` p ON p.name=i.parent WHERE i.sales_order_item=%s AND i.sales_order=%s AND p.docstatus<2""",
			(line.name, po.name),
			as_dict=True,
		)
		converted = defaultdict(float)
		for r in orders:
			converted[r.material_request_item] += flt(r.qty * r.conversion_factor)
			if r.status != "Closed":
				pending += max(0, flt(r.qty - r.received_qty) * flt(r.conversion_factor))
		pending += sum(max(0, flt(r.stock_qty) - converted[r.name]) for r in requests)
		result.append(
			{
				"line": line.name,
				"item_code": line.item_code,
				"warehouse": line.warehouse,
				"reserved": flt(own),
				"available": available,
				"incoming": pending,
				"shortage": max(0, needed - available - pending),
				"requests": [r.request for r in requests],
			}
		)
	return result


@frappe.whitelist(methods=["POST"])
def shortage_request(name):
	so = frappe.get_doc("Sales Order", name, check_permission="write", for_update=True)
	if so.docstatus != 1 or so.status in ("Closed", "Cancelled", "On Hold"):
		frappe.throw("请从已审核且可履约的销售订单申请补货。")
	rows = coverage(so)
	short = {r["line"]: r["shortage"] for r in rows if r["shortage"] > 0}
	if not short:
		return next((n for r in rows for n in r["requests"]), None)
	request = make_material_request(so.name)
	request.set("items", [r for r in request.items if r.sales_order_item in short])
	for line in request.items:
		line.qty = flt(short[line.sales_order_item] / line.conversion_factor, line.precision("qty"))
		line.stock_qty = short[line.sales_order_item]
		line.warehouse = next(r["warehouse"] for r in rows if r["line"] == line.sales_order_item)
	if not request.items:
		frappe.throw("原申请余额与销售行不符，请核对已关闭或已取消的补货单。")
	request.material_request_type = "Purchase"
	request.insert()
	from component_trade.draft_alerts import notify_generated_draft

	notify_generated_draft(request)
	audit.record(so, "申请缺口采购", changes={"采购申请": request.name, "缺少库存数量": short})
	return request.name
