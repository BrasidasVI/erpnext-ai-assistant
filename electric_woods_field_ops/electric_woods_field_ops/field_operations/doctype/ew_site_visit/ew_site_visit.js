frappe.ui.form.on("EW Site Visit", {
	async refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Add room"), () => frappe.new_doc("EW Field Checklist",{visit:frm.doc.name}));
		frm.add_custom_button(__("Save package revision"), () => frappe.new_doc("EW Visit Package",{visit:frm.doc.name}));
		const rooms = await frappe.db.get_list("EW Field Checklist",{filters:{visit:frm.doc.name},fields:["name","room_name","status"],limit:0});
		const wrap = frm.fields_dict.rooms.$wrapper.empty();
		for (const room of rooms) $("<a>").addClass("btn btn-default").css("min-height","44px").text(room.room_name+" · "+room.status)
			.attr("href",frappe.utils.get_form_link("EW Field Checklist",room.name)).appendTo(wrap);
	}
});
