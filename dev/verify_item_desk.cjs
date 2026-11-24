// Verify the native Item list and the customer's native reconciliation print path on the demo site.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("playwright");

const root = path.resolve(__dirname, "..");
const base = process.env.TRADE_TEST_URL || "http://127.0.0.1:18116";
const password = fs.readFileSync(path.join(__dirname, ".state/config/lab-password"), "utf8").trim();

async function login(browser, user, failures) {
	const page = await browser.newPage({viewport: {width: 1550, height: 930}, acceptDownloads: true});
	page.on("request", req => {
		if ([req.url(), req.postData()].some(value => value?.includes("client_akivision"))) failures.push(req.url());
	});
	page.on("response", res => {
		if (res.url().includes("/api/") && res.status() >= 400) {
			failures.push(res.status() + " " + res.url());
			console.error("接口失败", res.status(), res.url());
		}
	});
	page.on("pageerror", error => failures.push(error.message));
	await page.goto(base + "/login");
	await page.locator("#login_email").fill(user);
	await page.locator("#login_password").fill(password);
	await page.locator("button.btn-login").click();
	await page.waitForURL("**/desk/component-trade");
	return page;
}

async function settle(page) {
	await page.evaluate(async () => {
		await new Promise(resolve => frappe.after_ajax(resolve));
		await document.fonts.ready;
	});
	const modal = page.locator(".modal.show:visible");
	assert.equal(await modal.count(), 0, (await modal.allInnerTexts()).join(" "));
}

async function checkItems(page, account) {
	await page.getByRole("link", {name: "基础资料", exact: true}).first().click();
	await page.getByRole("link", {name: "物料档案", exact: true}).first().click();
	const rows = page.locator(".list-row-container .list-row:visible");
	await rows.first().waitFor();
	await page.reload();
	await rows.first().waitFor();
	await settle(page);
	const initial = await rows.count();
	// Frappe throttles list refreshes for 1 s, including the first page load.
	await page.waitForTimeout(1050);
	await page.getByRole("button", {name: "加载更多", exact: true}).click();
	await page.waitForFunction(n => [...document.querySelectorAll(".list-row-container .list-row")].filter(row => row.offsetHeight).length > n, initial);
	await settle(page);
	await page.waitForTimeout(1050);
	const group = page.locator('input[data-fieldname="item_group"]:visible');
	await group.fill("集成电路");
	await page.locator(".awesomplete [role=option]:visible").filter({hasText: "集成电路"}).first().click();
	await page.waitForFunction(() => cur_list.data?.length && cur_list.data.every(d => d.item_group === "集成电路"));
	await settle(page);
	if (account === "Administrator") await page.screenshot({path: path.join(root, "output/playwright/M01/统一-物料分组筛选.png")});
	const row = rows.first();
	const name = await row.locator(".list-row-checkbox").getAttribute("data-name");
	await row.locator(".list-row-checkbox").check();
	await page.locator(".actions-btn-group:visible button:visible").first().click();
	await page.locator(".dropdown-menu:visible").getByText("导出", {exact:true}).click();
	const dialog = page.getByRole("dialog");
	await dialog.getByText("将导出一笔记录", {exact: true}).waitFor();
	// Choose CSV so the selected item code can be verified inside the downloaded file.
	await dialog.locator('select[data-fieldname="file_type"]').selectOption("CSV");
	const downloaded = page.waitForEvent("download");
	await dialog.locator("button.btn-primary").click();
	const file = await downloaded;
	assert.equal(await file.failure(), null);
	assert.match(file.suggestedFilename(), /\.csv$/i);
	const csv = fs.readFileSync(await file.path(), "utf8");
	assert.ok(csv.includes(name), "The exported row should contain the selected item code");
	if (await dialog.isVisible()) await page.keyboard.press("Escape");
	await dialog.waitFor({state: "hidden"});
	await row.locator(".list-row-checkbox").uncheck();
	const target = page.locator('a[href$="/item/' + name + '"]:visible').first();
	await target.click();
	await page.waitForFunction(key => window.cur_frm?.doc?.name === key, name);
	const firstTab = page.locator('.form-tabs-list .nav-link.active');
	await firstTab.filter({hasText: "基本资料"}).first().waitFor();
	await settle(page);
	assert.equal(await page.locator(".form-tabs-list .nav-link:visible").filter({hasText: /制造|生产/}).count(), 0);
	assert.equal(await page.locator(".form-tabs-list .nav-link:visible").filter({hasText: "定价"}).count(),
		account === "Administrator" ? 1 : 0);
	assert.equal(await page.locator('.frappe-control[data-fieldname="is_fixed_asset"]:visible').count(), 0);
	const part = page.locator('.frappe-control[data-fieldname="default_manufacturer_part_no"]:visible');
	await part.waitFor();
	const partNo = await page.evaluate(() => cur_frm.doc.default_manufacturer_part_no);
	assert.ok(partNo);
	const edit = part.locator("input:visible");
	assert.equal(await edit.count() ? await edit.inputValue() : await part.locator(".like-disabled-input:visible").innerText(), partNo);
	await page.locator('.frappe-control[data-fieldname="default_item_manufacturer"]:visible').waitFor();
	const picture = account === "Administrator" ? "统一-物料原厂资料.png" : "统一-采购员物料档案.png";
	await page.screenshot({path: path.join(root, "output/playwright/M01", picture)});
	await page.goBack();
	await group.waitFor();
	await group.fill("");
	await group.press("Tab");
	await settle(page);
	await page.addInitScript(() => localStorage.removeItem("sidebar_item_map"));
	await page.goto(base + "/desk/item/" + encodeURIComponent(name));
	await page.waitForFunction(key => window.cur_frm?.doc?.name === key &&
		frappe.app.sidebar.sidebar_title === "Trade Masters", name);
	await page.locator('.frappe-control[data-fieldname="default_manufacturer_part_no"]:visible').waitFor();
	await settle(page);
	console.log(account, "物料", initial, "行后加载更多，集成电路筛选、选中行导出、原单直达与基础资料侧栏通过", name, file.suggestedFilename());
}

async function checkMasterFields(page) {
	const code = "ICJX000001";
	const form = page.locator(".form-layout:visible");
	const field = name => form.locator('.frappe-control[data-fieldname="' + name + '"]:visible');
	const summary = field("custom_component_trade_defaults");
	await page.setViewportSize({width: 1700, height: 1080});
	await page.goto(base + "/desk/item/" + code);
	await summary.getByText("13%", {exact: true}).first().waitFor();
	const required = ["item_code", "item_name", "brand", "item_group", "default_manufacturer_part_no",
		"default_item_manufacturer", "custom_component_package", "description", "stock_uom", "custom_component_mpq",
		"custom_component_alternative_group", "custom_component_rohs", "custom_component_reach", "country_of_origin",
		"customs_tariff_number", "shelf_life_in_days", "safety_stock", "valuation_method", "disabled"];
	for (const key of required) await field(key).waitFor();
	assert.equal(await summary.getByText("13%", {exact: true}).count(), 2);
	await summary.getByText("Stock In Hand - CTL", {exact:true}).waitFor();
	await summary.getByRole("link", {name: /ICJX000002/}).waitFor();
	const shots = path.join(root, "output/playwright/M01");
	await page.screenshot({path:path.join(shots, "需求字段-物料基本资料.png")});
	await summary.scrollIntoViewIfNeeded();
	await page.screenshot({path:path.join(shots, "需求字段-物料税率与替代.png")});
	await settle(page);
	await page.goto(base + "/desk/item");
	await page.getByRole("button", {name: "添加物料"}).click();
	await page.waitForFunction(() => window.cur_frm?.doctype === "Item" && cur_frm.is_new());
	await field("item_group").locator("input:visible").fill("集成电路");
	await page.locator(".awesomplete [role=option]:visible").filter({hasText: "集成电路"}).first().click();
	await summary.getByText("13%", {exact:true}).first().waitFor();
	await field("brand").locator("input:visible").fill("晶芯");
	await page.locator(".awesomplete [role=option]:visible").filter({hasText: "晶芯（测试）"}).first().click();
	await page.waitForFunction(() => cur_frm.doc.default_item_manufacturer === "晶芯原厂（测试）");
	await settle(page);
	await page.screenshot({path:path.join(shots, "需求字段-新建物料.png")});
	console.log("新旧物料在原生完整表单展示，18项需求和继承税率、库存科目、替代原单已核对。");
}

async function checkRegister(page) {
	await page.setViewportSize({width: 1920, height: 960});
	await page.getByRole("link", {name: "基础资料", exact: true}).first().click();
	await page.getByRole("link", {name: "元器件物料清单", exact: true}).first().click();
	const rows = page.locator(".dt-scrollable .dt-row[data-row-index]");
	await rows.first().waitFor();
	await settle(page);
	for (const width of [1920, 960]) {
		await page.setViewportSize({width, height: 960});
		await checkRegisterLayout(page);
		await page.evaluate(() => {
			const body = frappe.query_report.datatable.bodyScrollable;
			body.scrollTop = body.scrollHeight;
		});
		await page.screenshot({path: path.join(root, "output/playwright/M01", "物料清单-" + width + ".png"), animations: "disabled"});
	}

	// Exercise lengths absent from the demo data in this browser's report response only.
	const examples = [
		"高精度低噪声工业级隔离模拟信号转换器带温度补偿和过压保护".repeat(3),
		"TPS7A4701RGWRQ1".repeat(8),
	];
	await page.route("**/frappe.desk.query_report.run?*", async route => {
		const response = await route.fetch();
		const json = await response.json();
		examples.forEach((name, index) => { json.message.result[index].item_name = name; });
		await route.fulfill({response, json});
	});
	await page.reload();
	await rows.first().waitFor();
	await page.waitForFunction(name => frappe.query_report.data?.[0]?.item_name === name, examples[0]);
	for (const width of [960, 1920]) {
		await page.setViewportSize({width, height: 960});
		await checkRegisterLayout(page);
	}

	const header = page.locator(".dt-row-header .dt-cell").filter({hasText: "物料编码"});
	await header.hover();
	await header.locator(".dt-dropdown__toggle").click();
	await page.locator('.dt-dropdown__list-item[data-index="1"]:visible').click();
	await page.waitForFunction(() => frappe.query_report.datatable.datamanager.getColumns()
		.some(column => column.id === "name" && column.sortOrder === "desc"));
	const {name, colIndex} = await page.evaluate(() => ({
		name: frappe.query_report.data[0].name,
		colIndex: frappe.query_report.datatable.datamanager.getColumns().find(column => column.id === "name").colIndex,
	}));
	const filter = page.locator('.dt-header [data-col-index="' + colIndex + '"] .dt-filter');
	await filter.fill(name);
	await filter.press("Enter");
	await page.waitForFunction(() => document.querySelectorAll(".dt-scrollable .dt-row[data-row-index]").length === 1);
	await rows.first().locator('a[data-doctype="Item"]').click();
	await page.waitForFunction(key => window.cur_frm?.doctype === "Item" && cur_frm.doc.name === key, name);
	await settle(page);
	console.log("元器件物料清单：宽、窄屏实测文字边界、余宽、长名称、排序、列筛选、原单链接均通过。");
}

async function checkRegisterLayout(page) {
	await page.waitForFunction(() => {
		const dt = frappe.query_report?.datatable;
		if (!dt) return false;
		const grid = dt.datatableWrapper.getBoundingClientRect();
		const last = dt.header.querySelector(".dt-row-header")?.lastElementChild?.getBoundingClientRect();
		return last && Math.abs(grid.width - dt.bodyScrollable.getBoundingClientRect().width) < 3
			&& last.right >= grid.right - 16;
	});
	const result = await page.evaluate(async () => {
		const dt = frappe.query_report.datatable;
		const body = dt.bodyScrollable;
		const columns = dt.datamanager.getColumns().filter(c => c.id === "name" || c.id === "item_name");
		const errors = [];
		const seen = new Set();
		const painted = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
		for (let top = 0; ; top += Math.max(1, body.clientHeight)) {
			body.scrollTop = top;
			await painted();
			for (const row of body.querySelectorAll(".dt-row[data-row-index]")) {
				seen.add(row.dataset.rowIndex);
				for (const column of columns) {
					const cell = row.querySelector('[data-col-index="' + column.colIndex + '"]');
					const content = cell.querySelector(".dt-cell__content");
					const text = document.createTreeWalker(content, NodeFilter.SHOW_TEXT);
					const box = cell.getBoundingClientRect();
					const rowBottom = row.getBoundingClientRect().bottom;
					while (text.nextNode()) {
						const value = text.currentNode.textContent;
						if (!value.trim()) continue;
						const range = document.createRange();
						range.setStart(text.currentNode, value.length - value.trimStart().length);
						range.setEnd(text.currentNode, value.trimEnd().length);
						for (const rect of range.getClientRects()) {
							if (rect.right > box.right + 1 || rect.bottom > Math.min(rowBottom, box.bottom) + 1 ||
								rect.left < box.left - 1 || rect.top < box.top - 1) {
								errors.push([row.dataset.rowIndex, column.id, value.trim()]);
								break;
							}
						}
					}
				}
			}
			if (body.scrollTop + body.clientHeight >= body.scrollHeight - 1) break;
		}
		if (seen.size !== frappe.query_report.data.length) errors.push(["checked rows", seen.size, frappe.query_report.data.length]);
		body.scrollTop = 0;
		await painted();
		const grid = dt.datatableWrapper.getBoundingClientRect();
		const last = dt.header.querySelector(".dt-row-header").lastElementChild.getBoundingClientRect();
		body.scrollLeft = body.scrollWidth;
		await painted();
		const endHeader = dt.header.querySelector(".dt-row-header").lastElementChild.getBoundingClientRect();
		const endCell = body.querySelector(".dt-row[data-row-index]").lastElementChild.getBoundingClientRect();
		if (Math.abs(endHeader.right - endCell.right) > 2 || endCell.right > grid.right + 2) {
			errors.push(["last column after scrolling", endHeader.right, endCell.right, grid.right]);
		}
		body.scrollLeft = 0;
		await painted();
		return {width: innerWidth, bodyWidth: body.clientWidth, gridRight: grid.right, lastRight: last.right,
			endHeader: endHeader.right, endCell: endCell.right, rows: seen.size, errors};
	});
	console.log("物料清单布局", result);
	assert.deepEqual(result.errors, []);
}

async function checkStatement(page) {
	await page.goto(base + "/desk/china-reconciliation-statement/CNR-2026-00002");
	await page.waitForFunction(() => window.cur_frm?.doc?.name === "CNR-2026-00002");
	await settle(page);
	assert.equal(await page.getByRole("button", {name: "导出客户对账单 PDF"}).count(), 0);
	await page.keyboard.press(process.platform === "darwin" ? "Meta+p" : "Control+p");
	await page.waitForURL("**/desk/print/**");
	await page.getByRole("button", {name: "PDF", exact: true}).waitFor();
	await page.waitForFunction(() => [...document.querySelectorAll("iframe")].some(frame => frame.offsetHeight > 400 && frame.contentDocument?.body?.innerText.includes("CNR-2026-00002")));
	await settle(page);
	await page.screenshot({path: path.join(root, "output/playwright/M07/统一-客户对账单打印.png")});
	const pdf = page.context().waitForEvent("response", r => r.url().includes("download_pdf"));
	await page.getByRole("button", {name: "PDF", exact: true}).click();
	const res = await pdf;
	assert.equal(res.status(), 200);
	// Chrome renders inline PDFs through its built-in viewer. Read the same signed-in URL as bytes.
	assert.match(res.headers()["content-type"], /application\/pdf/);
	const file = await page.request.get(res.url());
	assert.equal(file.status(), 200);
	assert.ok((await file.body()).subarray(0, 5).equals(Buffer.from("%PDF-")));
	console.log("对账单 CNR-2026-00002 的原生打印和 PDF 导出通过");
}

(async () => {
	const browser = await chromium.launch({channel: "chrome"});
	const failures = [];
	try {
		if (process.argv.includes("masters")) {
			await checkMasterFields(await login(browser, "Administrator", failures));
			assert.deepEqual(failures, []);
			return;
		}
		if (process.argv.includes("register")) {
			await checkRegister(await login(browser, "buyer@ct.example", failures));
			assert.deepEqual(failures, []);
			return;
		}
		for (const account of ["Administrator", "buyer@ct.example"]) {
			const page = await login(browser, account, failures);
			await checkItems(page, account);
			await page.close();
		}
		await checkStatement(await login(browser, "finance@ct.example", failures));
		assert.deepEqual(failures, []);
		console.log("缺失应用请求 0，失败 API 请求 0，未捕获页面错误 0");
	} finally {
		await browser.close();
	}
})().catch(error => { console.error(error); process.exitCode = 1; });
