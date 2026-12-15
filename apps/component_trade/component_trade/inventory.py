from collections import defaultdict

import frappe
from frappe.utils import add_days, add_to_date, date_diff, flt, get_datetime, getdate, now_datetime, today

from component_trade import audit
from component_trade.items import is_component_group
from component_trade.master_data import field


def inventory_fields():
	return {
		"Warehouse": [
			field("location", "Data", "物理库位", "warehouse_type", search_index=1),
			field("location_barcode", "Data", "库位条码", "custom_component_location", unique=1),
			field(
				"stock_state",
				"Select",
				"库位库存状态",
				"custom_component_location_barcode",
				options="可用\n待检冻结\n不合格",
				default="可用",
			),
		],
		"Item": [
			field("idle_days", "Int", "呆滞预警天数", "safety_stock", default="180"),
			field(
				"msl", "Select", "湿敏等级 MSL", "shelf_life_in_days", options="\n1\n2\n2a\n3\n4\n5\n5a\n6"
			),
			field("exposure_hours", "Float", "允许开封时长（小时）", "custom_component_msl"),
		],
		"Batch": [field("opened_at", "Datetime", "首次开封时间", "custom_component_arrived_on")],
		"Stock Entry": [
			field(
				"split_from", "Link", "拆出原盘", "stock_entry_type", options="Batch", read_only=1, no_copy=1
			),
			field(
				"split_to",
				"Link",
				"拆出新批次",
				"custom_component_split_from",
				options="Batch",
				read_only=1,
				no_copy=1,
			),
		],
		"Company": [
			field("inventory_notify", "Link", "库存预警接收人", "custom_component_receiving", options="User")
		],
	}


def validate_item(doc, method=None):
	old = doc.get_doc_before_save()
	component = is_component_group(doc.item_group)
	# Existing active items may predate the flag, including when changing the category.
	was_active = old and (
		old.custom_component_valuation_locked or (not old.disabled and is_component_group(old.item_group))
	)
	if not component and not was_active:
		return
	if old and old.valuation_method and old.valuation_method != doc.valuation_method:
		if was_active or frappe.db.exists("Stock Ledger Entry", {"item_code": doc.name}):
			frappe.throw("此物料已启用，计价方式不可更改。")
	doc.custom_component_valuation_locked = int(bool(was_active or not doc.disabled))
	if flt(doc.get("custom_component_idle_days")) < 0 or flt(doc.get("custom_component_exposure_hours")) < 0:
		frappe.throw("预警天数和开封时限须大于等于零。")


def batch_dates(doc, method=None):
	arrival = doc.get("custom_component_arrived_on")
	if not arrival:
		return
	item = frappe.get_cached_doc("Item", doc.item)
	if not is_component_group(item.item_group):
		return
	if doc.manufacturing_date and getdate(arrival) < getdate(doc.manufacturing_date):
		frappe.throw("到货日期早于生产日期。")
	if item.shelf_life_in_days:
		doc.expiry_date = add_days(arrival, item.shelf_life_in_days)
	if doc.parent_batch == doc.name:
		frappe.throw("拆出批次不能指向自身。")


def protect_movement(doc, method=None):
	if not frappe.get_cached_value("Company", doc.company, "custom_component_receiving"):
		return
	if doc.doctype in ("Sales Invoice", "Purchase Invoice") and not doc.update_stock:
		return
	for row in doc.items:
		item = frappe.get_cached_doc("Item", row.item_code)
		if not item.is_stock_item or not is_component_group(item.item_group):
			continue
		if not item.has_batch_no:
			frappe.throw(f"第 {row.idx} 行电子料 {item.name} 须启用批次后办理库存业务。")
		warehouse = row.get("warehouse")
		if (
			not doc.get("is_return")
			and doc.doctype in ("Delivery Note", "Sales Invoice")
			and not is_available_warehouse(warehouse)
		):
			frappe.throw(f"第 {row.idx} 行待检或不合格库位不能发货。")
		if doc.doctype == "Stock Entry" and doc.purpose == "Material Issue" and not row.expense_account:
			frappe.throw(f"领用或报损第 {row.idx} 行须有费用科目。")


def is_available_warehouse(name):
	return not name or frappe.get_cached_value("Warehouse", name, "custom_component_stock_state") in (
		None,
		"",
		"可用",
	)


def effective_issue_date(ledger_date, voucher_type, purpose=None, is_return=0):
	"""Return the date that should reset component idle age, excluding transfers and returns."""
	if is_return:
		return False
	return voucher_type in ("Delivery Note", "Sales Invoice") or (
		voucher_type == "Stock Entry" and purpose == "Material Issue"
	)


def protect_reservation(doc, method=None):
	if not is_available_warehouse(doc.warehouse):
		frappe.throw("待检或不合格库存不能预留。")
	if (
		doc.voucher_type == "Sales Order"
		and frappe.get_cached_value("Company", doc.company, "custom_component_receiving")
		and is_component_group(frappe.get_cached_value("Item", doc.item_code, "item_group"))
		and frappe.get_cached_value("Item", doc.item_code, "has_batch_no")
		and not doc.sb_entries
	):
		frappe.throw("批次物料请按序列和批次预留，或启用原生自动批次分配。")


@frappe.whitelist(methods=["POST"])
def split_reel(batch, warehouse, qty, new_batch):
	frappe.has_permission("Stock Entry", "create", throw=True)
	original = frappe.get_doc("Batch", batch, for_update=True, check_permission="read")
	location = frappe.get_doc("Warehouse", warehouse, check_permission="read")
	qty = flt(qty)
	new_batch = (new_batch or "").strip()
	if qty <= 0 or not new_batch or new_batch == batch or not is_available_warehouse(warehouse):
		frappe.throw("请填写可用库位、正的拆出数量和独立新批号。")
	if existing := frappe.db.get_value(
		"Stock Entry",
		{"custom_component_split_to": new_batch, "docstatus": ["<", 2]},
		["name", "custom_component_split_from"],
		as_dict=True,
	):
		document = frappe.get_doc("Stock Entry", existing.name, check_permission="read")
		if (
			existing.custom_component_split_from == batch
			and len(document.items) == 2
			and flt(document.items[0].transfer_qty) == qty
			and document.items[0].s_warehouse == warehouse
		):
			return existing.name
		frappe.throw("该目标批号已用于另一笔拆盘。")
	item = frappe.get_cached_doc("Item", original.item)
	child = frappe.get_doc(
		{"doctype": "Batch", "batch_id": new_batch, "item": item.name, "parent_batch": batch}
	)
	for key in (
		"manufacturing_date",
		"expiry_date",
		"custom_component_arrived_on",
		"custom_component_original_lot",
		"custom_component_date_code",
		"custom_component_opened_at",
	):
		child.set(key, original.get(key))
	child.insert()
	common = {
		"item_code": item.name,
		"qty": qty,
		"uom": item.stock_uom,
		"conversion_factor": 1,
		"use_serial_batch_fields": 1,
	}
	doc = frappe.get_doc(
		{
			"doctype": "Stock Entry",
			"stock_entry_type": "Repack",
			"company": location.company,
			"custom_component_split_from": batch,
			"custom_component_split_to": child.name,
			"items": [
				{**common, "s_warehouse": warehouse, "batch_no": batch},
				{**common, "t_warehouse": warehouse, "batch_no": child.name, "is_finished_item": 1},
			],
		}
	)
	doc.insert()
	from component_trade.draft_alerts import notify_generated_draft

	notify_generated_draft(doc)
	from component_trade.approval import department_for, matched_rule

	if not matched_rule(doc, department_for(doc)):
		doc.submit()
	child.db_set({"reference_doctype": doc.doctype, "reference_name": doc.name}, update_modified=False)
	audit.record(doc, "拆盘", changes={"原批次": batch, "新批次": child.name, "库存数量": qty})
	return doc.name


def batch_status(filters):
	"""Aggregate the actual stock ledger, outward batch reservations and supplier-owned receipts."""
	if not filters.company:
		frappe.throw("请选择公司。")
	wh_filter = {"company": filters.company, "is_group": 0, "disabled": 0}
	if filters.warehouse:
		parent = frappe.get_doc("Warehouse", filters.warehouse, check_permission="read")
		wh_filter.update({"lft": [">=", parent.lft], "rgt": ["<=", parent.rgt]})
	warehouses = {
		r.name: r
		for r in frappe.get_list(
			"Warehouse",
			filters=wh_filter,
			fields=[
				"name",
				"parent_warehouse",
				"custom_component_location",
				"custom_component_location_barcode",
				"custom_component_stock_state",
			],
			limit=0,
		)
	}
	if not warehouses:
		return []
	params = {"warehouses": tuple(warehouses), "item": filters.item_code or "", "batch": filters.batch or ""}
	# Select the signed quantity from the same bundle as the effective SLE.
	# Pre-bundle historical documents keep the batch directly on the ledger.
	balances = frappe.db.sql(
		"""SELECT s.warehouse,s.item_code,COALESCE(e.batch_no,s.batch_no) batch,
		SUM(CASE WHEN e.name IS NULL THEN s.actual_qty ELSE e.qty END) qty,
		MAX(CASE WHEN s.actual_qty<0 AND (
		 s.voucher_type='Delivery Note' OR (s.voucher_type='Sales Invoice' AND IFNULL(si.is_return,0)=0)
		 OR (s.voucher_type='Stock Entry' AND m.purpose='Material Issue')) THEN s.posting_date END) last_issue
		FROM `tabStock Ledger Entry` s
		JOIN `tabItem` i ON i.name=s.item_code JOIN `tabItem Group` g ON g.name=i.item_group AND g.custom_component_group=1
		LEFT JOIN `tabSerial and Batch Entry` e ON e.parent=s.serial_and_batch_bundle AND e.parenttype='Serial and Batch Bundle'
		LEFT JOIN `tabStock Entry` m ON m.name=s.voucher_no AND s.voucher_type='Stock Entry'
		LEFT JOIN `tabSales Invoice` si ON si.name=s.voucher_no AND s.voucher_type='Sales Invoice'
		WHERE s.is_cancelled=0 AND s.warehouse IN %(warehouses)s AND (%(item)s='' OR s.item_code=%(item)s)
		AND (%(batch)s='' OR COALESCE(e.batch_no,s.batch_no)=%(batch)s)
		GROUP BY s.warehouse,s.item_code,COALESCE(e.batch_no,s.batch_no) HAVING ABS(qty)>0.000001""",
		params,
		as_dict=True,
	)
	reserved = frappe.db.sql(
		"""SELECT r.warehouse,r.item_code,e.batch_no,SUM(e.qty-e.delivered_qty) locked
		FROM `tabStock Reservation Entry` r JOIN `tabSerial and Batch Entry` e ON e.parent=r.name AND e.parenttype='Stock Reservation Entry'
		WHERE r.docstatus=1 AND r.status NOT IN ('Closed','Cancelled','Delivered') AND r.warehouse IN %(warehouses)s
		AND (%(item)s='' OR r.item_code=%(item)s) GROUP BY r.warehouse,r.item_code,e.batch_no""",
		params,
		as_dict=True,
	)
	locked = {(r.warehouse, r.item_code, r.batch_no): flt(r.locked) for r in reserved}
	rows = []
	for r in balances:
		wh = warehouses[r.warehouse]
		state = wh.custom_component_stock_state or "可用"
		b = frappe.get_cached_doc("Batch", r.batch) if r.batch else frappe._dict()
		number = locked.get((r.warehouse, r.item_code, r.batch), 0)
		r.update(
			{
				"location": wh.custom_component_location or r.warehouse,
				"area": wh.parent_warehouse,
				"barcode": wh.custom_component_location_barcode,
				"original_lot": b.get("custom_component_original_lot"),
				"arrived": b.get("custom_component_arrived_on"),
				"expiry": b.get("expiry_date"),
				"opened": b.get("custom_component_opened_at"),
				"available": (r.qty - number)
				if state == "可用"
				and not b.get("disabled")
				and (not b.get("expiry_date") or getdate(b.get("expiry_date")) >= getdate())
				else 0,
				"locked": number,
				"frozen": r.qty if state == "待检冻结" else 0,
				"rejected": r.qty if state == "不合格" else 0,
				"state": state,
			}
		)
		rows.append(r)
	return sorted(
		rows, key=lambda r: (r.location, r.item_code, r.arrived or getdate("1900-01-01"), r.batch or "")
	)


def warnings(filters, at=None):
	at = get_datetime(at or now_datetime())
	values = batch_status(filters)
	totals = defaultdict(float)
	alerts = []
	for r in values:
		totals[r.item_code] += r.available
		item = frappe.get_cached_doc("Item", r.item_code)
		age_date = r.get("last_issue") or r.arrived
		age = date_diff(at.date(), age_date) if age_date else None
		reasons = []
		if r.qty > 0 and r.expiry and getdate(r.expiry) < at.date():
			reasons.append("已超保质期")
		if r.qty > 0 and age is not None and age >= (item.get("custom_component_idle_days") or 180):
			reasons.append("呆滞库存")
		if (
			r.opened
			and item.get("custom_component_msl")
			and item.get("custom_component_exposure_hours")
			and at > add_to_date(r.opened, hours=flt(item.custom_component_exposure_hours))
		):
			reasons.append("开封超时")
		for reason in reasons:
			alerts.append({**r, "warning": reason, "days": age})
	# Include registered items that have zero balance and a safety stock target.
	where = {
		"safety_stock": [">", 0],
		"disabled": 0,
		"item_group": [
			"in",
			frappe.get_all("Item Group", filters={"custom_component_group": 1}, pluck="name") or [""],
		],
	}
	if filters.item_code:
		where["name"] = filters.item_code
	if not filters.batch:
		for item in frappe.get_list("Item", filters=where, fields=["name", "safety_stock"], limit=0):
			available = totals[item.name]
			if available < item.safety_stock:
				alerts.append(
					{
						"item_code": item.name,
						"available": available,
						"warning": "低于安全库存",
						"threshold": item.safety_stock,
					}
				)
	return alerts


def notify_warnings():
	for company, user in frappe.get_all(
		"Company",
		filters={"custom_component_inventory_notify": ["is", "set"]},
		fields=["name", "custom_component_inventory_notify"],
		as_list=True,
	):
		if not frappe.db.get_value("User", user, "enabled"):
			continue
		previous_user = frappe.session.user
		try:
			frappe.set_user(user)
			if not frappe.has_permission("Warehouse", "read"):
				continue
			for row in warnings(frappe._dict(company=company)):
				target, kind = (row["batch"], "Batch") if row.get("batch") else (row["item_code"], "Item")
				subject = f"{row['warning']} · {target} · {today()}"
				if not frappe.db.exists("Notification Log", {"for_user": user, "subject": subject}):
					frappe.get_doc(
						{
							"doctype": "Notification Log",
							"type": "Alert",
							"for_user": user,
							"document_type": kind,
							"document_name": target,
							"subject": subject,
						}
					).insert(ignore_permissions=True)
		finally:
			frappe.set_user(previous_user)


def create_safety_stock_requests():
	"""Create draft purchase requests for component items below their manual safety stock."""
	companies = frappe.get_all("Company", pluck="name")
	if not companies:
		return []
	created = []
	for company in companies:
		items = frappe.get_all(
			"Item",
			filters={
				"disabled": 0,
				"is_stock_item": 1,
				"safety_stock": [">", 0],
			},
			fields=["name", "safety_stock", "stock_uom", "default_material_request_type"],
			limit=0,
		)
		if not items:
			continue
		item_names = [
			item.name
			for item in items
			if is_component_group(frappe.get_cached_value("Item", item.name, "item_group"))
		]
		if not item_names:
			continue
		stock = frappe.db.sql(
			"""SELECT item_code, SUM(actual_qty) qty FROM `tabStock Ledger Entry`
			WHERE company=%s AND is_cancelled=0 AND item_code IN %s GROUP BY item_code""",
			(company, tuple(item_names)),
			as_dict=True,
		)
		stock_by_item = {row.item_code: flt(row.qty) for row in stock}
		open_requests = frappe.db.sql(
			"""SELECT mri.item_code, SUM(GREATEST(mri.stock_qty - COALESCE(mri.ordered_qty, 0), 0)) qty
			FROM `tabMaterial Request Item` mri
			JOIN `tabMaterial Request` mr ON mr.name=mri.parent
			WHERE mr.company=%s AND mr.material_request_type='Purchase' AND mr.docstatus<2
			AND mr.status NOT IN ('Stopped','Cancelled','Closed') AND mri.item_code IN %s
			GROUP BY mri.item_code""",
			(company, tuple(item_names)),
			as_dict=True,
		)
		requested_by_item = {row.item_code: flt(row.qty) for row in open_requests}
		request_items = []
		for item in items:
			if item.name not in item_names or item.default_material_request_type != "Purchase":
				continue
			total_qty = stock_by_item.get(item.name, 0)
			uncovered = flt(item.safety_stock) - total_qty - requested_by_item.get(item.name, 0)
			if uncovered <= 0:
				continue
			request_items.append(
				{
					"item_code": item.name,
					"qty": uncovered,
					"schedule_date": today(),
					"uom": item.stock_uom,
					"stock_uom": item.stock_uom,
					"conversion_factor": 1,
				}
			)
		if not request_items:
			continue
		request = frappe.get_doc(
			{
				"doctype": "Material Request",
				"company": company,
				"material_request_type": "Purchase",
				"transaction_date": today(),
				"schedule_date": today(),
				"items": request_items,
				"remarks": "系统根据物料手工维护的安全库存自动生成，请采购人员核对后提交。",
			}
		)
		request.insert(ignore_permissions=True)
		from component_trade.draft_alerts import notify_generated_draft

		notify_generated_draft(request)
		created.append(request.name)
	return created
