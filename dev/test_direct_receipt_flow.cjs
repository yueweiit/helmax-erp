const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { chromium } = require('../../erpnext.official/node_modules/playwright');

const ROOT = 'http://127.0.0.1:18116';
const INVOICE = 'ACC-SINV-2026-00004';
const OUT = path.resolve(__dirname, '../output/playwright/direct-receipt-flow');

async function main() {
	fs.mkdirSync(OUT, { recursive: true });
	const report = { invoice: INVOICE, checks: [], issues: [], blockers: [] };
	const browser = await chromium.launch({
		executablePath: 'C:/Users/46733/AppData/Local/ms-playwright/chromium-1208/chrome-win64/chrome.exe',
		headless: true,
	});
	const page = await browser.newPage({ viewport: { width: 1600, height: 1000 } });
	page.on('console', msg => {
		if (msg.type() === 'error') report.issues.push({ type: 'browser-console', message: msg.text() });
	});
	page.on('pageerror', error => report.issues.push({ type: 'page-error', message: error.message }));
	const password = fs.readFileSync(path.join(__dirname, '.state/config/lab-password'), 'utf8').trim();
	const check = (name, passed, details = {}) => report.checks.push({ name, passed, details });
	try {
		await page.goto(`${ROOT}/login`);
		await page.locator('#login_email').fill('Administrator');
		await page.locator('#login_password').fill(password);
		await page.locator('button.btn-login').click();
		await page.waitForFunction(() => window.frappe?.session?.user === 'Administrator', { timeout: 60000 });
		await page.goto(`${ROOT}/desk/sales-invoice/${INVOICE}`);
		await page.waitForFunction(name => window.cur_frm?.doc?.name === name, INVOICE, { timeout: 60000 });
		await page.waitForTimeout(1000);
		const source = await page.evaluate(() => ({ docstatus: cur_frm.doc.docstatus, status: cur_frm.doc.status,
			outstanding: cur_frm.doc.outstanding_amount, customer: cur_frm.doc.customer, currency: cur_frm.doc.currency }));
		check('销售应收单可打开且存在未结金额', source.docstatus === 1 && source.outstanding > 0, source);

		const button = page.getByRole('button', { name: '创建收款凭证', exact: true });
		await button.waitFor({ state: 'visible', timeout: 15000 });
		check('顶部显示创建收款凭证按钮', true);
		await page.screenshot({ path: path.join(OUT, '01-销售应收单入口.png') });
		await button.click();
		await page.waitForFunction(() => window.cur_frm?.doctype === 'Payment Entry' && window.cur_frm?.is_new(), { timeout: 30000 });
		await page.waitForTimeout(1200);
		const receipt = await page.evaluate(() => ({
			payment_type: cur_frm.doc.payment_type, company: cur_frm.doc.company, party_type: cur_frm.doc.party_type,
			party: cur_frm.doc.party, paid_from: cur_frm.doc.paid_from, paid_to: cur_frm.doc.paid_to,
			paid_amount: cur_frm.doc.paid_amount, received_amount: cur_frm.doc.received_amount,
			mode_of_payment: cur_frm.doc.mode_of_payment, reference_no: cur_frm.doc.reference_no,
			reference_date: cur_frm.doc.reference_date, difference_amount: cur_frm.doc.difference_amount,
			references: (cur_frm.doc.references || []).map(row => ({ doctype: row.reference_doctype,
				name: row.reference_name, total: row.total_amount, outstanding: row.outstanding_amount,
				allocated: row.allocated_amount, payment_request: row.payment_request })),
			mandatory: cur_frm.meta.fields.filter(df => df.reqd && !df.hidden).map(df => ({ field: df.fieldname, value: cur_frm.doc[df.fieldname] })),
		}));
		check('生成收款类型凭证', receipt.payment_type === 'Receive', receipt);
		check('客户和公司自动带入', receipt.party === source.customer && receipt.company === 'Helmax', { party: receipt.party, company: receipt.company });
		check('应收发票引用和金额自动分配', receipt.references.some(row => row.doctype === 'Sales Invoice' && row.name === INVOICE && row.allocated === source.outstanding), receipt.references);
		check('借贷金额平衡', receipt.difference_amount === 0 && receipt.paid_amount === receipt.received_amount, { paid: receipt.paid_amount, received: receipt.received_amount, difference: receipt.difference_amount });
		await page.screenshot({ path: path.join(OUT, '02-自动生成收款凭证.png'), fullPage: true });

		const missing = receipt.mandatory.filter(row => row.value === null || row.value === undefined || row.value === '');
		if (missing.length) report.blockers.push({ stage: '保存前', message: '存在未填写必填字段', fields: missing.map(row => row.field) });
		if (!receipt.paid_to) report.blockers.push({ stage: '保存前', message: '未自动带出收款账户 paid_to' });
		if (!receipt.mode_of_payment) report.issues.push({ type: 'data-completeness', message: '付款方式为空，需要财务人工选择实际到账方式' });
		if (!receipt.reference_no) report.issues.push({ type: 'data-completeness', message: '银行参考号/流水号为空，银行转账场景提交前需补充' });

		check('页面必填字段已自动满足', missing.length === 0, { missing: missing.map(row => row.field) });
		fs.writeFileSync(path.join(OUT, 'result.json'), JSON.stringify(report, null, 2));
		console.log(JSON.stringify(report, null, 2));
	} finally {
		await browser.close();
	}
}

main().catch(error => { console.error(error); process.exitCode = 1; });
