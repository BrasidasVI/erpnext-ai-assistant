// Shared by the dictation box, My Tasks, Review Quote and the Quotation form.
(() => {
	const text = (tag, css_class, value) => {
		const element = document.createElement(tag);
		element.className = css_class;
		element.textContent = value;
		return element;
	};

	// Lists the lines without a price. Resolves to whether to go ahead.
	function ask_unpriced(lines, label) {
		return new Promise((resolve) => {
			let go = false;
			const dialog = new frappe.ui.Dialog({
				title: __("Not priced"),
				primary_action_label: label,
				primary_action: () => {
					go = true;
					dialog.hide();
				},
				secondary_action_label: __("Go back"),
				secondary_action: () => dialog.hide(),
			});
			dialog.onhide = () => resolve(go);
			dialog.body.append(text("p", "", __("The client would see {0} on:", [format_currency(0)])));
			const list = document.createElement("ul");
			lines.forEach((line) => list.append(text("li", "", line)));
			dialog.body.append(list);
			dialog.show();
		});
	}

	// Buttons for one made or held PDF.
	function file_actions(task, file, done) {
		const record = {
			label: __("Go to {0}", [__(file.doctype)]),
			variant: "ghost",
			onclick: () => {
				window.__dd_my_tasks.go("Form", file.doctype, file.name);
				done?.("left");
			},
		};
		if (!file.held) return [{ label: __("Open PDF"), icon: "file-text", onclick: () => window.open(file.url, "_blank") }, record];
		const anyway = {
			label: __("Make PDF anyway"),
			onclick: async () => {
				if (!(await ask_unpriced(file.held, __("Make PDF anyway")))) return;
				const { message } = await frappe.call({
					method: "desk_dictation.api.make_held_pdf",
					type: "POST",
					freeze: true,
					freeze_message: __("Making the PDF"),
					args: { task: task.name, doctype: file.doctype, name: file.name },
				});
				Object.assign(file, { held: null }, message);
				done?.("made");
			},
		};
		return [anyway, record];
	}

	function answer_table({ columns, rows }) {
		const box = text("div", "dd-answer-table", "");
		const table = document.createElement("table");
		const add = (parent, tag, cells) => {
			const row = parent.insertRow();
			for (const cell of cells) row.append(text(tag, /^[^a-z]*\d[\d,.\s$%]*$/i.test(cell) ? "dd-number" : "", cell));
		};
		add(table.createTHead(), "th", columns);
		const body = table.createTBody();
		rows.forEach((row) => add(body, "td", row));
		box.append(table);
		return box;
	}

	// One answer with what it came from.
	function answer_body(answer) {
		const body = text("div", "dd-answer", "");
		body.append(text("div", "dd-answer-text", answer.text));
		if (answer.table) body.append(answer_table(answer.table));
		const note = (value) => body.append(text("div", "dd-answer-note", value));
		if (answer.unseen?.length) note(__("Check these numbers, they were not read from ERPNext: {0}", [answer.unseen.map((n) => format_number(n, null, n % 1 ? 2 : 0)).join(", ")]));
		if (!answer.covered) note(answer.kind === "data" ? __("ERPNext's records may not fully answer this.") : __("The manual does not fully cover this. Check it before relying on it."));
		const links = [
			...(answer.reports || []).map((r) => [__("Report: {0}", [__(r.name)]), () => {
				frappe.route_options = r.filters;
				window.__dd_my_tasks.go("query-report", r.name);
			}]),
			...(answer.records || []).slice(0, 8).map((r) => [`${__(r.doctype)} ${r.title || r.name}`, () => (r.url ? window.open(r.url, "_blank") : window.__dd_my_tasks.go("Form", r.doctype, r.name))]),
		];
		if (links.length) {
			const row = text("div", "dd-answer-links", "");
			for (const [label, onclick] of links) frappe.ui.button({ label, size: "sm", onclick }).appendTo(row);
			body.append(row);
		}
		if (answer.kind === "data" && answer.at) note(__("From ERPNext at {0}", [frappe.datetime.str_to_user(answer.at)]));
		for (const page of answer.pages) {
			const line = text("div", "dd-answer-note", page.url ? `${__("From the ERPNext manual")}: ` : `${__("From the AI Assistant help")}: `);
			if (page.url) {
				const link = text("a", "", page.title);
				Object.assign(link, { href: page.url, target: "_blank", rel: "noopener" });
				line.append(link);
			} else line.append(page.title);
			body.append(line);
		}
		return body;
	}

	window.__dd_files = { ask_unpriced, file_actions, answer_body };
})();
