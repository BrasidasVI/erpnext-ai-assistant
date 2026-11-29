frappe.ui.form.on("Dictation Task", {
	async refresh(frm) {
		const { message } = await frappe.call({
			method: "desk_dictation.api.task_status", type: "GET", args: { dictation: frm.doc.dictation },
		});
		message.drafts.forEach((name, i) =>
			frm.add_custom_button(message.drafts.length > 1 ? __("Review {0}", [i + 1]) : __("Review"), () =>
				frappe.set_route("quote-review", name)
			)
		);
	},
});
