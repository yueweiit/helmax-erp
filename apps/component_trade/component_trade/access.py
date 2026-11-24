import frappe
from frappe.core.doctype.user_permission.user_permission import get_user_permissions

SALES = "元器件销售员"
SALES_MANAGER = "元器件销售经理"
BUYING = "元器件采购员"
STOCK = "元器件仓管员"
FINANCE = "元器件财务"
ADMIN = "元器件管理员"
TRADE_ROLES = {SALES, SALES_MANAGER, BUYING, STOCK, FINANCE, ADMIN}
FULL_ACCESS = {FINANCE, ADMIN, "System Manager"}

CUSTOMER_SOURCE = {"Quotation": "quotation_to", "Opportunity": "opportunity_from"}
SELLING_PARTY = {
	"Opportunity": "party_name",
	"Customer": "name",
	"Quotation": "party_name",
	"Sales Order": "customer",
	"Delivery Note": "customer",
	"Sales Invoice": "customer",
	"Pick List": "customer",
}
BUYING_PARTY = {
	"Component Factory Claim": "supplier",
	"Component Goods Arrival": "supplier",
	"Supplier": "name",
	"Supplier Quotation": "supplier",
	"Purchase Order": "supplier",
	"Purchase Receipt": "supplier",
	"Purchase Invoice": "supplier",
}
# Warehouse fields on both the header and every line must stay in scope.
WAREHOUSES = {
	"Sales Order": (("set_warehouse",), "items", ("warehouse",)),
	"Serial and Batch Bundle": (("warehouse",), None, ()),
	"Component Goods Arrival": ((), "lines", ("warehouse",)),
	"Warehouse": (("name",), None, ()),
	"Bin": (("warehouse",), None, ()),
	"Stock Ledger Entry": (("warehouse",), None, ()),
	"Purchase Receipt": (
		("set_warehouse", "rejected_warehouse"),
		"items",
		("warehouse", "rejected_warehouse"),
	),
	"Delivery Note": (("set_warehouse",), "items", ("warehouse",)),
	"Stock Entry": (("from_warehouse", "to_warehouse"), "items", ("s_warehouse", "t_warehouse")),
	"Stock Reconciliation": (("set_warehouse",), "items", ("warehouse",)),
	"Pick List": ((), "locations", ("warehouse",)),
}
SCOPED = (
	set(SELLING_PARTY) | set(BUYING_PARTY) | set(WAREHOUSES) | {"Request for Quotation", "Material Request"}
)


def active_roles(user):
	if user in ("Administrator", "Guest"):
		return set()
	roles = set(frappe.get_roles(user))
	return set() if roles & FULL_ACCESS else roles & TRADE_ROLES


def owner_condition(master, roles, user):
	conditions = []
	if (master == "Customer" and SALES in roles) or (master == "Supplier" and BUYING in roles):
		conditions.append("custom_component_owner = " + frappe.db.escape(user))
	if master == "Customer" and SALES_MANAGER in roles:
		departments = frappe.get_all(
			"Employee", filters={"user_id": user, "status": "Active"}, pluck="department"
		)
		departments = [frappe.db.escape(d) for d in departments if d]
		conditions.append(
			"custom_component_department IN (" + ",".join(departments) + ")" if departments else "0=1"
		)
	return " OR ".join(conditions)


def allowed_warehouses(user, doctype):
	return {
		p.doc
		for p in get_user_permissions(user).get("Warehouse", [])
		if not p.applicable_for or p.applicable_for == doctype
	}


def child_scope(doctype, tablefield, columns, allowed_sql):
	child = frappe.get_meta(doctype).get_field(tablefield).options
	base = f"FROM `tab{child}` AS line WHERE line.parent=`tab{doctype}`.name AND line.parenttype='{doctype}'"
	in_scope = " OR ".join(f"line.`{f}` IN ({allowed_sql})" for f in columns)
	out_scope = " OR ".join(
		f"(COALESCE(line.`{f}`, '') != '' AND line.`{f}` NOT IN ({allowed_sql}))" for f in columns
	)
	return f"EXISTS (SELECT 1 {base} AND ({in_scope}))", f"NOT EXISTS (SELECT 1 {base} AND ({out_scope}))"


def query_condition(user=None, doctype=None):
	user = user or frappe.session.user
	roles = active_roles(user)
	if not roles or doctype not in SCOPED:
		return ""
	table = f"`tab{doctype}`"
	conditions = []
	for master, mapping in (("Customer", SELLING_PARTY), ("Supplier", BUYING_PARTY)):
		if doctype in mapping and (scope := owner_condition(master, roles, user)):
			conditions.append(
				f"{table}.`{mapping[doctype]}` IN (SELECT name FROM `tab{master}` WHERE {scope})"
			)
			if doctype in CUSTOMER_SOURCE:
				conditions.append(f"{table}.{CUSTOMER_SOURCE[doctype]}='Customer'")
	if doctype == "Request for Quotation" and BUYING in roles:
		allowed = "SELECT name FROM `tabSupplier` WHERE " + owner_condition("Supplier", roles, user)
		conditions.extend(child_scope(doctype, "suppliers", ("supplier",), allowed))
	if doctype == "Material Request" and (SALES in roles or SALES_MANAGER in roles):
		allowed = (
			"SELECT name FROM `tabSales Order` WHERE customer IN (SELECT name FROM `tabCustomer` WHERE "
			+ owner_condition("Customer", roles, user)
			+ ")"
		)
		conditions.extend(child_scope(doctype, "items", ("sales_order",), allowed))
		conditions.append(
			"NOT EXISTS (SELECT 1 FROM `tabMaterial Request Item` m WHERE m.parent=`tabMaterial Request`.name AND COALESCE(m.sales_order,'')='')"
		)
	if STOCK in roles and doctype == "Customer":
		order_scope = query_condition(user, "Sales Order")
		conditions.append(
			f"EXISTS (SELECT 1 FROM `tabSales Order` WHERE `tabSales Order`.docstatus=1 AND `tabSales Order`.customer={table}.name AND {order_scope})"
		)
	if STOCK in roles and doctype in WAREHOUSES:
		warehouses = allowed_warehouses(user, doctype)
		if not warehouses:
			return "0=1"
		allowed = ", ".join(frappe.db.escape(w) for w in warehouses)
		header, tablefield, cols = WAREHOUSES[doctype]
		header = [f for f in header if f == "name" or frappe.get_meta(doctype).has_field(f)]
		present = [f"{table}.`{f}` IN ({allowed})" for f in header]
		conditions.extend(f"(COALESCE({table}.`{f}`,'')='' OR {table}.`{f}` IN ({allowed}))" for f in header)
		if tablefield:
			some, every = child_scope(doctype, tablefield, cols, allowed)
			present.append(some)
			conditions.append(every)
		conditions.append("(" + " OR ".join(present) + ")")
	return " AND ".join(f"({p})" for p in conditions)


def has_scope(doc, user=None, ptype="read", **kwargs):
	user = user or frappe.session.user
	if doc.is_new():
		return True
	clause = query_condition(user, doc.doctype)
	return not clause or bool(
		frappe.db.sql(f"SELECT 1 FROM `tab{doc.doctype}` WHERE name=%s AND {clause}", doc.name)
	)


def assign_owner(doc, method=None):
	user = frappe.session.user
	roles = active_roles(user)
	key_role = SALES if doc.doctype == "Customer" else BUYING
	if doc.is_new() and key_role in roles and not doc.get("custom_component_owner"):
		doc.custom_component_owner = user
	if (
		doc.is_new()
		or doc.has_value_changed("custom_component_owner")
		or doc.has_value_changed("custom_component_department")
	):
		doc.custom_component_department = None
		if not doc.get("custom_component_owner"):
			return
		filters = {"user_id": doc.custom_component_owner, "status": "Active"}
		if doc.get("custom_component_company"):
			filters["company"] = doc.custom_component_company
		department = frappe.db.get_value("Employee", filters, "department")
		doc.custom_component_department = department


def validate_scope(doc, method=None):
	user = frappe.session.user
	roles = active_roles(user)
	if not roles:
		return
	if doc.doctype == "Pick List" and roles.intersection({SALES, SALES_MANAGER}):
		if doc.purpose != "Delivery" or not doc.locations:
			frappe.throw("请选择已确认的销售订单发起拣货。", frappe.PermissionError)
		for line in doc.locations:
			if not line.sales_order or not frappe.has_permission("Sales Order", "read", doc=line.sales_order):
				frappe.throw("发货申请只能引用本人有权处理的销售行。", frappe.PermissionError)
			order = frappe.get_cached_doc("Sales Order", line.sales_order)
			if order.customer != doc.customer or order.company != doc.company or order.docstatus != 1:
				frappe.throw("发货客户、公司及订单状态须与销售订单一致。")
			source = next((r for r in order.items if r.name == line.sales_order_item), None)
			packed = any(
				r.name == line.product_bundle_item
				and r.parent_detail_docname == line.sales_order_item
				and r.item_code == line.item_code
				for r in order.packed_items
			)
			if not source or (source.item_code != line.item_code and not packed):
				frappe.throw("发货申请行与原订单物料不符。")
	if doc.doctype == "Material Request" and (SALES in roles or SALES_MANAGER in roles):
		if doc.material_request_type != "Purchase" or any(
			not r.sales_order or not frappe.has_permission("Sales Order", "read", doc=r.sales_order)
			for r in doc.items
		):
			frappe.throw("只能按本人有权处理的销售行发起采购申请。", frappe.PermissionError)
	for master, mapping in (("Customer", SELLING_PARTY), ("Supplier", BUYING_PARTY)):
		if doc.doctype not in mapping or not (scope := owner_condition(master, roles, user)):
			continue
		if doc.doctype == master:
			owns = (
				doc.get("custom_component_owner") == user
				and (SALES if master == "Customer" else BUYING) in roles
			)
			manager = (
				master == "Customer"
				and SALES_MANAGER in roles
				and bool(doc.get("custom_component_department"))
				and frappe.db.exists(
					"Employee",
					{"user_id": user, "status": "Active", "department": doc.custom_component_department},
				)
			)
			allowed = owns or manager
		else:
			party = doc.get(mapping[doc.doctype])
			allowed = (
				bool(frappe.db.sql(f"SELECT 1 FROM `tab{master}` WHERE name=%s AND ({scope})", party))
				if party
				else False
			)
		if not allowed or (
			doc.doctype in CUSTOMER_SOURCE and doc.get(CUSTOMER_SOURCE[doc.doctype]) != "Customer"
		):
			frappe.throw("该往来单位不在当前岗位的授权范围。", frappe.PermissionError)
	if BUYING in roles and doc.doctype == "Request for Quotation":
		names = {r.supplier for r in doc.suppliers}
		owned = frappe.get_all(
			"Supplier", filters={"custom_component_owner": user, "name": ["in", list(names)]}, pluck="name"
		)
		if not names or names != set(owned):
			frappe.throw("询价涉及未获授权的供应商。", frappe.PermissionError)
	if STOCK in roles and doc.doctype in WAREHOUSES:
		header, tablefield, fields = WAREHOUSES[doc.doctype]
		names = {doc.get(f) for f in header if doc.get(f)}
		for row in (doc.get(tablefield) or []) if tablefield else ():
			names.update(row.get(f) for f in fields if row.get(f))
		if not names or not names.issubset(allowed_warehouses(user, doc.doctype)):
			frappe.throw("单据包含未获授权的仓库。", frappe.PermissionError)


def check_share(doc, method=None):
	if doc.share_doctype in SCOPED and (doc.everyone or active_roles(doc.user)):
		frappe.throw("本单据由负责人、部门或仓库授权。请在对应主档维护访问范围。", frappe.PermissionError)


def restrict_print(doc, method=None, settings=None):
	if active_roles(frappe.session.user):
		doc.apply_fieldlevel_read_permissions()
