// Changes the assistant made or wants to make: what changed, Undo, and a bar that walks through them on their own pages.
(() => {
	if (window.__dd_changes) return;
	const el = (tag, css_class, value = "") => {
		const node = document.createElement(tag);
		node.className = css_class;
		node.textContent = value;
		return node;
	};
	const call = (method, args) => frappe.call({ method: `desk_dictation.changes.${method}`, type: "POST", args }).then((r) => r.message);
	const shown = (value) => (value === "" || value == null ? __("empty") : value);
	const line = (d) => `${d.label}: ${d.before === "" ? "" : `${shown(d.before)} → `}${shown(d.after)}`;
	const place = (c) => `${__(c.doctype)} ${c.record_title || ""}`.trim();

	function body(change) {
		const box = el("div", "dd-change");
		box.append(el("div", "dd-change-place", place(change)));
		for (const d of change.diff) {
			const row = el("div", "dd-change-line");
			row.append(el("span", "dd-change-label", `${d.label}: `));
			if (d.before !== "") row.append(el("s", "", d.before), " → ");
			row.append(el("b", "", shown(d.after)));
			box.append(row);
		}
		if (change.reason) box.append(el("div", "dd-answer-note", change.status === "Waiting" && change.action !== "prepare" ? __("Waiting for you: {0}", [change.reason]) : change.reason));
		if (!["Waiting", "Applied"].includes(change.status)) box.append(el("div", "dd-answer-note", __(change.status)));
		return box;
	}

	async function undo(change) {
		const result = await call("undo", { name: change.name });
		const kept = result.kept ? " " + __("Kept {0} value(s) changed since.", [result.kept]) : "";
		frappe.show_alert({ message: __("Undone.") + kept, indicator: result.kept ? "orange" : "green" });
		refresh_form(change);
		return Object.assign(change, result);
	}
	const refresh_form = (change) => {
		if (window.cur_frm?.doctype === change.doctype && cur_frm.docname === change.record && !cur_frm.is_dirty()) cur_frm.reload_doc();
	};

	// Buttons for one change. done() runs after each.
	function actions(change, done) {
		const then = (work) => async () => {
			try {
				const result = await work();
				if (result) Object.assign(change, result);
			} catch {
				return; // Frappe has shown the reason.
			}
			done?.();
		};
		const open = { label: __("Open"), variant: "ghost", onclick: () => {
			done?.("left");
			window.__dd_my_tasks.go("Form", change.doctype, change.record);
		} };
		const discard = { label: __("Dismiss"), variant: "ghost", onclick: then(() => call("discard", { name: change.name })) };
		const opens = change.record ? [open] : [];
		if (change.status === "Waiting" && change.action === "prepare") return [{ ...open, variant: "solid" }, discard];
		if (change.status === "Waiting") return [{ label: __("Apply"), variant: "solid", onclick: then(() => call("apply", { name: change.name })) }, ...opens, discard];
		if (change.status === "Applied") return [
			{ label: __("Check"), onclick: () => {
				done?.("left");
				review([change]);
			} },
			{ label: __("Undo"), variant: "ghost", onclick: then(() => undo(change)) },
		];
		if (change.status === "Failed") return [...opens, discard];
		return change.status === "Checked" ? [...opens, { label: __("Undo"), variant: "ghost", onclick: then(() => undo(change)) }] : opens;
	}

	// --- the review bar -----------------------------------------------------
	const KEY = `desk_dictation:review:${frappe.session?.user || ""}`;
	let state = null; // { changes, at }
	let bar = null;
	const save = () => {
		try { state ? localStorage.setItem(KEY, JSON.stringify(state)) : localStorage.removeItem(KEY); } catch { /* not kept */ }
	};
	function review(changes) {
		state = { changes, at: 0 };
		go();
	}
	function go() {
		save();
		draw();
		const change = state.changes[state.at];
		if (change.record) window.__dd_my_tasks.go("Form", change.doctype, change.record);
	}
	async function finish() {
		const names = state.changes.map((c) => c.name);
		state = null;
		save();
		draw();
		clear_marks();
		await call("checked", { names: JSON.stringify(names) }).catch(() => {});
		window.__dd_my_tasks.reload();
		frappe.pages["my-tasks"]?.my_tasks?.load();
	}
	function draw() {
		bar?.remove();
		bar = null;
		document.body.classList.toggle("dd-reviewing", Boolean(state));
		setTimeout(() => window.dispatchEvent(new Event("resize"))); // the assistant button moves clear of the bar
		if (!state) return;
		const change = state.changes[state.at];
		const last = state.at === state.changes.length - 1;
		bar = el("div", "dd-review-bar");
		bar.setAttribute("role", "region");
		bar.setAttribute("aria-label", __("Check changes"));
		const text = el("div", "dd-review-text");
		const undone = change.status === "Undone";
		text.append(el("div", "dd-change-place", `${__("{0} of {1}", [state.at + 1, state.changes.length])} · ${place(change)}${undone ? ` · ${__("Undone")}` : ""}`));
		for (const d of change.diff.slice(0, 4)) text.append(el("div", "dd-review-line", line(d)));
		if (change.diff.length > 4) text.append(el("div", "dd-review-line", __("and {0} more", [change.diff.length - 4])));
		const buttons = el("div", "dd-review-buttons");
		const add = (opts) => frappe.ui.button(opts).appendTo(buttons);
		if (state.at) add({ label: __("Back"), variant: "ghost", onclick: () => { state.at--; go(); } });
		if (!undone) add({ label: __("Undo"), onclick: async () => {
			try { await undo(change); } catch { return; }
			save();
			draw();
		} });
		if (!last) add({ label: __("Finish all"), variant: "ghost", onclick: finish });
		add(last ? { label: __("Done"), variant: "solid", onclick: finish } : { label: __("Next"), variant: "solid", onclick: () => { state.at++; go(); } });
		bar.append(text, buttons);
		document.body.append(bar);
		mark();
	}
	const clear_marks = () => document.querySelectorAll(".dd-changed-field").forEach((n) => n.classList.remove("dd-changed-field"));
	// Show on the form what changed. The form may still be loading.
	function mark(tries = 20) {
		clear_marks();
		const change = state?.changes[state.at];
		if (!change?.record) return;
		const form = window.cur_frm;
		if (frappe.get_route?.()[0] !== "Form" || form?.doctype !== change.doctype || form.docname !== change.record || !form.fields_dict) {
			if (tries) setTimeout(() => mark(tries - 1), 400);
			return;
		}
		const names = [...new Set(change.diff.map((d) => d.table || d.field).filter(Boolean))];
		const fields = names.map((n) => form.fields_dict[n]).filter((f) => f?.$wrapper?.length);
		fields.forEach((f) => f.$wrapper[0].classList.add("dd-changed-field"));
		if (fields.length) form.scroll_to_field?.(fields[0].df.fieldname, false);
	}

	function start() {
		try { state = JSON.parse(localStorage.getItem(KEY)); } catch { /* none */ }
		if (!state?.changes?.length) state = null;
		draw();
		frappe.router?.on("change", () => state && setTimeout(mark, 300));
	}
	window.__dd_changes = { body, actions, review, place };
	if (window.frappe?.app) start();
	else $(document).one("app_ready", start);
})();
