// Called after a fresh role login by verify_trade_desk.cjs.
const assert = require("node:assert/strict");
const path = require("node:path");

const screenshots = {
	Administrator: "M14/升级-贸易首页.png",
	"sales-a": "M02/升级-销售工作台.png",
	stock: "M02/升级-仓管工作台.png",
	finance: "M09/升级-财务复核工作台.png",
};
const examples = {
	"sales-a": ["待发销售订单", "Trade Sales", "Sales Order", {company: "Component Trade Lab", status: ["To Deliver and Bill", "To Deliver"]}],
	manager: ["待我审批", "Trade Management", "ToDo", {allocated_to: "manager@ct.example", reference_type: "Component Approval Request"}],
	buyer: ["待收采购订单", "Trade Purchasing", "Purchase Order", {company: "Component Trade Lab", status: ["To Receive and Bill", "To Receive"]}],
	stock: ["待拣货", "Trade Stock", "Pick List", {purpose: "Delivery", docstatus: "0"}],
	finance: ["待我复核的凭证", "Trade Finance", "China Accounting Voucher", {custom_component_review_state: "待复核", prepared_by: "finance@ct.example"}],
	"finance-b": ["待我记账的凭证", "Trade Finance", "China Accounting Voucher", {custom_component_review_state: "已复核", reviewed_by: "finance-b@ct.example", prepared_by: "finance-b@ct.example"}],
};

module.exports = async function verifyTradeQueues(page, name, output) {
	await page.getByRole("heading", {name: "业务工作台"}).waitFor();
	await page.locator("#account").filter({hasText: "Component Trade Lab"}).waitFor();
	await page.getByText("分配给我的待办", {exact: true}).waitFor();
	if (name === "Administrator") assert.equal(await page.locator(".area-title").count(), 7);
	if (name === "finance") assert.equal(await page.locator(".queue").filter({hasText: "待我记账的凭证"}).count(), 0);
	if (name === "finance-b") assert.equal(await page.locator(".queue").filter({hasText: "待我复核的凭证"}).count(), 0);
	if (screenshots[name]) {
		await page.waitForFunction(() => {
			const block = [...document.querySelectorAll("*")].find(el => el.shadowRoot?.querySelector(".queue"));
			return block && [...block.shadowRoot.querySelectorAll(".queue span")].every(el => el.textContent !== "");
		});
		await page.evaluate(() => document.fonts.ready);
		await page.screenshot({path: path.join(output, screenshots[name]), animations: "disabled"});
	}
	if (!examples[name]) return;
	const [label, , doctype, expected] = examples[name];
	const request = page.waitForRequest(req => {
		const url = new URL(req.url());
		return url.pathname.endsWith("frappe.desk.reportview.get_list") && url.searchParams.get("doctype") === doctype;
	});
	await page.locator(".queue").filter({hasText: label}).click();
	const query = new URL((await request).url());
	const filters = JSON.parse(query.searchParams.get("filters"));
	for (const [field, value] of Object.entries(expected)) {
		if (["prepared_by", "reviewed_by"].includes(field)) assert.deepEqual(filters[field], ["!=", value]);
		else if (Array.isArray(value)) assert.deepEqual(filters[field], ["in", value]);
		else assert.equal(String(filters[field]), String(value));
	}
	const dialog = page.getByRole("dialog").filter({has: page.getByRole("heading", {name: label, exact: true})});
	await dialog.locator('.trade-queue-rows[data-ready="true"]').waitFor();
	assert.equal(new URL(page.url()).pathname, "/desk/component-trade");
	await dialog.locator(".btn-modal-close").click();
	await dialog.waitFor({state: "hidden"});
	if (name === "stock") {
		await page.locator(".area-title").filter({hasText: "库存"}).click();
		await page.getByRole("link", {name: "拣货单", exact: true}).first().click();
		await page.waitForFunction(() => window.cur_list?.doctype === "Pick List" && cur_list.data?.length > 0);
		assert.equal(await page.evaluate(() => cur_list.filter_area.get().some(row => row[1] === "docstatus" && String(row[3]) === "0")), false);
	}
	console.log("岗位队列", name, label, doctype);
};
