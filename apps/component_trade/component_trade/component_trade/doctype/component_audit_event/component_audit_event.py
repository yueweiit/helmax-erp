from uuid import uuid7

import frappe
from frappe.model.document import Document

from component_trade.audit import writing_audit


class ComponentAuditEvent(Document):
	def autoname(self):
		# Concurrent, unrelated transactions must not serialize on the audit ID series.
		self.name = f"AUD-{uuid7()}"

	def before_insert(self):
		if not writing_audit.get():
			frappe.throw("审计记录由业务操作自动生成。", frappe.PermissionError)

	def validate(self):
		if not self.is_new():
			self.reject_change()

	def on_trash(self):
		self.reject_change()

	def before_rename(self, *args, **kwargs):
		self.reject_change()

	def reject_change(self):
		frappe.throw("审计记录须永久保留。", frappe.PermissionError)
