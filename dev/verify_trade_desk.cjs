// Run with Playwright and Google Chrome installed. Uses only the local demonstration site.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const { execFileSync } = require("node:child_process");
const path = require("node:path");
const { chromium } = require("playwright");
const verifyTradeQueues = require("./verify_trade_queues.cjs");

const project = path.resolve(__dirname, "..");
const root = "http://127.0.0.1:18116";
const password = fs.readFileSync(path.join(__dirname, ".state/config/lab-password"), "utf8").trim();
const records = [];
const screenshots = process.env.TRADE_SCREENSHOTS || path.join(project, "output/playwright");
const sample = process.env.TRADE_DESK_SAMPLE || "DESK-202611-REVIEW";
assert.match(sample, /^DESK-[A-Z0-9-]{1,30}$/);
const extraSample = sample !== "DESK-202611-REVIEW";
const sampleScreens = extraSample
	? path.join(__dirname, ".state", sample)
	: screenshots;
const roles = {
	Administrator: [
		["售后与报关", "到岸成本单", "landed-cost-voucher", "M12", "关税计入成本"],
		["基础资料", "物料档案", "item", "M01", "维护物料"],
		["基础资料", "客户", "customer", "M01", "客户档案"],
		["报表与权限", "审批规则", "component-approval-rule", "M03", "规则与岗位"],
	],
	manager: [
		["报表与权限", "审批单", "component-approval-request", "M03", "审批交接", "AP-2026-00591"],
	],
	buyer: [
		["采购", "采购询价", "request-for-quotation", "M04", "采购询价"],
		["采购", "供应商报价", "supplier-quotation", "M04", "供应商报价"],
		["采购", "到货验收", "component-goods-arrival", "M04", "从采购到验收", "ARR-2026-00790"],
		["采购", "采购订单", "purchase-order", "M04", "采购订单来源", "PO2026110031"],
	],
	stock: [
		["库存", "批次档案与拆盘", "batch", "M05", "按批次追货"],
		["库存", "拣货单", "pick-list", "M05", "仓管拣货", "STO-PICK-2026-00005"],
	],
	"sales-a": [
		["销售", "客户询价", "opportunity", "M06", "客户询价", "CRM-OPP-2026-00002"],
		["销售", "销售订单", "sales-order", "M06", "销售到履约", "SO2026110016"],
	],
	finance: [
		["财务结算", "销售应收单", "sales-invoice", "M07", "从发票查往来", "SI2026110006"],
		["财务结算", "开票申请", "china-tax-invoice-request", "M08", "开票申请"],
		["财务结算", "税务发票", "china-tax-invoice", "M08", "销售税票", "CTI-2026-00009"],
		["财务结算", "会计凭证", "china-accounting-voucher", "M09", "复核与过账"],
		["售后与报关", "进口报关单", "component-customs-declaration", "M12", "进口报关", "IMP-2026-00712"],
		["售后与报关", "原厂索赔单", "component-factory-claim", "M13", "追偿结案", "CLM-2026-00752"],
		["售后与报关", "原厂赔付结算", "component-claim-settlement", "M13", "索赔收款", "CS-2026-00762"],
	],
	"finance-b": [
		["财务结算", "七步月结", "component-month-close", "M10", "业务账套十月结账", "CL-2026-00812"],
		["财务结算", "正式报表版本", "china-report-snapshot", "M10", "月末报表版本"],
		["财务结算", "销售应收单", "sales-invoice", "M14", "跨岗交易原单", "SI2026110012"],
	],
};

async function settle(page) {
	await page.evaluate(async () => {
		await new Promise(resolve => frappe.after_ajax(resolve));
		await document.fonts.ready;
	});
	const modal = page.locator(".modal.show:visible");
	assert.equal(await modal.count(), 0, await modal.allTextContents());
}

async function openRecord(page, area, action, slug, document) {
	await page.goto(root + "/desk/component-trade");
	const tab = page.getByRole("link", { name: area, exact: true });
	await tab.first().click();
	await page.getByRole("link", { name: action, exact: true }).first().click();
	await page.waitForURL(url => url.pathname === "/desk/" + slug);
	if (document) {
		await page.locator('input[data-fieldname="name"]:visible, .list-row-container .list-row:visible').first().waitFor();
	} else {
		await page.locator(".list-row-container .list-row:visible").first().waitFor();
	}
	await settle(page);
	if (document) {
		const entry = page.locator('a[href$="/' + slug + "/" + document + '"]:visible').first();
		if (!(await entry.count())) {
			const name = page.locator('input[data-fieldname="name"]:visible').first();
			await name.fill(document);
			await name.press("Enter");
		}
		await entry.click();
		await page.waitForFunction(key => window.cur_frm?.doc?.name === key, document);
		await settle(page);
	}
}

async function documentFromMenu(page, [area, action, slug, module, label, document]) {
	await openRecord(page, area, action, slug, document);
	const file = path.join(screenshots, module, "升级-" + label + ".png");
	await page.screenshot({path: file, animations: "disabled"});
	records.push({account: await page.evaluate(() => frappe.session.user), area, action, path: new URL(page.url()).pathname, image: path.relative(project, file)});
	console.log("通过", module, area, action, document || "");
	if (slug === "purchase-order" || slug === "sales-order") {
		const purchase = slug === "purchase-order";
		const button = purchase ? "到货台账" : "履约与补货";
		const field = purchase ? "purchase_order" : "sales_order";
		await page.getByRole("button", {name: button, exact: true}).click();
		await page.waitForFunction(([field, value]) => {
			const report = frappe.query_report;
			return report?.get_filter_value(field) === value && report.data?.length > 0
				&& report.last_ajax?.readyState === 4 && report.datatable?.wrapper?.offsetHeight;
		}, [field, document]);
		await settle(page);
		const screenshot = path.join(screenshots, module, "升级-原单" + button + ".png");
		await page.screenshot({path: screenshot, animations: "disabled"});
		records.push({source: document, action: button, image: path.relative(project, screenshot)});
		console.log("原单追踪", document, button);
	}
}

async function login(browser, name) {
	const ctx = await browser.newContext({viewport: {width: 1550, height: 950}, deviceScaleFactor: 1});
	const page = await ctx.newPage();
	page.setDefaultTimeout(30000);
	await page.goto(root + "/login");
	await page.locator("#login_email").fill(name === "Administrator" ? name : name + "@ct.example");
	await page.locator("#login_password").fill(password);
	await page.locator("button.btn-login").click();
	await page.waitForURL(url => url.pathname === "/desk/component-trade");
	return page;
}

function prepare(index, tag = sample) {
	const log = execFileSync("docker", ["compose", "--env-file", "dev/.env", "-f", "dev/compose.yaml",
		"exec", "-T", "bench", "sh", "-c",
		'cd sites && ../env/bin/python /workspace/scenarios/desk_settlement.py "$1" "$2"', "--", String(index), tag
	], {cwd: project, encoding: "utf8"});
	return JSON.parse(log.split("\n").find(line => line.startsWith("DESK_RESULT ")).slice(12));
}

async function reviewReceipt(review, data) {
	await openRecord(review, "财务结算", "会计凭证", "china-accounting-voucher", data.voucher);
	await review.getByRole("button", {name: "财务复核", exact: true}).click();
	const prompt = review.getByRole("dialog");
	await prompt.locator("textarea").fill("已核对本次收款 " + data.amount + " 元及原销售发票。");
	await prompt.getByRole("button", {name: "确认", exact: true}).click();
	await review.waitForFunction(() => cur_frm.doc.custom_component_review_state === "已复核");
	await settle(review);
}

async function preparePostingDemo(browser) {
	const data = prepare(1, "DESK-LIVE-PAYMENT");
	if (data.state === "待复核") {
		const review = await login(browser, "finance");
		await reviewReceipt(review, data);
		await review.context().close();
	}
	if (data.state !== "已过账") {
		const post = await login(browser, "finance-b");
		await post.locator(".queue").filter({hasText: "待我记账的凭证"}).click();
		const queue = post.getByRole("dialog", {name: "待我记账的凭证"});
		await queue.getByRole("link", {name: data.voucher, exact: true}).click();
		await post.getByRole("button", {name: "过账到总账", exact: true}).waitFor();
		await settle(post);
		await post.screenshot({path: path.join(screenshots, "M09/升级-等待记账的收款.png")});
	}
	records.push(data);
	console.log("演示交接", data.voucher, data.payment, data.invoice);
}

async function checkTradeForms(browser) {
	const page = await login(browser, "Administrator");
	await openRecord(page, "销售", "销售订单", "sales-order", "SO2026110027");
	await page.waitForFunction(() => cur_frm.cscript.is_onload === false);
	const sale = await page.evaluate(() => {
		const buttons = cur_frm.custom_buttons;
		return {
			shipment: Boolean(buttons[__("Delivery Note")]),
			hidden: ["Work Order", "Production Plan", "Project", "Request for Raw Materials", "我的提成", "财务核算统计"]
				.filter(label => buttons[__(label)]),
		};
	});
	assert.equal(sale.shipment, true);
	assert.deepEqual(sale.hidden, []);
	await openRecord(page, "库存", "调拨与领用", "stock-entry");
	await page.locator(".page-container:visible .page-actions .primary-action").click();
	await page.waitForFunction(() => window.cur_frm?.doctype === "Stock Entry" && cur_frm.is_new()
		&& cur_frm.cscript.is_onload === false);
	const type = page.locator('input[data-fieldname="stock_entry_type"]:visible');
	const result = page.waitForResponse(response => response.url().includes("frappe.desk.search.search_link")
		&& /Stock[ +]Entry[ +]Type/.test(decodeURIComponent(response.url() + (response.request().postData() || ""))));
	await type.click();
	await page.locator('.awesomplete [role="option"]:visible').first().waitFor();
	const purposes = (await (await result).json()).message.map(row => row.value).sort();
	assert.deepEqual(purposes, ["Material Issue", "Material Receipt", "Material Transfer", "Repack"]);
	await page.screenshot({path: path.join(project, "output/playwright/M05/统一-库存单据用途.png")});
	console.log("销售发货及库存用途通过", purposes.join(", "));
}

async function checkTwoReceipts(browser) {
	for (const module of ["M07", "M09"]) fs.mkdirSync(path.join(sampleScreens, module), {recursive: true});
	const review = await login(browser, "finance");
	const post = await login(browser, "finance-b");
	for (const index of [1, 2]) {
		const data = prepare(index);
		if (data.state === "待复核") {
			assert.equal(data.balance, index === 1 ? 2034 : 1034);
			await reviewReceipt(review, data);
			await review.screenshot({path: path.join(sampleScreens, "M09/升级-跨岗复核.png")});
		}
		if (data.state !== "已过账") {
			await openRecord(post, "财务结算", "会计凭证", "china-accounting-voucher", data.voucher);
			await post.getByRole("button", {name: "过账到总账", exact: true}).click();
			await post.getByRole("dialog").locator("button.btn-primary").click();
			await post.waitForFunction(() => cur_frm.doc.custom_component_review_state === "已过账");
		}
		await openRecord(post, "财务结算", "销售应收单", "sales-invoice", data.invoice);
		const balance = await post.evaluate(() => cur_frm.doc.outstanding_amount);
		if (index === 2 || data.state !== "已过账") assert.equal(balance, index === 1 ? 1034 : 0);
		await post.getByRole("button", {name: "逐笔核销", exact: true}).click();
		await post.locator(".dt-cell__content").filter({hasText: data.payment}).first().waitFor();
		await settle(post);
		if (index === 2 || balance === 1034) {
			const label = index === 1 ? "首款余1034" : "两次收清";
			await post.screenshot({path: path.join(sampleScreens, "M07/升级-" + label + ".png")});
		}
		records.push({...data, balanceAfter: balance});
		console.log("收款复验", data.invoice, data.payment, data.voucher, data.amount, balance);
	}
}

async function main() {
	const browser = await chromium.launch({channel: "chrome"});
	const selected = process.argv.slice(2);
	try {
		if (selected.includes("trade-forms")) return await checkTradeForms(browser);
		if (selected.includes("prepare-demo")) return await preparePostingDemo(browser);
		if (selected.includes("settlement")) return await checkTwoReceipts(browser);
		for (const [name, steps] of Object.entries(roles)) {
			if (selected.length && !selected.includes(name)) continue;
			const page = await login(browser, name);
			try {
				await verifyTradeQueues(page, name, screenshots);
				for (const step of steps) await documentFromMenu(page, step);
			} catch (error) {
				console.error("岗位检查失败", name, page.url());
				await page.screenshot({path: path.join(__dirname, ".state", "desk-failure-" + name + ".png")});
				throw error;
			} finally {
				await page.context().close();
			}
		}
	} finally {
		await browser.close();
		const file = "desktop-journeys" + (selected.length ? "-" + selected.join("-") : "")
			+ (selected.includes("settlement") && extraSample ? "-" + sample : "") + ".json";
		fs.writeFileSync(path.join(__dirname, ".state", file), JSON.stringify(records, null, 2));
	}
}

module.exports = {login, settle};
if (require.main === module) main().catch(error => { console.error(error); process.exitCode = 1; });
