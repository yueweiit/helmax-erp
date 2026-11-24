// Use the report's native grid, including its formatted values and virtual rows.
frappe.provide("component_trade.reports");
component_trade.reports.fit_columns = function (table) {
	const columns = table.datamanager.getColumns();
	const rows = table.datamanager.getRows();
	const measure = document.createElement("span");
	measure.style.cssText = "position:absolute; visibility:hidden; white-space:pre; width:max-content; height:0; overflow:hidden";
	const template = document.createElement("template");
	const primary = columns.find(col => ["item_name", "statement", "metric"].includes(col.id));

	for (const column of columns) {
		const index = column.colIndex;
		const textField = ["Data", "Link", "Dynamic Link", "Small Text"].includes(column.fieldtype);
		// Report Centre reuses this table when switching between different column sets.
		table.style.setStyle(`.dt-row > .dt-cell--col-${index}`, {
			flexGrow: (primary ? column === primary : textField) ? 1 : 0,
		});
		const header = table.header.querySelector(`.dt-cell__content--header-${index}`);
		if (!header) continue;
		header.appendChild(measure);
		measure.textContent = column.name;
		// Leave room for the header's sort indicator and dropdown.
		let width = Math.ceil(measure.getBoundingClientRect().width) + 28;
		const cell = table.bodyScrollable.querySelector(`.dt-cell__content--col-${index}`);
		if (cell) {
			(cell.querySelector("a") || cell).appendChild(measure);
			const values = new Set();
			for (const row of rows) {
				const entry = row[index];
				const html = entry.html ?? (column.format
					? column.format(entry.content, row, column, table.datamanager.getData(entry.rowIndex))
					: entry.content);
				if (typeof html === "string" && /[<&]/.test(html)) {
					template.innerHTML = html;
					values.add(template.content.textContent);
				} else {
					values.add(html);
				}
			}
			measure.textContent = Array.from(values).join("\n");
			const style = getComputedStyle(cell);
			const inset = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight)
				+ parseFloat(style.borderLeftWidth) + parseFloat(style.borderRightWidth);
			width = Math.max(width, Math.ceil(measure.getBoundingClientRect().width + inset));
		}
		table.datamanager.updateColumn(index, { width });
		if (column.id === "_rowIndex") {
			// The grid resets its serial column width when sorting or filtering rows.
			table.style.setStyle(`.dt-row > .dt-cell--col-${index}`, { minWidth: `${width + 1}px` });
		}
	}
	measure.remove();
	table.style.refreshColumnWidth();
	table.style.setStyle(".dt-scrollable", { minWidth: "100%", maxWidth: "100%" });
	table.style.setStyle(".dt-row", { minWidth: "100%" });
	table.style.setStyle(".dt-row > .dt-cell > .dt-cell__content", { minWidth: "100%" });
	table.style.setBodyStyle();
};
