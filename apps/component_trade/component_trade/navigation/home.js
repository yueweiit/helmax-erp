const areas = root_element.querySelector("#areas");
const company = frappe.boot.trade_company;
root_element.querySelector("#account").textContent = company ? "当前账套 · " + company : (frappe.boot.trade_company_message || "");

const sidebars = frappe.boot.workspace_sidebar_item;
const home = sidebars["component trade"];
const workspace = frappe.get_route().at(-1);
const isHome = workspace === "Component Trade";
if (!isHome) root_element.querySelector("section").classList.add("module-queues");
const unified = ["Trade Purchasing", "Trade Sales", "Trade Stock", "Trade Finance", "Trade Management"].includes(workspace);
if (unified) {
	root_element.querySelector("section").classList.add("unified-area");
	areas.setAttribute("aria-label", "业务办理");
	root_element.querySelector("section").removeAttribute("aria-labelledby");
	let group;
	for (const item of sidebars[workspace.toLowerCase()]?.items || []) {
		if (item.type === "Section Break") {
			group = document.createElement("article");
			const title = document.createElement("h3");
			title.textContent = item.label;
			group.append(title);
		} else if (group && item.type === "Link") {
			if (!group.isConnected) areas.append(group);
			group.append(openLink(workspace, item.link_to, item.link_type, item));
		}
	}
}
for (const area of isHome ? home.items : []) {
	if (area.link_type !== "Workspace" || area.link_to === "Component Trade") continue;
	const sidebar = sidebars[area.link_to.toLowerCase()];
	if (!sidebar) continue;

	const card = document.createElement("article");
	const heading = document.createElement("a");
	heading.className = "area-title";
	heading.href = "/desk/" + frappe.router.slug(area.link_to);
	const glyph = document.createElementNS("http://www.w3.org/2000/svg", "svg");
	const use = document.createElementNS(glyph.namespaceURI, "use");
	use.setAttribute("href", "/assets/frappe/icons/lucide/icons.svg#icon-" + area.icon);
	glyph.setAttribute("aria-hidden", "true");
	glyph.append(use);
	const title = document.createElement("strong");
	title.textContent = area.label;
	heading.append(glyph, title);
	card.append(heading);

	const links = document.createElement("div");
	links.className = "actions";
	const entries = sidebar.items.filter(item => item.type === "Link" && ["DocType", "Report"].includes(item.link_type));
	for (const item of entries.slice(0, 3)) {
		const action = openLink(area.link_to, item.link_to, item.link_type, item);
		action.textContent = item.label;
		links.append(action);
	}
	card.append(links);
	areas.append(card);
}

const queues = root_element.querySelector("#queues");
const roles = frappe.user_roles;
const user = frappe.session.user;

for (const queue of trade_queues) {
	if (queue.requires_review && !frappe.boot.trade_can_review_vouchers) continue;
	if ((!isHome && queue.area !== workspace) || !queue.roles.some(role => roles.includes(role))) continue;
	const target = queue.report || queue.target;
	const available = sidebars[queue.area.toLowerCase()]?.items.some(item => item.link_to === target);
	if (!available || (queue.filters?.company && !company)) continue;
	const filters = {};
	for (const [field, value] of Object.entries(queue.filters || {})) {
		if (value === "$company") filters[field] = company;
		else if (value === "$user") filters[field] = user;
		else if (Array.isArray(value) && value[1] === "$user") filters[field] = [value[0], user];
		else filters[field] = value;
	}
	const action = queue.report ? openLink(queue.area, target, "Report") : document.createElement("button");
	action.className = "queue";
	action.textContent = queue.label;
	if (!queue.report) {
		action.type = "button";
		action.addEventListener("click", () => showQueue(queue, filters));
		const count = document.createElement("span");
		frappe.db.count(target, {filters}).then(n => { count.textContent = String(n); });
		action.append(count);
	}
	queues.append(action);
}


function openLink(area, target, type, item = {}) {
	const docList = type === "DocType";
	const options = item.route_options ? JSON.parse(item.route_options) : {};
	const action = document.createElement("a");
	const path = type === "Report" ? "/desk/query-report/" + encodeURIComponent(target) : "/desk/" + frappe.router.slug(target);
	const url = new URL(path, location.origin);
	url.search = new URLSearchParams(options);
	action.href = item.url || url.href;
	action.textContent = item.label || target;
	action.addEventListener("click", event => {
		if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
		event.preventDefault();
		event.stopPropagation();
		frappe.app.sidebar.setup(area);
		frappe.route_options = null;
		if (type === "Page") frappe.set_route(target);
		else if (docList && frappe.model.is_single(target)) frappe.set_route("Form", target, target);
		else if (docList) frappe.set_route("List", target, options);
		else frappe.set_route("query-report", target, options);
	});
	return action;
}

if (unified && company) {
	const summary = {
		"Trade Purchasing": "到货及时率",
		"Trade Sales": "销售汇总表",
		"Trade Stock": "库存预警",
	}[workspace];
	const source = sidebars[workspace.toLowerCase()].items.find(item => item.label === summary);
	if (source) renderSummary(source);
}

async function renderSummary(source) {
	const panel = root_element.querySelector("#summary");
	const stock = workspace === "Trade Stock";
	const title = document.createElement("h3");
	title.textContent = stock ? source.label : "本月" + source.label.replace(/表$/, "");
	const detail = openLink(workspace, source.link_to, source.link_type, source);
	detail.textContent = "查看报表";
	const headings = document.createElement("div");
	headings.className = "summary-heading";
	headings.append(title, detail);
	panel.append(headings);
	panel.hidden = false;
	const text = document.createElement("p");
	text.textContent = "正在读取报表…";
	panel.append(text);
	const filters = {company, ...(source.route_options ? JSON.parse(source.route_options) : {})};
	try {
		const data = await frappe.xcall("frappe.desk.query_report.run", {report_name: source.link_to, filters});
		if (!data.result?.length) {
			text.textContent = stock ? "当前没有库存预警" : "本月暂无数据";
			return;
		}
		const table = document.createElement("table");
		if (stock) {
			const preview = data.result.slice(0, 4);
			const fields = data.columns.filter(column =>
				["warning", "item_code", "batch", "warehouse", "available", "threshold"].includes(column.fieldname)
				&& preview.some(row => row[column.fieldname] != null && row[column.fieldname] !== "")
			);
			const head = table.createTHead().insertRow();
			for (const field of fields) {
				const title = document.createElement("th");
				title.scope = "col";
				title.textContent = field.label;
				head.append(title);
			}
			const body = table.createTBody();
			for (const item of preview) {
				const row = body.insertRow();
				for (const field of fields) row.insertCell().textContent = item[field.fieldname] ?? "—";
			}
		} else {
			const chart = data.chart?.data;
			if (!chart?.datasets?.length) { text.textContent = "本月暂无数据"; return; }
			const values = chart.datasets[0].values;
			const percent = workspace === "Trade Purchasing";
			const max = percent ? 100 : Math.max(...values.map(Math.abs), 1);
			for (const [i, caption] of chart.labels.slice(0, 5).entries()) {
				const row = table.insertRow();
				row.insertCell().textContent = caption;
				const track = document.createElement("span");
				track.className = "bar-track";
				const bar = document.createElement("span");
				bar.className = "bar";
				bar.style.width = Math.min(100, Math.abs(values[i]) * 100 / max) + "%";
				track.append(bar);
				row.insertCell().append(track);
				row.insertCell().textContent = percent ? values[i] + "%" : format_currency(values[i], erpnext.get_currency(company));
			}
			table.className = "bars";
		}
		text.replaceWith(table);
	} catch {
		text.textContent = "报表读取失败，请打开报表查看";
	}
}

async function showQueue(queue, filters) {
	await frappe.model.with_doctype(queue.target);
	const titleField = frappe.get_meta(queue.target).title_field;
	const fields = [...new Set(["name", "modified", ...(titleField ? [titleField] : [])])];
	const referenceType = queue.target === "ToDo" && filters.reference_type;
	if (referenceType) fields.push("reference_name");
	const dialog = new frappe.ui.Dialog({
		title: queue.label,
		fields: [{fieldtype: "HTML", fieldname: "documents", label: "待办单据"}],
	});
	dialog.$wrapper.attr("aria-label", queue.label);
	const wrapper = dialog.fields_dict.documents.$wrapper[0];
	const rows = document.createElement("div");
	rows.setAttribute("aria-live", "polite");
	rows.className = "trade-queue-rows";
	const more = document.createElement("button");
	more.type = "button";
	more.className = "btn btn-default btn-sm mt-2";
	more.textContent = "显示更多";
	more.hidden = true;
	wrapper.append(rows, more);
	let start = 0;
	async function load() {
		more.disabled = true;
		let docs;
		try {
			docs = await frappe.db.get_list(queue.target, {fields, filters, order_by: "modified desc, name asc", start, limit: 26});
		} catch {
			if (!start) rows.textContent = "待办读取失败";
			more.textContent = "重试";
			more.hidden = false;
			more.disabled = false;
			return;
		}
		if (!start) rows.replaceChildren();
		more.textContent = "显示更多";
		if (!start && !docs.length) rows.textContent = "当前没有待处理单据";
		for (const doc of docs.slice(0, 25)) {
			const line = document.createElement("div");
			line.className = "d-flex align-items-center justify-content-between py-2 border-bottom";
			const a = document.createElement("a");
			const target = referenceType && doc.reference_name ? referenceType : queue.target;
			const name = referenceType && doc.reference_name ? doc.reference_name : doc.name;
			a.href = frappe.utils.get_form_link(target, name);
			a.textContent = name;
			a.addEventListener("click", event => {
				if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
				event.preventDefault();
				dialog.hide();
				frappe.app.sidebar.setup(queue.area);
				frappe.set_route("Form", target, name);
			});
			const info = document.createElement("small");
			info.className = "text-muted text-truncate ml-2";
			const caption = titleField && doc[titleField];
			info.textContent = caption && caption !== doc.name ? frappe.utils.html2text(String(caption)) : frappe.datetime.str_to_user(doc.modified);
			line.append(a, info);
			rows.append(line);
		}
		start += Math.min(docs.length, 25);
		more.hidden = docs.length <= 25;
		more.disabled = false;
		rows.dataset.ready = "true";
	}
	more.addEventListener("click", load);
	dialog.$wrapper.one("hidden.bs.modal", () => dialog.$wrapper.remove());
	dialog.show();
	await load();
}
