from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from component_trade.master_data import field


def install_workflow_fields():
	create_custom_fields(
		{
			"Workflow Document State": [
				field("mode", "Select", "贸易签核方式", "allow_edit", options="或签\n会签", default="或签"),
				field(
					"scope",
					"Select",
					"贸易审批人范围",
					"custom_component_mode",
					options="同公司\n同部门",
					default="同公司",
				),
				field("hours", "Float", "贸易节点限时小时数", "custom_component_scope", default="24"),
			]
		}
	)
