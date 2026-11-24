"""Inventory acceptance transactions for the isolated Component Trade Lab site."""

import os

import frappe
from component_trade import approval, finance, inventory, receiving
from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note
from frappe.utils import add_days, today

COMPANY = "Component Trade Lab"
STORE = "Stores - CTL"


def item(key, method):
	name = frappe.db.get_value("Item", {"default_manufacturer_part_no": key})
	if not name:
		doc = frappe.copy_doc(frappe.get_doc("Item", "ICJX000001"))
		doc.item_code = None
		doc.default_manufacturer_part_no = key
		doc.item_name = {
			"CT05-AVG": "移动平均验收芯片",
			"CT05-FIFO": "先进先出验收芯片",
			"CT05-STATE": "库位状态验收电容",
			"CT05-REEL": "可拆盘验收电阻",
			"CT05-COUNT": "盘点与领用验收电阻",
		}[key]
		doc.valuation_method = method
		doc.safety_stock = 80 if key == "CT05-STATE" else 0
		doc.custom_component_msl = "3" if key == "CT05-STATE" else None
		doc.custom_component_exposure_hours = 168 if key == "CT05-STATE" else None
		doc.has_expiry_date = 1
		name = doc.insert().name
	return name


def sign_order(po):
	request = approval.start(po.doctype, po.name)
	for who, step in (
		[("finance", 1)] if po.base_grand_total < 1130 else [("finance", 1), ("finance-b", 1), ("admin", 2)]
	):
		frappe.set_user(who + "@ct.example")
		approval.decide(request, "同意", "核对库龄和成本验收样单", step)
	po.reload()


def stock_in(code, qty, rate, tag, warehouse=STORE, lot=None):
	frappe.set_user("Administrator")
	po = frappe.db.get_value("Purchase Order", {"custom_component_change_reason": tag})
	if not po:
		due = add_days(today(), 3)
		p = frappe.get_doc(
			{
				"doctype": "Purchase Order",
				"company": COMPANY,
				"supplier": "SGD00001",
				"transaction_date": today(),
				"schedule_date": due,
				"custom_component_change_reason": tag,
				"items": [
					{
						"item_code": code,
						"qty": qty,
						"rate": rate,
						"uom": "PCS",
						"conversion_factor": 1,
						"warehouse": warehouse,
						"schedule_date": due,
					}
				],
			}
		).insert()
		po = p.name
		frappe.set_user("buyer@ct.example")
		sign_order(p)
	arr = frappe.db.get_value("Component Goods Arrival", {"purchase_order": po, "docstatus": 1}, "receipt")
	if not arr:
		frappe.set_user("Administrator")
		notice = receiving.prepare_notice(po)
		notice.arrival_on = today()
		r = notice.lines[0]
		r.arrived = r.qualified = r.notified
		r.original_lot = lot or tag.replace(" ", "-")
		r.date_code = "2646"
		r.manufactured_on = add_days(today(), -30)
		notice.insert().submit()
		arr = notice.receipt
	frappe.set_user("Administrator")
	return frappe.get_doc("Purchase Receipt", arr)


def sales_order(code, qty, reference, warehouse):
	frappe.set_user("Administrator")
	name = frappe.db.get_value("Sales Order", {"po_no": reference})
	if name:
		return frappe.get_doc("Sales Order", name)
	return (
		frappe.get_doc(
			{
				"doctype": "Sales Order",
				"company": COMPANY,
				"customer": "CGD00001",
				"po_no": reference,
				"delivery_date": add_days(today(), 1),
				"items": [
					{
						"item_code": code,
						"qty": qty,
						"rate": 15,
						"uom": "PCS",
						"conversion_factor": 1,
						"warehouse": warehouse,
						"delivery_date": add_days(today(), 1),
					}
				],
			}
		)
		.insert()
		.submit()
	)


def post(doc):
	label = frappe.db.get_value(finance.VOUCHER, {"source_key": f"Posting|{doc.doctype}|{doc.name}"})
	if label:
		frappe.set_user("finance@ct.example")
		finance.review(label, "核对库存变动与实际成本")
		frappe.set_user("finance-b@ct.example")
		finance.post(label)
	frappe.set_user("Administrator")
	return label


def costs(code, method, prefix="M05", order=None):
	receipts = [stock_in(code, 100, price, f"{prefix} {method} {price}") for price in (10, 14)]
	so = order or sales_order(code, 120, f"{prefix} {method}", STORE)
	dn_name = frappe.db.get_value(
		"Delivery Note Item", {"so_detail": so.items[0].name, "docstatus": 1}, "parent"
	)
	if not dn_name:
		dn = make_delivery_note(so.name)
		dn.insert()
		from erpnext.stock.serial_batch_bundle import SerialBatchCreation

		bundle = SerialBatchCreation(
			{
				"item_code": code,
				"warehouse": STORE,
				"posting_datetime": str(dn.posting_date) + " " + str(dn.posting_time),
				"voucher_type": dn.doctype,
				"voucher_no": dn.name,
				"voucher_detail_no": dn.items[0].name,
				"qty": -120,
				"type_of_transaction": "Outward",
				"company": COMPANY,
				"batches": {receipts[0].items[0].batch_no: 100, receipts[1].items[0].batch_no: 20},
				"do_not_submit": 1,
			}
		).make_serial_and_batch_bundle()
		dn.items[0].serial_and_batch_bundle = bundle.name
		dn.items[0].batch_no = dn.items[0].serial_no = None
		dn.items[0].use_serial_batch_fields = 0
		dn.save().submit()
		dn_name = dn.name
	dn = frappe.get_doc("Delivery Note", dn_name)
	post(dn)
	query = {"voucher_type": dn.doctype, "voucher_no": dn.name, "is_cancelled": 0}
	movements = frappe.get_all(
		"Stock Ledger Entry",
		filters=query,
		fields=["stock_value_difference", "stock_value", "qty_after_transaction"],
		order_by="posting_datetime,creation,name",
	)
	row = movements[-1].copy()
	row = frappe._dict(row)
	row.stock_value_difference = sum(r.stock_value_difference for r in movements)
	print(method, code, dn.name, dict(row))
	return row


def zones():
	for label, group, status, barcode in [
		("元器件实仓", 1, None, None),
		("A01 可用", 0, "可用", "CT-A01-A"),
		("A01 待检", 0, "待检冻结", "CT-A01-H"),
		("A01 不合格", 0, "不合格", "CT-A01-R"),
	]:
		if not frappe.db.exists("Warehouse", {"warehouse_name": label, "company": COMPANY}):
			frappe.get_doc(
				{
					"doctype": "Warehouse",
					"company": COMPANY,
					"warehouse_name": label,
					"is_group": group,
					"parent_warehouse": "All Warehouses - CTL" if group else "元器件实仓 - CTL",
					"custom_component_location": "A01" if not group else None,
					"custom_component_location_barcode": barcode,
					"custom_component_stock_state": status,
				}
			).insert()


def stock_entry(purpose, tag, lines):
	existing = frappe.db.get_value("Stock Entry", {"custom_component_change_reason": tag, "docstatus": 1})
	if existing:
		return frappe.get_doc("Stock Entry", existing)
	return (
		frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"company": COMPANY,
				"stock_entry_type": purpose,
				"custom_component_change_reason": tag,
				"items": lines,
			}
		)
		.insert()
		.submit()
	)


def setup():
	settings = frappe.get_single("Stock Settings")
	settings.do_not_use_batchwise_valuation = 1
	settings.enable_stock_reservation = settings.auto_reserve_serial_and_batch = (
		settings.allow_partial_reservation
	) = 1
	settings.auto_reserve_stock = 0
	settings.pick_serial_and_batch_based_on = "FIFO"
	settings.save()
	frappe.db.set_value("Company", COMPANY, "custom_component_inventory_notify", "admin@ct.example")
	zones()


def seed():
	setup()
	for key, method in [("CT05-AVG", "Moving Average"), ("CT05-FIFO", "FIFO")]:
		row = costs(item(key, method), method)
		expected = (-1440, 960) if method == "Moving Average" else (-1280, 1120)
		assert (row.stock_value_difference, row.stock_value) == expected, (row, expected)
	code = item("CT05-STATE", "FIFO")
	loc = "A01 可用 - CTL"
	r = stock_in(code, 100, 10, "M05 库位状态100", loc)
	batch = r.items[0].batch_no
	base = {
		"item_code": code,
		"uom": "PCS",
		"conversion_factor": 1,
		"use_serial_batch_fields": 1,
		"batch_no": batch,
		"s_warehouse": loc,
	}
	for qty, w in [(20, "A01 待检 - CTL"), (5, "A01 不合格 - CTL")]:
		stock_entry("Material Transfer", "M05 " + w, [{**base, "qty": qty, "t_warehouse": w}])
	so = sales_order(code, 15, "M05 锁单15", loc)
	if not frappe.db.exists("Stock Reservation Entry", {"voucher_no": so.name, "docstatus": 1}):
		so.create_stock_reservation_entries(
			items_details=[{"sales_order_item": so.items[0].name, "warehouse": loc, "qty_to_reserve": 15}],
			notify=False,
		)
	rows = inventory.batch_status(frappe._dict(company=COMPANY, item_code=code))
	print("库位", [(r.warehouse, r.qty, r.available, r.locked, r.frozen, r.rejected) for r in rows])
	assert sum(x.available for x in rows) == 60
	reel = item("CT05-REEL", "FIFO")
	r = stock_in(reel, 1000, 2, "M05 拆盘1000")
	name = inventory.split_reel(r.items[0].batch_no, STORE, 250, "M05-散件-250")
	print("拆盘", name, r.items[0].batch_no)
	counted = item("CT05-COUNT", "FIFO")
	rec = stock_in(counted, 10, 5, "M05 盘点及领用")
	b = rec.items[0].batch_no
	recon = frappe.db.get_value(
		"Stock Reconciliation", {"custom_component_change_reason": "M05 实盘八件", "docstatus": 1}
	)
	if not recon:
		doc = frappe.get_doc(
			{
				"doctype": "Stock Reconciliation",
				"company": COMPANY,
				"purpose": "Stock Reconciliation",
				"expense_account": "Stock Adjustment - CTL",
				"cost_center": "Main - CTL",
				"custom_component_change_reason": "M05 实盘八件",
				"items": [
					{
						"item_code": counted,
						"warehouse": STORE,
						"qty": 8,
						"valuation_rate": 5,
						"use_serial_batch_fields": 1,
						"batch_no": b,
					}
				],
			}
		).insert()
		doc.submit()
		recon = doc.name
	issue = stock_entry(
		"Material Issue",
		"M05 领用三件",
		[
			{
				"item_code": counted,
				"qty": 3,
				"uom": "PCS",
				"conversion_factor": 1,
				"use_serial_batch_fields": 1,
				"batch_no": b,
				"s_warehouse": STORE,
				"expense_account": "Stock Adjustment - CTL",
				"cost_center": "Main - CTL",
			}
		],
	)
	print("盘点及领用", recon, issue.name)
	inventory.notify_warnings()


if __name__ == "__main__":
	frappe.init("component-trade.localhost", sites_path=os.getcwd())
	frappe.connect()
	try:
		frappe.set_user("Administrator")
		seed()
		frappe.db.commit()
	finally:
		frappe.destroy()
