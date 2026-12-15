const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('../../erpnext.official/node_modules/playwright');

const ROOT = 'http://127.0.0.1:18116';
const OUT = path.resolve(__dirname, '../output/playwright');
const TAG = `PW-SHORTAGE-NOTIFY-${new Date().toISOString().replace(/[-:.TZ]/g, '').slice(0, 14)}`;

async function main() {
	const browser = await chromium.launch({
		executablePath: 'C:/Users/46733/AppData/Local/ms-playwright/chromium-1208/chrome-win64/chrome.exe',
		headless: true,
		args: ['--no-sandbox', '--disable-dev-shm-usage'],
	});
	const context = await browser.newContext({ viewport: { width: 1600, height: 1000 } });
	const page = await context.newPage();
	const password = fs.readFileSync(path.join(__dirname, '.state/config/lab-password'), 'utf8').trim();
	async function call(method, args = {}) {
		return page.evaluate(async ({ method, args }) => {
			try {
				const r = await frappe.call({ method, args });
				if (r.exc) throw new Error(JSON.stringify({ exc: r.exc, messages: r._server_messages, message: r.message }));
				return r.message;
			} catch (e) {
				throw new Error(e?.message || JSON.stringify(e));
			}
		}, { method, args });
	}
	async function list(doctype, fields, filters = {}) {
		return call('frappe.client.get_list', { doctype, fields, filters, limit_page_length: 500 });
	}
	async function get(doctype, name) { return call('frappe.client.get', { doctype, name }); }
	async function insert(doc) { return call('frappe.client.insert', { doc }); }
	async function submit(doc) { return call('frappe.client.submit', { doc }); }
	try {
		await page.goto(`${ROOT}/login`);
		await page.locator('#login_email').fill('Administrator');
		await page.locator('#login_password').fill(password);
		await page.locator('button.btn-login').click();
		await page.waitForFunction(() => window.frappe?.session?.user === 'Administrator', { timeout: 60000 });
		await page.goto(`${ROOT}/desk/component-trade`);
		await page.waitForFunction(() => window.frappe?.call);

		const item = (await list('Item', ['name', 'item_name', 'stock_uom'], { name: 'ICLX000001' }))[0];
		assert.ok(item, '测试物料 MCU32 存在');
		const itemDoc = await get('Item', item.name);
		if (itemDoc.disabled) {
			itemDoc.disabled = 0;
			await call('frappe.client.save', { doc: itemDoc });
		}
		const customer = (await list('Customer', ['name'], { name: ['like', '%'] } )).find(row => row.name === 'CHD00001');
		assert.ok(customer, '测试客户 CHD00001 存在');
		const customerDoc = await get('Customer', customer.name);
		if (customerDoc.disabled) {
			customerDoc.disabled = 0;
			await call('frappe.client.save', { doc: customerDoc });
		}
		const warehouse = (await list('Warehouse', ['name'], { company: 'Helmax' }))
			.find(row => row.name.startsWith('测试-合格仓') && row.name.endsWith(' - H'));
		assert.ok(warehouse, 'Helmax 测试合格仓存在');
		const order = await insert({
			doctype: 'Sales Order', company: 'Helmax', customer: customer.name,
			transaction_date: '2026-12-12', delivery_date: '2026-12-19', po_no: TAG,
			items: [{ item_code: item.name, qty: 150, rate: 27, delivery_date: '2026-12-19', warehouse: warehouse.name }],
		});
		await submit(order);
		await page.goto(`${ROOT}/desk/sales-order/${encodeURIComponent(order.name)}`);
		await page.waitForFunction(name => window.cur_frm?.doc?.name === name && !window.cur_frm?.is_new(), order.name, { timeout: 60000 });
		const action = page.getByRole('button', { name: '按缺口补货' });
		await action.waitFor({ state: 'visible', timeout: 30000 });
		await action.click();
		await page.waitForFunction(() => window.cur_frm?.doctype === 'Material Request' && !window.cur_frm?.is_new(), null, { timeout: 60000 });
		const requestName = await page.evaluate(() => cur_frm.doc.name);
		const request = await get('Material Request', requestName);
		assert.equal(request.docstatus, 0, '缺口补货应生成草稿采购申请');
		assert.equal(request.material_request_type, 'Purchase');
		const notifications = await list('Notification Log', ['name', 'document_type', 'document_name', 'read', 'subject', 'for_user'], {
			document_type: 'Material Request', document_name: requestName,
		});
		assert.ok(notifications.length, '生成的草稿采购申请应产生通知记录');
		const unread = notifications.find(n => !n.read && (!n.for_user || n.for_user === 'Administrator'));
		assert.ok(unread, 'Administrator 应收到未读通知');
		await page.waitForTimeout(6000);
		const badgeState = await page.evaluate(() => ({ loaded: window.__draftNotificationsBadgeScriptLoaded,
			button: !!document.querySelector('.sidebar-notification'),
			badge: document.querySelector('.draft-notifications-unread-badge')?.outerHTML || null,
			icons: [...document.querySelectorAll('.sidebar-notification')].map(node => node.outerHTML.slice(0, 1000)) }));
		const badge = page.locator('.draft-notifications-unread-badge');
		console.log('BADGE_STATE', JSON.stringify(badgeState));
		await page.locator('.sidebar-notification').waitFor({ state: 'visible', timeout: 10000 });
		const badgeText = (await badge.innerText().catch(() => '')).trim();
		assert.ok(badgeState.loaded, '红点脚本应加载');
		assert.ok(badgeState.button, '通知入口应存在');
		assert.equal(await badge.isVisible(), true, '未读红点应可见');
		assert.ok(Number.parseInt(badgeText, 10) > 0, `红点计数应大于零，实际为 ${badgeText}`);
		fs.mkdirSync(OUT, { recursive: true });
		await page.screenshot({ path: path.join(OUT, '缺口补货-草稿通知红点.png'), fullPage: false });
		console.log(JSON.stringify({ tag: TAG, salesOrder: order.name, item: item.name, warehouse: warehouse.name,
			materialRequest: requestName, docstatus: request.docstatus, notification: unread.name,
			forUser: unread.for_user, badgeCount: badgeText,
			screenshot: path.join(OUT, '缺口补货-草稿通知红点.png') }, null, 2));
	} finally {
		await context.close();
		await browser.close();
	}
}

main().catch(error => { console.error(error); process.exitCode = 1; });
