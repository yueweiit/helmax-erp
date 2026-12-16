const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('../../erpnext.official/node_modules/playwright');

const ROOT = 'http://127.0.0.1:18116';
const INVOICE = 'ACC-SINV-2026-00004';
const REQUEST = 'ACC-PRQ-2026-00002';
const INVOICE_VOUCHER = 'CNV-2026-00033';
const OUT = path.resolve(__dirname, '../output/playwright/payment-notice-complete-flow');

async function call(page, method, args = {}) {
	return page.evaluate(async ({ method, args }) => {
		const response = await frappe.call({ method, args, freeze: true });
		return response.message;
	}, { method, args });
}

async function openInvoice(page) {
	await page.goto(`${ROOT}/desk/sales-invoice/${INVOICE}`);
	await page.waitForFunction(name => window.cur_frm?.doc?.name === name, INVOICE, { timeout: 60000 });
	await page.waitForTimeout(1200);
}

async function invoiceState(page) {
	return page.evaluate(() => ({
		name: cur_frm.doc.name,
		status: cur_frm.doc.status,
		outstanding: cur_frm.doc.outstanding_amount,
		indicators: [...document.querySelectorAll('.form-dashboard .indicator')].map(node => node.textContent.trim()),
		buttons: [...document.querySelectorAll('.page-actions button')].map(node => node.textContent.trim()),
		menuItems: [...document.querySelectorAll('.dropdown-menu .dropdown-item')].map(node => node.textContent.trim()),
		help: document.querySelector('.component-trade-payment-notice-help')?.textContent?.trim(),
		paymentNoticeResources: performance.getEntriesByType('resource').map(item => item.name).filter(name => name.includes('payment_notice')),
		salesInvoiceRefreshHandlers: (frappe.ui.form.handlers['Sales Invoice']?.refresh || []).length,
	}));
}

async function createPayment(page, amount) {
	await page.getByRole('button', { name: '创建收款凭证', exact: true }).click();
	await page.waitForFunction(() => window.cur_frm?.doctype === 'Payment Entry' && window.cur_frm?.is_new(), { timeout: 30000 });
	await page.evaluate(async amount => {
		await cur_frm.set_value('paid_amount', amount);
		await cur_frm.set_value('received_amount', amount);
		await cur_frm.set_value('reference_no', `PW-NOTICE-${Date.now()}`);
		await cur_frm.set_value('reference_date', frappe.datetime.get_today());
		const row = cur_frm.doc.references.find(row => row.reference_doctype === 'Sales Invoice');
		await frappe.model.set_value(row.doctype, row.name, 'allocated_amount', amount);
		cur_frm.refresh_fields();
	}, amount);
	const draft = await page.evaluate(() => ({
		doc: cur_frm.doc,
		payment_request: cur_frm.doc.references[0]?.payment_request,
		difference_amount: cur_frm.doc.difference_amount,
	}));
	assert.equal(draft.payment_request, REQUEST);
	assert.equal(draft.difference_amount, 0);
	const saved = await call(page, 'frappe.client.save', { doc: draft.doc });
	const submitted = await call(page, 'frappe.client.submit', { doc: saved });
	return submitted.name;
}

async function cancelPayment(page, name, reason) {
	await call(page, 'component_trade.audit.cancel_with_reason', { doctype: 'Payment Entry', name, reason });
}

async function loginAs(browser, user, password) {
	const context = await browser.newContext({ viewport: { width: 1400, height: 900 } });
	const page = await context.newPage();
	await page.goto(`${ROOT}/login`);
	await page.locator('#login_email').fill(user);
	await page.locator('#login_password').fill(password);
	await page.locator('button.btn-login').click();
	await page.waitForFunction(expected => window.frappe?.session?.user === expected, user, { timeout: 60000 });
	return { context, page };
}

async function ensureInvoicePosted(browser, report) {
	const credentials = JSON.parse(fs.readFileSync(path.join(__dirname, '../output/playwright/business-data/.credentials.json'), 'utf8'));
	const reviewer = await loginAs(browser, 'pw-review@example.invalid', credentials['pw-review@example.invalid']);
	try {
		await call(reviewer.page, 'component_trade.finance.review', {
			name: INVOICE_VOUCHER,
			reason: 'Playwright 收款完整流程：核对销售发票会计凭证',
		});
	} finally {
		await reviewer.context.close();
	}
	const poster = await loginAs(browser, 'pw-post@example.invalid', credentials['pw-post@example.invalid']);
	try {
		await call(poster.page, 'component_trade.finance.post', { name: INVOICE_VOUCHER });
	} finally {
		await poster.context.close();
	}
	report.prerequisite = {
		voucher: INVOICE_VOUCHER,
		result: '已由独立复核员复核、独立记账员过账',
	};
}

async function reviewAndPostPayment(browser, adminPage, paymentName) {
	const voucherRow = await call(adminPage, 'frappe.client.get_value', {
		doctype: 'China Accounting Voucher',
		filters: { source_key: `Posting|Payment Entry|${paymentName}` },
		fieldname: 'name',
	});
	assert.ok(voucherRow?.name, `找不到 ${paymentName} 的待复核会计凭证`);
	const credentials = JSON.parse(fs.readFileSync(path.join(__dirname, '../output/playwright/business-data/.credentials.json'), 'utf8'));
	const reviewer = await loginAs(browser, 'pw-review@example.invalid', credentials['pw-review@example.invalid']);
	try {
		await call(reviewer.page, 'component_trade.finance.review', {
			name: voucherRow.name,
			reason: `Playwright 核对收款凭证 ${paymentName}`,
		});
	} finally {
		await reviewer.context.close();
	}
	const poster = await loginAs(browser, 'pw-post@example.invalid', credentials['pw-post@example.invalid']);
	try {
		await call(poster.page, 'component_trade.finance.post', { name: voucherRow.name });
	} finally {
		await poster.context.close();
	}
	return voucherRow.name;
}

async function main() {
	fs.mkdirSync(OUT, { recursive: true });
	const report = {
		title: '销售收款通知与直接收款凭证 Playwright 完整流程',
		startedAt: new Date().toISOString(),
		site: ROOT,
		invoice: INVOICE,
		paymentRequest: REQUEST,
		checks: [],
		issues: [],
		createdPayments: [],
		screenshots: [],
	};
	const check = (name, passed, details = {}) => {
		report.checks.push({ name, passed, details });
		assert.ok(passed, `${name}: ${JSON.stringify(details)}`);
	};
	const browser = await chromium.launch({
		executablePath: 'C:/Users/46733/AppData/Local/ms-playwright/chromium-1208/chrome-win64/chrome.exe',
		headless: true,
	});
	const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
	page.on('console', message => {
		if (message.type() === 'error') report.issues.push({ type: 'console', message: message.text() });
	});
	page.on('pageerror', error => report.issues.push({ type: 'page-error', message: error.message }));
	const password = fs.readFileSync(path.join(__dirname, '.state/config/lab-password'), 'utf8').trim();
	try {
		await ensureInvoicePosted(browser, report);
		await page.goto(`${ROOT}/login`);
		await page.locator('#login_email').fill('Administrator');
		await page.locator('#login_password').fill(password);
		await page.locator('button.btn-login').click();
		await page.waitForFunction(() => window.frappe?.session?.user === 'Administrator', { timeout: 60000 });

		await openInvoice(page);
		const initial = await invoiceState(page);
		check('销售发票初始未结金额为 11.30', initial.outstanding === 11.3, initial);
		check('顶部保留独立创建收款凭证按钮', initial.buttons.includes('创建收款凭证'), initial.buttons);
		check('收款通知摘要显示等待收款', initial.indicators.some(text => text.includes('已发送，等待收款')), initial.indicators);
		check('页面解释通知不等于到账', initial.help?.includes('不会改变发票付款状态'), { help: initial.help });
		check('创建菜单提供查看收款通知', initial.menuItems.includes('查看收款通知'), initial.menuItems);
		const shot1 = path.join(OUT, '01-发票收款入口与通知摘要.png');
		await page.screenshot({ path: shot1, fullPage: true });
		report.screenshots.push(shot1);

		const summary = await call(page, 'component_trade.payment_notice.get_sales_notice_summary', {
			reference_doctype: 'Sales Invoice', reference_name: INVOICE,
		});
		check('摘要接口限定 Inward 收款通知', summary.current?.name === REQUEST && summary.current?.status === 'Requested', summary);

		const partialName = await createPayment(page, 5);
		report.createdPayments.push({ name: partialName, amount: 5, lifecycle: 'submitted-then-cancelled' });
		await openInvoice(page);
		const partialPending = await invoiceState(page);
		check('待复核收款不提前减少发票未结金额', Math.abs(partialPending.outstanding - 11.3) < 0.0001, partialPending);
		check('待复核收款不提前显示部分收款', partialPending.indicators.some(text => text.includes('已发送，等待收款')), partialPending.indicators);
		const partialVoucher = await reviewAndPostPayment(browser, page, partialName);
		report.createdPayments[0].voucher = partialVoucher;
		await openInvoice(page);
		const partial = await invoiceState(page);
		check('部分收款后发票未结金额为 6.30', Math.abs(partial.outstanding - 6.3) < 0.0001, partial);
		check('部分收款后通知显示部分收款', partial.indicators.some(text => text.includes('部分收款')), partial.indicators);
		const shot2 = path.join(OUT, '02-部分收款后.png');
		await page.screenshot({ path: shot2, fullPage: true });
		report.screenshots.push(shot2);

		await cancelPayment(page, partialName, 'Playwright 部分收款取消恢复测试');
		await openInvoice(page);
		const restored = await invoiceState(page);
		check('取消部分收款后未结金额恢复为 11.30', Math.abs(restored.outstanding - 11.3) < 0.0001, restored);
		check('取消后通知恢复等待收款', restored.indicators.some(text => text.includes('已发送，等待收款')), restored.indicators);

		const fullName = await createPayment(page, 11.3);
		report.createdPayments.push({ name: fullName, amount: 11.3, lifecycle: 'submitted-then-cancelled' });
		await openInvoice(page);
		const fullPending = await invoiceState(page);
		check('待复核全额收款不提前把发票标为已付款', Math.abs(fullPending.outstanding - 11.3) < 0.0001, fullPending);
		check('待复核全额收款通知仍显示等待收款', fullPending.indicators.some(text => text.includes('已发送，等待收款')), fullPending.indicators);
		const fullVoucher = await reviewAndPostPayment(browser, page, fullName);
		report.createdPayments[1].voucher = fullVoucher;
		await openInvoice(page);
		const paid = await invoiceState(page);
		check('全额收款后发票未结金额为零', paid.outstanding === 0, paid);
		check('全额收款后通知显示已收款', paid.indicators.some(text => text.includes('已收款')), paid.indicators);
		const shot3 = path.join(OUT, '03-全额收款后.png');
		await page.screenshot({ path: shot3, fullPage: true });
		report.screenshots.push(shot3);

		await cancelPayment(page, fullName, 'Playwright 全额收款取消清理测试');
		await openInvoice(page);
		const finalState = await invoiceState(page);
		check('测试清理后发票恢复原未付状态', Math.abs(finalState.outstanding - 11.3) < 0.0001, finalState);
		check('测试清理后通知恢复等待收款', finalState.indicators.some(text => text.includes('已发送，等待收款')), finalState.indicators);

		const purchaseRejected = await page.evaluate(async () => {
			try {
				await frappe.call({
					method: 'component_trade.payment_notice.get_sales_notice_summary',
					args: { reference_doctype: 'Purchase Invoice', reference_name: 'ACC-PINV-2026-00003' },
				});
				return false;
			} catch {
				return true;
			}
		});
		check('采购发票不会进入销售收款通知分支', purchaseRejected);
	} catch (error) {
		report.failure = { message: error.message, stack: error.stack };
		throw error;
	} finally {
		report.finishedAt = new Date().toISOString();
		report.passed = !report.failure && report.checks.every(item => item.passed);
		fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify(report, null, 2));
		console.log(JSON.stringify(report, null, 2));
		await browser.close();
	}
}

main().catch(error => { console.error(error); process.exitCode = 1; });
