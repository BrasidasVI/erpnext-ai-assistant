frappe.ui.form.on("EW Checklist Template", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Create revised draft"), async () => {
			await frappe.model.with_doctype(frm.doctype);
			const copy = frappe.model.copy_doc(frm.doc);
			copy.previous_version = frm.doc.name;
			copy.state = "Draft";
			frappe.set_route("Form",copy.doctype,copy.name);
		});
	}
});

frappe.ui.form.on("EW Checklist Template", {
	refresh(frm) {
		if (frm.doc.state !== "Draft" || !frm.perm[0]?.write) return;
		const names = [...new Set((frm.doc.questions || []).map(q=>q.section).filter(Boolean))];
		if (!names.length) return;
		frm.add_custom_button(__("Organize sections"), () => frappe.prompt([
			{fieldname:"section",label:__("Section"),fieldtype:"Select",options:names,reqd:1},
			{fieldname:"action",label:__("Action"),fieldtype:"Select",options:"Move up\nMove down\nRename\nRemove",reqd:1},
			{fieldname:"new_name",label:__("New section name"),fieldtype:"Data",depends_on:"eval:doc.action === 'Rename'",mandatory_depends_on:"eval:doc.action === 'Rename'"}
		], ({section,action,new_name}) => {
			const rows = frm.doc.questions;
			const i = names.indexOf(section);
			if (action === "Rename") {
				for (const row of rows.filter(q=>q.section===section)) row.section=new_name;
			} else if (action === "Remove") {
				for (const row of [...rows].filter(q=>q.section===section)) frappe.model.clear_doc(row.doctype,row.name);
			} else {
				const dest = i + (action==="Move up" ? -1 : 1);
				if (dest < 0 || dest >= names.length) return;
				[names[i],names[dest]] = [names[dest],names[i]];
				rows.sort((a,b)=>names.indexOf(a.section)-names.indexOf(b.section));
			}
			frm.doc.questions.forEach((row,i)=>row.idx=i+1);
			frm.refresh_field("questions"); frm.dirty();
		},__("Organize sections")));
	}
});
