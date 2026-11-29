"""Deletes what was said after a while. The ERPNext records made from it stay."""

import frappe
from frappe.utils import add_months, now_datetime

KEEP_MONTHS = 3
# Still listed in My Tasks, so the words may be the only copy.
WAITING = ("Queued", "Processing", "Needs Input", "Needs Review", "Failed", "Not Available")


def clear_old_text():
	"""Daily. Text behind anything unfinished is kept until that is finished or dismissed."""
	old = {"creation": ("<", add_months(now_datetime(), -KEEP_MONTHS))}
	open_quotes = frappe.get_all("Quote Draft", {"status": "Open"}, ["name", "dictation", "dictation_task"])
	quotes = {q.name for q in open_quotes}
	keep = {q.dictation for q in open_quotes}
	rooms = []
	for room in frappe.get_all("Room Walkthrough", fields=["name", "status", "dictation", "quote_draft", "creation"]):
		if room.status == "Open" or room.quote_draft in quotes:
			keep.add(room.dictation)
			rooms.append(room.name)
	tasks = frappe.get_all("Dictation Task", fields=["name", "dictation", "status", "room", "quote_draft"])
	for task in tasks:
		if task.status in WAITING or task.room in rooms or task.quote_draft in quotes:
			keep.add(task.dictation)
	has_task = {t.dictation for t in tasks}
	for name in frappe.get_all("Dictation", {**old, "text": ("!=", "")}, pluck="name"):
		# Without a task nothing was made from it yet.
		if name in keep or name not in has_task:
			continue
		frappe.db.set_value("Dictation", name, "text", "", update_modified=False)
		for task in (t.name for t in tasks if t.dictation == name):
			blank = {"input": None, "conversation": None, "result": None, "question": None}
			frappe.db.set_value("Dictation Task", task, blank, update_modified=False)
	for name in frappe.get_all("Room Walkthrough", {**old, "name": ("not in", rooms or [""]), "said": ("!=", "")}, pluck="name"):
		frappe.db.set_value("Room Walkthrough", name, {"said": "", "before_edit": None}, update_modified=False)
