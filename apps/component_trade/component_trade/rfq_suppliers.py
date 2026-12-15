import json

import frappe
from frappe import _


def _item_codes(value):
	if isinstance(value, str):
		try:
			value = json.loads(value)
		except ValueError:
			value = [value]
	return sorted({item for item in (value or []) if item})


def supplier_map(item_codes):
	items = _item_codes(item_codes)
	result = {item: set() for item in items}
	if not items:
		return result
	for row in frappe.get_all(
		"Item Supplier",
		filters={"parent": ["in", items], "parenttype": "Item"},
		fields=["parent", "supplier"],
	):
		if row.supplier:
			result[row.parent].add(row.supplier)
	return result


@frappe.whitelist()
@frappe.validate_and_sanitize_search_inputs
def linked_supplier_query(doctype, txt, searchfield, start, page_len, filters):
	items = _item_codes((filters or {}).get("item_codes"))
	allowed = sorted(set().union(*supplier_map(items).values())) if items else []
	if not allowed:
		return []
	rows = frappe.get_list(
		"Supplier",
		fields=["name", "supplier_name"],
		filters={"name": ["in", allowed], "disabled": 0},
		or_filters={"name": ["like", f"%{txt}%"], "supplier_name": ["like", f"%{txt}%"]},
		order_by="supplier_name, name",
		start=start,
		page_length=page_len,
	)
	return [[row.name, row.supplier_name] for row in rows]


@frappe.whitelist()
def linked_suppliers(item_codes):
	mapping = supplier_map(item_codes)
	return {
		"suppliers": sorted(set().union(*mapping.values())) if mapping else [],
		"missing_items": [item for item, suppliers in mapping.items() if not suppliers],
	}


def validate_rfq_suppliers(doc, method=None):
	items = sorted({row.item_code for row in doc.items if row.item_code})
	if not items:
		return
	mapping = supplier_map(items)
	missing = [item for item, suppliers in mapping.items() if not suppliers]
	if missing:
		frappe.throw(_("以下物料尚未维护供应商：{0}").format("、".join(missing)))
	allowed = set().union(*mapping.values())
	invalid = sorted({row.supplier for row in doc.suppliers if row.supplier and row.supplier not in allowed})
	if invalid:
		frappe.throw(_("以下供应商未关联当前询价物料：{0}").format("、".join(invalid)))
