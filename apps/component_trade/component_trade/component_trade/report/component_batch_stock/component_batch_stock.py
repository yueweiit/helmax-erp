from component_trade.inventory import batch_status
from component_trade.report_context import company_filters


def execute(filters=None):
	fields = [
		("area", "仓库", 160),
		("location", "物理库位", 100),
		("item_code", "物料", 125),
		("batch", "批次", 165),
		("state", "状态", 85),
		("qty", "实存", 70),
		("available", "可用", 70),
		("locked", "已锁", 70),
		("frozen", "待检", 70),
		("rejected", "不合格", 75),
		("original_lot", "原厂批号", 140),
		("arrived", "到货日期", 105),
		("expiry", "到期日", 105),
		("barcode", "库位条码", 130),
	]
	return [
		{
			"fieldname": k,
			"label": label,
			"width": width,
			"fieldtype": "Float" if k in ("qty", "available", "locked", "frozen", "rejected") else "Data",
		}
		for k, label, width in fields
	], batch_status(company_filters(filters))
