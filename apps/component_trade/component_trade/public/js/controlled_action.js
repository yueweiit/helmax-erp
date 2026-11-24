if (!frappe.component_trade_cancel_registered) {
	frappe.component_trade_cancel_registered = true;
	frappe.ui.form.on("Stock Entry", {
		setup(frm) {
			// ERPNext also offers to load a manufacturing BOM after selecting a transfer.
			// The trade form takes its item rows from stock and purchasing documents.
			frm.events.show_bom_custom_button = (form) =>
				form.remove_custom_button(__("Bill of Materials"), __("Get Items From"));
		},
		refresh(frm) {
			if (!frm.is_new()) return;
			frm.set_query("stock_entry_type", () => ({
				filters: { purpose: ["in", ["Material Transfer", "Material Issue", "Material Receipt", "Repack"]] },
			}));
		},
	});
	frappe.ui.form.on("Sales Order", {
		setup(frm) {
			// The ERPNext controller creates its grouped actions after ordinary refresh handlers.
			const previous = frm.cscript.custom_refresh;
			frm.cscript.custom_refresh = function (...args) {
				const result = previous?.apply(this, args);
				for (const action of ["Work Order", "Production Plan", "Request for Raw Materials", "Project"]) {
					frm.remove_custom_button(__(action), __("Create"));
				}
				return result;
			};
		},
	});
	for (const doctype of [
		"Quotation",
		"Sales Order",
		"Purchase Order",
		"Request for Quotation",
		"Supplier Quotation",
		"Purchase Receipt",
		"Delivery Note",
		"Sales Invoice",
		"Purchase Invoice",
		"Payment Entry",
		"Journal Entry",
		"Stock Entry",
		"Stock Reconciliation",
		"Pick List",
		"Component Expense Request",
		"Component Goods Arrival",
		"Component Factory Claim",
		"Component Claim Settlement",
	]) {
		frappe.ui.form.on(doctype, {
			async refresh(frm) {
				if (
					frm.doctype === "Sales Invoice" &&
					frm.doc.docstatus === 1 &&
					!frm.doc.is_return &&
					frappe.model.can_create("China Tax Invoice Request")
				) {
					frm.add_custom_button(__("分次开票申请"), () =>
						frappe.prompt(
							{
								fieldname: "ratio",
								fieldtype: "Percent",
								label: __("本次占剩余额度比例"),
								default: 100,
								reqd: 1,
							},
							async ({ ratio }) => {
								const { message } = await frappe.call({
									method: "component_trade.tax.part_request",
									args: { sales_invoice: frm.docname, ratio },
									freeze: true,
								});
								frappe.set_route("Form", "China Tax Invoice Request", message);
							}
						)
					);
				}
				if (
					["Sales Invoice", "Purchase Invoice"].includes(frm.doctype) &&
					frm.doc.docstatus === 1 &&
					frappe.model.can_read("Payment Ledger Entry")
				) {
					frm.add_custom_button(__("逐笔核销"), () =>
						frappe.set_route("query-report", "Component Settlement Ledger", {
							source_type: frm.doctype,
							source_name: frm.docname,
						})
					);
				}
				if (frm.doctype === "Sales Order" && !frm.is_new()) {
					frm.add_custom_button(__("履约与补货"), () =>
						frappe.set_route("query-report", "Component Sales Fulfilment", {
							sales_order: frm.docname,
						})
					);
				}
				if (
					frm.doctype === "Sales Order" &&
					frm.doc.docstatus === 1 &&
					frm.perm[0]?.write &&
					!["Closed", "Cancelled", "On Hold"].includes(frm.doc.status)
				) {
					frm.add_custom_button(__("按缺口补货"), async () => {
						const { message } = await frappe.call({
							method: "component_trade.sales.shortage_request",
							args: { name: frm.docname },
							freeze: true,
						});
						if (message) frappe.set_route("Form", "Material Request", message);
						else frappe.show_alert(__("当前无需补货"));
					});
				}
				if (
					frm.doc.custom_component_defer_gl &&
					frm.doc.docstatus === 1 &&
					frappe.model.can_read("China Accounting Voucher")
				) {
					frm.add_custom_button(__("财务凭证"), async () => {
						const { message } = await frappe.db.get_value(
							"China Accounting Voucher",
							{ source_key: "Posting|" + frm.doctype + "|" + frm.docname },
							"name"
						);
						if (message?.name)
							frappe.set_route("Form", "China Accounting Voucher", message.name);
					});
				}
				if (
					frm.doctype === "Purchase Order" &&
					frm.doc.docstatus === 1 &&
					!["Closed", "On Hold", "Cancelled"].includes(frm.doc.status) &&
					frappe.model.can_create("Component Goods Arrival")
				) {
					frm.add_custom_button(__("到货通知"), () =>
						frappe.new_doc("Component Goods Arrival", { purchase_order: frm.docname })
					);
					frm.add_custom_button(__("到货台账"), () =>
						frappe.set_route("query-report", "Component Receiving Ledger", {
							purchase_order: frm.docname,
						})
					);
					if (frm.perm[0]?.write) {
						frm.add_custom_button(__("关闭剩余数量"), () =>
							frappe.prompt(
								[
									{
										fieldname: "responsible",
										fieldtype: "Data",
										label: __("责任方"),
										reqd: 1,
									},
									{
										fieldname: "reason",
										fieldtype: "Small Text",
										label: __("处置说明"),
										reqd: 1,
									},
								],
								async (values) => {
									await frappe.call({
										method: "component_trade.receiving.close_remaining",
										args: { name: frm.docname, ...values },
										freeze: true,
									});
									await frm.reload_doc();
								},
								__("关闭采购余量")
							)
						);
					}
				}
				if (
					!frm.is_new() &&
					[
						"Purchase Order",
						"Sales Order",
						"Quotation",
						"Purchase Receipt",
						"Delivery Note",
						"Stock Entry",
						"Stock Reconciliation",
						"Pick List",
						"Payment Entry",
						"Journal Entry",
						"Component Expense Request",
					].includes(frm.doctype)
				) {
					const { message: info } = await frappe.call(
						"component_trade.approval.status_for",
						{ doctype: frm.doctype, name: frm.docname }
					);
					if (info?.request)
						frm.add_custom_button(__("审批记录"), () =>
							frappe.set_route(
								"Form",
								"Component Approval Request",
								info.request.name
							)
						);
					if (info?.can_start)
						frm.add_custom_button(__("发起审批"), async () => {
							const { message: name } = await frappe.call({
								method: "component_trade.approval.start",
								args: { doctype: frm.doctype, name: frm.docname },
								freeze: true,
							});
							frappe.set_route("Form", "Component Approval Request", name);
						});
				}
				if (!frm.is_new() && frappe.model.can_read("Component Audit Event")) {
					frm.add_custom_button(__("审计记录"), () =>
						frappe.set_route("List", "Component Audit Event", {
							reference_type: frm.doctype,
							reference_name: frm.docname,
						})
					);
				}
				if (frm.doc.docstatus !== 1 || !frm.perm[0]?.cancel) return;
				frm.add_custom_button(__("撤销并说明"), () => {
					frappe.prompt(
						{
							fieldtype: "Small Text",
							fieldname: "reason",
							label: __("撤销原因"),
							reqd: 1,
						},
						async ({ reason }) => {
							await frappe.call({
								method: "component_trade.audit.cancel_with_reason",
								args: { doctype: frm.doctype, name: frm.docname, reason },
								freeze: true,
							});
							await frm.reload_doc();
						},
						__("撤销审核"),
						__("确认撤销")
					);
				});
			},
		});
	}
}
