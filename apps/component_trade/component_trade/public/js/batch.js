frappe.ui.form.on("Batch", {
	refresh(frm) {
		if (frm.is_new() || !frappe.model.can_create("Stock Entry")) return;
		frm.add_custom_button(__("拆盘"), () =>
			frappe.prompt(
				[
					{
						fieldname: "warehouse",
						fieldtype: "Link",
						options: "Warehouse",
						label: __("原盘库位"),
						reqd: 1,
					},
					{ fieldname: "qty", fieldtype: "Float", label: __("拆出库存数量"), reqd: 1 },
					{ fieldname: "new_batch", fieldtype: "Data", label: __("新批次"), reqd: 1 },
				],
				async (values) => {
					const { message } = await frappe.call({
						method: "component_trade.inventory.split_reel",
						args: { batch: frm.docname, ...values },
						freeze: true,
					});
					frappe.set_route("Form", "Stock Entry", message);
				},
				__("按原盘成本拆分")
			)
		);
	},
});
