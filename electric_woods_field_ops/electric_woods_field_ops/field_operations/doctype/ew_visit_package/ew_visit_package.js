frappe.ui.form.on("EW Visit Package", {
	refresh(frm) {
		if (frm.is_new()) return;
		function download(format, checklist) {
			const args = new URLSearchParams({name:frm.doc.name,format});
			if (checklist) args.set("checklist",checklist);
			window.open("/api/method/electric_woods_field_ops.packages.export_package?"+args,"_blank","noopener");
		}
		for (const format of ["pdf","json","csv"]) frm.add_custom_button(format.toUpperCase(),()=>download(format));
		const rooms = JSON.parse(frm.doc.payload).visit.rooms;
		if (rooms.length) frm.add_custom_button(__("Room PDF"),()=>frappe.prompt([{fieldname:"room",label:__("Room"),fieldtype:"Select",reqd:1,
			options:rooms.map(r=>({label:r.room_name,value:r.checklist_id}))}],v=>download("pdf",v.room),__("Room PDF")));
	}
});
