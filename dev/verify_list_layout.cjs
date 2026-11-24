// Check the native list entries published to the trade Desk. No documents are modified.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");
const { login, settle } = require("./verify_trade_desk.cjs");

function inspectRows() {
	const list = cur_list.$result[0];
	const rows = [...list.querySelectorAll(".list-row")];
	const cropped = new Map();
	for (const row of rows) {
		for (const cell of row.querySelectorAll(".list-row-col")) {
			if (!cell.getClientRects().length) continue;
			const walker = document.createTreeWalker(cell, NodeFilter.SHOW_TEXT);
			for (let node; (node = walker.nextNode());) {
				if (!node.textContent.trim() || !node.parentElement.getClientRects().length) continue;
				const range = document.createRange();
				const raw = node.textContent;
				range.setStart(node, raw.length - raw.trimStart().length);
				range.setEnd(node, raw.trimEnd().length);
				const rects = [...range.getClientRects()].filter(rect => rect.width > 0);
				const crop = rects.some(rect => {
					for (let el = node.parentElement; el && el !== row; el = el.parentElement) {
						const bounds = el.getBoundingClientRect();
						const style = getComputedStyle(el);
						if (style.display === "contents" || style.display === "inline") continue;
						if ((style.overflowX === "hidden" && (rect.left < bounds.left - 1 || rect.right > bounds.right + 1))
							|| (style.overflowY === "hidden" && (rect.top < bounds.top - 1 || rect.bottom > bounds.bottom + 1))) return true;
					}
					return false;
				});
				if (crop) {
					const title = cell.classList.contains("list-subject") ? "subject" : cell.className;
					cropped.set(title, node.textContent.trim().slice(0, 100));
				}
			}
		}
	}
	return {rows: rows.length, clipped: Object.fromEntries(cropped)};
}

(async () => {
	const baseline = process.argv.includes("--baseline");
	const browser = await chromium.launch({channel: "chrome"});
	try {
		const page = await login(browser, "Administrator");
		if (baseline) {
			await page.route("**/assets/component_trade/css/trade_list.css*", route =>
				route.fulfill({contentType: "text/css", body: ""}));
			await page.reload();
			await page.locator(".area-title").first().waitFor();
		}
		const entries = await page.evaluate(() => {
			const result = {};
			for (const menu of Object.values(frappe.boot.workspace_sidebar_item)) {
				for (const item of menu.items || []) {
					if (item.link_type === "DocType") result[item.link_to] = item.label;
				}
			}
			return Object.keys(result).sort();
		});
		const log = [];
		for (const type of entries) {
			if (process.argv.includes("--purchase") && type !== "Purchase Order") continue;
			await page.setViewportSize({width: 1920, height: 960});
			await page.evaluate(async type => {
				await frappe.model.with_doctype(type);
				await frappe.set_route("List", type);
			}, type);
			await page.waitForFunction(type => {
				const [kind, dt] = frappe.get_route();
				return dt === type && ((kind === "Form" && window.cur_frm?.doctype === type)
					|| kind === "Tree" || (kind === "List" && cur_list?.doctype === type && Array.isArray(cur_list.data)));
			}, type);
			await page.evaluate(() => new Promise(resolve => frappe.after_ajax(resolve)));
			const view = await page.evaluate(() => frappe.get_route()[0]);
			if (view !== "List") { log.push({type, view}); continue; }
			for (const width of [1920, 960]) {
				await page.setViewportSize({width, height: 960});
				const measured = await page.evaluate(inspectRows);
				log.push({type, width, ...measured});
				const pictures = {"Bank Account":"M07/资金账户列表", "Stock Entry":"M05/物料移动列表",
					"Sales Order":"M06/销售订单列表", "China Report Snapshot":"M10/正式报表版本列表"};
				if (!baseline && width === 1920 && pictures[type]) {
					await page.screenshot({path:path.join(__dirname, "../output/playwright", pictures[type] + ".png")});
				}
				if (type === "Purchase Order" && !baseline) {
					assert.equal(Object.keys(measured.clipped).length, 0, JSON.stringify(measured));
					const first = page.locator(".list-row:visible").first();
					const link = first.locator(".list-subject a");
					assert.match(await link.innerText(), /（测试）/);
					const checkbox = first.locator(".list-row-checkbox");
					await checkbox.check();
					await page.locator(".checkbox-actions:visible").waitFor();
					await checkbox.uncheck();
					await page.waitForFunction(() => !cur_list.$result[0].querySelector(".checkbox-actions").offsetHeight);
					const failures = await page.evaluate(() => {
						const list = cur_list.$result[0], scroll = list.parentElement;
						const area = scroll.getBoundingClientRect();
						const row = list.querySelector(".list-row");
						const issues = [];
						for (const field of ["supplier_name", "transaction_date", "schedule_date", "grand_total", "per_billed", "per_received", "name"]) {
							const cell = row.querySelector(".list-row-col." + field);
							scroll.scrollLeft += cell.getBoundingClientRect().x - area.left - 4;
							const box = cell.getBoundingClientRect();
							const header = list.querySelector("header .list-row-col." + field).getBoundingClientRect();
							if (box.left < area.left - 1 || box.right > area.right + 1
								|| Math.abs(header.x - box.x) > 1 || Math.abs(header.width - box.width) > 1) issues.push(field);
						}
						scroll.scrollLeft = scroll.scrollWidth;
						const actions = row.querySelector(".level-right").getBoundingClientRect();
						if (actions.left < area.left - 1 || actions.right > area.right + 1) issues.push("row actions");
						return issues;
					});
					assert.deepEqual(failures, []);
					await first.locator(".list-row-like:visible .like-action").click({trial:true});
					await page.evaluate(() => cur_list.$result[0].parentElement.scrollLeft = 0);
					await page.waitForFunction(() => {
						const box = cur_list.$paging_area[0].querySelector(".btn-more").getBoundingClientRect();
						return box.right <= innerWidth && box.bottom <= innerHeight + 2;
					});
					await page.screenshot({path:path.join(__dirname, "../output/playwright/M04", "采购订单列表-" + width + ".png")});
					if (width === 960) {
						const before = await page.locator(".list-row:visible").count();
						await page.getByRole("button", {name:"加载更多", exact:true}).click();
						await page.waitForFunction(before => cur_list.data.length > before, before);
						const order = await link.getAttribute("data-name");
						await link.click();
						await page.waitForFunction(order => window.cur_frm?.doc?.name === order, order);
						await settle(page);
					}
				}
			}
			console.log(type, JSON.stringify(log.slice(-2)));
		}
		if (!baseline) {
			await page.setViewportSize({width: 390, height: 844});
			for (const type of ["Purchase Order", "Sales Order"]) {
				await page.goto("http://127.0.0.1:18116/desk/" + type.toLowerCase().replaceAll(" ", "-"));
				await page.locator(".list-row:visible .list-subject a").first().waitFor();
				await settle(page);
				const sample = await page.evaluate(inspectRows);
				log.push({type, width:390, ...sample});
				console.log("手机", type, sample);
				if (type === "Purchase Order") await page.screenshot({path:path.join(__dirname, "../output/playwright/M04/采购订单列表-390.png")});
			}
		}
		fs.writeFileSync(path.join(__dirname, ".state", baseline ? "list-layout-baseline.json" : (process.argv.includes("--purchase") ? "list-layout-purchase.json" : "list-layout-results.json")), JSON.stringify(log, null, 2));
		if (!baseline) assert.deepEqual(log.filter(test => Object.keys(test.clipped || {}).length), []);
	} finally {
		await browser.close();
	}
})().catch(error => { console.error(error); process.exitCode = 1; });
