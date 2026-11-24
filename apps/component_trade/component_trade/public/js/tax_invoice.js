frappe.ui.form.on("China Tax Invoice", {
	refresh(frm) {
		if (
			frm.doc.docstatus !== 1 ||
			frm.doc.direction !== "进项" ||
			frm.doc.custom_component_usage_on
		)
			return;
		frm.add_custom_button(__("用途确认"), () =>
			frappe.prompt(
				[
					{
						fieldname: "confirmation_date",
						label: __("实际确认日期"),
						fieldtype: "Date",
						default: frappe.datetime.get_today(),
						reqd: 1,
					},
					{
						fieldname: "evidence",
						label: __("用途确认凭据或编号"),
						fieldtype: "Small Text",
						reqd: 1,
					},
				],
				async (values) => {
					await frappe.call({
						method: "component_trade.tax.confirm_usage",
						args: { name: frm.docname, ...values },
					});
					await frm.reload_doc();
				},
				__("进项票用途确认")
			)
		);
	},
});
