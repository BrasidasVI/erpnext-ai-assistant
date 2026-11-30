// Build estimate: topics to talk through for one room, with tabs. Topics are edited in place.
(() => {
	if (window.__dd_estimate) return;
	const html = frappe_escape;
	function frappe_escape(text) {
		return frappe.utils.escape_html(text || "");
	}

	window.__dd_estimate = ({ root, key, on_change, on_edit, on_open }) => {
		let data = null;
		let current = null; // room type name
		let editing = false;
		const btn = (icon, label, css_class, opts = {}) => frappe.ui.button.html({ icon, label, css_class, size: "sm", ...opts });
		const template = () => data?.templates.find((t) => t.name === current) || null;

		async function load() {
			try {
				const { message } = await frappe.call({ method: "desk_dictation.rooms.questions.get_all", type: "GET" });
				data = message;
				store_copy();
			} catch {
				// No signal: use the topics from last time.
				try { data = JSON.parse(localStorage.getItem(`${key}:topics`)); } catch { data = null; }
			}
			if (!template()) current = data?.templates[0]?.name || null;
			draw();
		}
		const store_copy = () => {
			try { localStorage.setItem(`${key}:topics`, JSON.stringify(data)); } catch { /* full */ }
		};

		function draw() {
			const room = template();
			if (!room) {
				root.innerHTML = `<div class="dd-empty">${html(data ? __("No room types yet. Add one under Room Template.") : __("The topics could not be loaded"))}</div>`;
				return on_change();
			}
			root.classList.toggle("dd-editing", editing);
			root.innerHTML = `
				<div class="dd-bar">
					<div class="dd-tabs" role="tablist" aria-label="${html(__("Room"))}">${data.templates.map((t) => `
						<button type="button" role="tab" class="dd-tab" data-room="${html(t.name)}" aria-selected="${t.name === current}"
							${editing && t.name !== current ? "disabled" : ""}>${html(t.title)}</button>`).join("")}</div>
					<div class="dd-tools">${editing
						? btn("", __("Cancel"), "dd-cancel", { variant: "ghost" }) + btn("", __("Save topics"), "dd-save", { variant: "solid" })
						: btn("", __("Open room form"), "dd-open-room", { variant: "solid" })
							+ (data.can_edit ? btn("pencil", __("Edit topics"), "dd-edit", { variant: "ghost" }) : "")}</div>
				</div>
				<div class="dd-sections" role="tablist" aria-label="${html(__("Section"))}" ${editing ? "hidden" : ""}>${room.sections.map((s, i) => `
					<button type="button" role="tab" class="dd-section-tab" data-index="${i}" aria-selected="${i === 0}">${html(s.section)}</button>`).join("")}</div>
				<div class="dd-topics" tabindex="-1">${editing ? "" : room.sections.map((s) => `
					<section><h4>${html(s.section)}</h4><ul>${s.questions.map((q) => `<li>${html(q.label)}</li>`).join("")}</ul></section>`).join("")}</div>`;
			if (editing) draw_editor(room);
			else follow_scroll();
			on_change();
		}

		// --- reading --------------------------------------------------------------
		function select(index) {
			root.querySelectorAll(".dd-section-tab").forEach((tab, i) => {
				const on = i === index;
				if (tab.getAttribute("aria-selected") === String(on)) return;
				tab.setAttribute("aria-selected", String(on));
				if (on) tab.parentElement.scrollTo({ left: tab.offsetLeft - 24, behavior: "smooth" });
			});
		}
		let jumping = 0;
		function follow_scroll() {
			const list = root.querySelector(".dd-topics");
			const sections = [...list.querySelectorAll("section")];
			list.addEventListener("scroll", () => {
				if (Date.now() < jumping) return;
				const end = list.scrollTop + list.clientHeight >= list.scrollHeight - 2;
				const at = sections.findIndex((s) => s.offsetTop - list.offsetTop + s.offsetHeight > list.scrollTop + 8);
				if (at >= 0) select(end && list.scrollTop > 0 ? sections.length - 1 : at);
			}, { passive: true });
		}
		root.addEventListener("click", async (event) => {
			const room_tab = event.target.closest(".dd-tab");
			const section_tab = event.target.closest(".dd-section-tab");
			if (room_tab && !editing) {
				current = room_tab.dataset.room;
				draw();
			} else if (section_tab) {
				const index = Number(section_tab.dataset.index);
				const list = root.querySelector(".dd-topics");
				const section = list.querySelectorAll("section")[index];
				jumping = Date.now() + 600;
				select(index);
				list.scrollTo({ top: section.offsetTop - list.offsetTop, behavior: "smooth" });
			} else if (event.target.closest(".dd-open-room")) {
				const button = event.target.closest(".dd-open-room");
				button.disabled = true;
				try { await on_open(template()); }
				finally { button.disabled = false; }
			} else if (event.target.closest(".dd-edit")) set_editing(true);
			else if (event.target.closest(".dd-cancel")) set_editing(false);
			else if (event.target.closest(".dd-save")) save();
			else if (event.target.closest(".dd-remove")) event.target.closest(".dd-topic").remove();
			else if (event.target.closest(".dd-add")) add_topic(event.target.closest("section"));
			else if (event.target.closest(".dd-add-section")) add_section().querySelector("input").focus();
		});

		// --- editing in place -----------------------------------------------------
		function set_editing(on) {
			editing = on;
			on_edit(on);
			draw();
		}
		const topic_html = (q = {}) => `<div class="dd-topic" data-name="${html(q.name)}">
			<span class="dd-handle" aria-hidden="true">${frappe.utils.icon("grip-vertical", "sm", "", "", "", true)}</span>
			<input class="form-control" maxlength="140" aria-label="${html(__("Topic"))}" value="${html(q.label)}">
			${btn("x", "", "dd-remove", { variant: "ghost", title: __("Remove topic") })}</div>`;

		function add_section(section = { section: "", questions: [{}] }) {
			const node = document.createElement("section");
			node.innerHTML = `<input class="form-control dd-section-name" maxlength="140" placeholder="${html(__("Section"))}"
					aria-label="${html(__("Section"))}" value="${html(section.section)}">
				<div class="dd-topic-list">${section.questions.map(topic_html).join("")}</div>
				${btn("plus", __("Add topic"), "dd-add", { variant: "ghost" })}`;
			const add = root.querySelector(".dd-add-section");
			add.before(node);
			const list = node.querySelector(".dd-topic-list");
			if (window.Sortable) window.Sortable.create(list, { handle: ".dd-handle", group: "dd-topics", animation: 120 });
			return node;
		}
		function add_topic(section) {
			const list = section.querySelector(".dd-topic-list");
			list.insertAdjacentHTML("beforeend", topic_html());
			list.lastElementChild.querySelector("input").focus();
		}
		function draw_editor(room) {
			const list = root.querySelector(".dd-topics");
			list.innerHTML = btn("plus", __("Add section"), "dd-add-section", { variant: "ghost" });
			room.sections.forEach((s) => add_section(s));
			list.addEventListener("keydown", (event) => {
				if (event.key === "Enter" && event.target.closest(".dd-topic")) {
					event.preventDefault();
					add_topic(event.target.closest("section"));
				}
			});
		}
		async function save() {
			const room = template();
			const sections = [...root.querySelectorAll(".dd-topics section")].map((node) => ({
				section: node.querySelector(".dd-section-name").value.trim(),
				questions: [...node.querySelectorAll(".dd-topic")].map((t) => ({
					name: t.dataset.name || null, label: t.querySelector("input").value,
				})),
			}));
			const button = root.querySelector(".dd-save");
			button.disabled = true;
			try {
				const { message } = await frappe.call({
					method: "desk_dictation.rooms.questions.save",
					type: "POST",
					args: { template: room.name, revision: room.revision || 0, sections: JSON.stringify(sections) },
				});
				data = message;
				store_copy();
				set_editing(false);
			} catch {
				button.disabled = false; // Frappe has shown the reason; what was typed is still here.
			}
		}

		return {
			load,
			get room() { return template(); },
			get editing() { return editing; },
			set room_name(name) { current = name; },
			close() {
				if (editing) set_editing(false);
			},
		};
	};
})();
