// Run directly for every trade report center view. --baseline records the original clipping.
const assert = require("node:assert/strict");
const path = require("node:path");
const fs = require("node:fs");
const { chromium } = require("playwright");
const { login } = require("./verify_trade_desk.cjs");

async function measureLayout(page) {
	await page.evaluate(() => document.fonts.ready);
	return page.evaluate(async () => {
		const r = frappe.query_report;
		const result = {viewport: innerWidth, rows: r.data?.length || 0, columns: [], clipped: {}, headerClipped: {}, bodyGap: 0, lastGap: 0, misalignment: 0, seen: 0};
		if (!result.rows) return result;
		const dt = r.datatable, body = dt.bodyScrollable;
		const paint = () => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
		const header = dt.header.querySelector(".dt-row-header");
		const columns = dt.datamanager.getColumns();
		result.columns = columns.map(c => c.id);
		const seen = new Set();
		const lastIndex = dt.datamanager.rowViewOrder.at(-1);
		function lastRowVisible() {
			const row = body.querySelector(`.dt-row[data-row-index="${lastIndex}"]`);
			if (!row) return false;
			const rect = row.getBoundingClientRect();
			const top = body.getBoundingClientRect().top + body.clientTop;
			return rect.top >= top - 1 && rect.bottom <= top + body.clientHeight + 1;
		}
		function inspect(content, column, issues) {
			const box = content.getBoundingClientRect();
			const walker = document.createTreeWalker(content, NodeFilter.SHOW_TEXT);
			while (walker.nextNode()) {
				const node = walker.currentNode, text = node.textContent;
				if (!text.trim() || node.parentElement.closest(".dt-dropdown")) continue;
				const range = document.createRange();
				range.setStart(node, text.length - text.trimStart().length);
				range.setEnd(node, text.trimEnd().length);
				if ([...range.getClientRects()].some(rect => rect.width && (rect.right > box.right + 1 || rect.left < box.left - 1 || rect.bottom > box.bottom + 1))) {
					issues[column] ??= text.trim().slice(0,120);
				}
			}
			if (content.scrollWidth > content.clientWidth + 1 && content.innerText.trim())
				issues[column] ??= content.innerText.trim().slice(0,120);
		}
		body.scrollLeft = 0;
		for (const cell of header.children) inspect(cell.querySelector(".dt-cell__content"), columns[cell.dataset.colIndex].id, result.headerClipped);
		for (let top = 0; ; top += Math.max(1, body.clientHeight - 33)) {
			body.scrollTop = top;
			await paint();
			if (top === 0) result.lastRowVisibleAtStart = lastRowVisible();
			for (const row of body.querySelectorAll(".dt-row[data-row-index]")) {
				if (seen.has(row.dataset.rowIndex)) continue;
				seen.add(row.dataset.rowIndex);
				for (const cell of row.children) inspect(cell.querySelector(".dt-cell__content"), columns[cell.dataset.colIndex].id, result.clipped);
			}
			if (body.scrollTop + body.clientHeight >= body.scrollHeight - 1) break;
		}
		result.lastRowReachable = lastRowVisible() &&
			(body.scrollTop === 0 || ["auto", "scroll"].includes(getComputedStyle(body).overflowY));
		result.seen = seen.size;
		body.scrollTop = 0;
		body.scrollLeft = body.scrollWidth;
		await paint();
		if (!dt.datatableWrapper.isConnected) throw new Error("Report changed while measuring rows");
		const visibleHeader = dt.header.querySelector(".dt-row-header");
		const row = body.querySelector(".dt-row[data-row-index]");
		const grid = dt.datatableWrapper.getBoundingClientRect();
		result.bodyGap = Math.round(grid.width - body.getBoundingClientRect().width);
		result.lastGap = Math.round(grid.right - row.lastElementChild.getBoundingClientRect().right);
		result.misalignment = Math.max(...Array.from(row.children, (cell, i) => Math.abs(cell.getBoundingClientRect().right - visibleHeader.children[i].getBoundingClientRect().right)));
		body.scrollLeft = 0;
		await paint();
		return result;
	});
}

function checkLastRow(result) {
	if (!result.rows) return;
	const description = (result.report || result.view) + " at " + result.viewport;
	if (result.rows <= 6) assert.ok(result.lastRowVisibleAtStart, "Short report clips last row: " + description);
	assert.ok(result.lastRowReachable, "Last row out of reach: " + description);
}

function checkLayout(result) {
	assert.equal(result.seen, result.rows);
	checkLastRow(result);
	assert.deepEqual(result.clipped, {});
	assert.deepEqual(result.headerClipped, {});
	assert.ok(Math.abs(result.bodyGap) <= 3, "bodyGap " + result.bodyGap);
	assert.ok(Math.abs(result.lastGap) <= 14, "lastGap " + result.lastGap);
	assert.ok(result.misalignment <= 2, "misalignment " + result.misalignment);
}

const base = "http://127.0.0.1:18116/desk/query-report/Component%20Trade%20Reports";

async function selectView(page, view) {
	const select = page.locator('select[data-fieldname="view"]:visible');
	if (await select.inputValue() !== view) {
		const response = page.waitForResponse(r => {
			const url = new URL(r.url());
			return url.pathname.endsWith("query_report.run")
				&& JSON.parse(url.searchParams.get("filters") || "{}").view === view;
		});
		await select.selectOption(view);
		assert.equal((await response).status(), 200);
	}
	await page.evaluate(() => new Promise(resolve => frappe.after_ajax(resolve)));
	await page.waitForFunction(() => !frappe.query_report.data?.length ||
		frappe.query_report.datatable?.bodyScrollable?.querySelector(".dt-row[data-row-index]")?.offsetHeight);
}

async function checkFilterWidths(page) {
	const issues = await page.evaluate(() => {
		const form = frappe.query_report.page.wrapper[0].querySelector(".page-form");
		const sample = document.createElement("span");
		sample.style.cssText = "position:absolute; white-space:pre; visibility:hidden; width:max-content";
		const failed = [];
		for (const field of form.querySelectorAll("input, select")) {
			if (!field.offsetWidth || !field.value) continue;
			const style = getComputedStyle(field);
			sample.style.fontFamily = style.fontFamily;
			sample.style.fontSize = style.fontSize;
			sample.style.fontWeight = style.fontWeight;
			sample.textContent = field.selectedOptions?.[0]?.textContent || field.value;
			form.appendChild(sample);
			const available = field.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
			if (sample.getBoundingClientRect().width > available + 1) failed.push([field.dataset.fieldname, sample.textContent]);
		}
		sample.remove();
		return failed;
	});
	assert.deepEqual(issues, []);
}

async function center() {
	const browser = await chromium.launch({channel: "chrome"});
	try {
		const page = await login(browser, "finance-b");
		await page.getByRole("link", {name: "报表与权限", exact: true}).first().click();
		await page.getByRole("link", {name: "贸易报表中心", exact: true}).first().click();
		await page.waitForFunction(() => frappe.query_report?.datatable?.bodyScrollable?.querySelector(".dt-row[data-row-index]"));
		const views = await page.locator('select[data-fieldname="view"]:visible option')
			.evaluateAll(options => options.map(o => o.value).filter(Boolean));
		const baseline = process.argv.includes("--baseline");
		const results = [];
		async function record(view) {
			for (const width of [1920, 960]) {
				await page.setViewportSize({width, height: 960});
				const measurement = await measureLayout(page);
				if (!baseline && width === 960) await checkFilterWidths(page);
				results.push({view, ...measurement});
				console.log(view, width, measurement.rows, "留白", measurement.bodyGap, "末列", measurement.lastGap,
					"截断", JSON.stringify(measurement.clipped), "表头", JSON.stringify(measurement.headerClipped));
				if (!baseline && ((view === "现金流量表" && width === 1920) || (view === "销售明细表" && width === 960))) {
					// Frappe Charts completes its SVG animation after the table is ready.
					await page.waitForTimeout(650);
					await page.screenshot({path: path.join(__dirname, "../output/playwright/M11", "报表布局-" + view + "-" + width + ".png"), animations: "disabled"});
				}
			}
		}
		for (const view of views) {
			await selectView(page, view);
			await record(view);
		}
		await selectView(page, "经营看板");
		await page.getByRole("link", {name: "未税销售额", exact: true}).click();
		await page.waitForFunction(() => frappe.query_report?.get_filter_value("view") === "销售明细表" && frappe.query_report.data?.length);
		const source = page.locator(".dt-scrollable a[data-doctype='Sales Invoice']").first();
		const sourceName = await source.getAttribute("data-value");
		await source.click();
		await page.waitForFunction(name => window.cur_frm?.doctype === "Sales Invoice" && cur_frm.doc.name === name, sourceName);
		console.log("经营看板 → 销售明细表 → 实际销售发票", sourceName);

		// Read the existing remaining batches at a cutoff beyond their dormancy threshold.
		const later = new URL(base);
		later.search = new URLSearchParams({view: "呆滞／超期库存表", from_date: "2027-06-01", to_date: "2027-06-30"});
		await page.goto(later.href);
		await page.waitForFunction(() => frappe.query_report?.data?.length && frappe.query_report.datatable?.bodyScrollable?.querySelector(".dt-row[data-row-index]"));
		await record("呆滞／超期库存表（2027-06-30 截止日）");
		const suffix = baseline ? "before" : "after";
		fs.writeFileSync(path.join(__dirname, ".state", "report-center-layout-" + suffix + ".json"), JSON.stringify(results, null, 2));
		if (!baseline) for (const result of results) checkLayout(result);
	} finally {
		await browser.close();
	}
}

module.exports = {measureLayout, checkLayout, checkLastRow};
if (require.main === module) center().catch(error => {console.error(error); process.exitCode = 1;});
