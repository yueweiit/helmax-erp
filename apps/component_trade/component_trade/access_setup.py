import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.permissions import setup_custom_perms

from component_trade.access import ADMIN, BUYING, FINANCE, SALES, SALES_MANAGER, STOCK
from component_trade.master_data import field

VIEW = "read select report print export"
EDIT = VIEW + " create write"
POST = EDIT + " submit"
MANAGE = POST + " cancel amend"
PROFILE_ROLES = {
	SALES: [],
	SALES_MANAGER: [],
	BUYING: [],
	STOCK: [],
	FINANCE: ["Accounts Manager", "China Finance User", "China Finance Auditor"],
	ADMIN: ["System Manager"],
}
BUY_DOCS = ("Supplier Quotation", "Purchase Order", "Request for Quotation")
SALES_DOCS = ("Opportunity", "Quotation", "Sales Order")
STOCK_DOCS = ("Purchase Receipt", "Delivery Note", "Stock Entry", "Pick List", "Stock Reconciliation")
COST_FIELDS = {
	"Serial and Batch Bundle": ("avg_rate", "total_amount"),
	"Serial and Batch Entry": ("incoming_rate", "stock_value_difference"),
	"Item": ("valuation_rate", "last_purchase_rate", "standard_rate"),
	"Bin": ("valuation_rate", "stock_value"),
	"Quotation Item": ("valuation_rate", "gross_profit"),
	"Sales Order Item": ("valuation_rate", "gross_profit"),
	"Delivery Note Item": ("incoming_rate",),
	"Sales Invoice Item": ("incoming_rate",),
	"Stock Ledger Entry": (
		"incoming_rate",
		"valuation_rate",
		"stock_value",
		"stock_value_difference",
		"outgoing_rate",
		"stock_queue",
	),
	"Stock Entry": (
		"total_outgoing_value",
		"total_incoming_value",
		"value_difference",
		"total_additional_costs",
	),
	"Stock Entry Detail": ("basic_rate", "basic_amount", "valuation_rate", "amount", "additional_cost"),
	"Stock Reconciliation Item": (
		"current_valuation_rate",
		"valuation_rate",
		"amount",
		"current_amount",
		"amount_difference",
	),
	"Purchase Receipt Item": (
		"valuation_rate",
		"rate",
		"base_rate",
		"amount",
		"base_amount",
		"net_amount",
		"base_net_amount",
		"net_rate",
		"base_net_rate",
		"price_list_rate",
		"base_price_list_rate",
	),
}
COST_ROLES = (SALES_MANAGER, FINANCE, ADMIN, "Accounts Manager", "Stock Manager", "System Manager")
# Purchase prices are required for the buyer to issue orders. Stock valuation and margins stay restricted.
PURCHASE_ROLES = (*COST_ROLES, BUYING, "Purchase Manager", "Purchase User")


def access_fields():
	records = {
		dt: [
			field("owner", "Link", "业务负责人", "custom_component_company", options="User", search_index=1),
			field(
				"department",
				"Link",
				"业务部门",
				"custom_component_owner",
				options="Department",
				read_only=1,
				search_index=1,
			),
		]
		for dt in ("Customer", "Supplier")
	}
	for dt in (
		*SALES_DOCS,
		*BUY_DOCS,
		*STOCK_DOCS,
		"Payment Entry",
		"Journal Entry",
		"Purchase Invoice",
		"Sales Invoice",
		"User Permission",
		"Stock Settings",
		"Role Profile",
		"Item",
	):
		meta = frappe.get_meta(dt)
		anchor = next(
			(
				key
				for key in ("remarks", "company", "user", "role_profile", "allow_negative_stock", "item_name")
				if meta.has_field(key)
			),
			None,
		)
		records.setdefault(dt, []).append(
			field("change_reason", "Small Text", "本次操作说明", anchor, no_copy=1, allow_on_submit=1)
		)
	return records


def grant(doctype, role, rights, level=0):
	setup_custom_perms(doctype)
	filters = {"parent": doctype, "role": role, "permlevel": level, "if_owner": 0}
	if frappe.db.exists("Custom DocPerm", filters):
		return
	values = dict.fromkeys(rights.split(), 1)
	frappe.get_doc(
		{
			"doctype": "Custom DocPerm",
			"parenttype": "DocType",
			"parentfield": "permissions",
			**filters,
			**values,
		}
	).insert(ignore_permissions=True)


def install_access():
	for role, extra in PROFILE_ROLES.items():
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert()
		if not frappe.db.exists("Role Profile", role):
			frappe.get_doc(
				{
					"doctype": "Role Profile",
					"role_profile": role,
					"roles": [{"role": r} for r in [role, *extra]],
				}
			).insert()
		for dt in (
			"Item",
			"Item Group",
			"Brand",
			"Manufacturer",
			"Item Manufacturer",
			"Item Alternative",
			"Component Alternative Group",
			"UOM",
			"Territory",
			"Company",
			"Price List",
			"Currency",
			"Department",
			"Payment Terms Template",
			"Customer Group",
			"Supplier Group",
		):
			grant(dt, role, EDIT if role == ADMIN else VIEW)
	for role, groups in {
		SALES: [
			(("Material Request",), EDIT),
			(("Customer", *SALES_DOCS), EDIT),
			(("Pick List",), EDIT),
			(("Delivery Note", "Sales Invoice", "Warehouse", "Bin"), VIEW),
		],
		SALES_MANAGER: [
			(("Material Request",), EDIT),
			(("Customer",), EDIT),
			(SALES_DOCS, MANAGE),
			(("Pick List",), EDIT),
			(("Delivery Note", "Sales Invoice", "Warehouse", "Bin"), VIEW),
		],
		BUYING: [
			(("Material Request",), POST),
			(("Supplier",), EDIT),
			(BUY_DOCS, POST),
			(("Purchase Receipt", "Purchase Invoice", "Warehouse", "Bin"), VIEW),
		],
		STOCK: [
			(("Stock Entry Type",), "read select"),
			(("Customer", "Sales Order"), "read select"),
			(("Serial and Batch Bundle",), MANAGE),
			(STOCK_DOCS, POST),
			(("Warehouse", "Bin", "Stock Ledger Entry"), VIEW),
			(("Batch",), EDIT),
		],
		FINANCE: [
			(("Customer", "Supplier", "Warehouse", "Bin", *SALES_DOCS, *BUY_DOCS, *STOCK_DOCS), VIEW),
			(("Bank Reconciliation Tool",), "read"),
		],
		ADMIN: [
			(("Customer", "Supplier", "Warehouse", "Batch"), EDIT),
			((*SALES_DOCS, *BUY_DOCS, *STOCK_DOCS), MANAGE),
		],
	}.items():
		for doctypes, rights in groups:
			for dt in doctypes:
				grant(dt, role, rights)
	for dt, names in COST_FIELDS.items():
		for f in names:
			df = frappe.get_meta(dt).get_field(f)
			if df and df.permlevel != 5:
				setter = make_property_setter(dt, f, "permlevel", "5", "Int")
				setter.db_set("module", "Component Trade")
		parent = dt.removesuffix(" Item") if dt.endswith(" Item") else dt
		if dt == "Stock Entry Detail":
			parent = "Stock Entry"
		if dt == "Serial and Batch Entry":
			parent = "Serial and Batch Bundle"
		for role in PURCHASE_ROLES if dt == "Purchase Receipt Item" else COST_ROLES:
			grant(parent, role, "read write", 5)
	frappe.clear_cache()
