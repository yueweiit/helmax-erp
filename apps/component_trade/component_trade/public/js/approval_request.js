frappe.ui.form.on("Component Approval Request", {
	async refresh(frm) {
		if (frm.is_new()) return;
		if (frm.doc.notify_email && frappe.model.can_read("Email Queue")) {
			frm.add_custom_button(__("邮件记录"), () =>
				frappe.set_route("List", "Email Queue", {
					reference_doctype: frm.doctype,
					reference_name: frm.docname,
				})
			);
		}
		if (frm.doc.status !== "待审") return;
		const { message: principals } = await frappe.call(
			"component_trade.approval.available_actions",
			{ name: frm.docname }
		);
		if (!principals?.length || frm.doc.status !== "待审") return;
		for (const action of ["同意", "驳回"]) {
			frm.add_custom_button(__(action), () => {
				const inputs = [
					{
						fieldname: "comment",
						fieldtype: "Small Text",
						label: __("审批意见"),
						reqd: 1,
					},
				];
				if (principals.length > 1)
					inputs.unshift({
						fieldname: "principal",
						fieldtype: "Select",
						label: __("本次代表"),
						options: principals.join("\n"),
						reqd: 1,
					});
				frappe.prompt(
					inputs,
					async (values) => {
						await frappe.call({
							method: "component_trade.approval.decide",
							args: {
								name: frm.docname,
								step: frm.doc.step,
								action,
								comment: values.comment,
								principal: values.principal || principals[0],
							},
							freeze: true,
						});
						await frm.reload_doc();
					},
					__(action),
					__("确认")
				);
			});
		}
	},
});
