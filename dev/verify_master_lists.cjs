// Check the ordinary Item, Customer and Supplier lists without modifying their records.
const assert = require("node:assert/strict");
const path = require("node:path");
const { chromium } = require("playwright");
const { login, settle } = require("./verify_trade_desk.cjs");

const itemFields = [
	"item_name", "name", "default_manufacturer_part_no", "brand", "default_item_manufacturer", "item_group",
	"custom_component_package", "description", "stock_uom", "custom_component_mpq", "custom_component_alternative_group",
	"trade_alternatives", "custom_component_rohs", "custom_component_reach", "country_of_origin", "customs_tariff_number",
	"shelf_life_in_days", "safety_stock", "trade_valuation_method", "trade_stock_account", "trade_sales_tax",
	"trade_purchase_tax", "disabled",
];
const sharedPartyFields = [
	"name", "custom_component_short_name", "tax_id", "trade_credit", "trade_bank", "trade_bank_number", "trade_terms_days",
	"trade_price_grade", "default_price_list", "custom_component_settlement", "default_currency", "custom_component_exchange_type",
	"trade_addresses", "trade_contacts", "trade_phones", "trade_emails", "trade_account", "disabled",
];
const cases = [
	["Item", "物料档案", "ICJX000001", itemFields],
	["Customer", "客户", "CGD00001", ["customer_name", "custom_component_buyer_type", ...sharedPartyFields]],
	["Supplier", "供应商", "SGD00001", ["supplier_name", "supplier_type", ...sharedPartyFields]],
];
const pictureDir = process.env.TRADE_MASTER_SCREENSHOTS || path.resolve(__dirname, "../output/playwright/M01");

function measureColumns({ fields, longField }) {
	const list = cur_list.$result[0];
	const rows = [...list.querySelectorAll(".list-row")];
	const headers = [...list.querySelectorAll(".list-row-head [data-trade-field]")];
	const errors = [];
	const keys = headers.map(header => header.dataset.tradeField);
	if (keys.length !== fields.length || fields.some(key => !keys.includes(key))) errors.push("表头不完整");
	if (keys.at(-1) !== "disabled") errors.push("末列不是状态");
	const bounds = headers.map(header => header.getBoundingClientRect());
	for (const [i, header] of headers.entries()) {
		if (!header.innerText.trim() || bounds[i].width < 1 || bounds[i].height < 1) errors.push("隐藏表头 " + keys[i]);
		if (i && bounds[i - 1].right > bounds[i].left + 1) errors.push("重叠表头 " + keys[i]);
	}
	function checkText(cell) {
		const bounds = cell.getBoundingClientRect();
		const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
		for (let node; (node = walker.nextNode());) {
			if (!node.textContent.trim()) continue;
			const raw = node.textContent;
			const range = document.createRange();
			range.setStart(node, raw.length - raw.trimStart().length);
			range.setEnd(node, raw.trimEnd().length);
			for (const r of range.getClientRects()) {
				if (r.width && (r.right > bounds.right + 1 || r.left < bounds.left - 1 ||
					r.bottom > bounds.bottom + 1 || r.top < bounds.top - 1)) {
					errors.push("文字溢出 " + cell.dataset.tradeField);
				}
			}
		}
	}
	for (const row of rows) {
		const cells = [...row.querySelectorAll("[data-trade-field]")];
		if (cells.length !== headers.length) errors.push("数据格数量与表头不一致");
		for (const [i, cell] of cells.entries()) {
			const rect = cell.getBoundingClientRect();
			if (keys[i] !== cell.dataset.tradeField || !cell.innerText.trim()) errors.push("字段或值缺失 " + keys[i]);
			if (!bounds[i] || Math.abs(bounds[i].left - rect.left) > 1 ||
				Math.abs(bounds[i].right - rect.right) > 1 || rect.height < 1) errors.push("表头未对齐 " + keys[i]);
			checkText(cell);
		}
	}
	// Exercise long/multiline text locally without changing any Frappe document.
	const cell = rows[0].querySelector('[data-trade-field="' + longField + '"]');
	const original = cell.textContent;
	cell.textContent = "规格与联系资料".repeat(20) + "\n" + "TPS7A123456789".repeat(12) + "\n末行";
	try { checkText(cell); } finally { cell.textContent = original; }
	return { errors: [...new Set(errors)], rows: rows.length, columns: keys.length };
}

async function checkViewport(page, dt, label, fields, width) {
	await page.setViewportSize({ width, height: width === 390 ? 850 : 960 });
	// Desk keeps its expanded desktop sidebar as a drawer after a resize.
	if (width === 390 && await page.locator(".overlay:visible").count()) {
		await page.mouse.click(width - 12, 200);
		await page.locator(".overlay:visible").waitFor({ state: "hidden" });
	}
	const table = page.locator(".result.trade-master-list:visible");
	const scroll = table.locator("..");
	await scroll.evaluate(el => el.scrollTo({ left: 0, top: 0, behavior: "instant" }));
	const metrics = await page.evaluate(measureColumns, { fields, longField: dt === "Item" ? "description" : "trade_emails" });
	assert.deepEqual(metrics.errors, [], dt + " " + width + " " + metrics.errors.join("、"));
	const first = table.locator(".list-row").first();
	const checkbox = first.locator(".list-row-checkbox");
	await checkbox.check();
	assert.equal(await checkbox.isChecked(), true);
	await checkbox.uncheck();
	if (width === 1920 || (width === 390 && dt === "Item")) {
		const filename = label + (width === 390 ? "-手机全字段.png" : "-需求字段列表.png");
		await page.screenshot({ path: path.join(pictureDir, filename), animations: "disabled" });
	}
	await scroll.evaluate(el => el.scrollTo({ left: el.scrollWidth, top: 0, behavior: "instant" }));
	const header = table.locator('.list-row-head [data-trade-field="disabled"]');
	const status = first.locator('[data-trade-field="disabled"]');
	const [h, c, viewport] = await Promise.all([header.boundingBox(), status.boundingBox(), scroll.boundingBox()]);
	assert.ok(h.x >= viewport.x - 1 && h.x + h.width <= Math.min(width, viewport.x + viewport.width) + 1,
		dt + " " + width + " 无法横向看全末列 " + JSON.stringify({ h, viewport }));
	assert.ok(Math.abs(h.x - c.x) <= 1 && Math.abs(h.width - c.width) <= 1, "滚动后表头与数据错位");
	if (width === 1920) await page.screenshot({ path: path.join(pictureDir, label + "-最右列.png"), animations: "disabled" });
	await scroll.evaluate(el => el.scrollTo({ left: 0, top: 0, behavior: "instant" }));
	console.log(label, width + "px", metrics.rows + "行", metrics.columns + "列", "表头、值、长文本、勾选及最右列通过");
}

(async () => {
	const browser = await chromium.launch({ channel: "chrome" });
	try {
		const page = await login(browser, "Administrator");
		await page.setViewportSize({ width: 1920, height: 960 });
		await page.getByRole("link", { name: "基础资料", exact: true }).first().click();
		for (const [doctype, label, name, fields] of cases) {
			await page.getByRole("link", { name: label, exact: true }).first().click();
			await page.waitForFunction(type => window.cur_list?.doctype === type && cur_list.data?.length, doctype);
			await settle(page);
			for (const width of [1920, 960, 390]) await checkViewport(page, doctype, label, fields, width);
			await page.setViewportSize({ width: 1920, height: 960 });
			if (doctype === "Item") {
				const mpn = page.locator('input[data-fieldname="default_manufacturer_part_no"]:visible');
				await mpn.fill("JX-LDO33");
				await mpn.press("Enter");
			}
			const row = page.locator(`.list-row:visible:has(.list-row-checkbox[data-name="${name}"])`);
			await row.waitFor();
			await settle(page);
			const rowText = await row.innerText();
			const expected = doctype === "Item" ? ["JX-LDO33-A", "晶芯", "SOT-23", "3.3", "PCS", "13%", "Stock In Hand"] :
				[doctype === "Customer" ? "华南器贸" : "华南晶芯", "电汇", "30", "CNY", doctype === "Customer" ? "200,000" : "300,000"];
			for (const value of [name, "启用", ...expected]) assert.ok(rowText.includes(value), doctype + " 列表缺值 " + value);
			if (doctype === "Customer") {
				const bankNumber = await page.evaluate(async customer => {
					const bank = (await frappe.db.get_value("Customer", customer, "custom_component_tax_bank")).message.custom_component_tax_bank;
					return (await frappe.db.get_value("Bank Account", bank, "bank_account_no")).message.bank_account_no;
				}, name);
				assert.ok(bankNumber);
				assert.equal(await row.locator('[data-trade-field="trade_bank_number"]').innerText(), bankNumber);
			}
			await row.locator(".list-subject a").first().click();
			await page.waitForFunction(name => window.cur_frm?.doc?.name === name, name);
			await settle(page);
			if (doctype === "Item") {
				await page.goBack();
				const mpn = page.locator('input[data-fieldname="default_manufacturer_part_no"]:visible');
				await mpn.fill("");
				await mpn.press("Enter");
				await page.waitForFunction(() => cur_list.data?.some(item => !item.default_manufacturer_part_no?.includes("JX-LDO33")));
			}
			console.log(label, name, "可从列表打开原始档案");
		}
	} finally {
		await browser.close();
	}
})().catch(error => { console.error(error); process.exitCode = 1; });
