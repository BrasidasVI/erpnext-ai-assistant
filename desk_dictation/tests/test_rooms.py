import json
import secrets

import frappe
from frappe.tests import IntegrationTestCase

from desk_dictation import api
from desk_dictation.agent import queue
from desk_dictation.quotes import draft as drafts
from desk_dictation.rooms import questions, room, rules

USER = "dd-room@example.com"
OTHER = "dd-room-other@example.com"
TOPICS = [
	("Top", "Countertop", "Laminate\nQuartz"), ("Top", "Sink mount", "Top-mount\nUndermount"),
	("Floor", "Floor finish", "Tile\nLaminate"), ("Floor", "Length", ""),
]
SINK = {"when_topic": "countertop, vanity top", "then_topic": "sink mount"}


def said(**answers):
	"""A reply from the assistant: q1="Quartz" or q1=("Quartz", "verify")."""
	rows = []
	for key, value in answers.items():
		answer, state = value if isinstance(value, tuple) else (value, "known")
		rows.append({"id": key, "answer": answer, "state": state})
	return {"room_name": None, "client": None, "notes": None, "answers": rows}


class TestRooms(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		for email, role in ((USER, "Sales Manager"), (OTHER, "Sales User")):
			if not frappe.db.exists("User", email):
				user = frappe.new_doc("User")
				user.update({"email": email, "first_name": "Room", "send_welcome_email": 0})
				user.append("roles", {"role": role})
				user.insert()
		for doctype in ("Dictation Task", "Quote Draft", "Room Walkthrough", "Room Question", "Room Template", "Estimate Rule"):
			frappe.db.delete(doctype)
		frappe.get_doc({"doctype": "Room Template", "title": "Galley", "position": 1}).insert()
		for i, (section, label, choices) in enumerate(TOPICS, 1):
			frappe.get_doc({"doctype": "Room Question", "template": "Galley", "section": section, "label": label,
				"choices": choices, "position": i}).insert()
		for answer, mount in (("laminate", "Top-mount"), ("quartz, granite", "Undermount")):
			frappe.get_doc({"doctype": "Estimate Rule", "rule": f"{answer}: {mount} sink", "when_answer": answer,
				"then_answer": mount, **SINK}).insert()
		frappe.db.set_single_value("Dictation Settings", "assistant_enabled", 1)
		frappe.clear_document_cache("Dictation Settings", "Dictation Settings")
		frappe.set_user(USER)

	def tearDown(self):
		frappe.set_user("Administrator")

	def dictate(self, text, reply, **screen):
		"""Send, then finish the task as the runner would."""
		sent = api.send(secrets.token_hex(8), text, "/desk", **screen)
		return sent, self.finish(reply)

	def finish(self, reply):
		job = queue._claim()
		status = queue._complete(job["task"], job["grant"], json.dumps(reply))["status"]
		return {**job, "status": status}

	def make(self, text="Quartz counter, ten feet", reply=None):
		sent, _job = self.dictate(text, reply or said(q1="Quartz", q4="10 feet"), room_template="Galley")
		return room.get(sent["room"])

	def answers(self, view):
		return {a["label"]: a["answer"] for a in view["answers"]}

	def test_room_is_filled_from_what_was_said(self):
		sent = api.send("room-1", "Quartz counter, ten feet", "/desk", room_template="Galley")
		self.assertEqual(sent, api.send("room-1", "Quartz counter, ten feet", "/desk", room_template="Galley"))
		self.assertEqual(frappe.db.count("Room Walkthrough"), 1)
		self.assertTrue(room.get(sent["room"])["busy"])
		self.assertRaises(frappe.ValidationError, room.save, sent["room"], 0, "{}")
		job = self.finish(said(q1="Quartz", q4="10 feet", q99="nonsense"))
		self.assertEqual(job["status"], "Needs Review")
		self.assertEqual([t["id"] for t in job["draft"]["topics"]], ["q1", "q2", "q3", "q4"])
		self.assertIn("laminate: Top-mount sink", job["prompt"])
		view = room.get(sent["room"])
		self.assertEqual(self.answers(view), {"Countertop": "Quartz", "Sink mount": "Undermount", "Floor finish": "", "Length": "10 feet"})
		self.assertEqual([a["check"] for a in view["answers"]], [0, 0, 0, 0])
		self.assertEqual(api.task_status(sent["name"])["rooms"][0]["name"], sent["room"])
		self.assertEqual(len(api.my_tasks()["rooms"]), 1)

	def test_manual_room_can_be_saved_and_dictated_into(self):
		request_id = secrets.token_hex(16)
		started = room.start("Galley", request_id)
		self.assertEqual(room.start("Galley", request_id), started)
		self.assertEqual(frappe.db.count("Room Walkthrough"), 1)
		self.assertEqual(frappe.db.count("Dictation Task"), 0)
		name = started["name"]
		view = room.get(name)
		self.assertEqual(view["answers"][0]["choices"], ["Laminate", "Quartz"])
		self.assertFalse(any(self.answers(view).values()))
		self.assertEqual(api.my_tasks()["rooms"][0]["name"], name)
		view = room.save(name, view["revision"], json.dumps({"answers": {"q3": {"answer": "Other finish"}}}))
		self.assertEqual(self.answers(room.get(name))["Floor finish"], "Other finish")
		self.dictate("Quartz counter", said(q1="Quartz"), screen_doctype="Room Walkthrough", screen_name=name)
		view = room.get(name)
		self.assertEqual(
			self.answers(view), {"Countertop": "Quartz", "Sink mount": "Undermount", "Floor finish": "Other finish", "Length": ""}
		)
		self.assertTrue(view["can_undo"])
		frappe.set_user(OTHER)
		self.assertRaises(frappe.DoesNotExistError, room.get, name)

	def test_typed_room_creates_scope_only_when_confirmed(self):
		name = room.start("Galley", secrets.token_hex(16))["name"]
		view = room.save(name, 0, json.dumps({"answers": {"q3": {"answer": "Tile"}}}))
		self.assertFalse(frappe.db.exists("Dictation Task", {"room": name}))
		quote = room.confirm(name, view["revision"])["quote_draft"]
		job = self.finish({"lines": [{"description": "Tile floor", "qty": None, "unit": None, "item": None}]})
		self.assertIn("Floor / Floor finish: Tile", job["text"])
		self.assertEqual(drafts.get(quote)["lines"][0]["description"], "Galley: Tile floor")

	def test_number_that_was_not_said_is_flagged(self):
		view = self.make("the length is twenty one feet", said(q4="21 feet"))
		self.assertEqual(view["answers"][3]["check"], 0)
		view = self.make("the length is ten feet", said(q4="3.05 m"))
		self.assertEqual(view["answers"][3]["check"], 1)

	def test_rules(self):
		# What he says wins, and is pointed out.
		view = self.make("quartz with a top mount sink", said(q1="Quartz", q2="Top-mount"))
		self.assertEqual(self.answers(view)["Sink mount"], "Top-mount")
		self.assertEqual([c["label"] for c in view["conflicts"]], ["Sink mount"])
		# A laminate floor is not a laminate countertop.
		self.assertEqual(self.answers(self.make("laminate floor", said(q3="Laminate")))["Sink mount"], "")
		# Two rules that disagree decide nothing.
		view = self.make("quartz, laminate island", said(q1="Quartz, laminate on the island"))
		self.assertEqual(self.answers(view)["Sink mount"], "")
		self.assertTrue(view["conflicts"])
		# A filled value follows the countertop, until the user sets it.
		view = self.make()
		view = room.save(view["name"], view["revision"], json.dumps({"answers": {"q1": {"answer": "Laminate"}}}))
		self.assertEqual(self.answers(view)["Sink mount"], "Top-mount")
		view = room.save(view["name"], view["revision"], json.dumps({"answers": {"q2": {"answer": ""}}}))
		self.assertEqual(self.answers(view)["Sink mount"], "")

	def test_rules_reach_ordinary_dictations(self):
		api.send("room-2", "a quote with a quartz countertop", "/desk")
		self.assertIn("quartz, granite: Undermount sink", queue._claim()["prompt"])

	def test_second_dictation_changes_only_what_was_said_and_can_be_undone(self):
		view = self.make()
		view = room.save(view["name"], view["revision"], json.dumps({"answers": {"q3": {"answer": "Tile", "state": "verify"}}}))
		sent, job = self.dictate(
			"make it twelve feet", said(q4="12 feet"), screen_doctype="Room Walkthrough", screen_name=view["name"]
		)
		self.assertEqual((job["status"], sent["room"]), ("Done", None))
		after = room.get(view["name"])
		self.assertEqual(self.answers(after), {**self.answers(view), "Length": "12 feet"})
		self.assertEqual((after["changed"], after["answers"][3]["check"]), (["q4"], 0))
		undone = room.undo(view["name"], after["revision"])
		self.assertEqual(undone["answers"], view["answers"])
		self.assertRaises(frappe.ValidationError, room.undo, view["name"], undone["revision"])

	def test_old_revision_is_refused(self):
		view = self.make()
		room.save(view["name"], view["revision"], "{}")
		self.assertRaises(frappe.TimestampMismatchError, room.save, view["name"], view["revision"], "{}")

	def test_two_rooms_make_one_estimate(self):
		first = self.make()
		first = room.save(first["name"], first["revision"], json.dumps({"title": "Main kitchen", "answers": {"q3": {"answer": "", "state": "verify"}}}))
		self.assertEqual(room.open_estimates(), [])
		quote = room.confirm(first["name"], first["revision"])["quote_draft"]
		self.assertEqual(room.confirm(first["name"], first["revision"])["quote_draft"], quote)  # a second tap
		self.assertTrue(drafts.get(quote)["busy"])
		lines = [
			{"description": "Quartz countertop", "qty": 10, "unit": "Foot", "item": "NOT-REAL"},
			{"description": "Undermount sink", "qty": 1, "unit": "Nos", "item": None},
			{"description": "Backsplash", "qty": 55, "unit": None, "item": None},
		]
		job = self.finish({"lines": lines})
		self.assertIn("Top / Countertop: Quartz", job["text"])
		self.assertIn("Floor / Floor finish:  [to verify]", job["text"])
		self.assertEqual(job["status"], "Done")
		view = drafts.get(quote)
		self.assertEqual(
			[(line["description"], line["qty"], line["item"], line["rate"]) for line in view["lines"]],
			[("Main kitchen: Quartz countertop", 10, None, None), ("Main kitchen: Undermount sink", 1, None, None),
				("Main kitchen: Backsplash", None, None, None)],
		)
		self.assertEqual(view["open_items"], ["Main kitchen: Floor finish"])
		# What was said is gone once the room is confirmed; the reviewed answers stay.
		self.assertEqual((view["text"], room.get(first["name"])["said"]), ("", ""))
		self.assertEqual(self.answers(room.get(first["name"]))["Countertop"], "Quartz")
		second = self.make("tile floor", said(q3="Tile"))
		self.assertEqual([r["rooms"] for r in room.open_estimates()], [["Main kitchen"]])
		self.assertEqual(room.confirm(second["name"], second["revision"], quote)["quote_draft"], quote)
		self.finish({"lines": [{"description": "Tile floor", "qty": None, "unit": None, "item": None}]})
		view = drafts.get(quote)
		self.assertEqual(len(view["lines"]), 4)
		self.assertEqual([r["title"] for r in view["rooms"]], ["Main kitchen", "Galley"])
		self.assertRaises(frappe.ValidationError, room.save, first["name"], 99, "{}")
		self.assertEqual(api.my_tasks()["rooms"], [])
		self.assertEqual(frappe.db.count("Quotation", {"owner": USER}), 0)
		drafts.discard(quote)

	def test_client_from_open_record_has_to_be_confirmed(self):
		frappe.set_user("Administrator")
		customer = frappe.get_doc({"doctype": "Customer", "customer_name": f"Room Client {secrets.token_hex(3)}", "customer_type": "Individual"}).insert()
		frappe.set_user(USER)
		sent, _job = self.dictate("quartz", said(q1="Quartz"), room_template="Galley", screen_doctype="Customer", screen_name=customer.name)
		view = room.get(sent["room"])
		quote = drafts.get(room.confirm(view["name"], view["revision"])["quote_draft"])
		self.assertEqual((quote["party"], quote["party_confirmed"], quote["outcome"]), (customer.name, 0, "Estimate for existing client"))

	def test_failed_room_can_be_filled_by_hand_or_tried_again(self):
		sent = api.send("room-3", "quartz", "/desk", room_template="Galley")
		job = queue._claim()
		queue._complete(job["task"], job["grant"], None, "No connection")
		view = room.get(sent["room"])
		self.assertEqual((view["busy"], view["task"]["status"]), (False, "Failed"))
		room.save(view["name"], view["revision"], json.dumps({"answers": {"q3": {"answer": "Tile"}}}))
		api.retry(view["task"]["name"])
		self.finish(said(q1="Quartz"))
		self.assertEqual(self.answers(room.get(sent["room"]))["Floor finish"], "Tile")

	def test_discarded_room_takes_no_late_reply(self):
		sent = api.send("room-4", "quartz", "/desk", room_template="Galley")
		job = queue._claim()
		room.discard(sent["room"])
		self.assertRaises(frappe.PermissionError, queue._complete, job["task"], job["grant"], json.dumps(said(q1="Quartz")))
		self.assertEqual(self.answers(room.get(sent["room"]))["Countertop"], "")

	def test_private(self):
		view = self.make()
		quote = room.confirm(view["name"], view["revision"])["quote_draft"]
		second = self.make()
		frappe.set_user(OTHER)
		self.assertRaises(frappe.DoesNotExistError, room.get, view["name"])
		self.assertRaises(frappe.DoesNotExistError, room.confirm, second["name"], second["revision"])
		mine = api.send("room-5", "quartz", "/desk", room_template="Galley")["room"]
		self.finish({"lines": []}), self.finish(said(q1="Quartz"))
		self.assertRaises(frappe.DoesNotExistError, room.confirm, mine, room.get(mine)["revision"], quote)
		self.assertEqual(frappe.get_list("Room Walkthrough", pluck="name"), [mine])

	def test_topics_are_edited_in_place(self):
		view = self.make()
		[template] = questions.get_all()["templates"]
		sections = template["sections"]
		kept = sections[0]["questions"][0]["name"]
		sections[0]["questions"] = [{"name": None, "label": "Lighting"}, {"name": kept, "label": "Counter"}, {"label": "  "}]
		after = questions.save("Galley", template["revision"], json.dumps(sections[:1]))["templates"][0]
		self.assertEqual([q["label"] for q in after["sections"][0]["questions"]], ["Lighting", "Counter"])
		self.assertEqual(frappe.db.get_value("Room Question", kept, "choices"), "Laminate\nQuartz")
		self.assertRaises(frappe.TimestampMismatchError, questions.save, "Galley", template["revision"], "[]")
		# A room that was already dictated keeps its own topics.
		self.assertEqual(self.answers(room.get(view["name"])), self.answers(view))
		frappe.set_user(OTHER)
		self.assertFalse(questions.get_all()["can_edit"])
		self.assertRaises(frappe.PermissionError, questions.save, "Galley", after["revision"], "[]")
		self.assertEqual(frappe.db.count("Room Question"), 2)

	def test_unknown_room_type_is_refused(self):
		self.assertRaises(frappe.ValidationError, api.send, "room-6", "x", "/desk", room_template="Nope")
		self.assertRaises(frappe.ValidationError, room.start, "Nope", secrets.token_hex(16))
		frappe.db.set_value("Room Template", "Galley", "disabled", 1)
		self.assertRaises(frappe.ValidationError, room.start, "Galley", secrets.token_hex(16))
		self.assertEqual(rules.conflicts([]), [])
