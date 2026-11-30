// What still needs the user. Shown as a sheet over any page, and as the My Tasks page.
(() => {
if (window.__dd_my_tasks) return;

class MyTasks {
	constructor(parent) {
		this.body = $('<div class="my-tasks"></div>').appendTo(parent);
	}

	start() {
		this.shown = true;
		this.load();
	}

	stop() {
		this.shown = false;
		clearTimeout(this.timer);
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

	show({ changes, receipts, held, tasks, drafts, rooms, partly, done }) {
		this.body.empty();
		const of = (...statuses) => tasks.filter((t) => statuses.includes(t.status));
		this.section(__("Questions for you"), of("Needs Input"), (t) => ({
			title: t.question,
			detail: t.summary,
			actions: [
				{ label: __("Answer"), variant: "solid", onclick: () => {
					window.__dd_my_tasks.close();
					window.desk_dictation?.answer(t);
				} },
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
		const change_rows = (list) => list.map((c) => ({ change: c }));
		const change_card = ({ change }) => ({
			title: change.title,
			bodies: [window.__dd_changes.body(change)],
			actions: window.__dd_changes.actions(change, (what) => what !== "left" && this.load()),
		});
		const applied = changes.filter((c) => c.status === "Applied");
		this.section(__("Changes waiting for you"), change_rows(changes.filter((c) => c.status === "Waiting")), change_card);
		this.section(__("Changes to check"), change_rows(applied), change_card);
		if (applied.length > 1) {
			const all = frappe.ui.button({ label: __("Check all {0}", [applied.length]), onclick: () => window.__dd_changes.review(applied) });
			$(all).css("justify-self", "start").appendTo(this.body.children().last());
		}
		this.section(__("Changes not made"), change_rows(changes.filter((c) => c.status === "Failed")), change_card);
		this.section(__("Receipts to check"), receipts, (r) => ({
			title: r.status === "Not a Receipt" ? __("Not a receipt") : [r.store || __("Unknown store"), r.total ? format_currency(r.total) : ""].filter(Boolean).join(" · "),
			detail: r.problems ? r.problems.split("\n").join(" · ") : frappe.datetime.str_to_user(r.receipt_date || r.creation),
			actions: [{ label: __("Check"), onclick: () => window.__dd_my_tasks.go("Form", "Store Receipt", r.name) }],
		}));
		this.section(__("Rooms to review"), rooms, (r) => ({
			title: r.title,
			detail: r.title === r.template ? frappe.datetime.str_to_user(r.creation) : r.template,
			actions: [{ label: __("Review"), onclick: () => window.__dd_my_tasks.go("room-review", r.name) }],
		}));
		this.section(__("Ready to review"), drafts, (d) => ({
			title: d.title || d.contact_name || __("Draft"),
			detail: __(d.outcome),
			actions: [{ label: __("Review"), onclick: () => window.__dd_my_tasks.go("quote-review", d.name) }],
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
			detail: [t.error, ...t.notes].filter(Boolean).join("\n"),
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

	// Photos or a PDF of one receipt.
	async add_receipt() {
		const files = await window.__dd_photos.pick("image/*,application/pdf");
		if (!files.length) return;
		frappe.show_alert(__("Uploading the receipt…"));
		try {
			const done = [];
			// Kept sharp: small print has to stay readable.
			for (const file of files) done.push((await window.__dd_photos.upload(file, {}, false)).name);
			await frappe.call({ method: "desk_dictation.receipts.add", type: "POST", args: { uploads: JSON.stringify(done) } });
			frappe.show_alert({ message: __("Receipt added. It will show here when it has been read."), indicator: "green" });
		} catch (error) {
			if (error?.message) frappe.msgprint({ title: __("Receipt not added"), message: frappe.utils.escape_html(error.message), indicator: "red" });
		}
		this.load();
	}

	finished(task) {
		const made = task.files.filter((f) => !f.held);
		return {
			title: task.summary || __("Request"),
			detail: [...made.map((f) => f.file_name), frappe.datetime.str_to_user(task.creation), ...(task.model ? [task.model] : [])].join(" · "),
			bodies: [...task.answers.map(window.__dd_files.answer_body), ...task.changes.filter((c) => !["Waiting", "Applied", "Failed"].includes(c.status)).map(window.__dd_changes.body)],
			actions: [
				...made.flatMap((f) => window.__dd_files.file_actions(task, f)),
				...task.changes.filter((c) => c.status === "Checked").flatMap((c) => window.__dd_changes.actions(c, (what) => what !== "left" && this.load())),
				...(task.answers.length ? [{ label: __("Follow up"), variant: "ghost", onclick: () => {
					window.__dd_my_tasks.close();
					window.desk_dictation?.resume(task);
				} }] : []),
				...(task.status === "Done" && task.answers.length ? [this.dismiss(task)] : []),
				...(task.has_log ? [{ label: __("Details"), variant: "ghost", onclick: () => this.show_log(task) }] : []),
			],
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
				actions.unshift({ label: __("{0} photo(s)", [row.photos]), variant: "ghost", onclick: () => window.__dd_my_tasks.go("Form", "Dictation", row.dictation) });
			}
			for (const action of actions) frappe.ui.button(action).appendTo(card.find(".my-tasks__actions"));
		}
	}

	// The searches behind a price lookup.
	async show_log(task) {
		const { message: log } = await frappe.call({ method: "desk_dictation.api.task_log", type: "GET", args: { task: task.name } });
		const esc = frappe.utils.escape_html;
		const html = log.map((entry) => {
			if (entry.choices) {
				const rows = entry.choices.map((c) => `<li>${c.found ? "✓" : "✗"} ${esc(c.line)}${c.how ? ` (${esc(c.how)})` : ""}${c.note ? `: ${esc(c.note)}` : ""}</li>`);
				return `<h5>${__("Decided")} · ${esc(entry.at)}</h5><ul>${rows.join("")}</ul>`;
			}
			const searched = entry.searched.map((s) => `${esc(s.source)}: ${s.problem ? esc(s.problem) : __("{0} result(s)", [s.results])}${s.cached ? ` (${__("saved search")})` : ""}`).join(" · ");
			const rows = entry.results.map((r) => `<li>${format_currency(r.price)} ${esc(r.store)}: ${esc(r.title)}</li>`);
			return `<h5>${esc(entry.query)}</h5><div>${esc(entry.at)} · ${searched}</div><details><summary>${__("Results")}</summary><ul>${rows.join("")}</ul></details>`;
		});
		frappe.msgprint({ title: task.summary, message: html.join("") || __("Nothing was logged"), wide: true });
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

// A card that slides up over the page, and down out of the way again.
class TaskSheet {
	constructor() {
		// The page stays visible around it, and a tap there closes it.
		this.scrim = $('<div class="dd-scrim" aria-hidden="true"></div>').appendTo(document.body).on("click", () => this.close());
		this.node = $(`<div class="dd-sheet" role="dialog" aria-modal="true" aria-label="${__("My Tasks")}" inert>
			<div class="dd-sheet-head"><div class="dd-sheet-grip"></div>
				<div class="dd-sheet-title">${__("My Tasks")}</div><div class="dd-sheet-tools"></div></div>
			<div class="dd-sheet-body"></div></div>`).appendTo(document.body);
		const tools = this.node.find(".dd-sheet-tools");
		frappe.ui.button({ label: __("Add receipt"), icon: "receipt-text", variant: "ghost", onclick: () => this.tasks.add_receipt() }).appendTo(tools);
		frappe.ui.button({ label: __("All tasks"), variant: "ghost", onclick: () => this.leave(() => frappe.set_route("List", "Dictation Task")) }).appendTo(tools);
		frappe.ui.button({ icon: "x", label: __("Close"), onclick: () => this.close() }).appendTo(tools);
		this.tasks = new MyTasks(this.node.find(".dd-sheet-body"));
		this.make_drag();
		// Back hides the sheet and stays on the page. Frappe would draw the page again, and a form would lose what
		// is not saved, so its router is not called for that.
		const route = frappe.router.route;
		frappe.router.route = (...args) => {
			if (!this.open_now) return route.apply(frappe.router, args);
			this.hide();
			const next = this.after;
			this.after = null;
			if (location.href !== this.place) return route.apply(frappe.router, args);
			if (next) setTimeout(next);
		};
		document.addEventListener("keydown", (event) => {
			if (event.key === "Escape" && this.open_now && !$(".modal.show").length) this.close();
		});
	}

	open() {
		if (this.open_now) return;
		this.open_now = true;
		this.before = document.activeElement;
		this.place = location.href;
		history.pushState({ dd_sheet: 1 }, "", location.href);
		this.scrim.addClass("dd-scrim-open");
		this.node.prop("inert", false).addClass("dd-sheet-open").css("transform", "");
		document.body.classList.add("dd-sheet-shown");
		this.tasks.start();
		this.node.find(".dd-sheet-tools button").last().trigger("focus");
	}

	hide() {
		this.open_now = false;
		this.scrim.removeClass("dd-scrim-open");
		this.node.prop("inert", true).removeClass("dd-sheet-open").css("transform", "");
		document.body.classList.remove("dd-sheet-shown");
		this.tasks.stop();
		if (this.before?.isConnected) this.before.focus({ preventScroll: true });
	}

	close() {
		if (!this.open_now) return;
		// Takes back the history entry that open() added, which hides the sheet.
		if (history.state?.dd_sheet) history.back();
		else this.hide();
	}

	// Hide first, so Back from the next page does not land on a hidden sheet.
	leave(go) {
		if (!this.open_now) return go();
		if (!history.state?.dd_sheet) {
			this.hide();
			return go();
		}
		this.after = go;
		this.close();
	}

	toggle() {
		if (this.open_now) this.close();
		else this.open();
	}

	// Pull down on the top bar to put it away.
	make_drag() {
		const head = this.node.find(".dd-sheet-head")[0];
		let start = null;
		const move = (event) => this.node.css("transform", `translateY(${Math.max(0, event.clientY - start)}px)`);
		head.addEventListener("pointerdown", (event) => {
			if (event.target.closest("button")) return;
			start = event.clientY;
			head.setPointerCapture(event.pointerId);
			this.node.addClass("dd-sheet-drag");
			head.addEventListener("pointermove", move);
		});
		const end = (event) => {
			if (start === null) return;
			const pulled = event.clientY - start;
			start = null;
			head.removeEventListener("pointermove", move);
			this.node.removeClass("dd-sheet-drag").css("transform", "");
			if (event.type === "pointerup" && pulled > 120) this.close();
		};
		head.addEventListener("pointerup", end);
		head.addEventListener("pointercancel", end);
	}
}

let sheet = null;
window.__dd_my_tasks = {
	MyTasks,
	// Drafts and rooms open as pages.
	go(...route) {
		// ERPNext drops what is not saved on a form when another page opens.
		if (!this.asked && frappe.get_route()[0] === "Form" && window.cur_frm?.is_dirty()) {
			return frappe.confirm(__("{0} has changes that are not saved. Open the task and lose them?", [cur_frm.docname]), () => {
				this.asked = true;
				this.go(...route);
				this.asked = false;
			});
		}
		if (sheet?.open_now) sheet.leave(() => frappe.set_route(...route));
		else frappe.set_route(...route);
	},
	toggle() {
		sheet ||= new TaskSheet();
		sheet.toggle();
	},
	close: () => sheet?.close(),
	reload: () => {
		if (sheet?.open_now) sheet.tasks.load();
	},
};
})();
