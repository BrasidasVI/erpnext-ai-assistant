// Photos go through ERPNext's own upload (upload_file), shrunk by its Optimize setting. Until that works they are
// kept on this device, so a bad signal or a reload loses nothing.
(() => {
	if (window.__dd_photos) return;
	const RETRY = [3, 5, 10, 20, 40, 60];
	const MAX = 50;
	const id = () => Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) => b.toString(16).padStart(2, "0")).join("");
	const done = (request) =>
		new Promise((resolve, reject) => {
			request.onsuccess = () => resolve(request.result);
			request.onerror = () => reject(request.error);
		});
	let opening = null;
	const open = () =>
		(opening ||= (async () => {
			const request = indexedDB.open("desk_dictation_photos", 1);
			request.onupgradeneeded = () => request.result.createObjectStore("photos", { keyPath: "id" });
			return done(request);
		})());
	async function store(mode, work) {
		const tx = (await open()).transaction("photos", mode);
		return done(work(tx.objectStore("photos")));
	}

	// Opens the tablet's own camera or gallery.
	function pick(accept = "image/*") {
		return new Promise((resolve) => {
			const input = document.createElement("input");
			Object.assign(input, { type: "file", accept, multiple: true });
			input.className = "dd-photo-input";
			input.style.display = "none";
			document.body.append(input);
			const end = (files) => {
				input.remove();
				resolve(files);
			};
			input.addEventListener("change", () => end([...input.files]));
			input.addEventListener("cancel", () => end([]));
			input.click();
		});
	}

	// What Frappe's own uploader sends. target: {doctype, docname} of a saved record, or nothing.
	async function upload(file, target = {}, optimize = true) {
		const body = new FormData();
		body.append("file", file, file.name || "photo.jpg");
		body.append("is_private", "1");
		body.append("folder", "Home/Attachments");
		if (optimize && file.size > 200 * 1024 && file.type.startsWith("image/")) body.append("optimize", "1");
		for (const [key, value] of Object.entries(target)) body.append(key, value);
		const response = await fetch("/api/method/upload_file", {
			method: "POST", headers: { "X-Frappe-CSRF-Token": frappe.csrf_token, Accept: "application/json" }, body,
		});
		const data = await response.json().catch(() => ({}));
		if (response.ok && data.message) return data.message;
		let reason = "";
		try { reason = JSON.parse(JSON.parse(data._server_messages)[0]).message; } catch { /* none */ }
		const error = new Error(reason || (response.status === 413 ? __("This photo is too large") : `${__("Server error")} (${response.status})`));
		// Signing in again can fix 401 and 403. Nothing fixes the other refusals.
		error.final = response.status >= 400 && response.status < 500 && ![401, 403, 408, 429].includes(response.status);
		throw error;
	}

	function thumb(src, label, on_remove, problem) {
		const box = document.createElement("div");
		box.className = "dd-photo";
		const img = document.createElement("img");
		Object.assign(img, { src, alt: label, title: problem || label, loading: "lazy" });
		img.onerror = () => {
			const name = document.createElement("span");
			name.textContent = label;
			img.replaceWith(name); // a format this browser cannot show
		};
		box.append(img);
		if (problem) box.classList.add("dd-photo-bad");
		if (on_remove) {
			const button = frappe.ui.button({ icon: "x", size: "sm", tooltip: __("Remove photo"), onclick: on_remove });
			$(button).addClass("dd-photo-remove").appendTo(box);
		}
		return box;
	}

	// The photos of the text being written. One text can wait while another is written, so each has its own.
	function queue({ user, on_change }) {
		let rows = [];
		let working = false;
		let timer = null;
		let failures = 0;
		const state = { error: "", on_device: true };
		const urls = new Map();
		const url = (row) => {
			if (!urls.has(row.id)) urls.set(row.id, URL.createObjectURL(row.blob));
			return urls.get(row.id);
		};
		async function save(row) {
			try {
				await store("readwrite", (s) => s.put(row));
			} catch {
				state.on_device = false; // kept in memory; leaving the page then warns
			}
		}
		function drop(gone) {
			rows = rows.filter((r) => !gone.includes(r));
			for (const row of gone) {
				row.gone = true;
				URL.revokeObjectURL(urls.get(row.id));
				urls.delete(row.id);
				store("readwrite", (s) => s.delete(row.id)).catch(() => {});
			}
		}
		const locked = (work) => (navigator.locks ? navigator.locks.request(`desk_dictation:photos:${user}`, work) : work());
		async function work() {
			if (working) return;
			clearTimeout(timer);
			working = true;
			await locked(async () => {
				let row;
				while ((row = rows.find((r) => !r.file && !r.problem))) {
					// Another tab may have sent it meanwhile.
					const saved = await store("readonly", (s) => s.get(row.id)).catch(() => null);
					if (saved?.file) {
						row.file = saved.file;
						continue;
					}
					on_change();
					try {
						const { name } = await upload(new File([row.blob], row.name, { type: row.blob.type }));
						if (row.gone) forget([name]);
						row.file = name;
						if (!row.gone) await save({ ...row });
						state.error = "";
						failures = 0;
					} catch (error) {
						if (error.final) row.problem = error.message;
						else {
							state.error = error.message;
							timer = setTimeout(work, RETRY[Math.min(failures++, RETRY.length - 1)] * 1000);
							break;
						}
					}
				}
			});
			working = false;
			on_change();
		}
		const forget = (names) =>
			fetch("/api/method/desk_dictation.photos.forget", {
				method: "POST", headers: { "X-Frappe-CSRF-Token": frappe.csrf_token },
				body: new URLSearchParams({ uploads: JSON.stringify(names) }),
			}).catch(() => {});
		const of = (draft) => rows.filter((r) => r.draft === draft);
		window.addEventListener("online", work);
		return {
			state,
			of,
			waiting: (draft) => of(draft).filter((r) => !r.file && !r.problem).length,
			bad: (draft) => of(draft).filter((r) => r.problem).length,
			ready: (draft) => of(draft).filter((r) => r.file).map((r) => r.file),
			unsafe: () => !state.on_device && rows.some((r) => !r.file),
			async add(draft, files) {
				for (const file of files.slice(0, MAX - of(draft).length)) {
					const row = { id: id(), user, draft, name: file.name || "photo.jpg", blob: file, at: Date.now() };
					rows.push(row);
					await save(row);
				}
				on_change();
				work();
			},
			remove(row) {
				if (row.file) forget([row.file]);
				drop([row]);
				on_change();
			},
			// Sent: the server has attached them.
			sent(draft, names) {
				drop(of(draft).filter((r) => names.includes(r.file)));
				on_change();
			},
			clear(draft) {
				const gone = of(draft);
				const names = gone.filter((r) => r.file).map((r) => r.file);
				if (names.length) forget(names);
				drop(gone);
				on_change();
			},
			async recover() {
				const saved = await store("readonly", (s) => s.getAll()).catch(() => []);
				rows.push(...saved.filter((r) => r.user === user && !rows.some((o) => o.id === r.id)).sort((a, b) => a.at - b.at));
				on_change();
				work();
			},
			show(box, draft) {
				box.replaceChildren(...of(draft).map((row) => thumb(url(row), row.name, () => this.remove(row), row.problem)));
				box.hidden = !box.children.length;
			},
		};
	}

	// Photos of a room or quote draft being reviewed.
	function strip({ box, doctype, name, photos, locked, on_change }) {
		const call = (method, args) =>
			frappe.call({ method: `desk_dictation.photos.${method}`, type: "POST", args: { doctype, name, ...args } }).then((r) => r.message);
		const draw = (list) => {
			photos = list;
			on_change?.(list);
			const thumbs = document.createElement("div");
			thumbs.className = "dd-photos";
			thumbs.append(...list.map((photo) => {
				const node = thumb(`${photo.file_url}?fid=${photo.name}`, photo.file_name, locked ? null : async () => draw(await call("remove", { file: photo.name })));
				node.querySelector("img").onclick = () => window.open(`${photo.file_url}?fid=${photo.name}`, "_blank");
				return node;
			}));
			box.replaceChildren(thumbs);
			if (locked) return;
			const button = frappe.ui.button({ label: __("Add photos"), icon: "camera", size: "sm", onclick: async () => {
				const files = await pick();
				if (files.length) add(files);
			} });
			$(button).appendTo(box);
		};
		async function add(files) {
			frappe.show_alert(__("Uploading {0} photo(s)…", [files.length]));
			const done = [];
			let problem = "";
			for (const file of files) {
				try {
					done.push((await upload(file)).name);
				} catch (error) {
					problem = error.message;
				}
			}
			if (done.length) draw(await call("attach", { uploads: JSON.stringify(done) }));
			if (problem) frappe.msgprint({ title: __("{0} photo(s) not added", [files.length - done.length]), message: frappe.utils.escape_html(problem), indicator: "red" });
		}
		draw(photos);
	}

	window.__dd_photos = { pick, upload, queue, strip };
})();
