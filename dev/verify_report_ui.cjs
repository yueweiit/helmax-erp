// Run with a local Playwright installation and Chrome: node dev/verify_report_ui.cjs
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");
const root = path.resolve(__dirname, "..");
const output = process.env.TRADE_SCREENSHOTS || path.join(root, "output/playwright");
const base = process.env.TRADE_TEST_URL || "http://127.0.0.1:18116";
const password =
	process.env.TRADE_TEST_PASSWORD ||
	fs.readFileSync(path.join(__dirname, ".state/config/lab-password"), "utf8").trim();

async function link(page, label) {
	const target = page.getByRole("link", { name: label, exact: true }).first();
	const href = await target.getAttribute("href");
	assert.ok(href && !href.includes("?"), label + " should use the normal menu entry");
	await target.click();
}
async function rows(page, report, view) {
	await page.waitForFunction(
		([name, kind]) => {
			const r = window.frappe?.query_report;
			return (
				r?.report_name === name &&
				r?.data?.length &&
				r.get_filter_value("view", false) === (kind || null) &&
				r.datatable?.wrapper?.offsetHeight &&
				!r.$report?.is(":hidden") &&
				r.last_ajax?.readyState === 4
			);
		},
		[report, view],
		{ timeout: 30000 },
	);
	const modal = page.locator(".modal.show:visible");
	assert.equal(await modal.count(), 0, (await modal.allTextContents()).join(" "));
	return page.evaluate(() => ({
		count: frappe.query_report.data.length,
		values: frappe.query_report.get_filter_values(),
	}));
}
async function capture(page, module, file) {
	await page.keyboard.press("Escape");
	await page.locator(".page-title:visible").last().click();
	// The chart uses SVG animations outside the browser CSS animation controls.
	await page.waitForTimeout(600);
	await page.screenshot({
		path: path.join(output, module, file + ".png"),
		animations: "disabled",
	});
}
async function login(browser, user) {
	const page = await browser.newPage({
		viewport: { width: 1550, height: 940 },
		acceptDownloads: true,
	});
	await page.goto(base + "/login");
	await page.locator("#login_email").fill(user);
	await page.locator("#login_password").fill(password);
	await page.locator(".btn-login:visible").click();
	await page.waitForURL("**/desk/component-trade");
	return page;
}
async function reportMenus(browser) {
	const page = await login(browser, "Administrator");
	const errors = [];
	page.on("pageerror", error => errors.push(error.message));
	const sidebar = page.locator(".body-sidebar");
	const click = view => sidebar.getByRole("link", { name: view, exact: true }).click();
	const highlighted = sidebar.locator(".active-sidebar .sidebar-item-label:visible");
	const groups = {
		库存: ["库存台账", "收发存汇总表", "库存周转天数", "呆滞／超期库存表", "库龄分析表"],
		采购: ["采购明细表", "到货及时率", "采购价格趋势"],
		销售: ["销售明细表", "销售汇总表", "毛利分析表", "客户贡献度排行", "业务员业绩表"],
		财务结算: ["应收账龄表", "应付账龄表", "费用明细表", "资产负债表", "利润表", "现金流量表"],
	};
	function isViewQuery(url, view) {
		return url.pathname.endsWith("query_report.run")
			&& url.searchParams.get("report_name") === "Component Trade Reports"
			&& JSON.parse(url.searchParams.get("filters") || "{}").view === view;
	}
	async function check(view, navigate) {
		const [response] = await Promise.all([
			page.waitForResponse(response => isViewQuery(new URL(response.url()), view)),
			navigate(),
		]);
		assert.equal(response.status(), 200, view);
		const { columns, result } = (await response.json()).message;
		await page.waitForFunction(({ view, count }) => {
			const r = window.frappe?.query_report;
			return r?.get_filter_value("view", false) === view && r.last_ajax?.readyState === 4
				&& new URLSearchParams(location.search).get("view") === view && r.data?.length === count;
		}, { view, count: result.length });
		await page.evaluate(() => frappe.after_ajax());
		assert.deepEqual(await highlighted.allInnerTexts(), [view]);
		const visibleColumns = await page.evaluate(() => {
			const r = frappe.query_report;
			return r.$report.is(":visible")
				? r.datatable.datamanager.getColumns().map(c => c.id).filter(id => id !== "_rowIndex")
				: [];
		});
		assert.deepEqual(visibleColumns, result.length ? columns.map(c => c.fieldname) : [], view);
	}
	for (const [group, views] of Object.entries(groups)) {
		await link(page, group);
		if (group === "库存") {
			// Click a second menu while the first ever report script is still loading.
			await page.route("**/frappe.desk.query_report.get_script*", async route => {
				await click("库存台账");
				await route.continue();
			}, { times: 1 });
			await check("库存台账", () => click("库龄分析表"));
		}
		for (const view of views) {
			await check(view, () => click(view));
		}
		if (group === "销售") {
			const view = "销售明细表";
			const selector = page.locator("select[data-fieldname=view]:visible");
			assert.equal(await selector.inputValue(), "业务员业绩表");
			let release;
			const resume = new Promise(resolve => { release = resolve; });
			const isDetailQuery = url => isViewQuery(url, view);
			await page.route(isDetailQuery, async route => {
				await resume;
				await route.continue();
			}, { times: 1 });
			await check(view, async () => {
				try {
					await Promise.all([
						page.waitForRequest(req => isDetailQuery(new URL(req.url()))),
						selector.selectOption(view),
					]);
					assert.equal(await selector.inputValue(), view);
					assert.equal(new URL(page.url()).searchParams.get("view"), view);
					assert.deepEqual(await highlighted.allInnerTexts(), [view], "报表加载期间");
				} finally { release(); }
			});
			await capture(page, "M06", "销售明细表与左侧菜单");
			assert.deepEqual(await highlighted.allInnerTexts(), [view], "报表渲染完成后");
			await check(view, () => page.reload());
		}
		if (group === "库存") {
			await check("呆滞／超期库存表", () => page.goBack());
			await check("库龄分析表", () => page.goForward());
			await check("销售汇总表", () => page.locator("select[data-fieldname=view]:visible").selectOption("销售汇总表"));
			await click("销售订单");
			await page.getByRole("tab", { name: /销售订单/, selected: true }).waitFor();
			await page.getByRole("tab").getByText("贸易报表中心", { exact: true }).click();
			await page.waitForURL(url => url.searchParams.get("view") === "销售汇总表");
			assert.deepEqual(await highlighted.allInnerTexts(), ["销售汇总表"]);
			await check("销售汇总表", () => page.reload());
		}
		await link(page, "贸易首页");
		console.log(group, views.length, "个报表菜单通过");
	}
	assert.deepEqual(errors, []);
	await page.close();
}
async function finance(browser) {
	const page = await login(browser, "finance@ct.example");
	await link(page, "财务结算");
	await link(page, "往来账龄");
	const ageing = await rows(page, "Component Party Ageing");
	assert.equal(ageing.values.company, "Component Trade Lab");
	assert.equal(await page.getByPlaceholder("公司").isVisible(), false);
	await capture(page, "M07", "升级-账龄");

	await link(page, "往来核销");
	const invoice = page.getByPlaceholder("业务发票");
	await invoice.fill("SI2026110001");
	await page
		.locator(".awesomplete [role=option]:visible")
		.filter({ hasText: "SI2026110001" })
		.first()
		.click();
	const ledger = await rows(page, "Component Settlement Ledger");
	assert.equal(ledger.count, 3);
	await capture(page, "M07", "升级-逐笔核销");
	await page
		.locator("select[data-fieldname=source_type]:visible")
		.selectOption("Purchase Invoice");
	assert.equal(await invoice.inputValue(), "");
	await invoice.fill("PI");
	const option = page
		.locator(".awesomplete [role=option]:visible p[title]")
		.filter({ hasText: /PI[0-9-]|PINV/ })
		.first();
	await option.waitFor();
	assert.doesNotMatch(await option.innerText(), /SI202611/);
	const refreshed = page.waitForResponse(
		(response) =>
			decodeURIComponent(response.url()).includes("Component Settlement Ledger") &&
			decodeURIComponent(response.url()).includes("Purchase Invoice") &&
			response.url().includes("query_report.run"),
	);
	await option.click();
	assert.equal((await refreshed).status(), 200);

	await link(page, "凭证与总账核对");
	const gl = await rows(page, "Component Voucher Reconciliation");
	assert.equal(gl.values.company, "Component Trade Lab");
	await capture(page, "M09", "升级-凭证核对");
	await link(page, "贸易首页");
	await link(page, "报表与权限");
	await link(page, "贸易报表中心");
	const start = await rows(page, "Component Trade Reports", "应收账龄表");
	const view = page.locator("select[data-fieldname=view]:visible");
	await view.selectOption("销售明细表");
	await rows(page, "Component Trade Reports", "销售明细表");
	await page.locator(".dt-cell:visible").filter({ hasText: "未税本币金额" }).first().waitFor();
	await capture(page, "M11", "升级-贸易报表");
	await view.selectOption("利润表");
	await rows(page, "Component Trade Reports", "利润表");
	await page
		.getByText(/正式版本/)
		.first()
		.waitFor();
	assert.equal(await page.getByPlaceholder("公司").isVisible(), true);
	const statement = await page.evaluate(() => frappe.query_report.get_filter_values());
	assert.equal(statement.company, "Component Trade Lab");
	assert.equal(statement.from_date, "2026-10-01");
	await capture(page, "M11", "升级-本账套财报");
	console.log(JSON.stringify({ ageing, ledger, gl, start, statement }));

	const historical = new URL(base + "/desk/query-report/Component%20Trade%20Reports");
	historical.search = new URLSearchParams({
		view: "利润表",
		company: "CT Closing Lab",
		from_date: "2026-10-01",
		to_date: "2026-10-31",
	});
	await page.goto(historical.toString());
	const original = await rows(page, "Component Trade Reports", "利润表");
	assert.equal(original.values.company, "CT Closing Lab");
	assert.equal(original.values.from_date, "2026-10-01");
	await page
		.getByText(/已结账 · 正式版本/)
		.first()
		.waitFor();
	const from = page.getByPlaceholder("起始日");
	await from.fill("2026-11-12");
	await from.press("Tab");
	await page
		.getByText(/2026-11-01 至 2026-11-30 .*未结账/)
		.first()
		.waitFor();
	console.log("历史链接保留公司和期间，改选日期自动查询完整11月并标明未结账");
	await page.close();
}

async function remainingReports(browser) {
	const page = await login(browser, "Administrator");
	const executions = [];
	const definitions = new Map();
	let selectedOrder;
	page.on("request", request => {
		const url = new URL(request.url());
		if (!url.pathname.endsWith("query_report.run") || !url.searchParams.has("report_name")) return;
		executions.push({
			name: url.searchParams.get("report_name"),
			filters: JSON.parse(url.searchParams.get("filters")),
		});
	});
	// Alongside the four screenshot reports, visit every other report with required filters.
	const groups = {
		库存: ["批次可用库存", "库存预警", "库存成本台账"],
		采购: ["供应商比价"],
		财务结算: ["税票分摊与红冲"],
		销售: ["履约与补货"],
	};
	for (const [group, reports] of Object.entries(groups)) {
		await link(page, group);
		for (const label of reports) {
			const target = page.getByRole("link", { name: label, exact: true }).first();
			const name = decodeURIComponent((await target.getAttribute("href")).split("/").pop());
			const run = page.waitForResponse((response) => {
				const url = new URL(response.url());
				return (
					url.pathname.endsWith("query_report.run") &&
					url.searchParams.get("report_name") === name
				);
			});
			const loaded = page.waitForResponse((r) =>
				r.url().includes("/frappe.desk.query_report.get_script"),
			);
			await link(page, label);
			const response = await loaded;
			assert.equal(response.status(), 200, label);
			const script = (await response.json()).message;
			definitions.set(name, script.filters);
			assert.ok(
				script.filters.some((f) => f.mandatory),
				label,
			);
			if (label === "履约与补货") {
				await page.getByPlaceholder("销售订单").fill("SO");
				const option = page
					.locator(".awesomplete [role=option]:visible p[title]")
					.filter({ hasText: /SO[-0-9]/ })
					.first();
				selectedOrder = await option.getAttribute("title");
				try {
					await option.click({ timeout: 5000 });
				} catch (error) {
					const dialogs = await page.locator(".modal.show:visible").allInnerTexts();
					assert.deepEqual(dialogs, [], JSON.stringify({ dialogs, executions }));
					throw error;
				}
			}
			assert.equal((await run).status(), 200, name);
			if (label === "履约与补货") {
				const rendered = await rows(page, name);
				assert.equal(rendered.values.sales_order, selectedOrder);
			}
			assert.equal(await page.locator(".modal.show:visible").count(), 0);
			console.log(
				group,
				label,
				script.filters.filter((f) => f.mandatory).map((f) => f.fieldname),
			);
		}
		await link(page, "贸易首页");
	}
	for (const { name, filters } of executions) {
		const fields = definitions.get(name);
		if (!fields) continue;
		const names = fields.map(f => f.fieldname);
		assert.ok(Object.keys(filters).every(k => names.includes(k)), JSON.stringify({ name, filters }));
		assert.ok(fields.filter(f => f.mandatory).every(f => filters[f.fieldname]), JSON.stringify({ name, filters }));
		if (name === "Component Sales Fulfilment") assert.equal(filters.sales_order, selectedOrder);
	}
	await page.close();
}

async function roles(browser) {
	for (const [account, expected] of [
		["sales-a", "销售明细表"],
		["buyer", "采购明细表"],
		["stock", "库存台账"],
	]) {
		const page = await login(browser, account + "@ct.example");
		await link(page, "报表与权限");
		await link(page, "贸易报表中心");
		const current = await rows(page, "Component Trade Reports", expected);
		assert.deepEqual(await page.locator(".body-sidebar .active-sidebar .sidebar-item-label").allInnerTexts(), ["贸易报表中心"]);
		assert.equal(current.values.company, "Component Trade Lab");
		assert.ok(
			!(await page.locator("select[data-fieldname=view]:visible").innerText()).includes(
				"利润表",
			),
		);
		if (account === "stock") {
			const downloaded = page.waitForEvent("download");
			await page.getByRole("button", { name: "下载完整库存 Excel" }).click();
			const file = await downloaded;
			assert.ok(file.suggestedFilename().endsWith(".xlsx"));
			assert.equal(await file.failure(), null);
		}
		console.log(account, expected, current.count);
		await page.close();
	}
}

(async () => {
	const browser = await chromium.launch({ channel: "chrome", headless: true });
	try {
		await reportMenus(browser);
		await finance(browser);
		await roles(browser);
		await remainingReports(browser);
	} finally {
		await browser.close();
	}
})().catch((error) => {
	console.error(error);
	process.exitCode = 1;
});
