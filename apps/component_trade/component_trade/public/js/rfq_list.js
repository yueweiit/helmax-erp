(() => {
	const doctype = "Request for Quotation";
	const settings = (frappe.listview_settings[doctype] ||= {});
	if (settings.trade_rfq_list) return;
	settings.trade_rfq_list = true;
	settings.add_fields = [...new Set([...(settings.add_fields || []), "company", "transaction_date"])];

	const escape = value => frappe.utils.escape_html(String(value ?? ""));
	const locale = frappe.boot.lang?.replaceAll("_", "-");
	const quantity = new Intl.NumberFormat(locale, {maximumFractionDigits: 9});
	const price = new Intl.NumberFormat(locale, {minimumFractionDigits: 2, maximumFractionDigits: 9});
	const statusColors = {"待回价": "gray", "报价草稿": "orange", "部分回价": "orange", "已回价": "green"};

	function itemRow(item, index, multiple) {
		const model = (multiple ? `${index + 1}. ` : "") + (item.model || "—");
		const code = item.item_code && item.item_code !== item.model ? escape(item.item_code) : "";
		return `<div class="rfq-item">
			<div><strong>${escape(model)}</strong><small>${code}</small></div>
			<div class="rfq-quantity">${quantity.format(item.qty)} ${escape(item.uom)}</div>
		</div>`;
	}

	function supplierRow(supplier, items, lineNumbers, canReadQuotes) {
		const prices = supplier.offers.map(q => {
			const line = lineNumbers.get(q.line);
			const showModel = items.length > 1 || q.model !== items[0]?.model;
			const model = showModel ? `<small>${line ? `第 ${line} 行 · ` : ""}${escape(q.model || q.item_code)}</small>` : "";
			const qty = `${quantity.format(q.price_break || q.qty)} ${escape(q.uom)}${q.price_break ? " 起" : ""}`;
			const currency = escape(q.currency);
			const rate = q.rate == null ? "单价未填写" : `${currency} ${price.format(q.rate)} / ${escape(q.uom)}`;
			const quotedQty = q.price_break && q.price_break !== q.qty ? `报价 ${quantity.format(q.qty)} ${escape(q.uom)} · ` : "";
			const amount = q.amount == null ? "" : `<small>${quotedQty}行金额 ${currency} ${price.format(q.amount)}</small>`;
			const url = escape(frappe.utils.get_form_link("Supplier Quotation", q.name));
			return `<div class="rfq-offer">${model}<span>${q.docstatus === 0 ? "草稿 · " : ""}${qty}</span> <a href="${url}" title="${escape(q.name)}">${rate}</a>${amount}</div>`;
		}).join("");
		const status = supplier.reply_status;
		const empty = canReadQuotes ? "—" : "无报价查看权限";
		return `<div class="rfq-supplier">
			<div>${escape(supplier.supplier_name || supplier.supplier)}<small>${supplier.email_sent ? "邮件已发送" : "无邮件发送记录"}</small></div>
			<div><span class="indicator-pill no-indicator-dot ${statusColors[status] || "gray"}">${escape(status)}</span></div>
			<div class="rfq-prices">${prices || empty}</div>
		</div>`;
	}

	const previousOnload = settings.onload;
	settings.onload = function (view) {
		previousOnload?.call(this, view);
		if (view.view !== "List") return;
		view.method = "component_trade.list_view.get_rfq_list";
		view.$result.addClass("trade-rfq-list");

		// Desk's standard supplier filter uses the RFQ's temporary print recipient.
		const nativeFilters = view.get_filters_for_args.bind(view);
		view.get_filters_for_args = () => nativeFilters().map(f =>
			f[0] === doctype && f[1] === "vendor" ? ["Request for Quotation Supplier", "supplier", f[2], f[3]] : f
		);
		const nativeHeader = view.get_header_html_skeleton.bind(view);
		view.get_header_html_skeleton = (left, right) => {
			const subject = $(left).filter(".list-subject");
			subject.find("[data-sort-by]").attr({"data-sort-by": "name", title: "按询价单号排序"}).text("询价单号");
			return nativeHeader(subject.prop("outerHTML") + `
				<div class="list-row-col rfq-items"><div class="rfq-item"><span>元器件型号</span><span>询价数量</span></div></div>
				<div class="list-row-col rfq-responses"><div class="rfq-supplier"><span>询价供应商</span><span>回价状态</span><span>报价单价 / 行金额</span></div></div>`, right);
		};
		view.get_left_html = doc => {
			const {items, suppliers, can_read_quotes} = doc._trade_details;
			const lines = new Map(items.map((item, index) => [item.line, index + 1]));
			const subject = view.get_subject_element(doc, doc.name).innerHTML;
			return `<div class="list-row-col list-subject">${subject}
				<div class="rfq-document-meta">${view.get_indicator_html(doc)} ${escape(doc.transaction_date)}<small>${escape(doc.company)}</small></div>
			</div>
			<div class="list-row-col rfq-items">${items.map((item, i) => itemRow(item, i, items.length > 1)).join("") || "—"}</div>
			<div class="list-row-col rfq-responses">${suppliers.map(s => supplierRow(s, items, lines, can_read_quotes)).join("") || "未列供应商"}</div>`;
		};
		view.render_header(true);
	};
})();
