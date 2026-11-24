import frappe
from frappe.model.document import Document

from component_trade.approval import processing


class ComponentApprovalRequest(Document):
	def validate(self):
		if not processing.get():
			frappe.throw("请通过送审或审批操作更新此单。", frappe.PermissionError)

	def on_trash(self):
		frappe.throw("审批历史须保留。", frappe.PermissionError)
