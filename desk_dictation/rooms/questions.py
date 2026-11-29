"""Room types and their topics: the reminders shown while dictating. Edited in place, kept on the site."""

import json

import frappe
from frappe import _
from frappe.utils import cint, strip_html

MAX_QUESTIONS = 200


def rows(template: str) -> list[dict]:
	return frappe.get_all(
		"Room Question", {"template": template}, ["name", "section", "label", "choices"], order_by="position, creation"
	)


@frappe.whitelist()
def get_all():
	"""Every room type with its topics, in order."""
	frappe.has_permission("Room Template", "read", throw=True)
	templates = frappe.get_all(
		"Room Template", {"disabled": 0}, ["name", "title", "revision"], order_by="position, creation"
	)
	for template in templates:
		sections = template["sections"] = []
		for row in rows(template.name):
			if not sections or sections[-1]["section"] != row.section:
				sections.append({"section": row.section, "questions": []})
			sections[-1]["questions"].append({"name": row.name, "label": row.label})
	return {"templates": templates, "can_edit": bool(frappe.has_permission("Room Question", "write"))}


@frappe.whitelist(methods=["POST"])
def save(template: str, revision: int, sections: str):
	"""Replace a room type's topics with the edited list. Normal permissions apply."""
	doc = frappe.get_doc("Room Template", template, for_update=True)
	if cint(revision) != cint(doc.revision):
		frappe.throw(_("These topics changed somewhere else. Reopen them and try again."), frappe.TimestampMismatchError)
	frappe.has_permission("Room Question", "write", throw=True)
	wanted = []
	for section in json.loads(sections):
		title = strip_html(str(section.get("section") or "")).strip()[:140]
		for question in section.get("questions") or []:
			if label := strip_html(str(question.get("label") or "")).strip()[:140]:
				wanted.append((question.get("name"), title or _("Other"), label))
	if len(wanted) > MAX_QUESTIONS:
		frappe.throw(_("A room can have at most {0} topics").format(MAX_QUESTIONS))
	existing = {row.name for row in rows(template)}
	kept = set()
	for position, (name, section, label) in enumerate(wanted, 1):
		values = {"section": section, "label": label, "position": position}
		if name in existing and name not in kept:
			question = frappe.get_doc("Room Question", name)
			question.update(values)
			question.save()
		else:
			question = frappe.get_doc({"doctype": "Room Question", "template": template, **values}).insert()
		kept.add(question.name)
	# Rooms already dictated keep their own copy of the topics.
	for name in existing - kept:
		frappe.delete_doc("Room Question", name)
	doc.revision = cint(doc.revision) + 1
	doc.save()
	return get_all()
