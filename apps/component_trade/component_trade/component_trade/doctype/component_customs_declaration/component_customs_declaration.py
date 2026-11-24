from frappe.model.document import Document

from component_trade import customs


class ComponentCustomsDeclaration(Document):
	def validate(self):
		customs.validate(self)

	def on_submit(self):
		customs.apply(self)

	def before_cancel(self):
		customs.frappe.throw("请从原申报办理更正并保留票据及财务轨迹。")
