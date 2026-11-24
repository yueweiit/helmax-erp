import frappe
from frappe.model.document import Document
from frappe.utils import flt

from component_trade.approval import SUPPORTED


class ComponentApprovalRule(Document):
	def validate(self):
		if self.source_type not in SUPPORTED:
			frappe.throw("请选择已接入审批的业务单据。")
		if flt(self.min_amount) < 0 or (self.max_amount and self.max_amount <= self.min_amount):
			frappe.throw("审批金额区间须为正向的左闭右开区间。")
		if self.department and frappe.db.get_value("Department", self.department, "company") != self.company:
			frappe.throw("规则部门与公司不符。")
		template = frappe.get_doc("Workflow", self.workflow)
		if template.document_type != "Component Approval Request" or template.is_active:
			frappe.throw("请选择单据类型为贸易审批单的独立流程模板。")
		if not template.states or not template.transitions:
			frappe.throw("流程模板至少需要一个有效审批节点。")
