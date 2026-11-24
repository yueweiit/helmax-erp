// Replay the duplicate workspace routes and old browser tabs on the local demonstration Desk.
const assert = require("node:assert/strict");
const path = require("node:path");
const {chromium} = require("playwright");
const {login, settle} = require("./verify_trade_desk.cjs");

const root = "http://127.0.0.1:18116/desk/";
const output = path.resolve(__dirname, "../output/playwright");
const modules = [
	["采购", "Trade Purchasing", "buying"], ["销售", "Trade Sales", "selling"],
	["库存", "Trade Stock", "stock"], ["财务结算", "Trade Finance", "accounting"],
];
const home = "component-trade";
const rail = ".custom-filters-right-sidebar-item";

async function workspace(page, slug) {
	await page.waitForURL(url => url.pathname === "/desk/" + slug);
	await page.waitForFunction(value => window.frappe?.router?.slug(frappe.get_route()[1] || "") === value
		&& frappe.router.slug(frappe.app?.sidebar?.sidebar_title || "") === value, slug);
	await settle(page);
}

async function fourEntries(page) {
	for (const [label, name, legacy] of modules) {
		const slug = name.toLowerCase().replaceAll(" ", "-");
		await page.goto(root + home);
		await page.locator(".area-title").filter({hasText: label}).click();
		await workspace(page, slug);
		await page.goto(root + home);
		await page.locator(".body-sidebar").getByRole("link", {name: label, exact: true}).click();
		await workspace(page, slug);
		await page.goto(root + home);
		const icon = page.locator(rail + '[data-icon-label="' + name + '"]');
		assert.equal(await icon.getAttribute("aria-haspopup"), null);
		await icon.click();
		await workspace(page, slug);
		await page.goto(root + legacy);
		await workspace(page, slug);
		const currentTabs = await page.evaluate(() => window.CustomFiltersDeskTabs.state.tabs.map(tab => tab.route_key));
		assert.equal(currentTabs.filter(key => key === "Workspaces/" + name).length, 1);
		assert.ok(!currentTabs.some(key => key.toLowerCase() === "workspaces/" + legacy));
		console.log(label, "首页卡片、侧栏、全局图标、旧书签", slug);
	}
}

async function oldSession(page) {
	await page.addInitScript(() => {
		if (sessionStorage.tradeTestSeeded) return;
		sessionStorage.tradeTestSeeded = "1";
		const routes = [
			["Workspaces", "Buying"], ["Workspaces", "Trade Purchasing"], ["Workspaces", "Manufacturing"],
			["Form", "Sales Order", "SO2026110027"], ["Form", "Quotation", "new-quotation-test"],
		];
		localStorage.setItem("custom_filters:desk_tabs:v1:" + location.host + ":Administrator", JSON.stringify({
			version: 1, auto_pin_migration_version: 2, active_route_key: "Workspaces/Buying",
			tabs: routes.map((route, i) => ({route, route_key: route.join("/"), pinned: i === 0})),
		}));
		localStorage.setItem("sidebar_item_map", JSON.stringify({"Purchase Order": ["Buying"], "Work Order": ["Manufacturing"]}));
	});
	await page.goto(root + "buying");
	await workspace(page, "trade-purchasing");
	const restored = await page.evaluate(() => ({
		tabs: window.CustomFiltersDeskTabs.state.tabs.map(t => [t.route_key, t.pinned]),
		choices: JSON.parse(localStorage.getItem("sidebar_item_map")),
	}));
	assert.equal(restored.tabs.filter(([key]) => key === "Workspaces/Trade Purchasing").length, 1);
	assert.ok(restored.tabs.some(([key, pinned]) => key === "Workspaces/Trade Purchasing" && pinned));
	assert.ok(restored.tabs.some(([key]) => key === "Form/Sales Order/SO2026110027"));
	assert.ok(restored.tabs.some(([key]) => key === "Form/Quotation/new-quotation-test"));
	assert.ok(!restored.tabs.some(([key]) => key === "Workspaces/Manufacturing"));
	assert.deepEqual(restored.choices["Purchase Order"], ["Trade Purchasing"]);
	assert.equal(restored.choices["Work Order"], undefined);
	console.log("旧会话", restored);
}

async function directDocuments(context) {
	const page = await context.newPage();
	await page.addInitScript(() => localStorage.removeItem("sidebar_item_map"));
	for (const [slug, name, area] of [
		["item", "ICJX000001", "Trade Masters"],
		["purchase-order", "PO2026110031", "Trade Purchasing"],
		["sales-order", "SO2026110027", "Trade Sales"],
		["sales-invoice", "SI2026110012", "Trade Finance"],
	]) {
		await page.goto(root + slug + "/" + name);
		await page.waitForFunction(([area, name]) =>
			window.cur_frm?.doc?.name === name && frappe.app.sidebar.sidebar_title === area, [area, name]);
		await settle(page);
		console.log("原单侧栏", name, area);
	}
	await page.goto(root + "item");
	await page.locator(".list-row-container .list-row:visible").first().waitFor();
	const first = page.locator('.list-row-container .list-row a[href*="/desk/item/"]:visible').first();
	await first.click();
	await page.waitForFunction(() => window.cur_frm?.doc?.doctype === "Item"
		&& frappe.app.sidebar.sidebar_title === "Trade Masters");
	await settle(page);
	await page.close();
}

async function main() {
	const browser = await chromium.launch({channel: "chrome"});
	try {
		for (const user of ["Administrator","sales-a","manager","buyer","stock","finance","finance-b"]) {
			const page = await login(browser, user);
			try {
				await workspace(page, home);
				const shown = await page.locator(rail).evaluateAll(items => items.map(i => i.getAttribute("data-icon-label")));
				assert.ok(shown.includes("Component Trade"));
				assert.ok(shown.every(name => name === "Component Trade" || name.startsWith("Trade ")));
				assert.equal(new Set(shown).size, shown.length);
				assert.equal(shown.includes("Trade Finance"), ["Administrator", "finance", "finance-b"].includes(user));
				assert.equal(await page.locator(rail + '[aria-haspopup="menu"]').count(), 0);
				if (user === "Administrator") {
					assert.equal(shown.length, 8);
					await page.getByRole("heading", {name: "业务工作台"}).waitFor();
					await page.screenshot({path: path.join(output, "M14/统一-贸易桌面.png")});
					await oldSession(page);
					await fourEntries(page);
					await directDocuments(page.context());
					for (const name of ["Company", "Budget", "Subscription"]) {
						await page.goto(root + name.toLowerCase());
						await page.waitForFunction(name => window.frappe?.get_route?.()?.[1] === name, name);
						assert.ok(new URL(page.url()).pathname.startsWith("/desk/" + name.toLowerCase()));
						console.log("原生清单", name, new URL(page.url()).pathname);
					}
				}
				if (user === "buyer") {
					await page.goto(root + "buying");
					await workspace(page, "trade-purchasing");
					await page.screenshot({path: path.join(output, "M02/统一-采购员工作区.png")});
					await page.goto(root + "accounting");
					await workspace(page, home);
				}
				console.log(user, shown);
			} finally {
				await page.context().close();
			}
		}
	} finally {
		await browser.close();
	}
}
main().catch(error => { console.error(error); process.exitCode = 1; });
