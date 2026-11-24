// Check the module content as the people who use it. All links use the local Desk.
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("playwright");

const base = "http://127.0.0.1:18116";
const password = fs.readFileSync(path.join(__dirname, ".state/config/lab-password"), "utf8").trim();
const folder = path.join(__dirname, "../output/playwright");

async function run(browser, account, route, module, title) {
	const page = await browser.newPage({ viewport: {width: 1550, height: 948} });
	const errors = [];
	page.on("pageerror", error => errors.push(error.message));
	try {
		await page.goto(base + "/login");
		await page.locator("#login_email").fill(account === "Administrator" ? account : account + "@ct.example");
		await page.locator("#login_password").fill(password);
		await page.locator("button.btn-login").click();
		await page.waitForURL("**/desk/component-trade");
		await page.goto(base + "/desk/" + route);
		const area = page.locator(".unified-area");
		await area.locator("#areas article a").first().waitFor();
		if (["trade-purchasing","trade-sales","trade-stock"].includes(route)) {
			await area.locator("#summary table, #summary p").filter({hasNotText: "正在读取"}).waitFor();
			assert.doesNotMatch(await area.locator("#summary").innerText(), /读取失败/);
		}
		await page.evaluate(async () => { await new Promise(resolve => frappe.after_ajax(resolve)); await document.fonts.ready; });
		await page.screenshot({path: path.join(folder,module,"统一-" + title + ".png")});
		if (route === "trade-management") {
			if (account === "Administrator") {
				await area.getByRole("link",{name:"单据编码规则",exact:true}).click();
				await page.waitForFunction(() => window.cur_list?.doctype === "Company");
				await page.getByRole("link",{name:"Component Trade Lab",exact:true}).first().click();
				await page.waitForFunction(() => window.cur_frm?.doc?.name === "Component Trade Lab" && cur_frm.fields_dict.custom_component_document_codes);
			} else {
				assert.equal(await page.locator(".body-sidebar").getByRole("link",{name:"单据编码规则",exact:true}).count(),0);
				assert.equal(await area.getByRole("link",{name:"单据编码规则",exact:true}).count(),0);
			}
			if (account === "finance-b") {
				await area.getByRole("link",{name:"科目映射",exact:true}).click();
				await page.waitForURL("**/desk/china-statement-mapping");
				await page.locator(".china-statement-mapping .smc-rows__list:visible").waitFor();
				await page.screenshot({path: path.join(folder, "M09", "统一-财务配置.png")});
			}
		}
		if (account === "buyer") {
			await area.getByRole("link", {name: "采购申请", exact:true}).click();
			await page.waitForFunction(() => window.cur_list?.doctype === "Material Request" && cur_list.filter_area?.get().some(r=>r[1]==="material_request_type" && r[3]==="Purchase"));
			await page.goto(base + "/desk/" + route);
			await page.locator(".body-sidebar").getByRole("link",{name:"采购价格趋势",exact:true}).click();
			await checkView(page, "采购价格趋势");
			for (const [action, type] of [["采购申请","Material Request"],["采购订单","Purchase Order"]]) {
				await page.goto(base + "/desk/" + route);
				await area.getByRole("link", {name: action, exact:true}).click();
				await page.locator(".page-head .primary-action:visible").first().click();
				await page.waitForFunction(type => window.cur_frm?.doctype === type && cur_frm.is_new() && cur_frm.cscript.is_onload === false,type);
				await page.evaluate(() => new Promise(resolve => frappe.after_ajax(resolve)));
				if (type === "Material Request") {
					assert.equal(await page.evaluate(() => cur_frm.doc.material_request_type),"Purchase");
					assert.deepEqual(await page.locator("select[data-fieldname=material_request_type]:visible option").evaluateAll(opts => opts.map(opt => opt.value).filter(Boolean)),["Purchase"]);
					assert.equal(await page.evaluate(() => Boolean(cur_frm.custom_buttons[__("Bill of Materials")])),false);
				} else {
					assert.equal(await page.evaluate(() => cur_frm.doc.is_subcontracted || 0),0);
					assert.equal(await page.evaluate(() => cur_frm.get_field("is_subcontracted").df.hidden),1);
					assert.equal(await page.locator("input[data-fieldname=is_subcontracted]:visible").count(),0);
				}
				await page.screenshot({path:path.join(folder,"M04/统一-新建" + action + ".png")});
				if (type === "Purchase Order") {
					// Exercise Frappe's duplicate action in memory. This demo has no historical subcontracted order.
					const source = await page.evaluate(() => {
						const name = cur_frm.doc.name;
						cur_frm.doc.is_subcontracted = 1;
						cur_frm.copy_doc();
						return name;
					});
					await page.waitForFunction(source => cur_frm.doc.name !== source && cur_frm.doc.is_subcontracted, source);
					const warning = "此副本保留了原单的委外属性。请从采购订单列表新建普通采购单。";
					await page.getByText(warning, {exact: true}).first().waitFor();
					const blocked = await page.evaluate(async () => {
						try { await cur_frm.script_manager.trigger("validate"); } catch (error) { return String(error); }
						return "";
					});
					assert.ok(blocked.includes(warning));
				}
			}
		}
		if (account === "sales-a" && route === "trade-sales") {
			assert.equal(await area.getByRole("link", {name:"毛利分析表",exact:true}).count(),0);
			await area.getByRole("link",{name:"销售汇总表",exact:true}).click();
			await checkView(page,"销售汇总表");
		}
		if (account === "manager") assert.equal(await area.getByRole("link",{name:"毛利分析表",exact:true}).count(),1);
		if (account === "stock") {
			await area.getByRole("link", { name: "调拨与领用", exact: true }).click();
			await page.locator(".page-head .primary-action:visible").first().click();
			await page.waitForFunction(() => window.cur_frm?.doctype === "Stock Entry" && cur_frm.is_new() && cur_frm.cscript.is_onload === false);
			const type = page.locator('input[data-fieldname="stock_entry_type"]:visible');
			await type.click();
			await page.getByRole("option").getByTitle("直接调拨", { exact:true }).click();
			await page.waitForFunction(() => cur_frm.doc.stock_entry_type === "Material Transfer" && cur_frm.doc.purpose === "Material Transfer");
			await page.evaluate(() => new Promise(resolve => frappe.after_ajax(resolve)));
			assert.equal(await page.evaluate(() => $("body .inner-group-button .dropdown-item")
				.filter((_, item) => $(item).text().trim() === __("Bill of Materials")).length), 0);
			await page.screenshot({path: path.join(folder, "M05/统一-仓库调拨.png")});
		}
		if (account === "finance") {
			for (const [action, slug, name, image] of [
				["资金账户", "bank-account"],
				["会计凭证", "china-accounting-voucher", "CNV-2026-00139", "M09/统一-会计凭证.png"],
				["七步月结", "component-month-close", "CL-2026-00812", "M10/统一-七步月结.png"],
			]) {
				await page.goto(base + "/desk/component-trade");
				await page.locator('.custom-filters-right-sidebar-item[data-icon-label="Trade Finance"]').click();
				await area.getByRole("link", {name: action, exact:true}).click();
				await page.waitForURL(url => url.pathname === "/desk/" + slug);
				await page.locator(".list-row-container .list-row:visible").first().waitFor();
				if (name) {
					const target = page.locator('a[href$="/' + slug + "/" + name + '"]:visible').first();
					if (!(await target.count())) {
						const input = page.locator('input[data-fieldname=name]:visible').first();
						await input.fill(name);
						await input.press("Enter");
					}
					await target.click();
					await page.waitForFunction(name => window.cur_frm?.doc?.name === name, name);
					await page.evaluate(() => new Promise(resolve => frappe.after_ajax(resolve)));
					await page.screenshot({path: path.join(folder,image)});
				}
			}
			await page.goto(base + "/desk/" + route);
			await area.getByRole("link",{name:"银行对账",exact:true}).click();
			await page.waitForFunction(() => window.cur_frm?.doctype==="Bank Reconciliation Tool" && cur_frm.doc.company==="Component Trade Lab");
			for (const name of ["资产负债表","利润表","现金流量表"]) {
				await page.goto(base + "/desk/" + route);
				await page.locator(".unified-area").getByRole("link",{name,exact:true}).click();
				await checkView(page,name);
				const company = await page.evaluate(() => frappe.query_report.get_filter_value("company"));
				assert.equal(company,"Component Trade Lab");
				if (name === "资产负债表") await page.screenshot({path:path.join(folder,"M11","统一-直接查看资产负债表.png")});
			}
		}
		assert.deepEqual(errors, []);
		console.log(account,title,"通过");
	} catch (error) {
		console.error(account,page.url(),await page.locator(".modal.show").allTextContents(),errors);
		throw error;
	} finally { await page.close(); }
}
async function checkView(page, name) {
	await page.waitForFunction(name => window.frappe?.query_report?.get_filter_value("view",false)===name && frappe.query_report.last_ajax?.readyState===4 && frappe.query_report.data?.length>0,name);
	assert.equal(await page.locator(".modal.show").count(),0);
}
(async () => {
	const browser=await chromium.launch({channel:"chrome"});
	try {
		for(const line of [
			["buyer","trade-purchasing","M04","采购"],
			["sales-a","trade-sales","M06","销售"],
			["manager","trade-sales","M06","销售经理"],
			["stock","trade-stock","M05","库存"],
			["finance","trade-finance","M07","财务结算"],
			["Administrator","trade-management","M02","管理员配置"],
			["sales-a","trade-management","M02","销售授权范围"],
			["finance-b","trade-management","M09","财务配置"],
		]) if (!process.argv[2] || process.argv.includes(line[0])) await run(browser,...line);
	} finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exitCode=1;});
