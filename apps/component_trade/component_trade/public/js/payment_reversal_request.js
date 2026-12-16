frappe.ui.form.on("Component Payment Reversal Request", {
	refresh(frm) {
		if (frm.is_new()) return;
		const roles = new Set(frappe.user_roles || []);
		const manager = roles.has("China Finance Manager") || frappe.session.user === "Administrator";
		if (frm.doc.status === "待审批" && manager && frm.doc.initiator !== frappe.session.user) {
			for (const action of ["批准", "驳回"]) {
				frm.add_custom_button(__(action), () => reversalDecision(frm, action), __("处理冲销"));
			}
		}
		if (frm.doc.status === "已批准" && manager && frm.doc.initiator !== frappe.session.user) {
			frm.add_custom_button(__("执行冲销"), () =>
				frappe.confirm(__("确认取消原收款并生成对应反向凭证？"), async () => {
					await frappe.call({
						method: "component_trade.payment_reversal.execute_payment_reversal",
						args: { request_name: frm.docname },
						freeze: true,
					});
					await frm.reload_doc();
				})
			);
		}
	},
});

function reversalDecision(frm, action) {
	frappe.prompt(
		{ fieldname: "comment", fieldtype: "Small Text", label: __("审批意见"), reqd: 1 },
		async ({ comment }) => {
			await frappe.call({
				method: "component_trade.payment_reversal.approve_payment_reversal",
				args: { request_name: frm.docname, action, comment },
				freeze: true,
			});
			await frm.reload_doc();
		},
		__(action),
		__("确认")
	);
}
