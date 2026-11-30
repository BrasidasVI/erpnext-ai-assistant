frappe.ui.form.on("Store Receipt", {
	async refresh(frm) {
		const call = async (method, done) => {
			if (frm.is_dirty()) await frm.save();
			const { message } = await frappe.call({ method: `desk_dictation.receipts.${method}`, type: "POST", freeze: true, args: { name: frm.doc.name } });
			await frm.reload_doc();
			done?.(message);
		};
		const open = !["Confirmed", "Discarded"].includes(frm.doc.status) && !frm.is_new();
		frm.set_intro("");
		if (frm.doc.status === "Reading") frm.set_intro(__("Being read. Come back in a minute."), "blue");
		if (frm.doc.status === "Needs Review") {
			frm.set_intro(__("Check the lines against the receipt under Attachments, then confirm. Prices are saved as what was paid."), "blue");
			frm.add_custom_button(__("Confirm"), () => call("confirm", (result) => {
				frappe.show_alert({ message: result.expense ? __("Prices saved, and draft expense {0}", [result.expense]) : __("Prices saved"), indicator: "green" });
				if (result.problem) frappe.msgprint({ title: __("Expense"), message: frappe.utils.escape_html(result.problem), indicator: "orange" });
			})).addClass("btn-primary");
		}
		if (open && frm.doc.status !== "Reading") {
			frm.add_custom_button(__("Read again"), () => call("read_again"));
			frm.add_custom_button(__("Discard"), () => frappe.confirm(__("Discard this receipt?"), () => call("discard")));
		}
		if (!["Needs Review", "Confirmed"].includes(frm.doc.status)) return;
		const { message: rows } = await frappe.call({ method: "desk_dictation.receipts.what_changes", type: "GET", args: { name: frm.doc.name } });
		if (!rows.length) return;
		const esc = frappe.utils.escape_html;
		const list = rows.map((r) => `<li>${esc(r.line)}: ${__("paid {0}", [format_currency(r.paid)])}. <a href="${frappe.utils.get_form_link(...r.link)}">${esc(r.what)}</a>: ${format_currency(r.price)}</li>`);
		frm.dashboard.add_section(`<ul>${list.join("")}</ul>`, __("Different from"));
		frm.dashboard.show();
	},
});
