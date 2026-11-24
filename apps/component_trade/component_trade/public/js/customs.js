frappe.ui.form.on("Component Customs Declaration", {
	setup(frm) {
		frm.set_query("receipt", "lines", () => ({
			filters: { company: frm.doc.company, docstatus: 1, is_return: 0 },
		}));
		for (const f of ["clearing_account", "input_account", "payable_account"])
			frm.set_query(f, () => ({
				filters: { company: frm.doc.company, is_group: 0, disabled: 0 },
			}));
	},
	refresh(frm) {
		if (frm.doc.docstatus === 1 && frappe.model.can_create(frm.doctype))
			frm.add_custom_button(__("更正申报"), () =>
				frappe.new_doc(frm.doctype, {}, (doc) => {
					for (const key of [
						"company",
						"declaration_no",
						"currency",
						"exchange_rate",
						"duty_total",
						"vat_total",
						"clearing_account",
						"input_account",
						"payable_account",
						"cost_center",
					])
						doc[key] = frm.doc[key];
					doc.revises = frm.doc.name;
					for (const row of frm.doc.lines) {
						const child = frappe.model.add_child(
							doc,
							"Component Customs Item",
							"lines"
						);
						for (const key of [
							"receipt",
							"receipt_row",
							"item_code",
							"origin",
							"hs_code",
							"qty",
							"cif",
							"duty_rate",
							"vat_rate",
						])
							child[key] = row[key];
					}
				})
			);
	},
});
frappe.ui.form.on("Component Customs Item", {
	async receipt(frm, cdt, cdn) {
		const row = locals[cdt][cdn];
		if (!row.receipt) return;
		const doc = await frappe.db.get_doc("Purchase Receipt", row.receipt);
		const select = async (line) => {
			const item = await frappe.db.get_doc("Item", line.item_code);
			await frappe.model.set_value(cdt, cdn, {
				receipt_row: line.name,
				item_code: line.item_code,
				qty: line.stock_qty,
				origin: item.country_of_origin,
				hs_code: item.customs_tariff_number,
				cif: line.net_amount,
			});
		};
		if (doc.items.length === 1) await select(doc.items[0]);
		else
			frappe.prompt(
				{
					fieldname: "line",
					fieldtype: "Select",
					label: __("入库明细"),
					options: doc.items.map((l) => ({
						label: l.idx + " · " + l.item_code + " · " + l.stock_qty,
						value: l.name,
					})),
					reqd: 1,
				},
				({ line }) => select(doc.items.find((l) => l.name === line))
			);
	},
});
