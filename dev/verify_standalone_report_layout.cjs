// Read every standalone report linked by the demo trade desk, at desktop and laptop widths.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const {chromium} = require("playwright");
const {login, settle} = require("./verify_trade_desk.cjs");
const {measureLayout, checkLayout, checkLastRow} = require("./verify_report_layout.cjs");

async function main() {
	const baseline = process.argv.includes("--baseline");
	const checkScrollbars = process.argv.includes("--visible-scrollbars");
	const browser = await chromium.launch({channel: "chrome", ignoreDefaultArgs: checkScrollbars ? ["--hide-scrollbars"] : []});
	try {
		const page = await login(browser, "finance");
		if (baseline) {
			// Compare the unmodified Frappe grid in this browser without reverting the local site.
			await page.route(/\/frappe\.desk\.query_report\.get_script(?:\?|$)/, async route => {
				const upstream = await route.fetch();
				const json = await upstream.json();
				json.message.script += "\ndelete frappe.query_reports[frappe.query_report.report_name].after_datatable_render;";
				await route.fulfill({response:upstream, json});
			});
		}
		const reports = await page.evaluate(() => {
			const menus = Object.values(frappe.boot.workspace_sidebar_item);
			const links = menus.flatMap(menu => menu.items).filter(entry => entry.link_type === "Report");
			return [...new Set(links.map(link => link.link_to))].sort();
		});
		const standalone = reports.filter(name => !["Component Item Register", "Component Trade Reports"].includes(name));
		const selected = checkScrollbars ? ["Component Purchase Comparison", "Component Receiving Ledger"] : standalone;
		if (!checkScrollbars) assert.equal(standalone.length, 10, JSON.stringify(reports));
		const examples = {
			"Component Sales Fulfilment": {sales_order: "SO2026110027"},
			"Component Settlement Ledger": {source_type: "Sales Invoice", source_name: "SI2026110012"},
		};
		const screenshots = {
			"Component Receiving Ledger": "M04/报表列宽-到货台账",
			"Component Batch Stock": "M05/报表列宽-批次可用库存",
			"Component Voucher Reconciliation": "M09/报表列宽-凭证与总账核对",
		};
		const results = [];
		for (const name of selected) {
			await page.setViewportSize({width:1920,height:960});
			const loaded = page.waitForResponse(res => {
				const url = new URL(res.url());
				return url.pathname.endsWith("query_report.run") && url.searchParams.get("report_name") === name;
			});
			const url = new URL("/desk/query-report/" + encodeURIComponent(name), page.url());
			url.search = new URLSearchParams(examples[name] || {});
			await page.goto(url.href);
			const response = await loaded;
			assert.equal(response.status(), 200, name + ": " + (await response.text()).slice(0,150));
			await page.waitForFunction(name => {
				const r = window.frappe?.query_report;
				return r?.report_name === name && r?.datatable?.bodyScrollable?.querySelector(".dt-row[data-row-index]")?.offsetHeight;
			}, name);
			await settle(page);
			if (baseline) {
				assert.equal(await page.evaluate(() => typeof frappe.query_report.report_settings.after_datatable_render), "undefined");
			}
			for (const width of [1920, 960]) {
				await page.setViewportSize({width,height:960});
				const result = await measureLayout(page);
				if (checkScrollbars) {
					checkLastRow({report:name, ...result});
					console.log(name, width, result.rows, "行", "初始末行可见", result.lastRowVisibleAtStart, "末行可达", result.lastRowReachable);
					continue;
				}
				results.push({report:name, ...result});
				console.log(name, width, result.rows, "留白", result.bodyGap, "末列", result.lastGap, "截断", JSON.stringify(result.clipped), "表头", JSON.stringify(result.headerClipped));
				if (!baseline && screenshots[name] && (width === 1920 || name === "Component Receiving Ledger")) {
					const suffix = width === 1920 ? "" : "-窄屏";
					await page.screenshot({path:path.join(__dirname, "../output/playwright", screenshots[name]+suffix+".png"), animations:"disabled"});
				}
			}
		}
		if (checkScrollbars) return;
		if (!baseline) {
			await page.goto(new URL("/desk/query-report/Component%20Party%20Ageing?report_date=2026-01-01", page.url()).href);
			await page.waitForFunction(() => {
				const r = window.frappe?.query_report;
				return r?.get_filter_value("report_date", false) === "2026-01-01" &&
					r?.data?.length === 0 && r.$message.is(":visible") && r.$message.text().trim();
			});
			await settle(page);
			for (const width of [1920, 960]) {
				await page.setViewportSize({width, height:960});
				assert.equal(await page.locator(".dt-scrollable:visible").count(), 0);
				assert.ok(await page.evaluate(() => frappe.query_report.$message.is(":visible")));
			}
			console.log("账龄按业务发生前日期查询，宽屏和窄屏均显示空结果。");
		}
		const file = path.join(__dirname, ".state", "standalone-report-layout-" + (baseline ? "before" : "after") + ".json");
		fs.writeFileSync(file, JSON.stringify(results, null, 2));
		if (!baseline) for (const result of results) checkLayout(result);
	} finally {
		await browser.close();
	}
}
main().catch(error => {console.error(error);process.exitCode = 1;});
