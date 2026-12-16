function install_pick_list_shortage_action() {
	if (frappe.component_trade_pick_list_shortage_action_installed) return;
	frappe.component_trade_pick_list_shortage_action_installed = true;

	window.component_trade_actions = window.component_trade_actions || {};
	window.component_trade_actions.create_purchase_request_from_pick_list = async function () {
		const frm = cur_frm;
		if (frm?.doctype !== "Pick List" || frm.doc.purpose !== "Delivery") return;

		frappe.hide_msgprint();
		const linked_orders = [...new Set((frm.doc.locations || []).map((row) => row.sales_order).filter(Boolean))];
		const create_request = async (sales_order) => {
			const { message } = await frappe.call({
				method: "component_trade.sales.shortage_request",
				args: { name: sales_order },
				freeze: true,
				freeze_message: __("正在按缺货数量生成采购申请..."),
			});
			if (message) frappe.set_route("Form", "Material Request", message);
			else frappe.show_alert(__("该销售订单当前无需补货"));
		};

		if (linked_orders.length === 1) return create_request(linked_orders[0]);

		const dialog = new frappe.ui.Dialog({
			title: __("发起采购申请"),
			fields: [
				{
					fieldname: "sales_order",
					fieldtype: "Link",
					options: "Sales Order",
					label: __("来源销售订单"),
					reqd: 1,
				},
			],
			primary_action_label: __("生成采购申请"),
			primary_action: async ({ sales_order }) => {
				dialog.hide();
				await create_request(sales_order);
			},
		});
		dialog.fields_dict.sales_order.get_query = () => {
			const filters = { company: frm.doc.company, docstatus: 1, status: ["not in", ["Closed", "Cancelled", "On Hold"]] };
			if (frm.doc.customer) filters.customer = frm.doc.customer;
			if (linked_orders.length) filters.name = ["in", linked_orders];
			return { filters };
		};
		dialog.show();
	};

	const original_msgprint = frappe.msgprint;
	frappe.msgprint = function (message, title, ...args) {
		const add_action = (data) => {
			if (
				data && typeof data === "object" &&
				cur_frm?.doctype === "Pick List" &&
				cur_frm.doc.purpose === "Delivery" &&
				["Insufficient Stock", __("Insufficient Stock"), "库存不足"].includes(data?.title || title) &&
				!data.primary_action
			) {
				data.primary_action = {
					label: __("发起采购申请"),
					client_action: "component_trade_actions.create_purchase_request_from_pick_list",
				};
			}
			return data;
		};

		if (Array.isArray(message)) {
			message = message.map((entry) => {
				if (typeof entry !== "string") return add_action(entry);
				try {
					return JSON.stringify(add_action(JSON.parse(entry)));
				} catch {
					return entry;
				}
			});
		} else if (message && typeof message === "object") {
			message = add_action(message);
		} else if (["Insufficient Stock", __("Insufficient Stock"), "库存不足"].includes(title)) {
			message = add_action({ message, title });
		}
		return original_msgprint.call(this, message, title, ...args);
	};
}

install_pick_list_shortage_action();

function rfq_item_codes(frm) {
	return [...new Set((frm.doc.items || []).map(row => row.item_code).filter(Boolean))];
}

async function refresh_rfq_suppliers(frm, show_message = true) {
	const item_codes = rfq_item_codes(frm);
	if (!item_codes.length) {
		if (show_message) frappe.show_alert({ indicator: "orange", message: __("请先添加询价物料") });
		return;
	}
	const { message } = await frappe.call({
		method: "component_trade.rfq_suppliers.linked_suppliers",
		args: { item_codes },
	});
	if (message?.missing_items?.length) {
		frappe.msgprint(__("以下物料尚未维护供应商：{0}", [message.missing_items.join("、")]));
	}
	const allowed = new Set(message?.suppliers || []);
	const removed = (frm.doc.suppliers || []).filter(row => row.supplier && !allowed.has(row.supplier));
	for (const row of removed) frappe.model.clear_doc(row.doctype, row.name);
	if (removed.length) {
		frm.refresh_field("suppliers");
		frappe.msgprint(__("已移除未关联当前询价物料的供应商：{0}", [removed.map(row => row.supplier).join("、")]));
	}
}

frappe.ui.form.on("Request for Quotation", {
	setup(frm) {
		frm.set_query("supplier", "suppliers", () => {
			const item_codes = rfq_item_codes(frm);
			if (!item_codes.length) {
				frappe.show_alert({ indicator: "orange", message: __("请先添加询价物料") });
			}
			return {
				query: "component_trade.rfq_suppliers.linked_supplier_query",
				filters: { item_codes },
			};
		});
	},
});

frappe.ui.form.on("Request for Quotation Item", {
	item_code(frm) {
		refresh_rfq_suppliers(frm, false);
	},
	items_remove(frm) {
		refresh_rfq_suppliers(frm, false);
	},
});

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
				const sales_invoice_action_group = frm.doctype === "Sales Invoice" ? __("创建") : undefined;
				if (
					frm.doctype === "Sales Invoice" &&
					frm.doc.docstatus === 1 &&
					!frm.doc.is_return &&
					flt(frm.doc.outstanding_amount) > 0 &&
					frappe.model.can_create("Payment Entry")
				) {
					frm.remove_custom_button(__("Payment"), __("Create"));
					setTimeout(() => frm.remove_custom_button(__("Payment"), __("Create")), 100);
					frm.add_custom_button(__("创建收款凭证"), async () => {
						const { message = {} } = await frappe.call({
							method: "component_trade.settlement.check_invoice_receipt_readiness",
							args: { invoice_name: frm.docname },
							freeze: true,
						});
						if (!message.ready) {
							const action = message.voucher
								? `<p><a class="btn btn-xs btn-default" href="/app/china-accounting-voucher/${encodeURIComponent(message.voucher)}">${__("查看会计凭证")}</a></p>`
								: "";
							frappe.msgprint({
								title: __("发票尚未正式记账"),
								indicator: "orange",
								message: `${__("当前阶段：{0}。下一步：{1}。", [message.stage, message.next_action])}${action}`,
							});
							return;
						}
						if (frm.cscript.make_payment_entry) {
							frm.cscript.make_payment_entry();
							return;
						}
						frappe.throw(__("收款凭证创建功能尚未加载，请刷新页面后重试"));
					});
				}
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
						),
						sales_invoice_action_group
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
					, sales_invoice_action_group);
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
					}, sales_invoice_action_group);
				}
				if (
					frm.doctype === "Purchase Order" &&
					frm.doc.docstatus === 0 &&
					frm.doc.custom_component_po_state === "草稿" &&
					frm.perm[0]?.write
				) {
					frm.add_custom_button(__("作废草稿"), () =>
						frappe.prompt(
							{
								fieldtype: "Small Text",
								fieldname: "reason",
								label: __("作废原因"),
								reqd: 1,
							},
							async ({ reason }) => {
								await frappe.call({
									method: "component_trade.receiving.void_draft",
									args: { name: frm.docname, reason },
									freeze: true,
								});
								await frm.reload_doc();
							},
							__("作废采购草稿"),
							__("确认作废")
						)
					);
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
					, sales_invoice_action_group);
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
				}, sales_invoice_action_group);
			},
		});
	}
}
