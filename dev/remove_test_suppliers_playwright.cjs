// Surgically remove the three test suppliers highlighted in the supplier list.
const fs = require("node:fs");
const path = require("node:path");
const { chromium } = require("../../erpnext.official/node_modules/playwright");

const root = "http://127.0.0.1:18116";
const suppliers = ["SGD00001", "SHD00001", "SOS00001"];
const expectedNames = ["测试-供应商1（模拟）", "测试-供应商2（模拟）", "测试-供应商3（模拟）"];
const password = fs.readFileSync(path.join(__dirname, ".state/config/lab-password"), "utf8").trim();
const out = path.resolve(__dirname, "../output/playwright/test-supplier-cleanup");

async function main() {
	const browser = await chromium.connectOverCDP("http://127.0.0.1:9222");
	const page = await browser.contexts()[0].newPage();
	async function call(method, args = {}) {
		return page.evaluate(
			async ({ method, args }) => {
				let r;
				try {
					r = await frappe.call({ method, args });
				} catch (e) {
					throw new Error(JSON.stringify({ message: e?.message, response: e?.responseJSON, exception: e?.exception }));
				}
				if (r.exc) throw new Error(r._server_messages || JSON.stringify(r.exc));
				return r.message;
			},
			{ method, args },
		);
	}
	async function list(doctype, filters, fields = ["name"]) {
		return call("frappe.client.get_list", { doctype, filters, fields, limit_page_length: 3000 });
	}
	try {
		await page.goto(root + "/desk/component-trade");
		await page.waitForFunction(() => window.frappe?.call);
		if (!(await page.evaluate(() => window.frappe?.session?.user === "Administrator"))) {
			await page.goto(root + "/login");
			await page.locator("#login_email").fill("Administrator");
			await page.locator("#login_password").fill(password);
			await page.locator("button.btn-login").click();
			await page.waitForFunction(() => window.frappe?.session?.user === "Administrator", { timeout: 60000 });
			await page.goto(root + "/desk/component-trade");
		}

		const supplierDocs = await Promise.all(suppliers.map(name => call("frappe.client.get", { doctype: "Supplier", name })));
		if (supplierDocs.some((doc, i) => doc.supplier_name !== expectedNames[i])) {
			throw new Error("Supplier code/name mismatch; refusing cleanup: " + JSON.stringify(supplierDocs.map(d => [d.name, d.supplier_name])));
		}
		const supplierSet = new Set(suppliers);
		const report = { suppliers: supplierDocs.map(d => ({ name: d.name, supplier_name: d.supplier_name, disabled: d.disabled })), linked: {} };
		for (const [doctype, field, values] of [
			["Purchase Order", "supplier", suppliers],
			["Purchase Receipt", "supplier", suppliers],
			["Purchase Invoice", "supplier", suppliers],
			["Supplier Quotation", "supplier", suppliers],
			["Payment Entry", "party", suppliers],
			["Bank Account", "party", suppliers],
			["Item Supplier", "supplier", suppliers],
		]) {
			try {
				const filters = { [field]: ["in", values] };
				if (doctype === "Payment Entry") filters.party_type = "Supplier";
				if (doctype === "Bank Account") filters.party_type = "Supplier";
				const ids = await list(doctype, filters);
				report.linked[doctype] = await Promise.all(ids.map(({ name }) => call("frappe.client.get", { doctype, name })));
			} catch (e) {
				report.linked[doctype] = { unavailable: String(e) };
			}
		}
		const dynamicLinkIds = await list("Dynamic Link", { link_doctype: "Supplier", link_name: ["in", suppliers] });
		const dynamicLinks = await Promise.all(dynamicLinkIds.map(({ name }) => call("frappe.client.get", { doctype: "Dynamic Link", name })));
		report.dynamicLinks = dynamicLinks.map(({ name, parent, parenttype, link_name }) => ({ name, parent, parenttype, link_name }));
		const parentDocs = [];
		for (const parent of dynamicLinks) {
			if (["Address", "Contact", "Bank Account"].includes(parent.parenttype)) {
				try { parentDocs.push(await call("frappe.client.get", { doctype: parent.parenttype, name: parent.parent })); }
				catch (e) { report.linkErrors = [...(report.linkErrors || []), { ...parent, error: String(e) }]; }
			}
		}
		report.linkedForms = parentDocs.map(d => ({ doctype: d.doctype, name: d.name, title: d.address_title || d.first_name || d.account_name, docstatus: d.docstatus, links: (d.links || []).map(link => ({ doctype: link.link_doctype, name: link.link_name })) }));
		const itemSupplierRows = report.linked["Item Supplier"];
		if (Array.isArray(itemSupplierRows)) {
			const parents = [...new Set(itemSupplierRows.map(row => row.parent))];
			report.itemsWithSupplierLinks = await Promise.all(parents.map(name => call("frappe.client.get", { doctype: "Item", name })));
			report.itemsWithSupplierLinks = report.itemsWithSupplierLinks.map(d => ({ name: d.name, supplierLinks: (d.supplier_items || []).filter(row => supplierSet.has(row.supplier)).map(row => ({ supplier: row.supplier, supplier_part_no: row.supplier_part_no })) }));
		}
		const otherDocs = [];
		for (const doctype of ["Request for Quotation", "Material Request", "Landed Cost Voucher", "Purchase Order", "Purchase Receipt", "Purchase Invoice", "Supplier Quotation", "Payment Entry", "Journal Entry"]) {
			try {
				const ids = report.linked[doctype];
				if (!Array.isArray(ids)) continue;
				for (const { name } of ids) otherDocs.push(await call("frappe.client.get", { doctype, name }));
			} catch (e) {
				report.docErrors = [...(report.docErrors || []), { doctype, error: String(e) }];
			}
		}
		report.transactionalReferences = otherDocs.map(d => ({
			doctype: d.doctype,
			name: d.name,
			docstatus: d.docstatus,
			status: d.status,
			supplier: d.supplier,
			supplier_name: d.supplier_name,
			party: d.party,
			references: Object.entries(d)
				.filter(([key, value]) => /purchase|quotation|receipt|invoice|supplier|party/i.test(key) && (typeof value === "string" || Array.isArray(value)))
				.map(([key, value]) => [
					key,
					typeof value === "string"
						? value
						: value.map(row =>
								Object.fromEntries(
									Object.entries(row).filter(([k, v]) => /purchase|quotation|receipt|invoice|supplier|material_request|item_code/i.test(k) && typeof v === "string"),
								),
							),
				]),
		}));
		const closureTypes = ["Request for Quotation", "Component Goods Arrival", "Landed Cost Voucher", "Stock Entry", "Delivery Note", "Material Request", "Component Approval Request", "China Accounting Voucher"];
		const closureDocs = [];
		for (const doctype of closureTypes) {
			try {
				const ids = await list(doctype, {});
				for (const { name } of ids) closureDocs.push(await call("frappe.client.get", { doctype, name }));
			} catch (e) {
				report.closureErrors = [...(report.closureErrors || []), { doctype, error: String(e) }];
			}
		}
		const targetNames = new Set([
			...suppliers,
			...dynamicLinks.map(row => row.parent),
			...parentDocs.map(row => row.name),
			...otherDocs.map(row => row.name),
		]);
		const targetDocs = [];
		for (let pass = 0; pass < 5; pass++) {
			let changed = false;
			for (const doc of closureDocs) {
				if (targetNames.has(doc.name)) continue;
				const containsTarget = value => {
					if (typeof value === "string") return targetNames.has(value);
					if (Array.isArray(value)) return value.some(containsTarget);
					if (value && typeof value === "object") return Object.entries(value).some(([key, child]) => !["name", "owner", "modified_by", "parent"].includes(key) && containsTarget(child));
					return false;
				};
				if (containsTarget(doc)) {
					targetNames.add(doc.name);
					targetDocs.push(doc);
					changed = true;
				}
			}
			if (!changed) break;
		}
		report.indirectReferences = targetDocs.map(d => ({
			doctype: d.doctype,
			name: d.name,
			docstatus: d.docstatus,
			status: d.status,
			source_doctype: d.source_doctype,
			source_name: d.source_name,
			purchase_order: d.purchase_order,
			purchase_receipt: d.purchase_receipt,
			items: (d.items || []).map(row => ({ item_code: row.item_code, purchase_order: row.purchase_order, purchase_order_item: row.purchase_order_item, purchase_receipt: row.purchase_receipt, purchase_receipt_item: row.purchase_receipt_item, material_request: row.material_request })),
			receipts: (d.receipts || []).map(row => ({ receipt_document_type: row.receipt_document_type, receipt_document: row.receipt_document })),
			suppliers: (d.suppliers || []).map(row => row.supplier),
		}));
		fs.mkdirSync(out, { recursive: true });
		fs.writeFileSync(path.join(out, "inventory.json"), JSON.stringify(report, null, 2));
		console.log(JSON.stringify({ suppliers: report.suppliers, linked: Object.fromEntries(Object.entries(report.linked).map(([dt, rows]) => [dt, Array.isArray(rows) ? rows.map(row => ({ name: row.name, docstatus: row.docstatus, status: row.status, party: row.party })) : rows])), linkedForms: report.linkedForms, itemSupplierParents: report.itemsWithSupplierLinks?.map(row => row.name), indirectReferences: report.indirectReferences, errors: [report.closureErrors, report.docErrors, report.linkErrors].flat().filter(Boolean) }, null, 2));
	} finally {
		await page.close();
		await browser.close();
	}
}

main().catch(error => {
	console.error(error);
	process.exitCode = 1;
});
