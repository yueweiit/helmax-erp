import frappe
from frappe.model.document import Document

from component_trade import receiving


class ComponentGoodsArrival(Document):
	def validate(self):
		receiving.validate_arrival(self)

	def on_submit(self):
		receiving.accept(self)

	def before_cancel(self):
		if self.receipt and frappe.db.get_value("Purchase Receipt", self.receipt, "docstatus") != 2:
			frappe.throw("请先处理关联入库单的撤销或退货。")

	def on_cancel(self):
		self.db_set("status", "已取消", update_modified=False)
