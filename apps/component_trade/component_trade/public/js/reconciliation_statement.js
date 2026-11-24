frappe.ui.form.on("China Reconciliation Statement", {
	refresh(frm) {
		// The upstream custom PDF button depends on the optional client_akivision app.
		if (!frappe.boot.versions.client_akivision) frm.remove_custom_button(__("导出客户对账单 PDF"));
	},
});
