from component_trade.settlement import ageing


def execute(filters=None):
	fields = [
		("party", "往来单位", 135),
		("voucher_no", "来源单据", 160),
		("due_date", "到期日", 110),
		("outstanding", "未核销额", 110),
		("current", "未逾期", 105),
		("days30", "1–30 天", 95),
		("days60", "31–60 天", 95),
		("days90", "61–90 天", 95),
		("older", "90 天以上", 110),
		("currency", "币种", 80),
	]
	return [
		{
			"fieldname": k,
			"label": label,
			"width": w,
			"fieldtype": "Currency"
			if k in ("outstanding", "current", "days30", "days60", "days90", "older")
			else "Data",
		}
		for k, label, w in fields
	], ageing(filters)
