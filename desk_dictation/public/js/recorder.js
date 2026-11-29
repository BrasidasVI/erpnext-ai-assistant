// Records until a minute of silence, in pieces cut at pauses. Each piece is kept on this device until its
// text is back, so a bad signal, a reload or a crash loses nothing. Then the audio is deleted.
(() => {
	if (window.__dd_recorder) return;
	const TYPES = ["audio/webm;codecs=opus", "audio/webm", "audio/mp4", "audio/ogg;codecs=opus"];
	const PIECE_SECONDS = 20; // cut at the first pause after this
	const PIECE_MAX = 120; // cut here even without a pause; the speech server takes 200
	const PAUSE = 0.7;
	const SILENCE = 60;
	const TOTAL_MAX = 60 * 60;
	const RETRY = [3, 5, 10, 20, 40, 60];

	const id = () =>
		Array.from(crypto.getRandomValues(new Uint8Array(8)), (b) => b.toString(16).padStart(2, "0")).join("");

	// --- storage on the device ----------------------------------------------
	const done = (request) =>
		new Promise((resolve, reject) => {
			request.onsuccess = () => resolve(request.result);
			request.onerror = () => reject(request.error);
		});
	let opening = null;
	const open = () =>
		(opening ||= (async () => {
			const request = indexedDB.open("desk_dictation", 1);
			request.onupgradeneeded = () => {
				request.result.createObjectStore("pieces", { keyPath: "id" });
				request.result.createObjectStore("parts", { keyPath: ["piece", "n"] });
			};
			return done(request);
		})());
	async function store(name, mode, work) {
		const tx = (await open()).transaction(name, mode);
		const finished = new Promise((resolve, reject) => {
			tx.oncomplete = resolve;
			tx.onerror = tx.onabort = () => reject(tx.error);
		});
		const result = work(...name.map((n) => tx.objectStore(n)));
		await finished;
		return result;
	}
	const all_parts = (piece) => IDBKeyRange.bound([piece, 0], [piece, Infinity]);

	// options: user, transcribe(blob) -> text, on_text(text, draft), on_change(reason)
	window.__dd_recorder = (options) => {
		const { user, transcribe, on_text, on_change } = options;
		const session = id();
		const queue = []; // finished pieces, oldest first
		const shelf = []; // pieces the speech server cannot read
		const state = { starting: false, recording: false, seconds: 0, quiet: 0, error: "", note: "", on_device: true };
		let live = null; // { stream, context, recorder, piece, ... } while the microphone is on
		let working = false;
		let timer = null;
		let failures = 0;

		async function keep(work) {
			try {
				await work();
			} catch {
				// No room or no access: it stays in memory, and leaving the page then warns.
				state.on_device = false;
			}
		}
		const forget = (piece) =>
			keep(() => store(["pieces", "parts"], "readwrite", (pieces, parts) => {
				pieces.delete(piece.id);
				parts.delete(all_parts(piece.id));
			}));

		// --- turning pieces into text -----------------------------------------
		async function work() {
			if (working) return;
			clearTimeout(timer);
			working = true;
			while (queue.length) {
				const piece = queue[0];
				on_change();
				let text = "";
				try {
					if (piece.parts.length) text = await transcribe(new Blob(piece.parts, { type: piece.type }));
				} catch (error) {
					if (queue[0] !== piece) continue; // cleared meanwhile
					if (error.unreadable) {
						shelf.push(queue.shift());
						continue;
					}
					state.error = error.message;
					timer = setTimeout(work, RETRY[Math.min(failures++, RETRY.length - 1)] * 1000);
					break;
				}
				state.error = "";
				failures = 0;
				if (queue[0] !== piece) continue;
				if (text) on_text(text, piece.draft);
				queue.shift();
				await forget(piece);
				// Noise can hide silence from the level meter. Pieces without words cannot.
				if (live && piece.session === session) {
					live.wordless = text ? 0 : live.wordless + piece.seconds;
					if (live.wordless >= SILENCE) stop("silence");
				}
			}
			working = false;
			on_change();
		}

		// --- recording ----------------------------------------------------------
		function new_piece(draft) {
			const { stream } = live;
			const type = TYPES.find((t) => MediaRecorder.isTypeSupported(t));
			const recorder = new MediaRecorder(stream, { ...(type && { mimeType: type }), audioBitsPerSecond: 48000 });
			const piece = {
				id: id(), user, session, draft, at: Date.now(), type: recorder.mimeType || type || "audio/webm", parts: [], seconds: 0,
			};
			const saved = keep(() => store(["pieces"], "readwrite", (pieces) => {
				const { parts, ...row } = piece;
				pieces.put(row);
			}));
			recorder.ondataavailable = ({ data }) => {
				if (!data.size) return;
				const n = piece.parts.push(data);
				saved.then(() => !piece.cleared && keep(() => store(["parts"], "readwrite", (parts) => parts.put({ piece: piece.id, n, data }))));
			};
			recorder.onstop = () => {
				piece.seconds = (Date.now() - piece.at) / 1000;
				if (piece.parts.length && !piece.cleared) queue.push(piece);
				else forget(piece);
				if (live?.ending === piece) finish();
				work();
			};
			recorder.start(1000);
			return { recorder, piece };
		}

		function level() {
			const { analyser, samples, context } = live;
			if (context.state !== "running") return null;
			analyser.getFloatTimeDomainData(samples);
			let sum = 0;
			for (const s of samples) sum += s * s;
			return Math.max(-80, 10 * Math.log10(sum / samples.length + 1e-12));
		}

		function watch() {
			if (!live || live.ending) return;
			const now = Date.now();
			const loud = level();
			if (loud === null) live.heard = now; // cannot tell, so do not cut or stop
			else {
				// The floor follows background noise: down at once, up slowly.
				live.floor = Math.min(live.floor + 0.02, loud);
				if (loud > Math.max(live.floor + 9, -58)) live.heard = now;
			}
			const quiet = (now - live.heard) / 1000;
			const piece_seconds = (now - live.piece.at) / 1000;
			const seconds = Math.floor((now - live.started) / 1000);
			const show = quiet > 30 ? Math.max(0, Math.ceil(SILENCE - quiet)) : 0;
			if (seconds !== state.seconds || show !== state.quiet) {
				Object.assign(state, { seconds, quiet: show });
				on_change();
			}
			if (quiet >= SILENCE) return stop("silence");
			if (seconds >= TOTAL_MAX) return stop("long");
			if ((piece_seconds >= PIECE_SECONDS && quiet >= PAUSE) || piece_seconds >= PIECE_MAX) {
				const old = live.recorder;
				Object.assign(live, new_piece(live.piece.draft)); // the next one starts first, so there is no gap
				if (old.state !== "inactive") old.stop();
			}
		}

		const stay_awake = async () => {
			try {
				if (live && document.visibilityState === "visible") live.lock = await navigator.wakeLock?.request("screen");
			} catch { /* battery saver: recording goes on */ }
		};
		document.addEventListener("visibilitychange", stay_awake);

		async function start(draft) {
			if (live || state.starting) return;
			Object.assign(state, { starting: true, note: "" });
			on_change();
			let stream;
			try {
				stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
				const context = new AudioContext();
				const analyser = context.createAnalyser();
				analyser.fftSize = 2048;
				context.createMediaStreamSource(stream).connect(analyser);
				context.resume();
				const now = Date.now();
				live = { stream, context, analyser, samples: new Float32Array(2048), floor: -50, heard: now, started: now, wordless: 0 };
				Object.assign(live, new_piece(draft));
				// The system can take the microphone away (a call, for example).
				stream.getTracks().forEach((track) => (track.onended = () => stop("taken")));
				live.tick = setInterval(watch, 100);
				Object.assign(state, { recording: true, seconds: 0, quiet: 0 });
				stay_awake();
			} catch (error) {
				stream?.getTracks().forEach((track) => track.stop());
				if (live) live.context.close();
				live = null;
				state.note = error.name === "NotAllowedError" ? "refused" : "unavailable";
			}
			state.starting = false;
			on_change();
		}

		function stop(why = "") {
			if (!live || live.ending) return;
			live.ending = live.piece;
			clearInterval(live.tick);
			state.note = why;
			if (live.recorder.state !== "inactive") live.recorder.stop();
			else finish();
		}

		function finish() {
			live.stream.getTracks().forEach((track) => track.stop());
			live.context.close();
			live.lock?.release?.();
			live = null;
			Object.assign(state, { recording: false, quiet: 0 });
			on_change("stopped");
		}

		// --- what a reload or crash left behind ---------------------------------
		async function recover() {
			// The lock is held while a page is open, so one page never takes another's recordings.
			if (!navigator.locks || !window.indexedDB) return;
			navigator.locks.request(`desk_dictation:${session}`, () => new Promise(() => {}));
			await keep(async () => {
				const request = await store(["pieces"], "readonly", (pieces) => pieces.getAll());
				const rows = request.result.filter((p) => p.user === user && p.session !== session).sort((a, b) => a.at - b.at);
				const sessions = [...new Set(rows.map((p) => p.session))];
				for (const other of sessions) {
					navigator.locks.request(`desk_dictation:${other}`, { ifAvailable: true }, async (lock) => {
						if (!lock) return;
						for (const piece of rows.filter((p) => p.session === other)) {
							const found = await store(["parts"], "readonly", (parts) => parts.getAll(all_parts(piece.id)));
							queue.push({ ...piece, parts: found.result.map((p) => p.data) });
						}
						work();
						await new Promise(() => {}); // ours now
					});
				}
			});
		}

		window.addEventListener("online", work);
		return {
			state,
			start,
			stop,
			recover,
			waiting: (draft) => [...queue, ...shelf].filter((p) => p.draft === draft).length,
			unreadable: (draft) => shelf.filter((p) => p.draft === draft).length,
			unsafe: () => Boolean(live) || (!state.on_device && queue.length > 0),
			retry() {
				queue.push(...shelf.splice(0));
				work();
			},
			// Where the recording's text goes, if the user moves on while it runs.
			clear(draft) {
				for (const list of [queue, shelf]) {
					for (let i = list.length - 1; i >= 0; i--) {
						if (list[i].draft !== draft) continue;
						const [piece] = list.splice(i, 1);
						piece.cleared = true;
						forget(piece);
					}
				}
				state.error = "";
				on_change();
			},
		};
	};
})();
