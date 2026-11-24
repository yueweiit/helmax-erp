from frappe.model.document import Document

from component_trade import closing


class ComponentMonthClose(Document):
	def validate(self):
		closing.validate_run(self)

	def on_trash(self):
		if self.step:
			closing.frappe.throw("已启动的结账单需保留。")
