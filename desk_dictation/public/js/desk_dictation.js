// Dictation box: record or type, review, Send. Also where a question from the assistant is answered.
// The box must stay a plain <textarea> that dictation apps and keyboards can type into
// (see plans/voice-assistant.md).
(() => {
	if (window.__desk_dictation) return;
	window.__desk_dictation = true;

	const store = {
		get(key) {
			try { return localStorage.getItem(key); } catch { return null; }
		},
		set(key, value) {
			try { localStorage.setItem(key, value); } catch { /* storage unavailable */ }
		},
	};

	// randomUUID needs HTTPS or localhost; getRandomValues does not.
	const newId = () =>
		Array.from(crypto.getRandomValues(new Uint8Array(16)), (b) => b.toString(16).padStart(2, "0")).join("");

	const call = (method, body) => call_method(`api.${method}`, body);
	async function call_method(method, body) {
		const response = await fetch(`/api/method/desk_dictation.${method}`, {
			method: "POST",
			headers: { "X-Frappe-CSRF-Token": frappe.csrf_token, Accept: "application/json" },
			body,
		});
		const data = await response.json().catch(() => ({}));
		if (response.ok && data.message) return data.message;
		let reason = data.message?.error;
		if (!reason && data._server_messages) {
			try { reason = JSON.parse(JSON.parse(data._server_messages)[0]).message; } catch { /* fall through */ }
		}
		const error = new Error(reason || (response.status === 403 ? "Sign in again" : `Server error (${response.status})`));
		error.unreadable = response.status === 422;
		throw error;
	}

	function mount() {
		// Drafts are kept per user, because tablets get shared.
		const user = frappe.session?.user || "unknown";
		// An answer has its own draft, so it never mixes with a new dictation.
		let asking = null; // the task whose question is being answered
		const DRAFT = () => `desk_dictation:draft:${user}${asking ? `:${asking.name}:${asking.turn}` : ""}`;
		const ID = `desk_dictation:id:${user}`;
		const PLACE = "desk_dictation:place";
		const CHAT = `desk_dictation:chat:${user}`;
		const CHAT_HOURS = 4; // after that, what is said next starts a new chat

		const root = document.createElement("div");
		root.className = "dd-root";
		const button_html = (icon, label, css_class, opts = {}) =>
			frappe.ui.button.html({ icon, label, css_class, size: "md", ...opts });
		root.innerHTML = `
			${button_html("mic", "", "dd-button", {
				variant: "solid", title: __("Open AI Assistant"), attrs: { "aria-expanded": "false", "aria-controls": "dd-panel" },
			})}
			<div class="dd-panel" id="dd-panel"><div class="dd-inner">
				<div class="dd-head">
					<label class="control-label" for="dd-text">${__("AI Assistant")}</label>
					${button_html("clipboard-list", __("Build estimate"), "dd-build", { size: "sm", attrs: { "aria-expanded": "false" } })}
					${button_html("list-checks", __("My Tasks"), "dd-tasks", { variant: "ghost", size: "sm" })}
				</div>
				<div class="dd-estimate" hidden></div>
				<div class="dd-question" hidden></div>
				<div class="dd-chat-head" hidden><span>${__("Chat")}</span>${button_html("", __("New chat"), "dd-new-chat", { variant: "ghost", size: "sm" })}</div>
				<div class="dd-result" hidden></div>
				<textarea id="dd-text" class="dd-text form-control" rows="4" autocapitalize="sentences" placeholder="${__("Dictate or type")}"></textarea>
				<div class="dd-photos dd-waiting-photos" hidden></div>
				<div class="dd-foot">
					<div class="dd-status" role="status"></div>
					${button_html("chevron-down", __("Model"), "dd-model", { variant: "ghost", size: "sm", attrs: { "aria-expanded": "false" } })}
				</div>
				<div class="dd-models" hidden></div>
				<div class="dd-actions">
					${button_html("mic", __("Record"), "dd-record")}
					${button_html("paperclip", __("Attach"), "dd-add-photos", { title: __("Photos or files") })}
					${button_html("refresh-cw", __("Try again"), "dd-retry")}
					${button_html("", __("Clear"), "dd-clear", { variant: "ghost" })}
					${button_html("", __("Answer later"), "dd-later", { variant: "ghost" })}
					${button_html("arrow-right", __("Review"), "dd-review")}
					${button_html("send", __("Send"), "dd-send", { variant: "solid" })}
				</div>
			</div></div>`;
		document.body.appendChild(root);

		const $ = (selector) => root.querySelector(selector);
		const [button, text, status, record, retry, clear, review, send, later, tasks_button, question, label, build, estimate_box] = [
			".dd-button", ".dd-text", ".dd-status", ".dd-record", ".dd-retry", ".dd-clear", ".dd-review", ".dd-send",
			".dd-later", ".dd-tasks", ".dd-question", ".dd-head label", ".dd-build", ".dd-estimate",
		].map($);
		const result_box = $(".dd-result");
		const photo_box = $(".dd-waiting-photos");
		const add_photos = $(".dd-add-photos");
		review.hidden = later.hidden = true;
		const set_face = (element, icon, label) => {
			element.querySelector("svg").outerHTML = frappe.utils.icon(icon, "sm", "", "", "", true);
			if (label) element.querySelector(".es-button__label").textContent = label;
		};

		// --- position ---------------------------------------------------------
		let place = { side: "left", bottom: 16 };
		try { place = { ...place, ...JSON.parse(store.get(PLACE)) }; } catch { /* keep default */ }

		function layout() {
			const view = window.visualViewport;
			const keyboard = view ? Math.max(0, innerHeight - view.height - view.offsetTop) : 0;
			const visible = view ? view.height : innerHeight;
			const bottom = Math.min(Math.max(place.bottom, 8), visible - root.offsetHeight - 8);
			root.dataset.side = place.side;
			const bar = document.querySelector(".dd-review-bar")?.offsetHeight || document.querySelector("frappe-mobile-nav.desk-mobile-nav")?.offsetHeight || 0;
			// Stay inside the page: clear of the sidebar and the phone tab bar.
			const main = document.querySelector(".main-section")?.getBoundingClientRect();
			root.style.left = place.side === "left" ? `${Math.max(16, (main?.left || 0) + 16)}px` : "";
			const edge = place.side === "left" ? Math.max(16, (main?.left || 0) + 16) : 16;
			root.style.setProperty("--dd-room", `${Math.max(220, innerWidth - edge - button.offsetWidth - 24)}px`);
			root.style.right = place.side === "left" ? "" : "16px";
			root.style.bottom = `${(keyboard || bar) + Math.max(8, bottom)}px`;
			root.style.setProperty("--dd-tall", `${Math.max(200, visible - Math.max(8, bottom) - (keyboard ? 0 : bar) - 12)}px`);
		}

		let screen = { route: location.pathname };
		const review_page = () =>
			frappe.get_route?.()[0] === "quote-review" ? frappe.pages["quote-review"]?.quote_review : null;
		const room_page = () =>
			frappe.get_route?.()[0] === "room-review" ? frappe.pages["room-review"]?.room_review : null;
		let drag = null;
		let ignoreClick = false;
		button.addEventListener("pointerdown", (event) => {
			drag = { x: event.clientX, y: event.clientY, bottom: place.bottom, moved: false };
			button.setPointerCapture(event.pointerId);
		});
		button.addEventListener("pointermove", (event) => {
			if (!drag) return;
			if (Math.hypot(event.clientX - drag.x, event.clientY - drag.y) > 10) drag.moved = true;
			if (!drag.moved) return;
			place.side = event.clientX < innerWidth / 2 ? "left" : "right";
			place.bottom = drag.bottom + drag.y - event.clientY;
			layout();
		});
		const endDrag = () => {
			if (drag?.moved) {
				place.bottom = Math.min(Math.max(place.bottom, 8), innerHeight - root.offsetHeight - 8);
				store.set(PLACE, JSON.stringify(place));
				ignoreClick = true;
				setTimeout(() => (ignoreClick = false), 0);
			}
			drag = null;
		};
		button.addEventListener("pointerup", endDrag);
		button.addEventListener("pointercancel", endDrag);

		const on_open_face = () => (root.classList.contains("dd-open") ? "x" : "mic");
		function toggle_box() {
			const open = root.classList.toggle("dd-open");
			button.setAttribute("aria-expanded", String(open));
			button.title = open ? __("Close AI Assistant") : __("Open AI Assistant");
			button.setAttribute("aria-label", button.title);
			set_face(button, on_open_face());
			layout();
			if (open) {
				load_models();
				load_chat();
			} else {
				model_box.hidden = true;
				model_button.setAttribute("aria-expanded", "false");
			}
			if (open) {
				// What "this" means is decided when the box opens.
				const form = frappe.get_route?.()[0] === "Form" ? window.cur_frm : null;
				const draft = review_page()?.draft;
				const room = room_page()?.room;
				if (room?.status === "Open") screen = { route: location.pathname, screen_doctype: "Room Walkthrough", screen_name: room.name };
				else screen = draft?.status === "Open"
					? { route: location.pathname, screen_doctype: "Quote Draft", screen_name: draft.name }
					: { route: location.pathname, screen_doctype: form?.doctype || "", screen_name: form?.docname || "" };
			}
			// Focus inside the tap, or Android will not open the keyboard.
			// With the topics open, the keyboard would cover them.
			if (open && !estimating) text.focus();
			else text.blur();
		}
		button.addEventListener("click", () => ignoreClick || toggle_box());
		const open_box = () => root.classList.contains("dd-open") || toggle_box();

		// --- text -------------------------------------------------------------
		let busy = ""; // "send" while sending
		let estimating = false; // the topics for a room are open
		let rec = null; // the recorder, made below
		let photos = null; // made below

		function refresh() {
			store.set(DRAFT(), text.value);
			const { recording, starting } = rec.state;
			const waiting = rec.waiting(DRAFT());
			later.disabled = Boolean(recording || starting || busy);
			const pictures = asking ? 0 : photos.waiting(DRAFT()) + photos.bad(DRAFT());
			add_photos.hidden = Boolean(asking);
			add_photos.disabled = Boolean(busy);
			send.disabled = Boolean(recording || starting || busy || waiting || pictures) || !text.value.trim() || (estimating && !estimate.room);
			clear.disabled = Boolean(recording || starting || busy);
			record.disabled = Boolean(busy || starting);
			build.disabled = Boolean(asking);
			retry.hidden = !waiting || recording || !(rec.state.error || rec.unreadable(DRAFT()));
			const look = recording ? "on" : "off";
			if (record.dataset.look !== look) {
				record.dataset.look = look;
				set_face(record, recording ? "square" : "mic", recording ? __("Stop") : __("Record"));
				for (const b of [record, button]) {
					if (recording) b.dataset.theme = "red";
					else delete b.dataset.theme;
				}
			}
			root.classList.toggle("dd-recording", Boolean(recording));
		}
		const say = (message) => (status.textContent = message);

		// Which AI model works on what is sent. The list comes from the AI worker.
		const model_button = $(".dd-model");
		const model_box = $(".dd-models");
		let ai = null;
		let choosing_model = false;
		let model_request = 0;
		function show_models() {
			const label = (list, id) => ai[list].find((o) => o.id === id)?.label;
			model_button.hidden = !ai?.enabled;
			if (!ai?.enabled) return (model_box.hidden = true);
			const chosen = [label("models", ai.model), label("efforts", ai.effort)].filter(Boolean).join(" · ");
			model_button.querySelector(".es-button__label").textContent = ai.online ? chosen || __("Model") : __("AI worker is not running");
			model_box.replaceChildren();
			for (const [field, list, heading] of [["model", "models", __("Model")], ["effort", "efforts", __("Effort")]]) {
				if (!ai[list].length) continue;
				const group = document.createElement("div");
				group.setAttribute("role", "radiogroup");
				group.setAttribute("aria-label", heading);
				const title = document.createElement("div");
				title.className = "dd-models-title";
				title.textContent = heading;
				group.append(title);
				for (const option of ai[list]) {
					const row = document.createElement("button");
					Object.assign(row, { type: "button", className: "dd-models-row" });
					row.disabled = choosing_model;
					row.setAttribute("role", "radio");
					row.setAttribute("aria-checked", String(option.id === ai[field]));
					const name = document.createElement("span");
					name.textContent = option.label;
					const note = document.createElement("small");
					note.textContent = option.note || "";
					row.append(name, note);
					if (option.id === ai[field]) row.insertAdjacentHTML("beforeend", frappe.utils.icon("check", "sm", "", "", "", true));
					row.addEventListener("click", async () => {
						++model_request;
						choosing_model = true;
						show_models();
						try {
							ai = await call_method("agent.models.choose", new URLSearchParams({ field, value: option.id }));
						} catch (error) {
							say(error.message);
						} finally {
							choosing_model = false;
							show_models();
						}
					});
					group.append(row);
				}
				model_box.append(group);
			}
			layout();
		}
		async function load_models() {
			if (choosing_model) return;
			const request = ++model_request;
			try {
				const response = await fetch("/api/method/desk_dictation.agent.models.options", { headers: { Accept: "application/json" } });
				if (response.ok) {
					const { message } = await response.json();
					if (request === model_request) ai = message;
				}
			} catch { /* offline: keep what is shown */ }
			if (request === model_request) show_models();
		}
		model_button.addEventListener("click", () => {
			model_box.hidden = !model_box.hidden;
			model_button.setAttribute("aria-expanded", String(!model_box.hidden));
			if (!model_box.hidden) text.blur();
			load_models();
		});
		model_button.hidden = true;

		// The chat: what was asked, with its answers and PDFs. What is sent next can refer to it.
		let chat = [];
		let pending = ""; // sent, and not answered yet
		let chat_loaded = false;
		function set_chat(tasks) {
			chat = tasks;
			chat_loaded = true;
			store.set(CHAT, chat.length ? JSON.stringify({ task: chat.at(-1).name, at: Date.now() }) : "");
			show_chat();
		}
		async function load_chat(task) {
			if (chat_loaded && !task) {
				let at = 0;
				try { at = JSON.parse(store.get(CHAT)).at; } catch { /* none */ }
				if (chat.length && !pending && Date.now() - at > CHAT_HOURS * 3600000) set_chat([]);
				return;
			}
			let saved = {};
			try { saved = JSON.parse(store.get(CHAT)) || {}; } catch { /* none */ }
			const name = task || (Date.now() - saved.at < CHAT_HOURS * 3600000 ? saved.task : "");
			if (!name) return (chat_loaded = true);
			try {
				const response = await fetch(`/api/method/desk_dictation.api.chat?task=${encodeURIComponent(name)}`, { headers: { Accept: "application/json" } });
				if (response.ok) set_chat((await response.json()).message);
				else if (response.status === 404) set_chat([]);
			} catch { /* offline: try again when it opens next */ }
		}
		function show_chat() {
			result_box.replaceChildren();
			const add = (css_class, value) => {
				const node = document.createElement("div");
				node.className = css_class;
				node.textContent = value;
				result_box.append(node);
				return node;
			};
			let newest = null;
			for (const task of chat) {
				newest = add("dd-asked", task.answers.map((a) => a.question).join(" ") || task.summary || "");
				for (const answer of task.answers) result_box.append(window.__dd_files.answer_body(answer));
				for (const file of task.files) {
					const row = add("dd-file", "");
					const name = document.createElement("span");
					name.textContent = file.held ? __("{0} has lines without a price", [file.title]) : file.file_name;
					row.append(name);
					const after = (what) => (what === "left" ? toggle_box() : show_chat());
					for (const action of window.__dd_files.file_actions(task, file, after)) frappe.ui.button({ size: "sm", ...action }).appendTo(row);
				}
				for (const change of task.changes) {
					result_box.append(window.__dd_changes.body(change));
					const row = add("dd-answer-links", "");
					const after = (what) => (what === "left" ? toggle_box() : show_chat());
					for (const action of window.__dd_changes.actions(change, after)) frappe.ui.button({ size: "sm", ...action }).appendTo(row);
				}
				if (!task.answers.length && !task.files.length && !task.changes.length) add("dd-answer-note", __(task.status));
			}
			if (pending && chat.length) newest = add("dd-asked dd-pending", pending);
			result_box.hidden = $(".dd-chat-head").hidden = !result_box.children.length || Boolean(asking);
			text.placeholder = chat.length ? __("Ask a follow-up, or anything else") : __("Dictate or type");
			layout();
			if (newest) result_box.scrollTop = newest.offsetTop - result_box.offsetTop;
		}
		$(".dd-new-chat").addEventListener("click", () => {
			pending = "";
			following = null;
			set_chat([]);
			say("");
			text.focus();
		});

		function set_asking(task) {
			store.set(DRAFT(), text.value);
			asking = task;
			text.value = store.get(DRAFT()) || "";
			question.hidden = later.hidden = !task;
			question.textContent = task?.question || "";
			label.textContent = task ? __("Your answer") : __("AI Assistant");
			if (task && estimating) set_estimating(false);
			show_send();
			review.hidden = true;
			say("");
			show_photos();
			show_chat();
			refresh();
			layout();
		}
		function show_send() {
			const room = estimating && !asking ? estimate.room : null;
			send.querySelector(".es-button__label").textContent = asking ? __("Answer") : room ? __("Send {0}", [room.title]) : __("Send");
		}

		// --- build estimate ---------------------------------------------------
		const ROOM = `desk_dictation:room:${user}`;
		const room_requests = new Map();
		async function open_room_form(template) {
			if (rec.state.recording || rec.state.starting || busy) {
				throw new Error(__("Finish the recording or send first"));
			}
			const client_id = room_requests.get(template) || newId();
			room_requests.set(template, client_id);
			busy = "open-room";
			refresh();
			try {
				const result = await call_method("rooms.room.start", new URLSearchParams({ template, client_id }));
				room_requests.delete(template);
				if (estimating) set_estimating(false);
				if (root.classList.contains("dd-open")) toggle_box();
				frappe.set_route("room-review", result.name);
				window.__dd_my_tasks.reload();
			} finally {
				busy = "";
				refresh();
			}
		}

		const estimate = window.__dd_estimate({
			root: estimate_box,
			key: "desk_dictation",
			async on_open(room) {
				try { await open_room_form(room.name); }
				catch (error) { say(error.message); }
			},
			on_change() {
				if (estimate?.room) store.set(ROOM, estimate.room.name);
				show_send();
				refresh();
				layout();
			},
			on_edit(editing) {
				if (editing) rec.stop(); // typing topics while recording would dictate over them
				root.classList.toggle("dd-topics-edit", editing);
				layout();
			},
		});
		function set_estimating(on) {
			estimating = on;
			estimate_box.hidden = !on;
			root.classList.toggle("dd-estimating", on);
			build.setAttribute("aria-expanded", String(on));
			set_face(build, on ? "x" : "clipboard-list", on ? __("Close topics") : __("Build estimate"));
			if (on) {
				estimate.room_name = store.get(ROOM);
				estimate.load();
				text.blur();
			} else {
				estimate.close();
				show_send();
				refresh();
			}
			layout();
		}
		build.addEventListener("click", () => set_estimating(!estimating));

		later.addEventListener("click", () => {
			set_asking(null);
			text.focus();
		});

		text.value = store.get(DRAFT()) || "";
		text.addEventListener("input", refresh);
		// Catches text that an app inserts without an input event.
		setInterval(() => {
			if (text.value !== (store.get(DRAFT()) ?? "")) refresh();
		}, 1000);

		clear.addEventListener("click", () => {
			const waiting = rec.waiting(DRAFT());
			if (waiting && !window.confirm(__("Delete the recording that is not transcribed yet?"))) return;
			const pictures = photos.of(DRAFT()).length;
			if (pictures && !window.confirm(__("Remove {0} photo(s) or file(s) too?", [pictures]))) return;
			rec.clear(DRAFT());
			photos.clear(DRAFT());
			text.value = "";
			if (!asking) store.set(ID, "");
			say("");
			refresh();
			text.focus();
		});

		send.addEventListener("click", async () => {
			const sent = text.value;
			if (send.disabled || !sent.trim()) return;
			// The same id and text are saved once, however often this is sent.
			const task = asking;
			const room = estimating && !task ? estimate.room : null;
			const draft_key = DRAFT();
			const pictures = task ? [] : photos.ready(draft_key);
			let saved = {};
			if (!task) {
				try { saved = JSON.parse(store.get(ID)) || {}; } catch { /* none */ }
				if (saved.text !== sent || saved.room !== room?.name) saved = { id: newId(), text: sent, room: room?.name };
				store.set(ID, JSON.stringify(saved));
			}
			busy = "send";
			text.readOnly = true;
			say(__("Sending…"));
			refresh();
			try {
				const open_draft = review_page()?.draft?.name;
				const target = task ? task.quote_draft : screen.screen_doctype === "Quote Draft" && screen.screen_name;
				const open_room = room_page();
				const on_room = !task && !room && screen.screen_doctype === "Room Walkthrough" && open_room?.room?.name === screen.screen_name;
				const page = on_room ? open_room : !room && target && target === open_draft ? review_page() : null;
				await page?.before_dictation();
				const reply = task
					? await call("answer", new URLSearchParams({ task: task.name, turn: task.turn, text: sent }))
					: await call("send", new URLSearchParams({ client_id: saved.id, text: sent, ...screen, room_template: room?.name || "", photos: JSON.stringify(pictures), follows: (!room && chat.at(-1)?.name) || "" }));
				photos.sent(draft_key, pictures);
				text.value = "";
				if (task) {
					set_asking(null);
					frappe.pages["my-tasks"]?.my_tasks?.load();
					window.__dd_my_tasks.reload();
				} else store.set(ID, "");
				review.hidden = true;
				if (!reply.task) {
					say(__("Sent and saved"));
					rooms = reply.room ? [reply.room] : [];
					review.hidden = !rooms.length;
				}
				else {
					say(room ? __("{0} sent. You can start the next room.", [room.title]) : __("Sent. Working it out…"));
					page?.dictated();
					pending = !task && !room ? sent : "";
					show_chat();
					follow(reply.name, Date.now());
				}
			} catch (error) {
				say(`Not sent: ${error.message}. Your text is kept.`);
			}
			busy = "";
			text.readOnly = false;
			refresh();
		});

		// --- result -----------------------------------------------------------
		let following = null;
		let drafts = [];
		let rooms = [];
		function follow(dictation, since) {
			following = dictation;
			setTimeout(async () => {
				if (following !== dictation) return;
				let result;
				try {
					const response = await fetch(
						`/api/method/desk_dictation.api.task_status?dictation=${encodeURIComponent(dictation)}`
					);
					result = (await response.json()).message;
				} catch { /* offline: ask again */ }
				const waiting = !result || result.tasks.some((t) => ["Queued", "Processing"].includes(t.status));
				if (following !== dictation) return;
				if (waiting && Date.now() - since < 10 * 60 * 1000) {
					if (Date.now() - since > 45000) say(__("Still waiting. It is saved; you can carry on."));
					return follow(dictation, since);
				}
				following = null;
				pending = "";
				const tasks = result?.tasks || [];
				const with_result = tasks.filter((t) => t.files.length || t.answers.length || t.changes.length);
				// A chat starts with an answer, a PDF or a change, and then takes in what follows.
				const turns = chat.length ? tasks.filter((t) => t.kind === "Intake" && !["Queued", "Processing", "Needs Input"].includes(t.status)) : with_result;
				if (turns.length) set_chat([...chat.filter((c) => !turns.some((t) => t.name === c.name)), ...turns]);
				else show_chat();
				if (rec.state.recording || rec.state.starting || busy || asking || text.value.trim() || rec.waiting(DRAFT()) || photos.of(DRAFT()).length) return; // do not talk over a new dictation
				drafts = result?.drafts || [];
				rooms = (result?.rooms || []).map((r) => r.name);
				const asked = tasks.find((t) => t.status === "Needs Input");
				const ready = with_result.length;
				const failed_task = tasks.find((t) => t.status === "Failed");
				const not_available = tasks.flatMap((t) => t.items).filter((i) => !i.available).length;
				const edited = tasks.length && tasks.every((t) => t.kind === "Edit" || (t.kind === "Room" && t.status === "Done"));
				if (asked && (asked.kind === "Edit" || !drafts.length)) set_asking(asked);
				else if (failed_task && failed_task.kind === "Edit") say(__("Not done: {0}", [failed_task.error]));
				else if (rooms.length) {
					say(failed_task ? __("Not filled in: {0}", [failed_task.error]) : __("{0} ready to review", [result.rooms[0].title]));
					review.hidden = false;
				} else if (edited) say(__("Change made"));
				else if (drafts.length) {
					let message = drafts.length > 1 ? __("{0} drafts ready to review", [drafts.length]) : __("1 draft ready to review");
					if (asked) message += `. ${__("There is also a question in My Tasks")}`;
					else if (not_available) message += `. ${__("{0} not available yet, saved in My Tasks", [not_available])}`;
					say(message);
					review.hidden = false;
				} else if (failed_task) say(__("Not done: {0}", [failed_task.error]));
				else if (ready && !not_available && tasks.some((t) => t.changes.length)) {
					const is = (status) => tasks.some((t) => t.changes.some((c) => c.status === status));
					say(is("Failed") ? __("Not done. See why above.") : is("Waiting") ? __("Waiting for you to check it") : __("Change made. Check it above."));
				} else if (ready && !not_available) say(tasks.some((t) => t.files.some((f) => f.held)) ? __("Check before the PDF is made") : __("Ready"));
				else if (tasks.length) say(__("Saved. Not available yet: {0}", [tasks.flatMap((t) => t.items).find((i) => !i.available)?.summary || tasks[0].summary]));
				else say(__("Still waiting. It is saved."));
			}, 1500);
		}
		review.addEventListener("click", () => {
			review.hidden = true;
			say("");
			if (rooms[0]) frappe.set_route("room-review", rooms[0]);
			else if (drafts[0]) frappe.set_route("quote-review", drafts[0]);
			if (estimating) set_estimating(false);
			toggle_box();
		});
		tasks_button.addEventListener("click", () => {
			toggle_box();
			if (frappe.get_route?.()[0] !== "my-tasks") window.__dd_my_tasks.toggle();
		});

		window.desk_dictation = {
			// Open the box on a task's question. Called by My Tasks and Review Quote.
			answer(task) {
				if (rec.state.recording || rec.state.starting || busy) return frappe.show_alert(__("Finish the recording first"));
				following = null;
				open_box();
				set_asking(task);
				text.focus();
			},
			follow(dictation) {
				follow(dictation, Date.now());
			},
			// Carry on a chat from My Tasks.
			async resume(task) {
				if (asking) set_asking(null);
				open_box();
				await load_chat(task.name);
				text.focus();
			},
			// Open the topics for the next room.
			estimate() {
				open_box();
				if (!asking && !estimating) set_estimating(true);
			},
			open_room_form,
			dictate_room(room) {
				if (rec.state.recording || rec.state.starting || busy) return;
				open_box();
				if (asking) set_asking(null);
				if (estimating) set_estimating(false);
				screen = { route: location.pathname, screen_doctype: "Room Walkthrough", screen_name: room.name };
				text.focus();
			},
		};

		// --- recording --------------------------------------------------------
		const clock = (seconds) => `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
		function show_recording(reason) {
			const { recording, starting, seconds, quiet, error, note } = rec.state;
			const waiting = rec.waiting(DRAFT());
			const kept = __("The recording is kept on this device.");
			if (starting) say(__("Starting…"));
			else if (recording) {
				let message = __("Recording {0}", [clock(seconds)]);
				if (quiet) message += `. ${__("Quiet: stops in {0} s", [quiet])}`;
				else if (error) message += `. ${__("No connection: {0}", [kept])}`;
				say(message);
			} else if (rec.unreadable(DRAFT())) say(__("Part of the recording could not be transcribed. {0}", [kept]));
			else if (waiting && error) say(`${__("Waiting to transcribe: {0}.", [error])} ${kept}`);
			else if (waiting) say(__("Transcribing…"));
			else if (note === "refused") say(__("Microphone permission was refused"));
			else if (note === "unavailable") say(__("The microphone is not available"));
			else if (was_waiting) {
				const why = { silence: __("Stopped after a minute of silence. "), taken: __("The microphone was taken away. "), long: __("Stopped after an hour. ") };
				say((why[note] || "") + (text.value.trim() ? __("Check the text, then send") : __("No speech heard")));
				rec.state.note = "";
			}
			was_waiting = Boolean(waiting || recording || reason === "stopped");
			refresh();
		}
		let was_waiting = false;
		let photo_said = false;
		rec = window.__dd_recorder({
			user,
			async transcribe(audio) {
				const body = new FormData();
				body.append("audio", audio, "audio");
				return (await call("transcribe", body)).text;
			},
			on_text(heard, draft) {
				// Add to what is there. Never replace it, and leave the cursor where it is.
				const join = (before) => (before && !/\s$/.test(before) ? " " : "") + heard;
				if (draft !== DRAFT()) return store.set(draft, (store.get(draft) || "") + join(store.get(draft) || ""));
				text.setRangeText(join(text.value), text.value.length, text.value.length, "preserve");
				if (document.activeElement !== text) text.scrollTop = text.scrollHeight;
				store.set(draft, text.value);
			},
			on_change: show_recording,
		});

		record.addEventListener("click", () => {
			if (rec.state.recording) rec.stop();
			else if (!navigator.mediaDevices || !window.MediaRecorder) {
				say(__("Recording needs HTTPS or localhost. Typing and dictation apps still work."));
			} else {
				review.hidden = true;
				rec.start(DRAFT());
			}
		});
		retry.addEventListener("click", () => rec.retry());
		window.addEventListener("beforeunload", (event) => {
			if (rec.unsafe() || photos.unsafe()) event.preventDefault();
		});
		// --- photos -----------------------------------------------------------
		function show_photos() {
			if (asking) photo_box.hidden = true;
			else photos.show(photo_box, DRAFT());
		}
		photos = window.__dd_photos.queue({
			user,
			on_change() {
				show_photos();
				const left = photos.waiting(DRAFT());
				if (!asking && !rec.state.recording && !rec.waiting(DRAFT()) && !busy) {
					if (left && photos.state.error) say(`${__("{0} file(s) not uploaded yet.", [left])} ${__("They are kept on this device.")}`);
					else if (left) say(__("Uploading {0} file(s)…", [left]));
					else if (photos.bad(DRAFT())) say(__("Remove the file that could not be uploaded: {0}", [photos.of(DRAFT()).find((r) => r.problem).problem]));
					else if (photo_said) say("");
					photo_said = Boolean(left);
				}
				refresh();
				layout();
			},
		});
		add_photos.addEventListener("click", async () => {
			const draft_key = DRAFT();
			const files = await window.__dd_photos.pick("image/*,.pdf,.docx,.xlsx,.csv,.tsv,.txt,.md");
			if (files.length) photos.add(draft_key, files);
		});
		rec.recover();
		photos.recover();

		// Stop Frappe shortcuts and open dialogs from taking over the box.
		// Nothing here cancels the event, so typing and pasting behave normally.
		for (const type of ["focusin", "keydown", "keypress", "keyup", "paste"]) {
			root.addEventListener(type, (event) => event.stopPropagation());
		}
		const main = document.querySelector(".main-section");
		if (main && window.ResizeObserver) new ResizeObserver(layout).observe(main);
		window.addEventListener("resize", layout);
		window.visualViewport?.addEventListener("resize", layout);
		window.visualViewport?.addEventListener("scroll", layout);
		refresh();
		layout();
	}

	// Frappe fills frappe.session when the desk starts.
	if (window.frappe?.app) mount();
	else $(document).one("app_ready", mount);
})();
