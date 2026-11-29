import frappe
from frappe.tests import IntegrationTestCase

from desk_dictation.retention import clear_finished


class TestRetention(IntegrationTestCase):
	def make(self, status, **task):
		dictation = frappe.get_doc({"doctype": "Dictation", "text": "said", "status": "Sent"}).insert()
		values = {"dictation": dictation.name, "status": status, "kind": "Intake", "input": "said", "result": "{}", **task}
		row = frappe.get_doc({"doctype": "Dictation Task", **values}).insert() if status else None
		return dictation.name, row and row.name

	def text(self, name):
		return frappe.db.get_value("Dictation", name, "text")

	def quote(self, status, **values):
		return frappe.get_doc({"doctype": "Quote Draft", "status": status, "title": "Kept", "contact_name": "Kept", **values}).insert()

	def room(self, status, **values):
		return frappe.get_doc(
			{"doctype": "Room Walkthrough", "status": status, "title": "R", "said": "said", "answers": "[]", **values}
		).insert()

	def test_finished_text_is_cleared_and_records_stay(self):
		done, task = self.make("Done")
		discarded, _task = self.make("Discarded")
		quote = self.quote("Confirmed", dictation=done)
		clear_finished()
		self.assertEqual([self.text(done), self.text(discarded)], ["", ""])
		self.assertEqual(frappe.db.get_value("Dictation Task", task, ["input", "result", "status"]), (None, None, "Done"))
		self.assertEqual(frappe.db.get_value("Quote Draft", quote.name, "contact_name"), "Kept")

	def test_confirmed_room_is_cleared_while_its_estimate_is_open(self):
		name, _task = self.make("Done", kind="Room")
		quote = self.quote("Open")
		room = self.room("Confirmed", dictation=name, quote_draft=quote.name)
		scope = frappe.get_doc({"doctype": "Dictation Task", "dictation": name, "kind": "Scope", "status": "Failed",
			"input": "reviewed", "room": room.name, "quote_draft": quote.name}).insert()
		clear_finished()
		self.assertEqual(self.text(name), "")
		self.assertEqual(frappe.db.get_value("Room Walkthrough", room.name, ["said", "answers"]), ("", "[]"))
		# It can still be tried again.
		self.assertEqual(frappe.db.get_value("Dictation Task", scope.name, "input"), "reviewed")

	def test_unfinished_text_is_kept(self):
		kept = [self.make(s)[0] for s in ("Queued", "Needs Input", "Needs Review", "Failed", "Not Available")]
		kept.append(self.make(None)[0])
		in_quote, _task = self.make("Done")
		quote = self.quote("Open", dictation=in_quote)
		kept += [in_quote, self.make("Done", kind="Edit", quote_draft=quote.name)[0]]
		in_room, _task = self.make("Done", kind="Room")
		room = self.room("Open", dictation=in_room)
		kept += [in_room, self.make("Done", kind="Room", room=room.name)[0]]
		clear_finished()
		self.assertEqual({self.text(name) for name in kept}, {"said"})
		self.assertEqual(frappe.db.get_value("Room Walkthrough", room.name, "said"), "said")
