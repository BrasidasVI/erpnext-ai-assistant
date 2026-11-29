// Dictation box: record or type, review, Send. Sending saves the text and runs nothing yet.
// The box must stay a plain <textarea> that dictation apps and keyboards can type into
// (see plans/voice-assistant.md).
(() => {
	if (window.__desk_dictation) return;
	window.__desk_dictation = true;

	const MAX_SECONDS = 180;
	const TYPES = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];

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

	async function call(method, body) {
		const response = await fetch(`/api/method/desk_dictation.api.${method}`, {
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
		throw new Error(reason || (response.status === 403 ? "Sign in again" : `Server error (${response.status})`));
	}

	function mount() {
		// Drafts are kept per user, because tablets get shared.
		const user = frappe.session?.user || "unknown";
		const DRAFT = `desk_dictation:draft:${user}`;
		const ID = `desk_dictation:id:${user}`;
		const PLACE = "desk_dictation:place";

		const root = document.createElement("div");
		root.className = "dd-root";
		const button_html = (icon, label, css_class, opts = {}) =>
			frappe.ui.button.html({ icon, label, css_class, size: "md", ...opts });
		root.innerHTML = `
			${button_html("mic", "", "dd-button", {
				variant: "solid", title: __("Open dictation box"), attrs: { "aria-expanded": "false", "aria-controls": "dd-panel" },
			})}
			<div class="dd-panel" id="dd-panel"><div class="dd-inner">
				<label class="control-label" for="dd-text">${__("Dictate or type")}</label>
				<textarea id="dd-text" class="dd-text form-control" rows="4" autocapitalize="sentences"></textarea>
				<div class="dd-status" role="status"></div>
				<div class="dd-actions">
					${button_html("mic", __("Record"), "dd-record")}
					${button_html("refresh-cw", __("Try again"), "dd-retry")}
					${button_html("", __("Clear"), "dd-clear", { variant: "ghost" })}
					${button_html("arrow-right", __("Review"), "dd-review")}
					${button_html("send", __("Send"), "dd-send", { variant: "solid" })}
				</div>
			</div></div>`;
		document.body.appendChild(root);

		const $ = (selector) => root.querySelector(selector);
		const [button, text, status, record, retry, clear, review, send] = [
			".dd-button", ".dd-text", ".dd-status", ".dd-record", ".dd-retry", ".dd-clear", ".dd-review", ".dd-send",
		].map($);
		review.hidden = true;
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
			const bar = document.querySelector("frappe-mobile-nav.desk-mobile-nav")?.offsetHeight || 0;
			// Stay inside the page: clear of the sidebar and the phone tab bar.
			const main = document.querySelector(".main-section")?.getBoundingClientRect();
			root.style.left = place.side === "left" ? `${Math.max(16, (main?.left || 0) + 16)}px` : "";
			root.style.right = place.side === "left" ? "" : "16px";
			root.style.bottom = `${(keyboard || bar) + Math.max(8, bottom)}px`;
		}

		let screen = { route: location.pathname };
		const review_page = () =>
			frappe.get_route?.()[0] === "quote-review" ? frappe.pages["quote-review"]?.quote_review : null;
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

		button.addEventListener("click", () => {
			if (ignoreClick) return;
			const open = root.classList.toggle("dd-open");
			button.setAttribute("aria-expanded", String(open));
			button.title = open ? __("Close dictation box") : __("Open dictation box");
			button.setAttribute("aria-label", button.title);
			set_face(button, open ? "x" : "mic");
			layout();
			if (open) {
				// What "this" means is decided when the box opens.
				const form = frappe.get_route?.()[0] === "Form" ? window.cur_frm : null;
				const draft = review_page()?.draft;
				screen = draft?.status === "Open"
					? { route: location.pathname, screen_doctype: "Quote Draft", screen_name: draft.name }
					: { route: location.pathname, screen_doctype: form?.doctype || "", screen_name: form?.docname || "" };
			}
			// Focus inside the tap, or Android will not open the keyboard.
			if (open) text.focus();
			else text.blur();
		});

		// --- text -------------------------------------------------------------
		let recorder = null; // set while the microphone is on
		let busy = ""; // "start", "transcribe" or "send"
		let failed = null; // audio kept for Try again
		let tick = null;

		function refresh() {
			store.set(DRAFT, text.value);
			send.disabled = Boolean(recorder || busy) || !text.value.trim();
			clear.disabled = Boolean(recorder || busy);
			record.disabled = Boolean(busy) || Boolean(failed);
			retry.hidden = !failed;
			retry.disabled = Boolean(busy);
			const look = recorder ? "on" : "off";
			if (record.dataset.look !== look) {
				record.dataset.look = look;
				set_face(record, recorder ? "square" : "mic", recorder ? __("Stop") : __("Record"));
				for (const b of [record, button]) {
					if (recorder) b.dataset.theme = "red";
					else delete b.dataset.theme;
				}
			}
			root.classList.toggle("dd-recording", Boolean(recorder));
		}
		const say = (message) => (status.textContent = message);

		text.value = store.get(DRAFT) || "";
		text.addEventListener("input", refresh);
		// Catches text that an app inserts without an input event.
		setInterval(() => {
			if (text.value !== (store.get(DRAFT) ?? "")) refresh();
		}, 1000);

		clear.addEventListener("click", () => {
			text.value = "";
			failed = null;
			store.set(ID, "");
			say("");
			refresh();
			text.focus();
		});

		send.addEventListener("click", async () => {
			const sent = text.value;
			if (busy || recorder || !sent.trim()) return;
			// The same id and text are saved once, however often this is sent.
			let saved = {};
			try { saved = JSON.parse(store.get(ID)) || {}; } catch { /* none */ }
			if (saved.text !== sent) saved = { id: newId(), text: sent };
			store.set(ID, JSON.stringify(saved));
			busy = "send";
			text.readOnly = true;
			say(__("Sending…"));
			refresh();
			try {
				const page = screen.screen_doctype === "Quote Draft" ? review_page() : null;
				await page?.before_dictation();
				const reply = await call("send", new URLSearchParams({ client_id: saved.id, text: sent, ...screen }));
				text.value = "";
				store.set(ID, "");
				review.hidden = true;
				if (!reply.task) say(__("Sent and saved"));
				else {
					say(__("Sent. Working it out…"));
					page?.dictated();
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
				if (recorder || busy || text.value.trim()) return; // do not talk over a new dictation
				drafts = result?.drafts || [];
				const tasks = result?.tasks || [];
				const asked = tasks.find((t) => t.status === "Needs Input");
				const failed_task = tasks.find((t) => t.status === "Failed");
				const edited = tasks.length && tasks.every((t) => t.kind === "Edit");
				if (drafts.length) {
					say(drafts.length > 1 ? __("{0} drafts ready to review", [drafts.length]) : tasks[tasks.length - 1].summary);
					review.hidden = false;
				} else if (asked) say(asked.question);
				else if (failed_task) say(__("Not done: {0}", [failed_task.error]));
				else if (edited) say(__("Change made"));
				else if (tasks.length) say(__("Saved. Not available yet: {0}", [tasks[0].summary]));
				else say(__("Still waiting. It is saved."));
			}, 1500);
		}
		review.addEventListener("click", () => {
			review.hidden = true;
			say("");
			if (drafts[0]) frappe.set_route("quote-review", drafts[0]);
			button.click();
		});

		// --- recording --------------------------------------------------------
		async function transcribe(audio) {
			busy = "transcribe";
			failed = null;
			say(__("Transcribing…"));
			refresh();
			try {
				const body = new FormData();
				body.append("audio", audio, "audio");
				const { text: heard } = await call("transcribe", body);
				if (heard) {
					// Add to what is there. Never replace it.
					const gap = text.value && !/\s$/.test(text.value) ? " " : "";
					text.value += gap + heard;
					text.scrollTop = text.scrollHeight;
					say(__("Check the text, then Send"));
				} else say(__("No speech heard"));
			} catch (error) {
				failed = audio;
				say(`Not transcribed: ${error.message}`);
			}
			busy = "";
			refresh();
		}

		async function start() {
			if (!navigator.mediaDevices || !window.MediaRecorder) {
				return say(__("Recording needs HTTPS or localhost. Typing and dictation apps still work."));
			}
			busy = "start";
			refresh();
			let stream;
			try {
				stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
				const type = TYPES.find((t) => MediaRecorder.isTypeSupported(t));
				const active = new MediaRecorder(stream, { ...(type && { mimeType: type }), audioBitsPerSecond: 48000 });
				const parts = [];
				const started = Date.now();
				active.ondataavailable = (event) => event.data.size && parts.push(event.data);
				active.onstop = () => {
					clearInterval(tick);
					stream.getTracks().forEach((track) => track.stop());
					recorder = null;
					const audio = new Blob(parts, { type: active.mimeType || type || "audio/webm" });
					if (audio.size) transcribe(audio);
					else {
						say(__("Nothing was recorded"));
						refresh();
					}
				};
				// The system can take the microphone away (a call, for example).
				stream.getTracks().forEach((track) => (track.onended = () => active.state !== "inactive" && active.stop()));
				active.start(1000);
				recorder = active;
				const show = () => {
					const seconds = Math.floor((Date.now() - started) / 1000);
					say(`Recording ${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")} of 3:00`);
					if (seconds >= MAX_SECONDS && active.state !== "inactive") active.stop();
				};
				show();
				tick = setInterval(show, 500);
			} catch (error) {
				stream?.getTracks().forEach((track) => track.stop());
				recorder = null;
				say(error.name === "NotAllowedError" ? __("Microphone permission was refused") : __("The microphone is not available"));
			}
			busy = "";
			refresh();
		}

		record.addEventListener("click", () => {
			if (recorder) {
				if (recorder.state !== "inactive") recorder.stop();
			} else if (!busy) start();
		});
		retry.addEventListener("click", () => failed && !busy && transcribe(failed));
		window.addEventListener("beforeunload", (event) => {
			if (recorder || failed || busy === "transcribe") event.preventDefault();
		});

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
