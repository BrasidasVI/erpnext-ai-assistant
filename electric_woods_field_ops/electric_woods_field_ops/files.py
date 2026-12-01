import frappe
from electric_woods_field_ops.validation import FINAL, fail


def guard(doc, method):
	old = doc.get_doc_before_save()
	for record in [old, doc]:
		if not record or record.attached_to_doctype not in {"EW Site Visit", "EW Field Checklist"}:
			continue
		if not doc.is_private or doc.is_remote_file:
			fail("Field files must be private local attachments.")
		parent = frappe.get_doc(record.attached_to_doctype, record.attached_to_name)
		parent.check_permission("write")
		if old and (old.attached_to_name, old.attached_to_doctype, old.file_url) != (doc.attached_to_name, doc.attached_to_doctype, doc.file_url):
			fail("Field attachments cannot be moved or renamed.")
		if parent.get("status") in FINAL:
			fail("Completed checklist files are locked.")
		if method != "before_insert" and frappe.db.sql(
			"select name from `tabEW Visit Package` where find_in_set(%s, replace(file_refs, char(10), ',')) limit 1",
			(doc.name,),
		):
			fail("This attachment is preserved in a package revision.")
