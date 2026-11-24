frappe.ui.form.on("Component Month Close", {
	refresh(frm) {
		if (frm.is_new()) return;
		const steps = [
			"关账锁单",
			"成本重算核验",
			"暂估冲回",
			"费用与税金计提",
			"生成及复核凭证",
			"正式过账",
			"出具报表",
		];
		if (["准备中", "关账中"].includes(frm.doc.state))
			frm.add_custom_button(__(steps[frm.doc.step]), async () => {
				const { message } = await frappe.call({
					method: "component_trade.closing.advance",
					args: { name: frm.docname, expected_step: frm.doc.step },
					freeze: true,
				});
				await frm.reload_doc();
				if (message.pending?.length)
					frappe.msgprint(__("请处理“最近检查”中的项目后重试。"));
			});
		if (
			["已结账", "关账中"].includes(frm.doc.state) &&
			frappe.user.has_role("China Finance Manager")
		)
			frm.add_custom_button(__("反结账"), () =>
				frappe.prompt(
					{
						fieldname: "reason",
						fieldtype: "Small Text",
						label: __("反结账原因"),
						reqd: 1,
					},
					async ({ reason }) => {
						await frappe.call({
							method: "component_trade.closing.reopen",
							args: { name: frm.docname, reason },
							freeze: true,
						});
						await frm.reload_doc();
					}
				)
			);
	},
});
