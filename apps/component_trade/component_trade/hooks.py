from component_trade.access import SCOPED as _SCOPED
from component_trade.access import TRADE_ROLES as _TRADE_ROLES
from component_trade.approval import SUPPORTED as _APPROVED_SOURCES
from component_trade.audit import SECURITY_FIELDS as _SECURITY_FIELDS
from component_trade.branding import BRAND_MARK as _BRAND_MARK
from component_trade.branding import BRAND_NAME as _BRAND_NAME
from component_trade.closing import DATES as _PERIOD_DATES
from component_trade.finance import SOURCES as _GL_SOURCES

app_name = "component_trade"
app_title = _BRAND_NAME
app_logo_url = _BRAND_MARK
app_publisher = "Component Trade"
app_description = "电子元器件贸易管理扩展"
required_apps = ["erpnext", "china_finance"]
role_home_page = dict.fromkeys(sorted(_TRADE_ROLES), "desk/component-trade")
boot_session = "component_trade.navigation.add_trade_context"
app_include_js = ["/assets/component_trade/js/trade_desk.js?v=20261211.2"]
doctype_list_js = dict.fromkeys(("Item", "Customer", "Supplier"), "public/js/master_list.js")
doctype_list_js["Request for Quotation"] = "public/js/rfq_list.js"
app_include_css = [
	"/assets/component_trade/css/trade_navigation.css",
	"/assets/component_trade/css/trade_list.css",
	"/assets/component_trade/css/trade_report_filters.css",
]
update_website_context = "component_trade.navigation.resolve_upstream_assets"
after_request = "component_trade.branding.redirect_brand_asset"

before_install = "component_trade.setup.check_existing_part_numbers"
after_install = "component_trade.setup.install_fields"
before_migrate = "component_trade.setup.configure_optional_finance_navigation"
after_migrate = "component_trade.setup.install_fields"
clear_cache = "component_trade.branding.restore_migrated_brand"
after_uninstall = "component_trade.setup.remove_constraints"

doctype_js = {
	"Customer": "public/js/party.js",
	"Supplier": "public/js/party.js",
	"Item": "public/js/item.js",
	"China Reconciliation Statement": "public/js/reconciliation_statement.js",
}
extend_doctype_class = {
	"Sales Order": "component_trade.sales.TradeSalesOrder",
	"Purchase Order": "component_trade.receiving.TradePurchaseOrder",
	"Purchase Invoice Item": "component_trade.receiving.PurchaseInvoiceReceiptRow",
	"Item Manufacturer": "component_trade.items.ComponentPartMixin",
	"Item": "component_trade.master_data.TradeItemNaming",
	"Customer": "component_trade.master_data.TradePartyNaming",
	"Supplier": "component_trade.master_data.TradePartyNaming",
}
doc_events = {
	"*": {
		"before_naming": "component_trade.master_data.set_transaction_series",
		"before_print": "component_trade.access.restrict_print",
	},
	"Company": {"validate": "component_trade.master_data.validate_company_codes"},
	"Customer": {"validate": "component_trade.master_data.validate_party"},
	"Supplier": {"validate": "component_trade.master_data.validate_party"},
	"Territory": {"validate": "component_trade.master_data.validate_dictionary"},
	"Batch": {"before_naming": "component_trade.master_data.set_receipt_batch"},
	"Brand": {
		"validate": [
			"component_trade.items.validate_brand",
			"component_trade.master_data.validate_dictionary",
		],
		"on_trash": "component_trade.items.protect_used_brand",
	},
	"Item Group": {
		"validate": [
			"component_trade.items.validate_group",
			"component_trade.master_data.validate_dictionary",
		]
	},
	"Item": {
		"validate": ["component_trade.items.validate_item", "component_trade.inventory.validate_item"],
		"on_update": "component_trade.items.sync_primary_part",
		"before_rename": "component_trade.items.validate_renamed_code",
	},
	"Item Manufacturer": {
		"before_validate": "component_trade.items.validate_part",
		"on_update": "component_trade.items.sync_primary_brand",
		"on_trash": "component_trade.items.protect_primary_part",
	},
}

permission_query_conditions = dict.fromkeys(sorted(_SCOPED), "component_trade.access.query_condition")
has_permission = dict.fromkeys(sorted(_SCOPED), "component_trade.access.has_scope")
ignore_links_on_delete = ["Component Audit Event"]
_delegation = (
	"component_trade.component_trade.doctype.component_approval_delegation.component_approval_delegation"
)
permission_query_conditions["Component Approval Delegation"] = _delegation + ".query"
has_permission["Component Approval Delegation"] = _delegation + ".permission"
override_whitelisted_methods = {
	"frappe.client.get_value": "component_trade.stock_form_settings.get_value",
	"frappe.client.get_single_value": "component_trade.stock_form_settings.get_single_value",
	"erpnext.stock.get_item_details.get_item_details": "component_trade.access_api.item_details",
	"erpnext.stock.get_item_details.get_valuation_rate": "component_trade.access_api.valuation_rate",
	"frappe.core.doctype.data_import.data_import.download_template": "component_trade.access_api.download_template",
	"frappe.core.doctype.data_export.exporter.export_data": "component_trade.access_api.export_data",
}
doc_events["DocShare"] = {"validate": "component_trade.access.check_share"}
for _dt in ("Customer", "Supplier"):
	doc_events[_dt]["before_validate"] = "component_trade.access.assign_owner"
for _dt in sorted(_SCOPED):
	_events = doc_events.setdefault(_dt, {})
	_previous = _events.get("validate")
	_events["validate"] = ([_previous] if _previous else []) + ["component_trade.access.validate_scope"]
_events = doc_events["Request for Quotation"]
_events["validate"] = list(_events.get("validate", [])) + ["component_trade.rfq_suppliers.validate_rfq_suppliers"]
for _dt in sorted(_SECURITY_FIELDS):
	_events = doc_events.setdefault(_dt, {})
	_previous = _events.get("on_update")
	_events["on_update"] = ([_previous] if _previous else []) + ["component_trade.audit.observe"]
	if _dt in ("User Permission", "Custom DocPerm", "Role Profile"):
		_events["on_trash"] = "component_trade.audit.observe"
for _dt in sorted(
	(_SCOPED - {"Customer", "Supplier", "Warehouse", "Bin", "Stock Ledger Entry", "Serial and Batch Bundle"})
	| {"Payment Entry", "Journal Entry"}
):
	_events = doc_events.setdefault(_dt, {})
	for _event in ("on_update", "on_submit", "on_cancel", "on_update_after_submit"):
		_events[_event] = "component_trade.audit.observe"
	_events["before_cancel"] = "component_trade.audit.require_cancel_reason"
	doctype_js[_dt] = "public/js/controlled_action.js"
for _dt in (
	"Quotation",
	"Sales Order",
	"Sales Invoice",
	"Delivery Note",
	"Supplier Quotation",
	"Purchase Order",
	"Purchase Receipt",
	"Purchase Invoice",
):
	doc_events[_dt]["before_validate"] = "component_trade.master_data.set_trade_taxes"
for _dt in ("Stock Settings", "Item"):
	doc_events[_dt]["before_save"] = "component_trade.audit.check_stock_exception"

doctype_js["Component Approval Request"] = "public/js/approval_request.js"
doctype_js["Component Payment Reversal Request"] = "public/js/payment_reversal_request.js"
permission_query_conditions["Component Payment Reversal Request"] = "component_trade.payment_reversal.query"
has_permission["Component Payment Reversal Request"] = "component_trade.payment_reversal.permission"
permission_query_conditions["Component Approval Request"] = "component_trade.approval.query"
has_permission["Component Approval Request"] = "component_trade.approval.permission"
for _dt in sorted(_APPROVED_SOURCES):
	_events = doc_events.setdefault(_dt, {})
	_events["before_save"] = "component_trade.approval.check_source_write"
	_events["before_submit"] = "component_trade.approval.require_approval"
	doctype_js[_dt] = "public/js/controlled_action.js"
scheduler_events = {"cron": {"*/5 * * * *": ["component_trade.approval.remind_overdue"]}}
scheduler_events["daily"] = [
	"component_trade.inventory.notify_warnings",
	"component_trade.inventory.create_safety_stock_requests",
]
doc_events["Batch"]["before_save"] = "component_trade.inventory.batch_dates"
doc_events["Stock Reservation Entry"] = {"before_submit": "component_trade.inventory.protect_reservation"}
doctype_js["Batch"] = "public/js/batch.js"
doc_events["Purchase Receipt"]["validate"].append("component_trade.receiving.validate_bound_receipt")
doc_events["Purchase Invoice"]["validate"].append("component_trade.receiving.validate_invoice_receipts")
for _dt in ("Purchase Invoice", "Sales Invoice"):
	_previous = doc_events[_dt].get("before_validate", [])
	doc_events[_dt]["before_validate"] = (
		[_previous] if isinstance(_previous, str) else _previous
	) + ["component_trade.purchase_advances.prepare_order_advances"]
for _dt in ("Payment Entry", "Journal Entry", "Purchase Invoice", "Sales Invoice"):
	for _event in ("on_submit", "on_cancel", "on_update_after_submit"):
		_previous = doc_events[_dt].get(_event, [])
		doc_events[_dt][_event] = (
			[_previous] if isinstance(_previous, str) else _previous
		) + ["component_trade.purchase_advances.sync_deferred_invoice_status"]
for _event in ("on_submit", "on_cancel", "on_update_after_submit"):
	_previous = doc_events["Payment Entry"].get(_event, [])
	doc_events["Payment Entry"][_event] = ([_previous] if isinstance(_previous, str) else _previous) + [
		"component_trade.payment_notice.sync_notice_projection_from_payment_entry"
	]
doc_events["Purchase Order"]["validate"].append("component_trade.receiving.apply_quotation")
doc_events["Purchase Order"]["validate"].append("component_trade.receiving.set_pending_quantities")
doc_events["Purchase Order"]["validate"].append("component_trade.purchase_order_state.on_po_validate")
_po_submit_hooks = doc_events["Purchase Order"].get("on_submit", [])
_po_submit_hooks = [_po_submit_hooks] if isinstance(_po_submit_hooks, str) else _po_submit_hooks
doc_events["Purchase Order"]["on_submit"] = [
	*_po_submit_hooks,
	"component_trade.purchase_order_state.on_po_submit",
]
_po_cancel_hooks = doc_events["Purchase Order"].get("on_cancel", [])
_po_cancel_hooks = [_po_cancel_hooks] if isinstance(_po_cancel_hooks, str) else _po_cancel_hooks
doc_events["Purchase Order"]["on_cancel"] = [
	*_po_cancel_hooks,
	"component_trade.purchase_order_state.on_po_cancel",
]
for _event in ("on_submit", "on_cancel"):
	_previous = doc_events["Purchase Receipt"].get(_event, [])
	doc_events["Purchase Receipt"][_event] = ([_previous] if isinstance(_previous, str) else _previous) + [
		"component_trade.receiving.sync_pending_quantities",
		"component_trade.purchase_order_state.on_receipt_change",
	]
doc_events["Purchase Order"]["before_submit"] = [
	"component_trade.approval.require_approval",
	"component_trade.receiving.validate_order_review",
]
doc_events["Purchase Receipt"]["before_validate"] = [
	"component_trade.master_data.set_trade_taxes",
	"component_trade.receiving.clear_unused_rejection_warehouse",
]
doc_events["Purchase Order"]["before_cancel"] = [
	"component_trade.audit.require_cancel_reason",
	"component_trade.receiving.check_order_cancel",
]
doctype_js["Component Goods Arrival"] = ["public/js/goods_arrival.js", "public/js/controlled_action.js"]
doctype_js["China Accounting Voucher"] = "public/js/voucher.js"
extend_doctype_class["China Accounting Voucher"] = "component_trade.finance.TradeCancellationVoucher"
doc_events["China Accounting Voucher"] = {
	"validate": "component_trade.finance.protect_draft",
	"before_submit": "component_trade.finance.protect_draft",
	"on_trash": "component_trade.finance.protect_draft",
}
for _dt in sorted(_GL_SOURCES):
	extend_doctype_class[_dt] = "component_trade.finance.DeferredPosting"
	_events = doc_events.setdefault(_dt, {})
	for _event, _method in (
		("before_submit", "component_trade.finance.stamp"),
		("before_cancel", "component_trade.finance.check_cancel"),
	):
		_previous = _events.get(_event, [])
		_events[_event] = ([_previous] if isinstance(_previous, str) else _previous) + [_method]
	_previous = _events.get("on_cancel", [])
	_events["on_cancel"] = ([_previous] if isinstance(_previous, str) else _previous) + [
		"component_trade.finance.void_unposted_reversal"
	]
for _dt in (
	"Purchase Receipt",
	"Delivery Note",
	"Stock Entry",
	"Stock Reconciliation",
	"Sales Invoice",
	"Purchase Invoice",
):
	doc_events[_dt]["before_submit"].append("component_trade.inventory.protect_movement")
for _dt in ("Sales Order", "Quotation"):
	doc_events[_dt]["validate"].append("component_trade.sales.check_sales")
	doc_events[_dt]["before_submit"] = [
		"component_trade.approval.require_approval",
		"component_trade.sales.require_exception",
	]
doc_events["Delivery Note"]["before_submit"].append("component_trade.sales.check_selected_batch")
doc_events["Payment Entry"]["before_submit"].append("component_trade.settlement.check_allocations")
doc_events["Payment Request"] = {
	"before_validate": "component_trade.settlement.configure_payment_request_email",
	"after_insert": "component_trade.draft_alerts.notify_payment_request",
	"on_submit": "component_trade.payment_notice.sync_notice_projection_from_request",
	"on_cancel": "component_trade.payment_notice.sync_notice_projection_from_request",
}
doctype_js["Sales Invoice"] = ["public/js/controlled_action.js", "public/js/payment_notice.js"]
doctype_js["Payment Request"] = "public/js/payment_notice.js"
doctype_js["Payment Entry"] = ["public/js/controlled_action.js", "public/js/payment_entry.js"]
doctype_js["User"] = "public/js/user.js"
doc_events["Component Expense Request"]["before_cancel"] = "component_trade.audit.require_cancel_reason"
doc_events["Component Expense Request"]["on_submit"] = "component_trade.audit.observe"
doc_events["China Tax Invoice Request"] = {"validate": "component_trade.tax.prepare_request"}
doc_events["China Tax Invoice"] = {
	"before_validate": "component_trade.tax.map_tax_rows",
	"validate": "component_trade.tax.check_tax",
	"before_cancel": "component_trade.tax.void_check",
}
doctype_js["China Tax Invoice"] = "public/js/tax_invoice.js"
extend_doctype_class["China Closing Run"] = "component_trade.closing.TradeClosingRun"
extend_doctype_class["China Reconciliation Statement"] = (
	"component_trade.closing.TradeReconciliationStatement"
)
extend_doctype_class["China Reconciliation Scope"] = "component_trade.closing.TradeReconciliationScope"
extend_doctype_class["Period Closing Voucher"] = "component_trade.closing.TradePeriodClosing"
override_whitelisted_methods["china_finance.services.closing.reopen_closing"] = (
	"component_trade.closing.reopen_native"
)
doctype_js["Issue"] = "public/js/quality_issue.js"
doctype_js["Component Factory Claim"] = ["public/js/claim.js", "public/js/controlled_action.js"]
doctype_js["Component Claim Settlement"] = "public/js/controlled_action.js"
doc_events["Issue"] = {"validate": "component_trade.quality.validate_issue"}
permission_query_conditions["Issue"] = "component_trade.quality.issue_query"
has_permission["Issue"] = "component_trade.quality.issue_perm"
for _dt in ("Component Factory Claim", "Component Claim Settlement"):
	doc_events[_dt] = {
		"before_cancel": "component_trade.audit.require_cancel_reason",
		"on_cancel": "component_trade.audit.observe",
	}
doc_events["Component Claim Settlement"]["on_cancel"] = [
	"component_trade.quality.refresh_claim",
	"component_trade.audit.observe",
]
doctype_js["Component Month Close"] = "public/js/month_close.js"
doc_events["Component Customs Declaration"] = {"on_submit": "component_trade.audit.observe"}
doctype_js["Component Customs Declaration"] = "public/js/customs.js"
extend_doctype_class["Landed Cost Voucher"] = "component_trade.customs.TradeLandedCost"
extend_doctype_class["Repost Item Valuation"] = "component_trade.customs.TradeRepostItemValuation"
doc_events.setdefault("Landed Cost Voucher", {})["before_cancel"] = "component_trade.customs.protect_child"
doc_events["Journal Entry"]["before_cancel"].append("component_trade.customs.protect_child")
for _dt in sorted(_PERIOD_DATES):
	_events = doc_events.setdefault(_dt, {})
	for _event in ("before_validate", "before_submit", "before_cancel", "before_update_after_submit"):
		_prev = _events.get(_event, [])
		_events[_event] = ([_prev] if isinstance(_prev, str) else _prev) + [
			"component_trade.closing.guard_period"
		]
for _dt in (
	"Item Price",
	"Budget",
	"Component Approval Rule",
	"Component Month Close",
	"Company",
	"Component Expense Request",
	"Component Customs Declaration",
	"Component Factory Claim",
	"Component Claim Settlement",
	"China Tax Invoice",
	"China Tax Invoice Request",
):
	_events = doc_events.setdefault(_dt, {})
	for _event in ("on_update", "on_update_after_submit"):
		_prev = _events.get(_event, [])
		_events[_event] = ([_prev] if isinstance(_prev, str) else _prev) + ["component_trade.audit.observe"]
