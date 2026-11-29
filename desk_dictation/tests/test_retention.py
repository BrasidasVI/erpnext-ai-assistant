import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, add_months, now_datetime

from desk_dictation.retention import clear_old_text


class TestRetention(IntegrationTestCase):
	def make(self, status, days=1, **task):
		"""A dictation with one task, this many days past the limit."""
		dictation = frappe.get_doc({"doctype": "Dictation", "text": "said", "status": "Sent"}).insert()
		values = {"dictation": dictation.name, "status": status, "input": "said", "result": "{}", **task}
		row = frappe.get_doc({"doctype": "Dictation Task", **values}).insert() if status else None
		self.age("Dictation", dictation.name, days)
		return dictation.name, row and row.name

	def age(self, doctype, name, days=1):
		when = add_days(add_months(now_datetime(), -3), -days)
		frappe.db.set_value(doctype, name, "creation", when, update_modified=False)

	def text(self, name):
		return frappe.db.get_value("Dictation", name, "text")

	def quote(self, status, **values):
		return frappe.get_doc({"doctype": "Quote Draft", "status": status, "title": "Kept", "contact_name": "Kept", **values}).insert()

	def test_old_finished_text_is_cleared(self):
		done, task = self.make("Done")
		discarded, _task = self.make("Discarded")
		quote = self.quote("Confirmed", dictation=done)
		room = frappe.get_doc({"doctype": "Room Walkthrough", "status": "Confirmed", "title": "R", "said": "said", "answers": "[]",
			"quote_draft": quote.name}).insert()
		self.age("Room Walkthrough", room.name)
		clear_old_text()
		self.assertEqual([self.text(done), self.text(discarded)], ["", ""])
		self.assertEqual(frappe.db.get_value("Dictation Task", task, ["input", "result", "status"]), (None, None, "Done"))
		self.assertEqual(frappe.db.get_value("Room Walkthrough", room.name, ["said", "answers"]), ("", "[]"))
		self.assertEqual(frappe.db.get_value("Quote Draft", quote.name, "contact_name"), "Kept")

	def test_recent_and_unfinished_text_is_kept(self):
		recent, _task = self.make("Done", days=-2)
		waiting = [self.make(s)[0] for s in ("Queued", "Needs Input", "Needs Review", "Failed", "Not Available")]
		no_task, _none = self.make(None)
		in_quote, _task = self.make("Done")
		quote = self.quote("Open", dictation=in_quote)
		edit, _task = self.make("Done", quote_draft=quote.name)
		in_room, _task = self.make("Done")
		room = frappe.get_doc({"doctype": "Room Walkthrough", "status": "Confirmed", "title": "R", "said": "said",
			"dictation": in_room, "quote_draft": quote.name}).insert()
		self.age("Room Walkthrough", room.name)
		clear_old_text()
		for name in (recent, *waiting, no_task, in_quote, edit, in_room):
			self.assertEqual(self.text(name), "said")
		self.assertEqual(frappe.db.get_value("Room Walkthrough", room.name, "said"), "said")
