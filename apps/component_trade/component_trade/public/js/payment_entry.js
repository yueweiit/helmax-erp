frappe.ui.form.on("Payment Entry", {
	async refresh(frm) {
		if (!frm.is_new()) await renderPaymentStateAndReversal(frm);
		if (!frm.is_new() || frm.doc.payment_type === "Internal Transfer") return;
		await promptForBankReference(frm);
		const receive = frm.doc.payment_type === "Receive";
		const label = receive ? __("选销售应收单") : __("选采购应付单");
		frm.remove_custom_button(label);
		frm.add_custom_button(label, () => open_posted_invoice_selector(frm, receive));
	},
});

async function promptForBankReference(frm) {
	const invoice = (frm.doc.references || []).find((row) => row.reference_doctype === "Sales Invoice");
	if (!invoice || (frm.doc.reference_no && frm.doc.reference_date)) return;
	const account = frm.doc.payment_type === "Receive" ? frm.doc.paid_to : frm.doc.paid_from;
	const { message = {} } = await frappe.call({
		method: "component_trade.settlement.get_receipt_prerequisites",
		args: { invoice_name: invoice.reference_name, account },
	});
	if (!message.requires_bank_reference) return;
	frappe.prompt(
		[
			{ fieldname: "reference_no", fieldtype: "Data", label: __("银行交易业务单号"), reqd: 1 },
			{ fieldname: "reference_date", fieldtype: "Date", label: __("银行业务日期"), default: message.reference_date, reqd: 1 },
		],
		async (values) => {
			await frm.set_value(values);
		},
		__("填写银行流水信息"),
		__("确认")
	);
}

async function renderPaymentStateAndReversal(frm) {
	if (frm.doc.payment_type !== "Receive") return;
	const [{ message: stage = {} }, { message: reversal = {} }] = await Promise.all([
		frappe.call({
			method: "component_trade.payment_notice.get_receipt_business_status",
			args: { payment_entry_name: frm.docname },
		}),
		frappe.call({
			method: "component_trade.payment_reversal.get_payment_reversal_status",
			args: { payment_entry: frm.docname },
		}),
	]);
	if (stage.stage) {
		frm.dashboard.set_headline_alert(__("到账状态：{0}", [stage.stage]), stage.posted ? "green" : "orange");
	}
	if (reversal.name) {
		frm.add_custom_button(__("查看冲销申请"), () =>
			frappe.set_route("Form", "Component Payment Reversal Request", reversal.name)
		);
		return;
	}
	if (frm.doc.docstatus === 1 && stage.posted) {
		frm.add_custom_button(__("发起冲销"), () => {
			frappe.prompt(
				{ fieldname: "reason", fieldtype: "Small Text", label: __("冲销原因"), reqd: 1 },
				async ({ reason }) => {
					const { message } = await frappe.call({
						method: "component_trade.payment_reversal.request_payment_reversal",
						args: { payment_entry: frm.docname, reason },
						freeze: true,
					});
					frappe.set_route("Form", "Component Payment Reversal Request", message);
				},
				__("发起收款冲销"),
				__("提交")
			);
		});
	}
}

async function open_posted_invoice_selector(frm, receive) {
	const doctype = receive ? "Sales Invoice" : "Purchase Invoice";
	const partyField = receive ? "customer" : "supplier";
	const partyType = receive ? "Customer" : "Supplier";
	const { message = {} } = await frappe.call({
		method: "component_trade.settlement.get_settleable_invoices",
		args: { doctype, company: frm.doc.company, party: frm.doc.party || null },
		freeze: true,
	});
	const eligible = message.eligible || [];
	const pending = message.pending || [];
	if (!eligible.length) {
		const detail = pending.length ? `：${pending.slice(0, 5).join("、")}` : "";
		frappe.msgprint(__("没有可核销的已过账单据。请先完成发票财务复核和记账{0}", [detail]));
		return;
	}

	const setters = { company: frm.doc.company };
	setters[partyField] = frm.doc.party || null;
	const dialog = new frappe.ui.form.MultiSelectDialog({
		doctype,
		target: frm,
		setters,
		add_filters_group: 1,
		get_query() {
			const filters = { name: ["in", eligible], company: frm.doc.company, docstatus: 1 };
			if (frm.doc.party) filters[partyField] = frm.doc.party;
			return { filters };
		},
		action(selections) {
			if (!selections.length) return frappe.msgprint(__("请选择至少一张单据"));
			dialog.dialog.hide();
			load_posted_invoices(frm, doctype, partyField, partyType, selections);
		},
	});
}

async function load_posted_invoices(frm, doctype, partyField, partyType, names) {
	const fields = [
		"name", partyField, "company", "posting_date", "due_date", "grand_total",
		"outstanding_amount", "currency", doctype === "Sales Invoice" ? "debit_to" : "credit_to",
	];
	if (doctype === "Purchase Invoice") fields.push("bill_no");
	const invoices = await frappe.db.get_list(doctype, {
		filters: { name: ["in", names], docstatus: 1, outstanding_amount: [">", 0] },
		fields,
		limit: names.length,
	});
	const parties = [...new Set(invoices.map((invoice) => invoice[partyField]).filter(Boolean))];
	if (parties.length > 1 || (frm.doc.party && parties.some((party) => party !== frm.doc.party))) {
		frappe.throw(__("选择的单据必须属于同一个往来单位"));
	}
	if (!frm.doc.party && parties[0]) {
		await frm.set_value("party_type", partyType);
		await frm.set_value("party", parties[0]);
	}
	const existing = new Set(
		(frm.doc.references || [])
			.filter((row) => row.reference_doctype === doctype)
			.map((row) => row.reference_name)
	);
	for (const invoice of invoices) {
		if (existing.has(invoice.name)) continue;
		const row = frm.add_child("references");
		Object.assign(row, {
			reference_doctype: doctype,
			reference_name: invoice.name,
			due_date: invoice.due_date,
			total_amount: invoice.grand_total,
			outstanding_amount: invoice.outstanding_amount,
			allocated_amount: 0,
			bill_no: invoice.bill_no,
			account: invoice.debit_to || invoice.credit_to,
			exchange_rate: 1,
		});
	}
	frm.refresh_field("references");
	frm.events.set_unallocated_amount(frm);
}
