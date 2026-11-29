// Also checked on the server: files.before_submit_quotation.
frappe.ui.form.on("Quotation", {
	async before_submit(frm) {
		const { message: lines } = await frappe.call({
			method: "desk_dictation.files.unpriced_lines", type: "GET", args: { name: frm.doc.name },
		});
		if (!lines.length) return;
		if (!(await window.__dd_files.ask_unpriced(lines, __("Submit anyway")))) {
			frappe.validated = false;
			return;
		}
		await frappe.call({
			method: "desk_dictation.files.submit_unpriced", type: "POST", args: { name: frm.doc.name, lines: JSON.stringify(lines) },
		});
	},
});
