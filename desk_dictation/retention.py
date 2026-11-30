"""Deletes what was said once its review is finished. The reviewed records stay."""

import frappe

# Still listed in My Tasks, so the words may be the only copy.
WAITING = ("Queued", "Processing", "Needs Input", "Needs Review", "Failed", "Not Available")


def clear_finished():
	"""Runs after each confirm, discard or dismiss, and daily in case one was missed."""
	for name in frappe.get_all("Room Walkthrough", {"status": ("!=", "Open"), "said": ("!=", "")}, pluck="name"):
		frappe.db.set_value("Room Walkthrough", name, {"said": "", "before_edit": None}, update_modified=False)
	names = frappe.get_all("Dictation", {"text": ("!=", "")}, pluck="name")
	if not names:
		return
	open_rooms = set(frappe.get_all("Room Walkthrough", {"status": "Open"}, pluck="name"))
	open_quotes = set(frappe.get_all("Quote Draft", {"status": "Open"}, pluck="name"))
	made = {"dictation": ("in", names)}
	tasks = frappe.get_all("Dictation Task", made, ["name", "dictation", "kind", "status", "room", "quote_draft"])
	quotes = frappe.get_all("Quote Draft", made, ["name", "dictation"])
	rooms = frappe.get_all("Room Walkthrough", made, ["name", "dictation"])
	keep = {q.dictation for q in quotes if q.name in open_quotes} | {r.dictation for r in rooms if r.name in open_rooms}
	# Scope and Price tasks work from the reviewed room or lines, not from what was said.
	for task in tasks:
		if task.kind not in ("Scope", "Price") and (task.status in WAITING or task.room in open_rooms or task.quote_draft in open_quotes):
			keep.add(task.dictation)
	worked_on = {row.dictation for row in [*tasks, *rooms]}  # otherwise nothing was made from it yet
	for name in names:
		if name not in worked_on or name in keep:
			continue
		frappe.db.set_value("Dictation", name, "text", "", update_modified=False)
		for task in tasks:
			if task.dictation == name and task.status not in WAITING:
				blank = {"input": None, "conversation": None, "result": None, "question": None}
				frappe.db.set_value("Dictation Task", task.name, blank, update_modified=False)
