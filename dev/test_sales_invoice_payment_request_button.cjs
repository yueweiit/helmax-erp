const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('../../erpnext.official/node_modules/playwright');

const ROOT = 'http://127.0.0.1:18116';

async function main() {
	const browser = await chromium.launch({
		executablePath: 'C:/Users/46733/AppData/Local/ms-playwright/chromium-1208/chrome-win64/chrome.exe',
		headless: true,
	});
	const page = await browser.newPage({ viewport: { width: 1600, height: 900 } });
	const password = fs.readFileSync(path.join(__dirname, '.state/config/lab-password'), 'utf8').trim();
	try {
		await page.goto(`${ROOT}/login`);
		await page.locator('#login_email').fill('Administrator');
		await page.locator('#login_password').fill(password);
		await page.locator('button.btn-login').click();
		await page.waitForFunction(() => window.frappe?.session?.user === 'Administrator', { timeout: 60000 });
		await page.goto(`${ROOT}/desk/sales-invoice/ACC-SINV-2026-00004`);
		await page.waitForFunction(() => window.cur_frm?.doc?.name === 'ACC-SINV-2026-00004', { timeout: 60000 });
		await page.waitForTimeout(1500);
		console.log('FORM_DEBUG', await page.evaluate(() => ({
			docstatus: cur_frm.doc.docstatus, outstanding: cur_frm.doc.outstanding_amount,
			isReturn: cur_frm.doc.is_return, canCreate: frappe.model.can_create('Payment Request'),
			buttons: [...document.querySelectorAll('.page-actions button')].map(node => node.textContent.trim()),
		})));
		const button = page.getByRole('button', { name: '创建收款凭证', exact: true });
		await button.waitFor({ state: 'visible', timeout: 20000 });
		const placement = await button.evaluate(node => ({
			grouped: !!node.closest('.dropdown-menu'),
			parentClass: node.parentElement?.className,
			text: node.textContent.trim(),
		}));
		assert.equal(placement.grouped, false, '按钮必须直接显示在工具栏，而不是创建下拉菜单中');
		const output = path.resolve(__dirname, '../output/playwright/销售应收单-创建收款凭证按钮.png');
		await page.screenshot({ path: output, fullPage: false });
		await page.getByRole('button', { name: '创建', exact: true }).click();
		await page.waitForTimeout(300);
		console.log('MENU_DOM', await page.evaluate(() => [...document.querySelectorAll('.dropdown-menu')].map(node => ({
			text: node.textContent.trim(), className: node.className, display: getComputedStyle(node).display,
		}))));
		const createActions = await page.locator('.dropdown-menu').allTextContents();
		console.log('CREATE_MENU_DEBUG', createActions);
		for (const action of ['分次开票申请', '逐笔核销', '财务凭证', '审计记录', '撤销并说明']) {
			assert.ok(createActions.some(text => text.includes(action)), `${action} 应收纳在创建菜单`);
		}
		const visibleCreateMenu = await page.locator('.dropdown-menu.show').innerText();
		assert.ok(!visibleCreateMenu.split('\n').map(text => text.trim()).includes('付款'), '创建菜单不应重复显示付款入口');
		const menuOutput = path.resolve(__dirname, '../output/playwright/销售应收单-创建菜单收纳.png');
		await page.screenshot({ path: menuOutput, fullPage: false });
		await page.keyboard.press('Escape');
		await button.click();
		await page.waitForFunction(() => window.cur_frm?.doctype === 'Payment Entry' && window.cur_frm?.is_new(), { timeout: 30000 });
		const payment = await page.evaluate(() => ({
			type: cur_frm.doc.payment_type,
			partyType: cur_frm.doc.party_type,
			party: cur_frm.doc.party,
			paidAmount: cur_frm.doc.paid_amount,
			references: cur_frm.doc.references.map(row => ({ doctype: row.reference_doctype, name: row.reference_name, allocated: row.allocated_amount })),
		}));
		assert.equal(payment.type, 'Receive');
		assert.equal(payment.party, 'CE100001');
		assert.ok(payment.references.some(row => row.doctype === 'Sales Invoice' && row.name === 'ACC-SINV-2026-00004'));
		console.log(JSON.stringify({ invoice: 'ACC-SINV-2026-00004', button: placement,
			createActions: createActions.map(text => text.trim()).filter(Boolean),
			payment, screenshot: output, menuScreenshot: menuOutput }, null, 2));
	} finally {
		await browser.close();
	}
}

main().catch(error => { console.error(error); process.exitCode = 1; });
