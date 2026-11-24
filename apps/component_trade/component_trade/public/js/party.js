// Show the same payment schedule, price grade and bank account that transactions use.
if (!frappe.component_trade_party_registered) {
	frappe.component_trade_party_registered = true;
	for (const doctype of ["Customer", "Supplier"]) {
		const customer = doctype === "Customer";
		const nameField = customer ? "customer_name" : "supplier_name";
		frappe.ui.form.on(doctype, {
			setup(frm) {
				frm.set_query("custom_component_tax_bank", () => ({
					filters: { party_type: doctype, party: frm.doc.name, is_company_account: 0, disabled: 0 },
				}));
			},
			async onload(frm) {
				if (frm.is_new()) {
					await frm.set_value("custom_component_party", 1);
					if (!frm.doc.custom_component_company && frappe.boot.trade_company) {
						await frm.set_value("custom_component_company", frappe.boot.trade_company);
					}
				}
			},
			refresh(frm) {
				frm.toggle_display("custom_component_party", !frm.is_new() && !frm.doc.custom_component_party);
				frm.set_df_property(nameField, "description", frm.is_new() ? "编码在保存时自动生成" : "编码 " + frappe.utils.escape_html(frm.doc.name));
				frm.set_df_property("tax_id", "description", "开票时必填");
				for (const event of ["custom_component_party", "payment_terms", "default_price_list", "custom_component_tax_bank", "custom_component_company"]) {
					frm.trigger(event);
				}
			},
			custom_component_party(frm) {
				frm.toggle_reqd(["payment_terms", "default_price_list", "default_currency", ...(customer ? ["credit_limits", "territory"] : [])], !!frm.doc.custom_component_party);
			},
			async payment_terms(frm) {
				const name = frm.doc.payment_terms;
				const terms = name && await frappe.db.get_doc("Payment Terms Template", name);
				if (name !== frm.doc.payment_terms) return;
				const schedule = (terms?.terms || []).map(row => {
					const months = row.due_date_based_on.startsWith("Month(s)");
					const from = row.due_date_based_on.endsWith("invoice date") ? "发票日" : "发票月末";
					return from + "后 " + (months ? row.credit_months + " 个月" : row.credit_days + " 天") + "（" + row.invoice_portion + "%）";
				});
				frm.set_df_property("payment_terms", "description", schedule.join("、"));
			},
			async default_price_list(frm) {
				const name = frm.doc.default_price_list;
				const grade = name && (await frappe.db.get_value("Price List", name, "custom_component_grade")).message?.custom_component_grade;
				if (name === frm.doc.default_price_list) {
					frm.set_df_property("default_price_list", "description", grade ? "价格等级 " + frappe.utils.escape_html(grade) : "");
				}
			},
			async custom_component_tax_bank(frm) {
				const name = frm.doc.custom_component_tax_bank;
				const canRead = frappe.model.can_read("Bank Account");
				const bank = name && canRead && await frappe.xcall("erpnext.accounts.doctype.bank_account.bank_account.get_bank_account_details", {bank_account: name});
				if (name !== frm.doc.custom_component_tax_bank) return;
				const missing = name && !canRead ? "需银行账户查看权限" : "待补录";
				frm.set_df_property("custom_component_tax_bank", "description",
					"开户行　" + frappe.utils.escape_html(bank?.bank || missing) + "<br>银行账号　" + frappe.utils.escape_html(bank?.bank_account_no || missing));
			},
			async custom_component_company(frm) {
				const company = frm.doc.custom_component_company;
				const account = company && await frappe.xcall("erpnext.accounts.party.get_party_account", {
					party_type: doctype, party: frm.is_new() ? null : frm.doc.name, company,
				});
				if (company === frm.doc.custom_component_company) {
					frm.set_df_property("accounts", "description", account ? "当前使用　" + frappe.utils.escape_html(account) : "");
					frm.fields_dict.accounts.grid.set_grid_description();
				}
			},
		});
	}
}
