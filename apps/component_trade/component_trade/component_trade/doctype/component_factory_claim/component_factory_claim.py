from frappe.model.document import Document

from component_trade import quality


class ComponentFactoryClaim(Document):
	def validate(self):
		quality.validate_claim(self)

	def on_submit(self):
		quality.confirm_claim(self)

	def before_cancel(self):
		quality.cancel_claim(self)

	def on_cancel(self):
		quality.reverse_journal(self)
		quality.reopen_claim_issue(self.issue, "原厂索赔已撤销")
