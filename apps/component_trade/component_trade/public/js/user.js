frappe.ui.form.on("User", {
	refresh(frm) {
		frm.set_df_property(
			"logout_all_sessions",
			"description",
			__(
				"密码要求：强度至少达到 2 级。建议使用 16 位以上、多个无关词并搭配数字或符号；避免姓名、邮箱、Admin、password、123456，以及连续或重复字符。系统按密码的可猜测程度综合评分，不强制固定的字符组合。"
			)
		);
		frm.refresh_field("logout_all_sessions");
	},
});
