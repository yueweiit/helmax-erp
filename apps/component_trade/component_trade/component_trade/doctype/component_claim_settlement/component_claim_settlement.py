from frappe.model.document import Document

from component_trade import quality


class ComponentClaimSettlement(Document):
	def validate(self):
		quality.validate_settlement(self)

	def on_submit(self):
		quality.settle(self)

	def on_cancel(self):
		quality.reverse_journal(self)
