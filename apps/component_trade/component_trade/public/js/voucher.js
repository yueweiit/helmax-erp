frappe.ui.form.on("China Accounting Voucher", {
	refresh(frm) {
		const stage = frm.doc.custom_component_review_state;
		if (
			stage === "已复核" &&
			(frappe.user.has_role("元器件财务") || frappe.user.has_role("China Finance Auditor"))
		) {
			frm.add_custom_button(__("撤回复核"), () =>
				frappe.prompt(
					{
						fieldname: "reason",
						fieldtype: "Small Text",
						label: __("撤回原因"),
						reqd: 1,
					},
					async ({ reason }) => {
						await frappe.call("component_trade.finance.withdraw_review", {
							name: frm.docname,
							reason,
						});
						await frm.reload_doc();
					}
				)
			);
		}
		if (
			stage === "待复核" &&
			frappe.boot.trade_can_review_vouchers &&
			frappe.session.user !== frm.doc.prepared_by
		) {
			frm.add_custom_button(__("财务复核"), () =>
				frappe.prompt(
					{
						fieldname: "reason",
						fieldtype: "Small Text",
						label: __("复核意见"),
						reqd: 1,
					},
					async ({ reason }) => {
						await frappe.call({
							method: "component_trade.finance.review",
							args: { name: frm.docname, reason },
							freeze: true,
						});
						await frm.reload_doc();
					},
					__("财务复核"),
					__("确认")
				)
			);
		}
		if (
			stage === "已复核" &&
			frappe.user.has_role("China Finance Manager") &&
			![frm.doc.reviewed_by, frm.doc.prepared_by].includes(frappe.session.user)
		) {
			frm.add_custom_button(__("过账到总账"), () =>
				frappe.confirm(__("确认将本凭证记入正式总账？"), async () => {
					await frappe.call({
						method: "component_trade.finance.post",
						args: { name: frm.docname },
						freeze: true,
					});
					await frm.reload_doc();
				})
			);
		}
	},
});
