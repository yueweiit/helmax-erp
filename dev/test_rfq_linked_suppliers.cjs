const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('../../erpnext.official/node_modules/playwright');

const ROOT = 'http://127.0.0.1:18116';
const ITEM = 'ICLX000001';
const LINKED = ['SGD00001', 'SHD00001', 'SOS00001'];

async function main() {
	const browser = await chromium.launch({
		executablePath: 'C:/Users/46733/AppData/Local/ms-playwright/chromium-1208/chrome-win64/chrome.exe',
		headless: true,
	});
	const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
	const password = fs.readFileSync(path.join(__dirname, '.state/config/lab-password'), 'utf8').trim();
	async function call(method, args = {}) {
		return page.evaluate(async ({ method, args }) => (await frappe.call({ method, args })).message, { method, args });
	}
	try {
		await page.goto(`${ROOT}/login`);
		await page.locator('#login_email').fill('Administrator');
		await page.locator('#login_password').fill(password);
		await page.locator('button.btn-login').click();
		await page.waitForFunction(() => window.frappe?.session?.user === 'Administrator', { timeout: 60000 });
		await page.goto(`${ROOT}/desk/request-for-quotation/new-request-for-quotation`);
		await page.waitForFunction(() => cur_frm?.doctype === 'Request for Quotation', { timeout: 60000 });
		for (const supplier of LINKED) {
			const doc = await call('frappe.client.get', { doctype: 'Supplier', name: supplier });
			if (doc.disabled) {
				doc.disabled = 0;
				await call('frappe.client.save', { doc });
			}
		}
		await page.evaluate(item => {
			const row = cur_frm.add_child('items');
			row.item_code = item;
			row.qty = 1;
			row.uom = 'PCS';
			row.schedule_date = '2026-12-19';
			cur_frm.refresh_field('items');
			cur_frm.add_child('suppliers');
			cur_frm.refresh_field('suppliers');
		}, ITEM);

		const query = await page.evaluate(() => cur_frm.fields_dict.suppliers.grid.get_field('supplier').get_query(cur_frm.doc));
		assert.equal(query.query, 'component_trade.rfq_suppliers.linked_supplier_query');
		assert.deepEqual(query.filters.item_codes, [ITEM]);
		const result = await call('frappe.desk.search.search_link', {
			doctype: 'Supplier', txt: '', query: query.query, filters: query.filters, page_length: 20,
		});
		const values = result.map(row => row.value).sort();
		assert.deepEqual(values, LINKED);

		const allSuppliers = await call('frappe.client.get_list', {
			doctype: 'Supplier', fields: ['name'], filters: { disabled: 0 }, limit_page_length: 100,
		});
		const unrelated = allSuppliers.map(row => row.name).find(name => !LINKED.includes(name));
		assert.ok(unrelated, '需要一个无关供应商验证服务端拦截');
		const rejection = await page.evaluate(async ({ item, unrelated }) => {
			try {
				await frappe.call({ method: 'frappe.client.insert', args: { doc: {
					doctype: 'Request for Quotation', company: 'Helmax', transaction_date: '2026-12-12',
					schedule_date: '2026-12-19', suppliers: [{ supplier: unrelated }],
					items: [{ item_code: item, qty: 1, uom: 'PCS', conversion_factor: 1, warehouse: '测试-合格仓 - H', schedule_date: '2026-12-19' }],
				} } });
				return '';
			} catch (error) {
				return error?.responseJSON?._server_messages || error?.message || JSON.stringify(error);
			}
		}, { item: ITEM, unrelated });
		assert.match(rejection, /未关联当前询价物料/);
		await page.evaluate(() => frappe.hide_msgprint());
		await page.keyboard.press('Escape');
		await page.locator('.modal.show').waitFor({ state: 'hidden', timeout: 5000 }).catch(() => {});
		await page.goto(`${ROOT}/desk/request-for-quotation/new-request-for-quotation`);
		await page.waitForFunction(() => window.cur_frm?.doctype === 'Request for Quotation', { timeout: 60000 });
		await page.evaluate(item => {
			const itemRow = cur_frm.add_child('items');
			itemRow.item_code = item;
			cur_frm.refresh_field('items');
			cur_frm.add_child('suppliers');
			cur_frm.refresh_field('suppliers');
		}, ITEM);

		const supplierCell = page.locator('[data-fieldname="suppliers"] .grid-row').last().locator('[data-fieldname="supplier"]');
		await supplierCell.click();
		const input = supplierCell.locator('input').last();
		await input.fill('S');
		await page.waitForTimeout(1200);
		const visibleOptions = await page.locator('.awesomplete ul:visible li, [role="option"]:visible, .autocomplete-result:visible').allTextContents();
		if (!visibleOptions.length) {
			console.log('AUTOCOMPLETE_DEBUG', await page.evaluate(() => [...document.querySelectorAll('[class*="autocomplete"], .awesomplete')].map(node => node.outerHTML.slice(0, 1200))));
		}
		assert.ok(visibleOptions.length, '供应商下拉应显示关联供应商');
		for (const supplier of LINKED) assert.ok(visibleOptions.some(text => text.includes(supplier)), `${supplier} 应出现在下拉列表`);
		assert.ok(!visibleOptions.some(text => text.includes(unrelated)), `${unrelated} 不应出现在下拉列表`);

		const output = path.resolve(__dirname, '../output/playwright/采购询价-关联供应商过滤.png');
		await page.screenshot({ path: output, fullPage: false });
		console.log(JSON.stringify({ item: ITEM, linkedSuppliers: values, unrelatedSupplier: unrelated,
			serverRejected: true, visibleOptions, screenshot: output }, null, 2));
	} finally {
		await browser.close();
	}
}

main().catch(error => { console.error(error); process.exitCode = 1; });
