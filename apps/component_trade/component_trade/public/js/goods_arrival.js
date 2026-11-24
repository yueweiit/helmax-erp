frappe.ui.form.on("Component Goods Arrival", {
	setup(frm) {
		frm.set_query("purchase_order", () => ({
			filters: { docstatus: 1, status: ["not in", ["Closed", "On Hold", "Cancelled"]] },
		}));
	},
	async purchase_order(frm) {
		if (!frm.is_new() || !frm.doc.purchase_order) return;
		const order = frm.doc.purchase_order;
		const { message } = await frappe.call("component_trade.receiving.prepare_notice", {
			order,
		});
		if (frm.doc.purchase_order !== order) return;
		await frm.set_value({ company: message.company, supplier: message.supplier });
		frm.clear_table("lines");
		for (const row of message.lines) {
			const {
				order_line,
				item_code,
				uom,
				stock_uom,
				conversion_factor,
				notified,
				warehouse,
			} = row;
			frm.add_child("lines", {
				order_line,
				item_code,
				uom,
				stock_uom,
				conversion_factor,
				notified,
				warehouse,
			});
		}
		frm.refresh_field("lines");
	},
});
