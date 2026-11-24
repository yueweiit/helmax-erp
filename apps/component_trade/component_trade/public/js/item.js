// ERPNext fetches item prices on every form refresh, including for read-only buyers.
if (!frappe.model.can_read("Item Price")) {
	erpnext.item.render_item_prices = () => {};
}

async function setComponentFields(frm) {
	const {name, item_group: group, brand} = frm.doc;
	const isCurrent = () => frm.doc.name === name && frm.doc.item_group === group && frm.doc.brand === brand;
	const result = group && (await frappe.db.get_value("Item Group", group, [
		"custom_component_group", "custom_component_code",
	]));
	if (!isCurrent()) return;
	const component = Boolean(Number(result?.message?.custom_component_group));
	const entering = !group && frm.is_new();
	frm.toggle_reqd(["brand", "default_manufacturer_part_no", "custom_component_rohs", "custom_component_reach"], component);
	frm.toggle_enable("default_manufacturer_part_no", component || entering);
	frm.toggle_display([
		"custom_component_package", "custom_component_rohs", "custom_component_reach",
		"custom_component_pack_uom", "custom_component_mpq", "custom_component_trade_defaults", "custom_component_alternative_group",
	], component || entering);
	const savedMethod = !frm.is_new() && (frm.doc.custom_component_valuation_locked || !frm.doc.disabled);
	frm.toggle_enable("valuation_method", !(component && savedMethod));
	frm.set_df_property("shelf_life_in_days", "depends_on", component || entering ? "eval:true" : "has_expiry_date");
	frm.layout.refresh_dependency();
	if (component || entering) {
		frm.toggle_display("item_code", true);
		frm.toggle_enable("item_code", frm.is_new());
	}
	const autoCode = component && result.message.custom_component_code;
	const originalCode = frappe.get_meta("Item").fields.find(df => df.fieldname === "item_code");
	frm.toggle_reqd("item_code", originalCode.reqd && !autoCode);
	frm.set_df_property("item_code", "description", frm.is_new() && autoCode ? "留空时按类别和品牌自动编号" : "");
	const box = frm.fields_dict.custom_component_trade_defaults.$wrapper.empty();
	if (!component && !entering) return;
	const details = component && (await frappe.xcall("component_trade.items.item_trade_details", {
		item_group: group, item_code: frm.is_new() ? null : name, brand: brand || null,
	}));
	if (!isCurrent()) return;
	box.empty();
	const row = $("<div>", {class: "row"}).appendTo(box);
	function cell(label) {
		const col = $("<div>", {class: "col-sm-3 mb-3"}).appendTo(row);
		$("<div>", {class: "text-muted mb-1", text: label}).appendTo(col);
		return $("<div>").appendTo(col);
	}
	const alternatives = cell("逐项替代关系");
	if (details?.alternatives?.length) {
		for (const alt of details.alternatives) {
			$("<a>", {class: "d-block", href: frappe.utils.get_form_link("Item Alternative", alt.relation),
				text: alt.code + " · " + alt.label}).appendTo(alternatives);
		}
	} else {
		alternatives.text(frm.is_new() ? "保存物料后可关联" : details?.alternatives ? "未关联" : "当前岗位无权查看");
	}
	if (!frm.is_new() && frm.doc.allow_alternative_item && frappe.model.can_create("Item Alternative")) {
		$("<button>", {type: "button", class: "btn btn-xs btn-default mt-1", text: "添加替代料"})
			.on("click", () => frappe.new_doc("Item Alternative", {item_code: name})).appendTo(alternatives);
	}
	const pending = component ? "未配置" : "选择物料类别后显示";
	cell("存货科目").text(details?.account || pending);
	for (const [direction, label] of [["Sales", "销售税率"], ["Purchase", "采购税率"]]) {
		const rates = details?.[direction] || [];
		cell(label).text(rates.length ? rates.map(n => n === "N/A" ? "不适用" : n + "%").join("、") : pending);
	}
	if (component && brand && frm.is_new()) {
		const maker = await frappe.db.get_value("Brand", brand, "custom_component_manufacturer");
		if (isCurrent()) await frm.set_value("default_item_manufacturer", maker.message?.custom_component_manufacturer || "");
	}
}

frappe.ui.form.on("Item", {
	refresh: setComponentFields,
	item_group: setComponentFields,
	brand: setComponentFields,
});
