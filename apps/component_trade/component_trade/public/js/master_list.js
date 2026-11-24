// Keep Desk's subject link, checkboxes, filters and paging. Headers and rows use the same column order.
(() => {
	const item = {
		name: "物料编码",
		default_manufacturer_part_no: "原厂料号（MPN）",
		brand: "品牌",
		default_item_manufacturer: "原厂",
		item_group: "类别",
		custom_component_package: "封装",
		description: "规格描述 / 参数",
		stock_uom: "计量单位",
		custom_component_mpq: "包装规格（MPQ）",
		custom_component_alternative_group: "替代料组",
		trade_alternatives: "定向替代料",
		custom_component_rohs: "RoHS",
		custom_component_reach: "REACH",
		country_of_origin: "原产国",
		customs_tariff_number: "HS 编码",
		shelf_life_in_days: "保质期（天）",
		safety_stock: "安全库存",
		trade_valuation_method: "计价方式",
		trade_stock_account: "存货科目",
		trade_sales_tax: "销售税率",
		trade_purchase_tax: "采购税率",
		disabled: "状态",
	};
	function party(customer) {
		return {
			name: customer ? "客户编码" : "供应商编码",
			custom_component_short_name: "简称",
			...(customer ? {custom_component_buyer_type: "客户类型"} : {supplier_type: "主体类型"}),
			tax_id: "税号",
			trade_bank: "开户行",
			trade_bank_number: "银行账号",
			trade_credit: "信用额度",
			trade_terms_days: "账期",
			trade_price_grade: "价格等级",
			default_price_list: "价格表",
			custom_component_settlement: "结算方式",
			default_currency: "结算币种",
			custom_component_exchange_type: "汇率类型",
			trade_addresses: "收货地址",
			trade_contacts: "联系人",
			trade_phones: "电话",
			trade_emails: "邮箱",
			trade_account: customer ? "应收科目" : "应付科目",
			disabled: "状态",
		};
	}
	const escape = value => frappe.utils.escape_html(String(value));

	function display(doc, key) {
		const value = key.startsWith("trade_") ? doc._trade_details?.[key] : doc[key];
		if (key === "disabled") return Number(value) ? "停用" : "启用";
		if (key === "shelf_life_in_days" && !Number(value)) return "不限";
		if (key === "custom_component_mpq" && !Number(value)) return "未设置";
		if (value == null || value === "") return ["tax_id", "trade_bank", "trade_bank_number"].includes(key) ? "待补录" : "—";
		if (key === "description") {
			const template = document.createElement("template");
			template.innerHTML = String(value).replace(/<br\s*\/?>|<\/p>/gi, "\n");
			return template.content.textContent.trim() || "—";
		}
		if (["supplier_type", "country_of_origin"].includes(key)) return __(value);
		return Array.isArray(value) ? value.join("\n") : value;
	}

	for (const [doctype, labels] of Object.entries({Item: item, Customer: party(true), Supplier: party(false)})) {
		const settings = frappe.listview_settings[doctype];
		if (!settings || settings.trade_master_columns) continue;
		settings.trade_master_columns = true;
		const columns = Object.entries(labels);
		const fields = Object.keys(labels).filter(key => !key.startsWith("trade_"));
		settings.add_fields = [...new Set([...(settings.add_fields || []), ...fields])];
		const onload = settings.onload;
		settings.onload = function (view) {
			onload?.call(this, view);
			if (view.view !== "List") return;
			view.method = "component_trade.master_data.get_master_list";
			view.$result.addClass("trade-master-list");
			const titleKey = view.columns[0].df.fieldname;
			const nativeHeader = view.get_header_html_skeleton.bind(view);
			view.get_header_html_skeleton = (left, right) => {
				const subject = $(left).filter(".list-subject").attr("data-trade-field", titleKey).prop("outerHTML");
				const headings = columns.map(([key, label]) => {
					const sort = key.startsWith("trade_") ? "" : ` data-sort-by="${key}"`;
					return `<div class="list-row-col" data-trade-field="${key}"><span${sort}>${escape(label)}</span></div>`;
				});
				return nativeHeader(subject + headings.join(""), right);
			};
			view.get_left_html = doc => {
				const title = view.get_subject_element(doc, doc[titleKey]).innerHTML;
				const subject = `<div class="list-row-col list-subject" data-trade-field="${titleKey}">${title}</div>`;
				const cells = columns.map(([key]) =>
					`<div class="list-row-col" data-trade-field="${key}">${escape(display(doc, key))}</div>`
				);
				return subject + cells.join("");
			};
			view.render_header(true);
		};
	}
})();
