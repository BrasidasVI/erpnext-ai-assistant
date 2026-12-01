import frappe
from .validation import FINAL, fail


@frappe.whitelist(methods=["POST"])
def revise(name):
	old = frappe.get_doc("EW Field Checklist", name)
	old.check_permission("write")
	if old.status not in FINAL:
		fail("Complete this checklist before starting a revision.")
	frappe.db.get_value(old.doctype, old.name, "name", for_update=True)
	if frappe.db.exists(old.doctype, {"revises":old.name}):
		fail("This checklist already has a revision.")
	doc = frappe.copy_doc(old)
	known = {r.file_url for r in doc.attachments}
	for url in frappe.get_all("File", filters=dict(attached_to_doctype=old.doctype, attached_to_name=old.name, is_private=1), pluck="file_url"):
		if url not in known:
			doc.append("attachments", {"file_url": url})
	doc.revises = old.name
	doc.status = "In Progress"
	doc.insert()
	return doc.name
