"""Rebuild Frappe's native Workspace and Workspace Sidebar records from the trade menu."""

import json
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "apps/component_trade/component_trade"
SALES, MANAGER, BUYER, STORE, FINANCE, ADMIN = (
	"元器件销售员",
	"元器件销售经理",
	"元器件采购员",
	"元器件仓管员",
	"元器件财务",
	"元器件管理员",
)
ALL = (SALES, MANAGER, BUYER, STORE, FINANCE)
UNIFIED = {"Trade Purchasing", "Trade Sales", "Trade Stock", "Trade Finance", "Trade Management"}
# Report/ opens a report. View/ selects a view of the shared trade report.
AREAS = {
	"Trade Purchasing": (
		"采购",
		"shopping-cart",
		(BUYER, FINANCE),
		{
			"询价与下单": {
				"采购询价": "Request for Quotation",
				"供应商报价": "Supplier Quotation",
				"供应商比价": "Report/Component Purchase Comparison",
				"采购订单": "Purchase Order",
				"采购申请": "Material Request",
				"采购预算": "Budget",
			},
			"到货与退货": {
				"到货验收": "Component Goods Arrival",
				"采购入库与退货": "Purchase Receipt",
				"到货台账": "Report/Component Receiving Ledger",
				"采购发票": "Purchase Invoice",
			},
			"采购报表": {view: "View/" + view for view in ("采购明细表", "到货及时率", "采购价格趋势")},
		},
	),
	"Trade Stock": (
		"库存",
		"warehouse",
		(STORE, BUYER, SALES, MANAGER, FINANCE),
		{
			"收发与盘点": {
				"到货验收": "Component Goods Arrival",
				"采购入库": "Purchase Receipt",
				"拣货单": "Pick List",
				"销售出库": "Delivery Note",
				"调拨与领用": "Stock Entry",
				"库存盘点": "Stock Reconciliation",
			},
			"批次与库存": {
				"批次档案与拆盘": "Batch",
				"批次可用库存": "Report/Component Batch Stock",
				"库存预警": "Report/Component Stock Alerts",
				"库存成本台账": "Report/Component Inventory Valuation",
			},
			"库存报表": {
				view: "View/" + view
				for view in ("库存台账", "收发存汇总表", "库存周转天数", "呆滞／超期库存表", "库龄分析表")  # noqa: RUF001 - exact report name
			},
		},
	),
	"Trade Sales": (
		"销售",
		"shopping-bag",
		(SALES, MANAGER, FINANCE),
		{
			"询价到订单": {
				"客户询价": "Opportunity",
				"销售报价": "Quotation",
				"销售订单": "Sales Order",
				"履约与补货": "Report/Component Sales Fulfilment",
			},
			"发货与开票": {
				"发货申请与拣货": "Pick List",
				"销售出库与退货": "Delivery Note",
				"销售发票": "Sales Invoice",
			},
			"销售报表": {
				view: "View/" + view
				for view in ("销售明细表", "销售汇总表", "毛利分析表", "客户贡献度排行", "业务员业绩表")
			},
		},
	),
	"Trade Finance": (
		"财务结算",
		"wallet",
		(FINANCE,),
		{
			"应收应付与资金": {
				"销售应收单": "Sales Invoice",
				"采购应付单": "Purchase Invoice",
				"收付款": "Payment Entry",
				"往来核销": "Report/Component Settlement Ledger",
				"往来账龄": "Report/Component Party Ageing",
				"费用报销": "Component Expense Request",
				"资金账户": "Bank Account",
				"银行流水": "Bank Transaction",
				"银行对账": "Bank Reconciliation Tool",
			},
			"税票与抵扣": {
				"开票申请": "China Tax Invoice Request",
				"税务发票": "China Tax Invoice",
				"税票分摊与红冲": "Report/Component Tax Allocation",
				"进项抵扣批次": "China Input Tax Deduction Batch",
			},
			"凭证与月结": {
				"会计凭证": "China Accounting Voucher",
				"凭证与总账核对": "Report/Component Voucher Reconciliation",
				"七步月结": "Component Month Close",
				"正式报表版本": "China Report Snapshot",
			},
			"财务报表": {
				view: "View/" + view
				for view in ("应收账龄表", "应付账龄表", "费用明细表", "资产负债表", "利润表", "现金流量表")
			},
		},
	),
	"Trade Masters": (
		"基础资料",
		"database",
		ALL,
		{
			"物料与品牌": {
				"物料档案": "Item",
				"元器件物料清单": "Report/Component Item Register",
				"品牌": "Brand",
				"原厂": "Manufacturer",
				"物料分组": "Item Group",
				"客户价格表": "Price List",
			},
			"往来与仓库": {"客户": "Customer", "供应商": "Supplier", "仓库": "Warehouse", "计量单位": "UOM"},
		},
	),
	"Trade Service": (
		"售后与报关",
		"package-check",
		(*ALL, "Quality Manager"),
		{
			"客诉与索赔": {
				"客户质量问题": "Issue",
				"原厂索赔单": "Component Factory Claim",
				"原厂赔付结算": "Component Claim Settlement",
			},
			"进口与成本": {
				"进口报关单": "Component Customs Declaration",
				"到岸成本单": "Landed Cost Voucher",
			},
		},
	),
	"Trade Management": (
		"报表与权限",
		"chart-column",
		ALL,
		{
			"经营与审批": {
				"贸易报表中心": "Report/Component Trade Reports",
				"待办事项": "ToDo",
				"审批单": "Component Approval Request",
				"限时委托": "Component Approval Delegation",
			},
			"规则与授权": {
				"审批规则": "Component Approval Rule",
				"岗位配置": "Role Profile",
				"单据编码规则": "Company",
				"科目映射": "Page/china-statement-mapping",
				"仓库授权": "User Permission",
				"业务审计记录": "Component Audit Event",
			},
		},
	),
}


def link(label, target):
	if target.startswith("View/"):
		return dict(
			type="Link",
			label=label,
			link_type="Report",
			link_to="Component Trade Reports",
			route_options=json.dumps({"view": target.removeprefix("View/")}, ensure_ascii=False),
		)
	if target == "Material Request":
		return dict(
			type="Link",
			label=label,
			link_type="DocType",
			link_to=target,
			route_options=json.dumps({"material_request_type": "Purchase"}),
		)
	if target.startswith("Page/"):
		return dict(type="Link", label=label, link_type="Page", link_to=target.removeprefix("Page/"))
	if target.startswith("Report/"):
		return dict(type="Link", label=label, link_type="Report", link_to=target.split("/", 1)[1])
	return dict(type="Link", label=label, link_type="DocType", link_to=target)


def workspace(name, icon, roles, sequence):
	return dict(
		doctype="Workspace",
		name=name,
		title=name,
		label=name,
		app="component_trade",
		module="Component Trade",
		type="Workspace",
		public=1,
		hide_custom=1,
		icon=icon,
		sequence_id=sequence,
		roles=[{"role": role} for role in (*roles, ADMIN, "System Manager")],
	)


def sidebar(name, icon, items):
	return dict(
		doctype="Workspace Sidebar",
		name=name,
		title=name,
		app="component_trade",
		module="Component Trade",
		standard=1,
		header_icon=icon,
		items=items,
	)


def workspace_link(name, label, icon):
	return dict(type="Link", link_type="Workspace", link_to=name, label=label, icon=icon)


def widget(kind, name, col, index):
	return {"id": f"ct-{kind}-{index}", "type": kind, "data": {f"{kind}_name": name, "col": col}}


def write(document):
	slug = document["name"].lower().replace(" ", "_")
	if document["doctype"] == "Workspace":
		folder = APP / "component_trade/workspace" / slug
	else:
		folder = APP / "workspace_sidebar"
	folder.mkdir(parents=True, exist_ok=True)
	(folder / (slug + ".json")).write_text(json.dumps(document, ensure_ascii=False, indent=1) + "\n")


def build():
	home = workspace("Component Trade", "boxes", (*ALL, "Quality Manager"), 23)
	home["custom_blocks"] = [{"custom_block_name": "贸易业务导航", "label": "贸易业务导航"}]
	todo_filter = '[["ToDo","allocated_to","=",frappe.session.user],["ToDo","status","=","Open"]]'
	home["quick_lists"] = [
		{"label": "分配给我的待办", "document_type": "ToDo", "quick_list_filter": todo_filter}
	]
	home["content"] = json.dumps(
		[widget("custom_block", "贸易业务导航", 12, 0), widget("quick_list", "分配给我的待办", 12, 0)],
		ensure_ascii=False,
	)
	home_link = workspace_link("Component Trade", "贸易首页", "home")
	home_items = [home_link]
	for sequence, (name, (label, icon, roles, groups)) in enumerate(AREAS.items(), 24):
		area_link = workspace_link(name, label, icon)
		home_items.append(area_link)
		area = workspace(name, icon, roles, sequence)
		area["parent_page"] = "Component Trade"
		blocks, links, items = [], [], [area_link, home_link]
		if name in ("Trade Purchasing", "Trade Sales", "Trade Stock", "Trade Management", "Trade Finance"):
			area["custom_blocks"] = home["custom_blocks"]
			blocks.append(widget("custom_block", "贸易业务导航", 12, 0))
		for index, (group, targets) in enumerate(groups.items()):
			if name not in UNIFIED:
				blocks.append(widget("card", group, 4, index))
				links.append(dict(type="Card Break", label=group, link_count=len(targets)))
			items.append(dict(type="Section Break", label=group, collapsible=1))
			for text, target in targets.items():
				entry = link(text, target)
				items.append(dict(entry, child=1))
				if name in UNIFIED:
					continue
				if entry["link_type"] == "Report":
					entry["is_query_report"] = 1
				links.append(entry)
		area["links"] = links
		area["content"] = json.dumps(blocks, ensure_ascii=False)
		write(area)
		write(sidebar(name, icon, items))
	home_items.append(link("待办事项", "ToDo"))
	write(home)
	write(sidebar("Component Trade", "boxes", home_items))


if __name__ == "__main__":
	build()
