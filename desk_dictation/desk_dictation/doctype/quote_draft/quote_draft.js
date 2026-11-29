frappe.ui.form.on("Quote Draft", {
	refresh(frm) {
		frm.add_custom_button(__("Review"), () => frappe.set_route("quote-review", frm.doc.name));
	},
});
