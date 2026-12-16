// Run via Windows Node in this WSL setup while the local Chromium CDP endpoint is available.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("../../erpnext.official/node_modules/playwright");

const root = "http://127.0.0.1:18116";
const password = fs.readFileSync(path.join(__dirname, ".state/config/lab-password"), "utf8").trim();
const screenshots = path.resolve(__dirname, "../output/playwright");

async function main() {
	const browser = await chromium.connectOverCDP("http://127.0.0.1:9222");
	const context = browser.contexts()[0];
	const page = await context.newPage();
	async function call(method, args = {}) {
		return page.evaluate(
			async ({ method, args }) => {
				const response = await frappe.call({ method, args });
				if (response.exc) throw new Error(response._server_messages || response.exc);
				return response.message;
			},
			{ method, args },
		);
	}
	async function get(doctype, name) {
		return call("frappe.client.get", { doctype, name });
	}
	async function save(doc) {
		return call("frappe.client.save", { doc });
	}
	try {
		await page.goto(root + "/desk/component-trade");
		await page.waitForFunction(() => window.frappe?.call);
		if (!(await page.evaluate(() => window.frappe?.session?.user === "Administrator"))) {
			await page.goto(root + "/login");
			await page.locator("#login_email").fill("Administrator");
			await page.locator("#login_password").fill(password);
			await page.locator("button.btn-login").click();
			await page.waitForFunction(() => window.frappe?.session?.user === "Administrator", { timeout: 60000 });
		}

		// Existing imported stock fixtures, each with positive stock in the qualified warehouse.
		const staleItem = await get("Item", "ICJX000001");
		const staleBatch = await get("Batch", "MAT-PRE-2026-00001-1");
		const expiryItem = await get("Item", "ICJX000002");
		const expiryBatch = await get("Batch", "MAT-PRE-2026-00004-1");
		assert.equal(staleBatch.item, staleItem.name);
		assert.equal(expiryBatch.item, expiryItem.name);

		staleItem.custom_component_idle_days = 1;
		await save(staleItem);
		expiryItem.shelf_life_in_days = 1;
		await save(expiryItem);
		expiryBatch.custom_component_arrived_on = "2026-11-29";
		await save(expiryBatch);

		const staleBatchAfter = await get("Batch", staleBatch.name);
		const expiryItemAfter = await get("Item", expiryItem.name);
		const expiryBatchAfter = await get("Batch", expiryBatch.name);
		assert.equal(Number((await get("Item", staleItem.name)).custom_component_idle_days), 1);
		assert.equal(Number(expiryItemAfter.shelf_life_in_days), 1);
		assert.equal(expiryBatchAfter.expiry_date, "2026-11-30");

		await page.goto(
			root +
				"/desk/query-report/Component%20Trade%20Reports?" +
				new URLSearchParams({
					company: "Helmax",
					from_date: "2026-12-01",
					to_date: "2026-12-31",
					view: "呆滞／超期库存表",
				}),
		);
		await page.waitForFunction(
			() =>
				frappe.query_report?.report_name === "Component Trade Reports" &&
				frappe.query_report.last_ajax?.readyState === 4,
				{ timeout: 60000 },
		);
		await page.waitForTimeout(800);
		const result = await page.evaluate(() => ({
			columns: frappe.query_report.datatable.datamanager
				.getColumns()
				.filter(column => column.id !== "_rowIndex")
				.map(column => ({ fieldname: column.id, label: column.name })),
			rows: frappe.query_report.data,
			filters: frappe.query_report.get_filter_values(),
		}));
		const staleRow = result.rows.find(row => row.item_code === staleItem.name && row.batch === staleBatch.name);
		const expiryRow = result.rows.find(row => row.item_code === expiryItem.name && row.batch === expiryBatch.name);
		assert.ok(staleRow, "呆滞批次应出现在报表");
		assert.ok(expiryRow, "超期批次应出现在报表");
		assert.match(staleRow.reason, /呆滞/);
		assert.match(expiryRow.reason, /超期/);
		assert.deepEqual(
			result.columns.map(column => column.label),
			["物料编码", "仓库", "批次", "到货日期", "保质期截止日", "结存数量", "库存天数", "未出库天数", "最近出库日期", "预警类型"],
		);
		fs.mkdirSync(screenshots, { recursive: true });
		const table = page.locator(".datatable:visible").first();
		await table.scrollIntoViewIfNeeded();
		await table.screenshot({ path: path.join(screenshots, "呆滞超期库存表-字段结果.png") });
		console.log(
			JSON.stringify(
				{
					items: [staleItem.name, expiryItem.name],
					staleBatch: { batch: staleBatch.name, qty: staleRow.ending, idleDays: staleRow.idle_days, reason: staleRow.reason },
					expiryBatch: { batch: expiryBatch.name, qty: expiryRow.ending, expiry: expiryRow.expiry, reason: expiryRow.reason },
					columns: result.columns,
					filters: result.filters,
					screenshot: path.join(screenshots, "呆滞超期库存表-字段结果.png"),
				},
				null,
				2,
			),
		);
	} finally {
		await page.close();
		await browser.close();
	}
}

main().catch(error => {
	console.error(error);
	process.exitCode = 1;
});
