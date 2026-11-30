// What still needs the user: questions to answer, drafts to review, and tasks that did not work.
frappe.pages["my-tasks"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("My Tasks"), single_column: true });
	wrapper.my_tasks = new MyTasks(page);
};

frappe.pages["my-tasks"].on_page_show = function (wrapper) {
	wrapper.my_tasks.shown = true;
	wrapper.my_tasks.load();
};

frappe.pages["my-tasks"].on_page_hide = function (wrapper) {
	wrapper.my_tasks.shown = false;
	clearTimeout(wrapper.my_tasks.timer);
};

class MyTasks {
	constructor(page) {
		this.page = page;
		this.body = $('<div class="my-tasks"></div>').appendTo(page.body);
		page.add_menu_item(__("All tasks"), () => frappe.set_route("List", "Dictation Task"));
	}

	async load() {
		clearTimeout(this.timer);
		let data = null;
		try {
			const response = await fetch("/api/method/desk_dictation.api.my_tasks", { headers: { Accept: "application/json" } });
			if (response.ok) data = (await response.json()).message;
		} catch {
			// Offline: keep what is shown and ask again.
		}
		if (!this.shown) return;
		// Redraw only when something changed, so a button never moves under a finger.
		const next = data && JSON.stringify(data);
		if (data && next !== this.last) {
			this.last = next;
			this.show(data);
		}
		const working = !data || data.tasks.some((t) => ["Queued", "Processing"].includes(t.status));
		this.timer = setTimeout(() => this.load(), working ? 3000 : 20000);
	}

	show({ held, tasks, drafts, rooms, partly, done }) {
		this.body.empty();
		const of = (...statuses) => tasks.filter((t) => statuses.includes(t.status));
		this.section(__("Questions for you"), of("Needs Input"), (t) => ({
			title: t.question,
			detail: t.summary,
			actions: [
				{ label: __("Answer"), variant: "solid", onclick: () => window.desk_dictation?.answer(t) },
				this.dismiss(t),
			],
		}));
		const on_hold = held.flatMap((t) => t.files.filter((f) => f.held).map((f) => ({ task: t, file: f })));
		this.section(__("PDFs waiting for a price"), on_hold, ({ task, file }) => ({
			title: `${file.title} (${file.name})`,
			detail: file.held.join("; "),
			actions: [
				...window.__dd_files.file_actions(task, file, (what) => what === "made" && this.load()),
				...(task.status === "Done" ? [this.dismiss(task)] : []),
			],
		}));
		this.section(__("Rooms to review"), rooms, (r) => ({
			title: r.title,
			detail: r.title === r.template ? frappe.datetime.str_to_user(r.creation) : r.template,
			actions: [{ label: __("Review"), onclick: () => frappe.set_route("room-review", r.name) }],
		}));
		this.section(__("Ready to review"), drafts, (d) => ({
			title: d.title || d.contact_name || __("Draft"),
			detail: __(d.outcome),
			actions: [{ label: __("Review"), onclick: () => frappe.set_route("quote-review", d.name) }],
		}));
		this.section(__("Working on it"), of("Queued", "Processing"), (t) => ({
			title: t.summary || __("New request"),
			detail: t.status === "Queued" ? __("Waiting for the assistant") : __("Working it out"),
		}));
		this.section(__("Not done"), of("Failed"), (t) => ({
			title: t.summary || __("Request"),
			detail: t.error,
			actions: [{ label: __("Try again"), onclick: () => this.act("retry", t) }, this.dismiss(t)],
		}));
		const mixed = partly.filter((t) => t.items.every((i) => i.available));
		this.section(__("Done, with a draft to review"), mixed, (t) => ({ ...this.finished(t), title: t.summary }));
		this.section(__("Not available yet"), [...of("Not Available"), ...partly.filter((t) => !mixed.includes(t))], (t) => ({
			title: t.status === "Not Available" && t.items.length < 2 ? t.summary : __("{0} requests", [t.items.length]),
			items: t.status === "Not Available" && t.items.length < 2 ? [] : t.items,
			bodies: this.finished(t).bodies,
			actions: [...this.finished(t).actions, ...(t.status === "Not Available" ? [this.dismiss(t)] : [])],
		}));
		this.section(__("Recently done"), done, (t) => this.finished(t));
		if (!this.body.children().length) {
			$('<div class="my-tasks__empty"></div>').text(__("Nothing is waiting for you")).appendTo(this.body);
		}
	}

	finished(task) {
		const made = task.files.filter((f) => !f.held);
		return {
			title: task.summary || __("Request"),
			detail: [...made.map((f) => f.file_name), frappe.datetime.str_to_user(task.creation), ...(task.model ? [task.model] : [])].join(" · "),
			bodies: task.answers.map(window.__dd_files.answer_body),
			actions: made.flatMap((f) => window.__dd_files.file_actions(task, f)),
		};
	}

	section(heading, rows, describe) {
		if (!rows.length) return;
		const section = $('<div class="my-tasks__section"></div>').appendTo(this.body);
		$('<div class="my-tasks__heading"></div>').text(heading).appendTo(section);
		for (const row of rows) {
			const { title, detail, items = [], bodies = [], actions = [] } = describe(row);
			const card = $(`<div class="frappe-card my-tasks__row"><div class="my-tasks__body">
				<div class="my-tasks__title"></div></div><div class="my-tasks__actions"></div></div>`).appendTo(section);
			card.find(".my-tasks__title").text(title || "");
			const body = card.find(".my-tasks__body");
			if (detail && detail !== title) $('<div class="my-tasks__detail"></div>').text(detail).appendTo(body);
			for (const item of items) {
				const line = $('<div class="my-tasks__item"><span></span></div>').appendTo(body);
				line.find("span").text(item.summary);
				line.prepend(frappe.ui.badge.html(
					item.available ? { label: { pdf: __("PDF"), explain: __("Answered") }[item.kind] || __("Draft made"), theme: "green" } : { label: __("Not available"), theme: "gray" }
				));
			}
			body.append(bodies);
			if (row.photos) {
				actions.unshift({ label: __("{0} photo(s)", [row.photos]), variant: "ghost", onclick: () => frappe.set_route("Form", "Dictation", row.dictation) });
			}
			for (const action of actions) frappe.ui.button(action).appendTo(card.find(".my-tasks__actions"));
		}
	}

	dismiss(task) {
		return { label: __("Dismiss"), variant: "ghost", onclick: () => {
			if (!task.photos) return this.act("dismiss", task);
			const ask = __("Dismiss this? {0} photo(s) that joined no draft will be deleted and cannot be recovered.", [task.photos]);
			frappe.confirm(ask, () => this.act("dismiss", task));
		} };
	}

	async act(method, task) {
		try {
			await frappe.call({ method: `desk_dictation.api.${method}`, type: "POST", args: { task: task.name } });
			if (method === "retry") window.desk_dictation?.follow(task.dictation);
		} catch {
			// Frappe has shown the reason.
		}
		this.load();
	}
}
