"""Source and permission aware operating reports for the trade workspace."""

import json
from collections import defaultdict

import frappe
from frappe.utils import date_diff, flt, getdate

from component_trade import access, inventory
from component_trade.report_context import period_filters
from component_trade.settlement import ageing, finance_access, require_finance

SALES = ["销售明细表", "销售汇总表", "毛利分析表", "客户贡献度排行", "业务员业绩表"]
PURCHASE = ["采购明细表", "到货及时率", "供应商比价表", "采购价格趋势"]
STOCK = ["库存台账", "收发存汇总表", "库存周转天数", "呆滞／超期库存表", "库龄分析表"]
FIN = ["应收账龄表", "应付账龄表", "费用明细表", "资产负债表", "利润表", "现金流量表"]
DIMS = {"customer", "supplier", "item_code", "warehouse", "brand", "sales_person"}
LABELS = {
	"day": "日期",
	"dt": "来源类型",
	"source": "来源单据",
	"customer": "客户",
	"supplier": "供应商",
	"item_code": "物料",
	"brand": "品牌",
	"warehouse": "仓库",
	"sales_person": "业务员",
	"qty": "数量（库存单位）",
	"amount": "未税本币金额",
	"cost": "实际出库成本",
	"gross": "实际毛利",
	"estimate": "订单预计毛利",
	"percent": "比例（%）",
	"month": "月份",
	"price": "本币未税单价",
	"tiers": "起订量",
	"batch": "批次",
	"reason": "预警原因",
	"days": "天数",
	"opening": "期初数量",
	"incoming": "入库数量",
	"outgoing": "出库数量",
	"ending": "期末数量",
	"end_value": "期末库存金额",
	"movement": "价值变动",
	"avg_stock": "平均库存金额",
	"turnover": "周转天数",
	"arrived": "到货日",
	"expiry": "到期日",
	"last_issue": "最近出库日",
	"idle_days": "未出库天数",
	"on_time": "按期到货数量",
	"due_qty": "本期应到数量",
	"metric": "指标",
	"value": "数值",
	"department": "部门",
	"expense_type": "费用类型",
	"bearer": "承担对象",
	"statement": "报表项目",
	"current": "本期",
	"comparison": "比较期",
	"version": "报表版本",
	"party": "往来单位",
	"outstanding": "未核销",
	"current_age": "未逾期",
	"days30": "1–30天",
	"days60": "31–60天",
	"days90": "61–90天",
	"older": "90天以上",
	"currency": "原币",
	"original_price": "原币未税价",
	"uom": "库存单位",
	"stock_rate": "出库单位成本",
	"voucher": "会计分录",
}
MONEY = {
	"amount",
	"cost",
	"gross",
	"estimate",
	"price",
	"end_value",
	"movement",
	"avg_stock",
	"current",
	"comparison",
	"outstanding",
	"current_age",
	"days30",
	"days60",
	"days90",
	"older",
	"stock_rate",
	"original_price",
}
NUM = {
	"qty",
	"tiers",
	"opening",
	"incoming",
	"outgoing",
	"ending",
	"turnover",
	"days",
	"idle_days",
	"on_time",
	"due_qty",
	"value",
}
LINK = {
	"item_code": "Item",
	"customer": "Customer",
	"supplier": "Supplier",
	"warehouse": "Warehouse",
	"brand": "Brand",
	"sales_person": "Sales Person",
	"source": "dt",
	"voucher": "Journal Entry",
	"version": "China Report Snapshot",
}


def columns(keys):
	return [
		{
			"fieldname": k,
			"label": LABELS[k],
			"fieldtype": "Dynamic Link"
			if k == "source"
			else "Link"
			if k in LINK
			else "Currency"
			if k in MONEY
			else "Float"
			if k in NUM
			else "Percent"
			if k == "percent"
			else "Date"
			if k in {"day", "arrived", "expiry", "last_issue"}
			else "Data",
			"options": LINK.get(k),
			"width": 170 if k in {"source", "batch", "statement", "version"} else 140 if k in LINK else 108,
		}
		for k in keys.split()
	]


def cost_access():
	roles = set(frappe.get_roles())
	return frappe.session.user == "Administrator" or bool(
		roles & {access.SALES_MANAGER, access.FINANCE, access.ADMIN, "System Manager", "Accounts Manager"}
	)


def allowed(view):
	if view in SALES or view == "经营看板":
		return {"customer", "brand", "sales_person", "warehouse", "item_code"}
	if view in PURCHASE:
		return (
			{"supplier", "brand", "item_code", "warehouse"}
			if view != "供应商比价表"
			else {"supplier", "brand", "item_code"}
		)
	if view in STOCK:
		return {"warehouse", "brand", "item_code"}
	return {"customer"} if view == FIN[0] else {"supplier"} if view == FIN[1] else set()


def available_views():
	roles = set(frappe.get_roles())
	costs = cost_access()
	views = []
	if frappe.has_permission("Sales Invoice", "read"):
		views.extend(v for v in SALES if v != SALES[2] or costs)
	if costs or access.BUYING in roles:
		sources = ["Purchase Invoice", "Purchase Order", "Supplier Quotation", "Purchase Invoice"]
		views.extend(v for v, dt in zip(PURCHASE, sources, strict=True) if frappe.has_permission(dt, "read"))
	if frappe.has_permission("Stock Ledger Entry", "read"):
		views.extend(v for v in STOCK if v != STOCK[2] or costs)
	if finance_access():
		views.extend(FIN)
	return [*views, "经营看板"] if views else []


def default_view(views):
	roles = set(frappe.get_roles())
	for role, view in (
		(access.ADMIN, SALES[0]),
		("System Manager", SALES[0]),
		(access.FINANCE, FIN[0]),
		(access.SALES_MANAGER, SALES[0]),
		(access.SALES, SALES[0]),
		(access.BUYING, PURCHASE[0]),
		(access.STOCK, STOCK[0]),
	):
		if role in roles and view in views:
			return view
	return views[0] if views else None


@frappe.whitelist()
def report_defaults(report_name, company=None, view=None, from_date=None, to_date=None):
	from frappe.desk.query_report import get_report_doc

	report = get_report_doc(report_name)
	if report.module != "Component Trade":
		frappe.throw("请选择元器件贸易报表。")
	if report.name != "Component Trade Reports":
		return period_filters({"company": company, "from_date": from_date, "to_date": to_date})
	views = available_views()
	if view and view not in views:
		frappe.throw("当前岗位无权查看该报表。", frappe.PermissionError)
	selected = view or default_view(views)
	if not selected:
		frappe.throw("当前岗位没有可用的经营报表。", frappe.PermissionError)
	f = period_filters({"company": company, "from_date": from_date, "to_date": to_date}, selected in FIN[-3:])
	f.update(
		{
			"view": selected,
			"dimensions": {v: sorted(allowed(v)) for v in views},
			"can_export_inventory": STOCK[0] in views
			and bool(frappe.permissions.can_export("Stock Ledger Entry")),
			"statements": FIN[-3:],
		}
	)
	return f


def names(dt, f, date_field, extra=None):
	return frappe.get_list(
		dt,
		filters={
			"company": f.company,
			"docstatus": 1,
			date_field: ["between", [f.from_date, f.to_date]],
			**(extra or {}),
		},
		pluck="name",
		limit=0,
	)


def commercial(f, dt, party, kind):
	header = [party, "currency", "conversion_rate"]
	date = "posting_date" if dt.endswith("Invoice") else "transaction_date"
	parents = names(dt, f, date, {party: f[party]} if f.get(party) else {})
	rows = []
	for name in parents:
		doc = frappe.get_doc(dt, name)
		team = [(r.sales_person, r.allocated_percentage) for r in doc.get("sales_team") or []] or [
			(None, 100)
		]
		for r in doc.items:
			brand = r.get("brand") or frappe.get_cached_value("Item", r.item_code, "brand")
			if (
				(f.item_code and r.item_code != f.item_code)
				or (f.brand and brand != f.brand)
				or (f.warehouse and r.get("warehouse") != f.warehouse)
			):
				continue
			qty = flt(
				r.stock_qty if r.get("stock_qty") is not None else r.qty * (r.get("conversion_factor") or 1)
			)
			price = flt(r.base_net_amount) / qty if qty else 0
			base = {
				"day": str(doc.get(date)),
				"month": str(doc.get(date))[:7],
				"dt": dt,
				"source": name,
				"item_code": r.item_code,
				"brand": brand,
				"warehouse": r.get("warehouse"),
				"uom": r.get("stock_uom") or r.uom,
				"price": price,
				"tiers": r.get("custom_component_price_break") or r.qty,
				"original_price": price / (doc.conversion_rate or 1),
				**{k: doc.get(k) for k in header},
			}
			if kind == "毛利分析表":
				linked = r.get("dn_detail")
				if (
					doc.get("is_return")
					and linked
					and not frappe.db.get_value("Delivery Note", r.get("delivery_note"), "is_return")
				):
					linked = None
				if doc.get("is_return") and doc.get("custom_component_quality_issue"):
					physical = frappe.db.get_value(
						"Issue", doc.custom_component_quality_issue, "custom_component_return_delivery"
					)
					linked = (
						frappe.db.get_value(
							"Delivery Note Item", {"parent": physical, "item_code": r.item_code}, "name"
						)
						if physical
						else None
					)
				key = r.name if doc.get("update_stock") else linked
				unit = (
					frappe.db.sql(
						"""SELECT -SUM(stock_value_difference)/NULLIF(-SUM(actual_qty),0) FROM `tabStock Ledger Entry` WHERE voucher_detail_no=%s AND is_cancelled=0""",
						key,
					)[0][0]
					if key
					else None
				)
				if doc.get("is_return") and not key:
					unit = 0
				order = frappe.db.get_value(
					"Sales Order Item",
					r.get("so_detail") or "",
					["custom_component_unit_cost", "custom_component_margin", "base_net_amount", "stock_qty"],
					as_dict=True,
				)
				estimate = (
					order.custom_component_margin / order.stock_qty
					if order
					and order.stock_qty
					and (
						order.custom_component_unit_cost
						or order.custom_component_margin
						or not order.base_net_amount
					)
					else None
				)
			else:
				unit = estimate = None
			for person, percent in team if dt == "Sales Invoice" else [(None, 100)]:
				if f.sales_person and person != f.sales_person:
					continue
				share = flt(percent) / 100
				rows.append(
					{
						**base,
						"sales_person": person,
						"qty": qty * share,
						"amount": flt(r.base_net_amount) * share,
						"cost": flt(unit) * qty * share if unit is not None else None,
						"gross": (price - unit) * qty * share if unit is not None else None,
						"estimate": estimate * qty * share if estimate is not None else None,
					}
				)
	return rows


def grouped(rows, group, values):
	totals = {}
	for row in rows:
		key = tuple(row.get(k) for k in group)
		out = totals.setdefault(key, {**dict(zip(group, key, strict=True)), **dict.fromkeys(values, 0)})
		for k in values:
			out[k] += flt(row.get(k))
	return list(totals.values())


def sales_data(f):
	rows = commercial(f, "Sales Invoice", "customer", f.view)
	if f.view == SALES[0]:
		return "day source customer item_code brand warehouse sales_person qty amount", rows
	if f.view == SALES[2]:
		return "day source customer item_code qty amount cost gross estimate", rows
	group = {
		SALES[1]: ["month", "customer", "brand", "sales_person"],
		SALES[3]: ["customer"],
		SALES[4]: ["month", "sales_person"],
	}[f.view]
	rows = grouped(rows, group, ["qty", "amount"])
	return " ".join(group) + " qty amount", sorted(rows, key=lambda r: -r["amount"])


def purchase_data(f):
	if f.view == "到货及时率":
		pos = frappe.get_list(
			"Purchase Order",
			filters={
				"company": f.company,
				"docstatus": 1,
				**({"supplier": f.supplier} if f.supplier else {}),
			},
			pluck="name",
			limit=0,
		)
		rows = []
		for po in pos:
			doc = frappe.get_doc("Purchase Order", po)
			for r in doc.items:
				if (
					not getdate(f.from_date) <= getdate(r.schedule_date) <= getdate(f.to_date)
					or (f.warehouse and r.warehouse != f.warehouse)
					or (f.item_code and r.item_code != f.item_code)
					or (f.brand and frappe.get_cached_value("Item", r.item_code, "brand") != f.brand)
				):
					continue
				on = frappe.db.sql(
					"""SELECT COALESCE(SUM(i.stock_qty),0) FROM `tabPurchase Receipt Item` i JOIN `tabPurchase Receipt` p ON p.name=i.parent WHERE p.docstatus=1 AND p.is_return=0 AND i.purchase_order_item=%s AND p.posting_date<=%s""",
					(r.name, r.schedule_date),
				)[0][0]
				rows.append(
					{"supplier": doc.supplier, "due_qty": r.stock_qty, "on_time": min(r.stock_qty, flt(on))}
				)
		data = grouped(rows, ["supplier"], ["due_qty", "on_time"])
		for r in data:
			r["percent"] = r["on_time"] / r["due_qty"] * 100 if r["due_qty"] else None
		return "supplier due_qty on_time percent", data
	dt = "Supplier Quotation" if f.view == "供应商比价表" else "Purchase Invoice"
	rows = commercial(f, dt, "supplier", f.view)
	if f.view == "供应商比价表":
		return "day source supplier item_code brand tiers uom original_price currency price", rows
	if f.view == "采购明细表":
		return "day source supplier item_code warehouse qty uom price amount", rows
	rows = grouped(rows, ["month", "supplier", "item_code", "currency", "uom"], ["qty", "amount"])
	for r in rows:
		r["price"] = r["amount"] / r["qty"] if r["qty"] else None
	return "month item_code supplier qty uom price amount currency", rows


def inventory_scope(f):
	warehouses = frappe.get_list(
		"Warehouse",
		filters={"company": f.company, "is_group": 0, **({"name": f.warehouse} if f.warehouse else {})},
		pluck="name",
		limit=0,
	)
	if not warehouses:
		return []
	where = {
		"company": f.company,
		"is_cancelled": 0,
		"warehouse": ["in", warehouses],
	}
	if f.item_code:
		where["item_code"] = f.item_code
	if f.brand:
		items = frappe.get_list(
			"Item",
			filters={"brand": f.brand, **({"name": f.item_code} if f.item_code else {})},
			pluck="name",
			limit=0,
		)
		if not items:
			return []
		where["item_code"] = ["in", items]
	return where


LEDGER_PAGE_SIZE = 500


def stock_rows(f, history=False, page=0):
	where = inventory_scope(f)
	if not where:
		return []
	where["posting_date"] = ["<=", f.to_date] if history else ["between", [f.from_date, f.to_date]]
	# Warehouse and Item filters above enforce the same business scope for page, chart and export.
	return frappe.get_all(
		"Stock Ledger Entry",
		filters=where,
		fields=[
			"posting_date as day",
			"voucher_type as dt",
			"voucher_no as source",
			"item_code",
			"warehouse",
			"batch_no as batch",
			"serial_and_batch_bundle",
			"voucher_type",
			"actual_qty as qty",
			"stock_value_difference as movement",
			"qty_after_transaction as ending",
			"stock_value as end_value",
		],
		order_by="posting_datetime,creation,name",
		start=(page - 1) * LEDGER_PAGE_SIZE if page else 0,
		limit_page_length=LEDGER_PAGE_SIZE if page else 0,
	)


def inventory_data(f, page=0):
	if f.view == STOCK[0]:
		rows = stock_rows(f, page=page)
		bundles = {r.serial_and_batch_bundle for r in rows if r.serial_and_batch_bundle and not r.batch}
		if bundles:
			batches = defaultdict(list)
			for e in frappe.get_all(
				"Serial and Batch Entry",
				filters={"parenttype": "Serial and Batch Bundle", "parent": ["in", list(bundles)]},
				fields=["parent", "batch_no"],
				order_by="parent,idx",
			):
				if e.batch_no:
					batches[e.parent].append(e.batch_no)
			for r in rows:
				if not r.batch:
					r.batch = " / ".join(dict.fromkeys(batches.get(r.serial_and_batch_bundle, [])))

		return "day source item_code warehouse batch qty ending" + (
			" movement end_value" if cost_access() else ""
		), rows
	if f.view in STOCK[3:]:
		rows = stock_rows(f, True)
		return_flags = {}
		for doctype in ("Delivery Note", "Sales Invoice"):
			vouchers = list({r.source for r in rows if r.voucher_type == doctype})
			if vouchers:
				return_flags.update(
					{
						r.name: r.is_return
						for r in frappe.get_all(
							doctype,
							filters={"name": ["in", vouchers]},
							fields=["name", "is_return"],
							limit=0,
						)
					}
				)
		entry_info = {}
		entries = [r for r in rows if r.voucher_type == "Stock Entry"]
		if entries:
			entry_info = {
				doc.name: doc
				for doc in frappe.get_all(
					"Stock Entry",
					filters={"name": ["in", list({r.source for r in entries})]},
					fields=["name", "purpose"],
					limit=0,
				)
			}
		groups = {}
		for r in rows:
			entries = (
				frappe.get_all(
					"Serial and Batch Entry",
					filters={"parent": r.serial_and_batch_bundle},
					fields=["batch_no", "qty"],
				)
				if r.serial_and_batch_bundle
				else [frappe._dict(batch_no=r.batch, qty=r.qty)]
			)
			for e in entries:
				if not e.batch_no:
					continue
				line = groups.setdefault(
					(r.item_code, r.warehouse, e.batch_no),
					{
						"item_code": r.item_code,
						"warehouse": r.warehouse,
						"batch": e.batch_no,
						"ending": 0,
						"first": r.day,
						"last": None,
					},
				)
				line["ending"] += e.qty
				purpose = entry_info.get(r.source, {}).get("purpose")
				movement_qty = e.qty if r.serial_and_batch_bundle else r.qty
				if movement_qty < 0 and inventory.effective_issue_date(
					r.day, r.voucher_type, purpose, return_flags.get(r.source, 0)
				):
					line["last"] = r.day
		result = []
		for (_, _, b), row in groups.items():
			if row["ending"] <= 0:
				continue
			batch = frappe.get_cached_doc("Batch", b)
			arr = batch.get("custom_component_arrived_on") or row["first"]
			row.update(
				arrived=arr,
				expiry=batch.expiry_date,
				days=date_diff(f.to_date, arr),
				last_issue=row["last"],
			)
			item = frappe.get_cached_doc("Item", row["item_code"])
			age = date_diff(f.to_date, row["last"] or arr)
			row["idle_days"] = age
			reasons = []
			if age >= (item.get("custom_component_idle_days") or 180):
				reasons.append("呆滞")
			if batch.expiry_date and getdate(batch.expiry_date) < getdate(f.to_date):
				reasons.append("超期")
			row["reason"] = "、".join(reasons)
			if f.view == STOCK[4] or reasons:
				result.append(row)
		return "item_code warehouse batch arrived expiry ending days idle_days last_issue reason", result
	scope = inventory_scope(f)
	data = []
	if scope:
		params = {
			"company": f.company,
			"warehouses": tuple(scope["warehouse"][1]),
			"start": f.from_date,
			"end": f.to_date,
		}
		item_filter = ""
		if scope.get("item_code"):
			items = scope["item_code"]
			params["items"] = tuple(items[1]) if isinstance(items, list) else (items,)
			item_filter = " AND item_code IN %(items)s"
		data = frappe.db.sql(
			"""SELECT item_code,warehouse,
		SUM(IF(posting_date<%(start)s,actual_qty,0)) opening,
		SUM(IF(posting_date>=%(start)s,GREATEST(actual_qty,0),0)) incoming,
		SUM(IF(posting_date>=%(start)s,GREATEST(-actual_qty,0),0)) outgoing,
		SUM(actual_qty) ending,SUM(stock_value_difference) end_value,
		SUM(IF(posting_date<%(start)s,stock_value_difference,0)) open_value,
		-SUM(IF(posting_date>=%(start)s AND voucher_type IN ('Delivery Note','Sales Invoice'),stock_value_difference,0)) cost
		FROM `tabStock Ledger Entry` WHERE company=%(company)s AND is_cancelled=0 AND posting_date<=%(end)s AND warehouse IN %(warehouses)s"""
			+ item_filter
			+ " GROUP BY item_code,warehouse ORDER BY item_code,warehouse",
			params,
			as_dict=True,
		)
	for row in data:
		row.avg_stock = flt((row.open_value + row.end_value) / 2)
		row.turnover = (
			row.avg_stock / flt(row.cost) * (date_diff(f.to_date, f.from_date) + 1) if row.cost > 0 else None
		)
	return (
		"item_code warehouse cost avg_stock turnover"
		if f.view == STOCK[2]
		else "item_code warehouse opening incoming outgoing ending" + (" end_value" if cost_access() else "")
	), data


def financial_data(f):
	require_finance()
	if f.view in FIN[:2]:
		rows = ageing(
			{
				"company": f.company,
				"report_date": f.to_date,
				"side": "应收" if f.view == FIN[0] else "应付",
				"party": f.customer or f.supplier,
			}
		)
		for r in rows:
			r.update(source=r.voucher_no, dt=r.voucher_type, current_age=r.get("current"))
		return "party source outstanding current_age days30 days60 days90 older", rows
	if f.view == FIN[2]:
		ids = names("Component Expense Request", f, "posting_date")
		rows = [frappe.get_doc("Component Expense Request", n) for n in ids]
		return "day source department expense_type bearer amount voucher", [
			{
				"day": r.posting_date,
				"source": r.name,
				"dt": r.doctype,
				"department": r.department,
				"expense_type": r.expense_type,
				"bearer": r.bearer,
				"amount": r.amount,
				"voucher": r.journal_entry,
			}
			for r in rows
		]
	from china_finance.services.financial_statement import build_statement

	kind = dict(zip(FIN[-3:], ("Balance Sheet", "Profit and Loss", "Cash Flow"), strict=True))[f.view]
	version = frappe.db.sql(
		"""SELECT s.name FROM `tabChina Report Snapshot` s JOIN `tabChina Closing Run` c ON c.name=s.closing_run WHERE c.company=%s AND c.status='Closed' AND c.from_date=%s AND c.to_date=%s AND s.statement_type=%s ORDER BY c.closed_on DESC LIMIT 1""",
		(f.company, f.from_date, f.to_date, kind),
	)
	name = version[0][0] if version else None
	payload = (
		json.loads(frappe.db.get_value("China Report Snapshot", name, "data_json"))
		if name
		else build_statement(f.company, kind, f.from_date, f.to_date)
	)
	return "statement current comparison version", [
		{
			"statement": r.get("row_name") or r.get("label") or r["row_code"],
			"current": r["amount"],
			"comparison": r.get("comparison_amount"),
			"version": name,
		}
		for r in payload["rows"]
	]


def execute(filters=None):
	f = frappe._dict(filters or {})
	views = available_views()
	f.view = f.view or default_view(views)
	if f.view not in SALES + PURCHASE + STOCK + FIN + ["经营看板"]:
		frappe.throw("请选择报表项目。")
	if f.view not in views:
		frappe.throw("当前岗位无权查看该报表。", frappe.PermissionError)
	f = period_filters(f, f.view in FIN[-3:])
	unsupported = sorted(LABELS[k] for k in DIMS - allowed(f.view) if f.get(k))
	if unsupported:
		frappe.throw("本表的业务来源不含这些维度：" + "、".join(unsupported))
	page = 0
	if f.view in SALES:
		keys, rows = sales_data(f)
	elif f.view in PURCHASE:
		keys, rows = purchase_data(f)
	elif f.view in STOCK:
		if f.view == STOCK[0] and f.get("ledger_page") is not None:
			from frappe.utils import cint

			page = cint(f.ledger_page)
			if page < 1:
				frappe.throw("台账页码从 1 开始。")
		keys, rows = inventory_data(f, page=page)
	elif f.view in FIN:
		keys, rows = financial_data(f)
	else:
		keys = "metric value"
		rows = []
		for view, func, amount, label in [
			(SALES[0], sales_data, "amount", "未税销售额"),
			(PURCHASE[1], purchase_data, "on_time", "按期到货数量"),
			(STOCK[3], inventory_data, "ending", "呆滞或超期数量"),
		]:
			if any(f.get(k) for k in DIMS - allowed(view)):
				continue
			if view not in views:
				continue
			_, detail = func(frappe._dict({**f, "view": view}))
			rows.append(
				{"metric": label, "value": sum(flt(d.get(amount)) for d in detail), "report_view": view}
			)
	cols = columns(keys)
	if f.view == STOCK[3]:
		labels = {
			"item_code": "物料编码",
			"warehouse": "仓库",
			"batch": "批次",
			"arrived": "到货日期",
			"expiry": "保质期截止日",
			"ending": "结存数量",
			"days": "库存天数",
			"idle_days": "未出库天数",
			"last_issue": "最近出库日期",
			"reason": "预警类型",
		}
		for col in cols:
			col["label"] = labels.get(col["fieldname"], col["label"])
	# Only the projected fields may leave the server, including the raw report API and Excel.
	visible = set(keys.split()) | {"dt", "report_view"}
	result = [{k: v for k, v in row.items() if k in visible} for row in rows]
	metric = next(
		(
			k
			for k in (
				"gross",
				"amount",
				"ending",
				"outstanding",
				"current",
				"percent",
				"value",
				"turnover",
				"price",
				"qty",
			)
			if k in keys.split()
		),
		None,
	)
	label = next(
		(
			k
			for k in (
				"metric",
				"statement",
				"customer",
				"supplier",
				"party",
				"sales_person",
				"item_code",
				"source",
			)
			if k in keys.split()
		),
		None,
	)
	chart = None
	if metric and label and result and f.view != STOCK[2]:
		top = grouped(result, [label], [metric])
		top.sort(key=lambda r: abs(r[metric]), reverse=True)
		top = top[:10]
		chart = {
			"data": {
				"labels": [r[label] or "未分配" for r in top],
				"datasets": [{"name": LABELS[metric], "values": [flt(r[metric], 2) for r in top]}],
			},
			"type": "bar",
		}
	message = None
	if page and (len(result) == LEDGER_PAGE_SIZE or page > 1):
		message = f"库存台账第 {page} 页，本页 {len(result)} 行。图表按本页汇总，完整明细可点「下载完整库存 Excel」。"
	if f.view in FIN[-3:]:
		from frappe.utils import escape_html

		status = "已结账 · 正式版本" if result and result[0].get("version") else "未结账 · 当前计算数"
		message = f"{escape_html(f.company)} ｜ {f.from_date} 至 {f.to_date} ｜ {status}"
	return cols, result, message, chart


@frappe.whitelist()
def export_inventory(filters):
	"""Download all authorized ledger detail in chronological order as a typed XLSX."""
	from io import BytesIO

	import xlsxwriter
	from frappe.desk.query_report import get_report_doc

	get_report_doc("Component Trade Reports")
	f = period_filters(frappe.parse_json(filters))
	if f.view != STOCK[0] or f.view not in available_views():
		frappe.throw("当前岗位无权导出所选报表。", frappe.PermissionError)
	if any(f.get(k) for k in DIMS - allowed(f.view)):
		frappe.throw("该筛选条件不适用于库存台账。")
	frappe.permissions.can_export("Stock Ledger Entry", raise_exception=True)
	keys, rows = inventory_data(f)
	keys = keys.split()
	buf = BytesIO()
	with xlsxwriter.Workbook(
		buf, {"constant_memory": True, "strings_to_formulas": False, "strings_to_urls": False}
	) as book:
		sheet = book.add_worksheet("库存台账")
		heading = book.add_format({"bold": True})
		for c, k in enumerate(keys):
			sheet.write_string(0, c, LABELS[k], heading)
		sheet.freeze_panes(1, 0)
		sheet.set_column(0, len(keys) - 1, 22)
		for index, row in enumerate(rows, 1):
			for col, k in enumerate(keys):
				v = row.get(k)
				if v is None:
					continue
				if k in MONEY | NUM:
					sheet.write_number(index, col, flt(v))
				else:
					sheet.write_string(index, col, str(v))
		sheet.autofilter(0, 0, len(rows), len(keys) - 1)
	frappe.response.filename = f"库存台账-{f.from_date}-{f.to_date}.xlsx"
	frappe.response.filecontent = buf.getvalue()
	frappe.response.type = "binary"
