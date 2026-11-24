from component_trade.inventory import warnings
from component_trade.report_context import company_filters


def execute(filters=None):
	fields = [
		("warning", "预警", 140),
		("item_code", "物料", 145),
		("batch", "批次", 180),
		("warehouse", "库位仓", 160),
		("available", "可用量", 95),
		("threshold", "安全库存", 95),
		("days", "未出库天数", 105),
		("expiry", "到期日", 125),
		("opened", "首次开封", 170),
	]
	return [
		{"fieldname": k, "label": label, "width": w, "fieldtype": "Data"} for k, label, w in fields
	], warnings(company_filters(filters))
