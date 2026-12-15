function component_trade_remove_standard_payment_request(frm) {
	for (const group of [__("Create"), __("创建")]) {
		frm.remove_custom_button(__("Payment Request"), group);
		frm.remove_custom_button(__("Create Payment Request"), group);
	}
}

function component_trade_open_payment_request(frm) {
	if (frm.cscript.make_payment_request_with_schedule) {
		frm.cscript.make_payment_request_with_schedule();
		return;
	}
	if (frm.cscript.make_payment_request) {
		frm.cscript.make_payment_request();
		return;
	}
	frappe.throw(__("收款通知创建功能尚未加载，请刷新页面后重试"));
}

async function component_trade_render_payment_notice(frm) {
	if (frm.is_new() || frm.doc.docstatus !== 1 || frm.doc.is_return) return;

	component_trade_remove_standard_payment_request(frm);
	setTimeout(() => component_trade_remove_standard_payment_request(frm), 150);

	if (flt(frm.doc.outstanding_amount) > 0 && frappe.model.can_create("Payment Request")) {
		frm.add_custom_button(
			__("发送收款通知"),
			() => component_trade_open_payment_request(frm),
			__("创建")
		);
	}
	if (frappe.model.can_read("Payment Request")) {
		frm.add_custom_button(
			__("查看收款通知"),
			() => frappe.set_route("List", "Payment Request", {
				reference_doctype: frm.doctype,
				reference_name: frm.docname,
				payment_request_type: "Inward",
			}),
			__("创建")
		);
	}

	try {
		const { message } = await frappe.call({
			method: "component_trade.payment_notice.get_sales_notice_summary",
			args: { reference_doctype: frm.doctype, reference_name: frm.docname },
		});
		if (!message) return;
		const current = message.current;
		const label = current ? current.label : __("未发送");
		const indicator = current?.indicator || "gray";
		frm.dashboard.add_indicator(__("收款通知：{0}", [label]), indicator);
		frm.dashboard.set_headline(
			`<div class="component-trade-payment-notice-help">${frappe.utils.escape_html(message.message)}</div>`,
			"blue",
			true
		);
	} catch (error) {
		console.warn("Unable to load payment notice summary", error);
	}
}

frappe.ui.form.on("Sales Invoice", {
	refresh(frm) {
		component_trade_render_payment_notice(frm);
	},
});

frappe.ui.form.on("Payment Request", {
	refresh(frm) {
		if (frm.doc.payment_request_type !== "Inward") return;
		frm.page.set_title_sub(__("收款通知"));
		const labels = {
			Requested: __("已发送，等待收款"),
			Initiated: __("支付处理中"),
			"Partially Paid": __("部分收款"),
			Paid: __("已收款"),
		};
		if (labels[frm.doc.status]) {
			frm.dashboard.add_indicator(labels[frm.doc.status], frm.doc.status === "Paid" ? "green" : "orange");
		}
		frm.set_intro(__("收款通知不代表实际到账；实际到账以收款会计凭证正式过账后的核销结果为准。"), "blue");
	},
});
