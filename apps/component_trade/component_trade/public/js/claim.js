frappe.ui.form.on("Component Factory Claim", {
	refresh(frm) {
		if (
			frm.doc.docstatus === 1 &&
			frm.doc.open_amount > 0 &&
			frappe.model.can_create("Component Claim Settlement")
		)
			frm.add_custom_button(__("登记赔付"), () =>
				frappe.new_doc("Component Claim Settlement", {
					claim: frm.docname,
					company: frm.doc.company,
					amount: frm.doc.open_amount,
				})
			);
	},
});
