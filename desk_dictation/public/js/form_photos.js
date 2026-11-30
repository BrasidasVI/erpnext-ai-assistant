// Add photos to a saved record straight from the camera or gallery. They are ordinary attachments.
for (const doctype of ["Lead", "Opportunity", "Customer", "Quotation", "Project"]) {
	frappe.ui.form.on(doctype, {
		refresh(frm) {
			// This file is loaded with each of these forms, so the button may be there already.
			const label = __("Add photos");
			if (frm.is_new() || !frm.has_perm("write") || frm.custom_buttons[label]) return;
			frm.add_custom_button(label, async () => {
				const files = await window.__dd_photos.pick();
				if (!files.length) return;
				frappe.show_alert(__("Uploading {0} photo(s)…", [files.length]));
				let added = 0;
				for (const file of files) {
					try {
						const doc = await window.__dd_photos.upload(file, { doctype: frm.doctype, docname: frm.docname });
						frm.attachments.attachment_uploaded(doc);
						added += 1;
					} catch (error) {
						const esc = frappe.utils.escape_html;
						frappe.msgprint({ title: __("{0} was not added", [esc(file.name)]), message: esc(error.message), indicator: "red" });
					}
				}
				if (added) frappe.show_alert({ message: __("{0} photo(s) added", [added]), indicator: "green" });
			});
		},
	});
}
