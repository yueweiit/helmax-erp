frappe.ui.form.on("China Accounting Voucher", {
	async refresh(frm) {
		frm.set_df_property("source_hash", "hidden", 1);
		const integrityValid = await render_integrity(frm);
		const stage = frm.doc.custom_component_review_state;
		const roles = new Set(frappe.user_roles || []);
		const canReview = roles.has("元器件财务") || roles.has("China Finance Auditor");
		const canPost = roles.has("China Finance Manager");
		const preparedByCurrentUser = frappe.session.user === frm.doc.prepared_by;
		const reviewedByCurrentUser = frappe.session.user === frm.doc.reviewed_by;

		if (stage === "待复核" && integrityValid) {
			if (canReview && !preparedByCurrentUser) {
				frm.add_custom_button(__("财务复核"), () =>
					frappe.prompt(
						{
							fieldname: "reason",
							fieldtype: "Small Text",
							label: __("复核意见"),
							reqd: 1,
						},
						async ({ reason }) => {
							await frappe.call({
								method: "component_trade.finance.review",
								args: { name: frm.docname, reason },
								freeze: true,
							});
							await frm.reload_doc();
						},
						__("财务复核"),
						__("确认")
					)
				);
			} else {
				const reason = preparedByCurrentUser
					? __("制单人不能复核自己的凭证。")
					: __("需由元器件财务或 China Finance Auditor 岗位复核。请联系财务负责人分配该角色。");
				frm.dashboard.set_headline_alert(reason, "orange");
			}
		}
		if (stage === "已复核" && integrityValid && canPost && !preparedByCurrentUser && !reviewedByCurrentUser) {
			frm.add_custom_button(__(("过账到总账")), () =>
				frappe.confirm(__(("确认将本凭证记入正式总账？")), async () => {
					await frappe.call({
						method: "component_trade.finance.post",
						args: { name: frm.docname },
						freeze: true,
					});
					await frm.reload_doc();
				})
			);
		} else if (stage === "已复核" && !canPost) {
			frm.dashboard.set_headline_alert(
				__("凭证已复核，需由独立的 China Finance Manager 岗位过账后才会写入会计总账。"),
				"orange"
			);
		} else if (stage === "已复核" && (preparedByCurrentUser || reviewedByCurrentUser)) {
			frm.dashboard.set_headline_alert(
				__("记账人须与制单人和复核人不同，请由另一位 China Finance Manager 过账。"),
				"orange"
			);
		}
		if (stage === "已复核" && canReview) {
			frm.add_custom_button(__("撤回复核"), () =>
				frappe.prompt(
					{
						fieldname: "reason",
						fieldtype: "Small Text",
						label: __("撤回原因"),
						reqd: 1,
					},
					async ({ reason }) => {
						await frappe.call("component_trade.finance.withdraw_review", {
							name: frm.docname,
							reason,
						});
						await frm.reload_doc();
					}
				)
			);
		}
	},
});

async function render_integrity(frm) {
	const field = frm.get_field("custom_component_integrity_panel");
	if (!field || frm.is_new()) return true;
	const { message } = await frappe.call({
		method: "component_trade.finance.get_voucher_integrity",
		args: { name: frm.docname },
	});
	const valid = Boolean(message && message.valid);
	const color = valid ? "green" : "red";
	const label = valid ? __("正常") : __("异常");
	const details = message.show_details
		? `<details class="mt-3"><summary>${__("审计信息")}</summary><div class="text-muted mt-2 text-break">${message.hash}</div></details>`
		: "";
	field.$wrapper.html(`
		<div class="form-group">
			<label class="control-label">${__("分录校验")}</label>
			<div class="control-input-wrapper">
				<div class="control-value like-disabled-input d-flex align-items-center justify-content-between">
					<span><span class="indicator-pill ${color}">${label}</span> <code>${message.fingerprint || __("无校验值")}</code></span>
					<button type="button" class="btn btn-xs btn-default copy-entry-hash">${__("复制完整校验值")}</button>
				</div>
				${details}
			</div>
		</div>
	`);
	field.$wrapper.find(".copy-entry-hash").on("click", () => {
		frappe.utils.copy_to_clipboard(message.hash || "");
		frappe.show_alert({ message: __("完整校验值已复制"), indicator: "green" });
	});
	if (!valid) {
		frm.dashboard.set_headline_alert(
			__("分录完整性校验失败，已禁止复核和过账，请联系财务管理员核查。"),
			"red"
		);
	}
	return valid;
}
