frappe.ui.form.on("Issue", {
	async custom_component_delivery(frm) {
		if (!frm.doc.custom_component_complaint || !frm.doc.custom_component_delivery) return;
		const dn = await frappe.db.get_doc("Delivery Note", frm.doc.custom_component_delivery);
		await frm.set_value({ company: dn.company, customer: dn.customer });
		const apply = async (row) => {
			await frm.set_value("custom_component_delivery_row", row.name);
			if (row.batch_no) await frm.set_value("custom_component_lot", row.batch_no);
		};
		if (dn.items.length === 1) await apply(dn.items[0]);
		else
			frappe.prompt(
				{
					fieldname: "line",
					fieldtype: "Select",
					label: __("出库行"),
					options: dn.items.map((r) => ({
						label: r.idx + " · " + r.item_code,
						value: r.name,
					})),
					reqd: 1,
				},
				({ line }) => apply(dn.items.find((r) => r.name === line))
			);
	},
	refresh(frm) {
		if (frm.is_new() || !frm.doc.custom_component_complaint) return;
		const d = frm.doc;
		const has = (...roles) => roles.some((r) => frappe.user.has_role(r));
		const ask = (label, method, fields) =>
			frm.add_custom_button(__(label), () =>
				frappe.prompt(fields, async (values) => {
					await frappe.call({
						method: "component_trade.quality." + method,
						args: { name: frm.docname, ...values },
						freeze: true,
					});
					await frm.reload_doc();
				})
			);
		const link = (fieldname, label, options, reqd = 1) => ({
			fieldname,
			label: __(label),
			fieldtype: "Link",
			options,
			reqd,
		});
		if (d.custom_component_stage === "待质检" && has("Quality Manager", "System Manager"))
			ask("质检判责", "inspect", [
				{
					fieldname: "liability",
					label: __("责任方"),
					fieldtype: "Select",
					options: "原厂\n供应商\n本公司\n客户",
					reqd: 1,
				},
				{
					fieldname: "decision",
					label: __("结论"),
					fieldtype: "Select",
					options: "接受\n驳回",
					reqd: 1,
				},
				{ fieldname: "reason", label: __("判定依据"), fieldtype: "Small Text", reqd: 1 },
			]);
		if (
			d.custom_component_stage === "同意退回" &&
			has("元器件仓管员", "Stock Manager", "System Manager")
		)
			ask("隔离退库", "receive", [link("warehouse", "收货隔离库位", "Warehouse")]);
		if (
			d.custom_component_return_delivery &&
			!d.custom_component_disposal &&
			has("元器件仓管员", "Stock Manager", "Quality Manager", "System Manager")
		)
			ask("处置隔离品", "dispose", [
				{
					fieldname: "decision",
					label: __("决定"),
					fieldtype: "Select",
					options: "报损\n放行",
					reqd: 1,
				},
				link("account", "报损费用科目", "Account", 0),
				link("warehouse", "放行到库位", "Warehouse", 0),
			]);
		if (
			d.custom_component_return_delivery &&
			d.custom_component_policy === "退货退款" &&
			!d.custom_component_credit &&
			has("元器件财务", "Accounts Manager", "System Manager")
		)
			ask("按原价开贷项", "credit", [
				link("invoice", "原销售业务发票", "Sales Invoice"),
				link("blue", "原蓝字税票", "China Tax Invoice", 0),
			]);
		if (
			d.custom_component_return_delivery &&
			d.custom_component_policy === "等量换货" &&
			!d.custom_component_replacement &&
			has("元器件仓管员", "Stock Manager", "System Manager")
		)
			ask("发出换货", "replace", [
				link("warehouse", "换出库位", "Warehouse"),
				link("batch", "换出批次", "Batch"),
			]);
		if (
			d.custom_component_disposal &&
			["原厂", "供应商"].includes(d.custom_component_liability) &&
			frappe.model.can_create("Component Factory Claim")
		)
			frm.add_custom_button(__("原厂索赔"), () =>
				frappe.new_doc("Component Factory Claim", {
					issue: frm.docname,
					company: d.company,
					qty: d.custom_component_return_qty,
				})
			);
		if (
			d.custom_component_disposal &&
			d.custom_component_stage !== "已结案" &&
			has("Quality Manager", "元器件销售经理", "System Manager")
		)
			frm.add_custom_button(__("质量结案"), async () => {
				await frappe.call("component_trade.quality.complete", { name: frm.docname });
				await frm.reload_doc();
			});
	},
});
