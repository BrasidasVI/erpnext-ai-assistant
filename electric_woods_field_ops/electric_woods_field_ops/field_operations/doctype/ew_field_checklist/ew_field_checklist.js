frappe.ui.form.on("EW Field Checklist", {
	setup(frm) {
		frm.set_query("related_room", () => ({ filters: { visit: frm.doc.visit } }));
		frm.set_query("template", () => ({ filters: { state: "Active" } }));
	},
	refresh(frm) {
		const locked = ["Completed", "Reviewed"].includes(frm.doc.status) && !frm.is_dirty();
		if (!frm.is_new()) frm.add_custom_button(__("Add related checklist"), () => frappe.new_doc(frm.doctype, {visit:frm.doc.visit, related_room:frm.doc.name, room_name:frm.doc.room_name}));
		if (locked) frm.add_custom_button(__("Revise checklist"), async () => {
			const r = await frappe.call("electric_woods_field_ops.revisions.revise", {name:frm.doc.name});
			frappe.set_route("Form",frm.doctype,r.message);
		});
		frm.toggle_enable(["visit", "template", "revises", "related_room"], frm.is_new());
		frm.toggle_enable(["room_name", "responsible", "outstanding", "attachments", "measurements"], !locked);
		for (const field of ["measurements", "attachments"]) frm.toggle_display(field, false);
		const root = frm.fields_dict.capture.$wrapper[0];
		const openSections = new Set([...root.querySelectorAll("details[open] summary")].map(e => e.textContent));
		root.replaceChildren();
		if (frm.is_new()) {
			root.textContent = __("Save the room to open its checklist.");
			return;
		}
		const el = (tag, parent, label) => {
			const e = document.createElement(tag);
			parent.append(e);
			if (label !== undefined) e.textContent = label;
			return e;
		};
		const style = el("style", root);
		style.textContent = ".ew-capture summary,.ew-capture label,.ew-capture button,.ew-capture select,.ew-capture input:not([type=checkbox]),.ew-capture textarea{min-height:44px}.ew-capture label,.ew-capture summary{display:flex;align-items:center;gap:8px}.ew-capture details{padding:8px;border-bottom:1px solid var(--border-color)}.ew-capture button{margin:4px}.ew-capture figure{margin:8px 0}.ew-capture img{max-width:100%;max-height:180px}";
		const panel = el("div", root);
		panel.className = "ew-capture";
		const progress = el("p", panel);
		const questions = JSON.parse(frm.doc.snapshot);
		const answers = JSON.parse(frm.doc.answers || "{}");
		const sections = new Map(), rows = new Map();
		function section(title) {
			if (!sections.has(title)) {
				const block = el("details", panel);
				el("summary", block, title);
				block.open = openSections.size ? openSections.has(title) : sections.size === 0;
				sections.set(title, block);
			}
			return sections.get(title);
		}
		function update() {
			let count = 0, total = 0;
			const shown = new Set();
			for (const q of questions) {
				const parent = answers[q.depends_id];
				const visible = !q.depends_id || (shown.has(q.depends_id) && (Array.isArray(parent) ? parent.includes(q.depends_value) : parent === q.depends_value));
				rows.get(q.question_id).hidden = !visible;
				if (visible) {
					shown.add(q.question_id);
					total++;
					const v = answers[q.question_id];
					if ((v != null && v !== "" && (!Array.isArray(v) || v.length)) || [...(frm.doc.measurements||[]), ...(frm.doc.attachments||[])].some(r => r.question_id === q.question_id)) count++;
				}
			}
			progress.textContent = __("{0} of {1} visible questions answered", [count,total]);
		}
		function save(key,value) {
			answers[key] = value;
			frm.set_value("answers", JSON.stringify(answers));
			if (frm.doc.status === "Not Started") frm.set_value("status", "In Progress");
			update();
		}
		for (const q of questions) {
			const key = q.question_id, kind = q.kind;
			const wrap = el("div", section(q.section));
			rows.set(key, wrap);
			const label = el("label", wrap, q.wording + (q.mandatory ? " *" : ""));
			if (q.guidance) el("p", wrap, q.guidance);
			const opts = (q.choices || "").split("\n").filter(Boolean);
			if (kind === "Measurement") {
				for (const m of (frm.doc.measurements || []).filter(r => r.question_id === key))
					el("p", wrap, [m.feature, m.dimension, m.amount, m.unit, m.source].join(" · "));
				if (!locked) button(wrap, "Add reading", () => editReading(null, q));
				continue;
			}
			if (kind === "Photograph") {
				for (const f of (frm.doc.attachments || []).filter(r => r.question_id === key)) {
					el("p", wrap, f.caption || f.file_url.split("/").pop());
					markupButton(wrap, f);
				}
				if (!locked) button(wrap, "Attach photograph", () => addPhoto(key));
				continue;
			}
			if (kind === "Multiple selection") {
				for (const option of opts) {
					const row = el("label", wrap);
					const input = el("input", row);
					input.type = "checkbox";
					input.disabled = locked;
					input.checked = (answers[key] || []).includes(option);
					row.append(option);
					input.onchange = () => save(key, opts.filter((_,i) => wrap.querySelectorAll("input")[i].checked));
				}
				continue;
			}
			let input;
			if (["Checkbox","Dropdown","Single selection","Yes / No / NA / Unknown"].includes(kind)) {
				input = el("select", wrap);
				const list = kind === "Checkbox" ? ["Yes","No"] : kind === "Yes / No / NA / Unknown" ? ["Yes","No","Not Applicable","Unknown"] : opts;
				input.add(new Option(__("Unanswered"), ""));
				list.forEach(v => input.add(new Option(__(v),v)));
				input.value = kind === "Checkbox" && typeof answers[key] === "boolean" ? (answers[key] ? "Yes":"No") : answers[key] ?? "";
			} else {
				input = el(kind === "Long text" ? "textarea":"input", wrap);
				if (kind === "Date") input.type = "date";
				input.value = answers[key] ?? "";
			}
			input.id = "ew-" + key;
			label.htmlFor = input.id;
			input.className = "form-control";
			input.disabled = locked;
			input.oninput = () => save(key, kind === "Checkbox" && input.value ? input.value === "Yes" : input.value || null);
		}
		function button(parent, title, run) {
			const b = el("button", parent, __(title));
			b.type = "button"; b.className = "btn btn-default"; b.onclick = run;
		}
		function linkField(kind) {
			const linked = questions.filter(q => q.kind === kind);
			return {fieldname:"question_id", label:__("Related question"), fieldtype:"Select",
				options:[{label:__("None"),value:""},...linked.map(q=>({label:q.wording,value:q.question_id}))]};
		}
		function append(table, data) {
			frm.add_child(table,data);
			frm.dirty();
			frm.trigger("refresh");
		}
		function remove(table, row) {
			frappe.model.clear_doc(row.doctype,row.name);
			frm.dirty();
			frm.trigger("refresh");
		}
		const readings = section(__("Measurements"));
		for (const m of frm.doc.measurements || []) {
			const row = el("p", readings, [m.feature,m.dimension,m.amount,m.unit,m.source,m.category].join(" · "));
			if (!locked) button(row,"Edit reading",()=>editReading(m));
			if (!locked) button(row,"Remove reading",()=>remove("measurements",m));
		}
		function editReading(m, question) {
			const fields = [
			{fieldname:"feature",label:__("Wall, opening or feature"),fieldtype:"Data",reqd:1},
			{fieldname:"dimension",label:__("Dimension"),fieldtype:"Data",reqd:1},
			{fieldname:"amount",label:__("Reading (for example 7 3/8)"),fieldtype:"Data",reqd:1},
			{fieldname:"unit",label:__("Unit"),fieldtype:"Select",options:"\nft\nin\nmm\ncm\nm",reqd:1},
			{fieldname:"category",label:__("Condition"),fieldtype:"Select",options:"\nExisting Conditions\nProposed Conditions",reqd:1},
			{fieldname:"source",label:__("Source"),fieldtype:"Select",options:"\nMeasured\nClient-provided\nApproximate\nUnverified",reqd:1},
			linkField("Measurement")
		 ];
			const defaults = m || {question_id: question?.question_id, category:
				["Existing Conditions", "Proposed Conditions"].includes(question?.category) ? question.category : ""};
			for (const field of fields) field.default = defaults[field.fieldname];
			frappe.prompt(fields, values => {
				if (m) {
					Object.assign(m, values);
					frm.dirty(); frm.trigger("refresh");
				} else append("measurements",values);
			}, m ? __("Edit measurement") : __("Add measurement"));
		}
		if (!locked) button(readings, "Add measurement", () => editReading(null));
		function markupButton(parent, file) {
			if (!locked && /\.(jpe?g|png|webp)$/i.test(file.file_url)) {
				button(parent, "Mark up", () => editFieldPhoto(file, marks => {
					file.photo_markup = marks.length ? JSON.stringify(marks) : "";
					frm.dirty();
					frm.trigger("refresh");
				}));
			}
		}
		const photos = section(__("Photographs and documents"));
		for (const f of frm.doc.attachments || []) {
			const fig = el("figure",photos);
			if (/^\/private\/files\//.test(f.file_url)) {
				const a = el("a",fig,f.caption || f.file_url.split("/").pop());
				a.href = f.file_url; a.target="_blank"; a.rel="noopener";
				if (/\.(jpe?g|png|webp)$/i.test(f.file_url)) {
					const img = el("img", fig);
					img.alt = f.caption || __("Site photograph");
					if (f.photo_markup) img.onload = () => {
						const canvas = document.createElement("canvas");
						canvas.style.cssText = "display:block;max-width:100%;max-height:180px;width:auto;height:auto";
						canvas.setAttribute("aria-label", __("Marked-up photograph"));
						drawFieldPhoto(canvas, img, JSON.parse(f.photo_markup));
						img.replaceWith(canvas);
					};
					img.src = f.file_url;
					markupButton(fig, f);
				}
			}
			if (!locked) button(fig,"Remove from checklist",()=>remove("attachments",f));
		}
		function addPhoto(key) {
			frappe.prompt([
			{fieldname:"caption",label:__("Caption"),fieldtype:"Data"},
			{fieldname:"in_report",label:__("Include photograph in report"),fieldtype:"Check"},
			{...linkField("Photograph"), default: key}
		], values => new frappe.ui.FileUploader({doctype:frm.doctype,docname:frm.doc.name,make_attachments_public:false,allow_take_photo:true,allow_web_link:false,allow_google_drive:false,disable_file_browser:true,
			allow_toggle_private:false,allow_multiple:false,on_success:file=>append("attachments",{...values,file_url:file.file_url})}), __("Photograph or document"), __("Choose file"));
		}
		if (!locked) button(photos, "Add photo or document", () => addPhoto(""));
		update();
	}
});

function drawFieldPhoto(canvas, img, marks) {
	const factor = Math.min(1, 1600 / Math.max(img.naturalWidth, img.naturalHeight));
	const w = Math.max(1, Math.round(img.naturalWidth * factor));
	const h = Math.max(1, Math.round(img.naturalHeight * factor));
	if (canvas.width !== w || canvas.height !== h) {
		canvas.width = w;
		canvas.height = h;
	}
	const ctx = canvas.getContext("2d");
	ctx.clearRect(0, 0, w, h);
	ctx.drawImage(img, 0, 0, w, h);
	ctx.lineWidth = Math.max(1, Math.min(w, h) * 0.009);
	ctx.lineJoin = ctx.lineCap = "round";
	ctx.font = Math.max(1, Math.min(w, h) * 0.05) + "px DejaVu Sans, sans-serif";
	ctx.textBaseline = "top";
	for (const mark of marks) {
		ctx.fillStyle = ctx.strokeStyle = mark.color;
		if (mark.tool === "text") {
			ctx.fillText(mark.text, mark.at[0] * w, mark.at[1] * h);
		} else {
			const [first, ...rest] = mark.points;
			ctx.beginPath();
			if (!rest.length) {
				ctx.arc(first[0]*w, first[1]*h, ctx.lineWidth/2, 0, 2*Math.PI);
				ctx.fill();
			} else {
				ctx.moveTo(first[0]*w, first[1]*h);
				for (const [x,y] of rest) ctx.lineTo(x*w, y*h);
				ctx.stroke();
			}
		}
	}
}

async function editFieldPhoto(file, apply) {
	const img = new Image();
	img.src = file.file_url;
	try {
		await img.decode();
	} catch {
		frappe.msgprint(__("This photograph could not be opened."));
		return;
	}
	const marks = JSON.parse(file.photo_markup || "[]");
	const dialog = new frappe.ui.Dialog({
		title: __("Mark up photo"),
		fields: [{fieldname:"editor", fieldtype:"HTML"}],
		primary_action_label: __("Use markup"),
		primary_action() {
			apply(marks);
			dialog.hide();
		}
	});
	const root = dialog.fields_dict.editor.$wrapper[0];
	const toolbar = document.createElement("div");
	toolbar.style.cssText = "display:flex;align-items:center;flex-wrap:wrap;gap:4px";
	root.append(toolbar);
	let tool = "pen", color = "#e53935", pointer = null;
	function control(title, action) {
		const b = document.createElement("button");
		b.type = "button";
		b.className = "btn btn-default";
		b.textContent = __(title);
		b.style.minHeight = b.style.minWidth = "44px";
		b.onclick = action;
		toolbar.append(b);
		return b;
	}
	const pen = control("Pen", () => select("pen"));
	const text = control("Text", () => select("text"));
	const undo = control("Undo", () => { pointer = null; marks.pop(); render(); });
	const palette = document.createElement("div");
	palette.setAttribute("role","group");
	palette.setAttribute("aria-label",__("Mark color"));
	palette.style.cssText = toolbar.style.cssText;
	root.append(palette);
	const swatches = [];
	for (const [name, ink] of Object.entries({Red:"#e53935", Yellow:"#ffd600", Blue:"#00a6ff", White:"#ffffff", Black:"#111111"})) {
		const b = control(name, () => { color = ink; render(); });
		b.title = __(name);
		b.setAttribute("aria-label", b.title);
		b.textContent = "";
		const dot = document.createElement("span");
		dot.style.cssText = "display:inline-block;border:1px solid var(--border-color);border-radius:50%;width:22px;height:22px;vertical-align:middle";
		dot.style.backgroundColor = ink;
		b.append(dot);
		palette.append(b);
		swatches.push([b, ink]);
	}
	const label = document.createElement("input");
	label.className = "form-control";
	label.maxLength = 100;
	label.placeholder = __("Type a label, then tap the photo");
	label.setAttribute("aria-label", __("Photo label"));
	const canvas = document.createElement("canvas");
	canvas.setAttribute("aria-label", __("Photo markup surface"));
	canvas.style.cssText = "display:block;max-width:100%;max-height:52vh;width:auto;height:auto;margin:8px auto;touch-action:none;cursor:crosshair";
	root.append(label, canvas);
	function select(next) {
		tool = next;
		render();
		if (next === "text") label.focus();
	}
	function render() {
		for (const [b, active] of [[pen,tool==="pen"],[text,tool==="text"],...swatches.map(([b,c])=>[b,c===color])]) {
			b.setAttribute("aria-pressed", String(active));
			b.style.outline = active ? "2px solid var(--text-color)" : "";
		}
		undo.disabled = !marks.length;
		label.hidden = tool !== "text";
		drawFieldPhoto(canvas, img, marks);
	}
	function point(e) {
		const r = canvas.getBoundingClientRect();
		return [(e.clientX-r.left)/r.width, (e.clientY-r.top)/r.height]
			.map(n => Math.round(Math.max(0, Math.min(1, n))*10000)/10000);
	}
	canvas.onpointerdown = e => {
		if (pointer !== null || e.button !== 0) return;
		if (marks.length >= 200) return frappe.show_alert(__("This photo has reached 200 marks."));
		const at = point(e);
		if (tool === "text") {
			if (!label.value.trim()) return label.focus();
			marks.push({tool,color,at,text:label.value.trim()});
			label.value = "";
			label.blur();
		} else {
			pointer = e.pointerId;
			canvas.setPointerCapture(pointer);
			marks.push({tool,color,points:[at]});
		}
		render();
	};
	canvas.onpointermove = e => {
		if (pointer !== e.pointerId) return;
		const points = marks.at(-1).points;
		if (points.length < 4000) points.push(point(e));
		drawFieldPhoto(canvas, img, marks);
	};
	canvas.onpointerup = canvas.onpointercancel = canvas.onlostpointercapture = () => { pointer = null; };
	render();
	dialog.show();
}
