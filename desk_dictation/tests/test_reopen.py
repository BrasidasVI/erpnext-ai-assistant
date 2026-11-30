import json
import secrets

import frappe
from frappe.tests import IntegrationTestCase

from desk_dictation import api
from desk_dictation.agent import queue
from desk_dictation.quotes import confirm as confirming
from desk_dictation.quotes import draft as drafts

USER = "dd-reopen@example.com"
OTHER = "dd-reopen-other@example.com"


class TestReopen(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email, roles in ((USER, ("Sales User", "Sales Manager")), (OTHER, ("Employee",))):
			if not frappe.db.exists("User", email):
				user = frappe.new_doc("User")
				user.update({"email": email, "first_name": "Reopen", "send_welcome_email": 0})
				user.insert()
				user.add_roles(*roles)
		frappe.db.set_value("User", OTHER, "user_type", "System User")
		settings = frappe.get_doc("Dictation Settings")
		settings.update({"assistant_enabled": 1, "runner_token": secrets.token_urlsafe(32), "price_research": "Never"})
		settings.save()

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.delete("Dictation Task")
		frappe.set_user(USER)
		self.lead = frappe.get_doc({"doctype": "Lead", "lead_name": "Reopen Lead"}).insert().name
		quotation = frappe.new_doc("Quotation")
		quotation.update({"quotation_to": "Lead", "party_name": self.lead, "order_type": "Sales", "company": drafts.default_company()})
		for name, rate in (("Deck", 500), ("Stairs", 0), ("Railing", 80)):
			quotation.append("items", {"item_name": name, "qty": 2, "uom": "Nos", "conversion_factor": 1, "rate": rate})
		self.quotation = quotation.insert().name

	def tearDown(self):
		frappe.set_user("Administrator")

	def ask(self, name=None, user=USER):
		frappe.set_user(user)
		sent = api.send(secrets.token_hex(8), "Find prices for that quotation")
		job = queue._claim()
		client = {"spoken_name": None, "match": "none", "doctype": None, "record": None, "phone": None, "email": None, "address": None,
			"city": None, "state": None, "pincode": None}
		entry = {"kind": "edit_quotation", "summary": "Price it", "client": client, "lines": [], "notes": None, "missing": [], "answer": None,
			"quotation": {"name": name or self.quotation, "instruction": "Find prices"}, "change": None, "memory": None}
		frappe.set_user("Guest")
		status = queue._complete(job["task"], job["grant"], json.dumps({"question": None, "tasks": [entry]}))["status"]
		frappe.set_user(user)
		return status, frappe.db.get_value("Quote Draft", {"dictation": sent["name"]}), job["task"]

	def confirm(self, name):
		view = drafts.get(name)
		return confirming.confirm(name, view["revision"], unpriced_ok=True, reviewed=json.dumps({x["id"]: x["rate"] for x in view["lines"]}))

	def test_changes_reach_the_same_quotation_only_on_confirm(self):
		status, name, _task = self.ask()
		self.assertEqual(status, "Needs Review")
		edit = queue._claim()
		self.assertEqual((edit["kind"], edit["text"]), ("Edit", "Find prices"))
		frappe.db.set_value("Dictation Task", edit["task"], "status", "Done")
		view = drafts.get(name)
		self.assertEqual([(x["description"], x["rate"]) for x in view["lines"]], [("Deck", 500), ("Stairs", None), ("Railing", 80)])
		lines = view["lines"]
		lines[1].update(rate=120, manual_rate=1, description="Stairs, 3 steps")
		lines = [lines[0], lines[1], {"id": "new", "description": "Paint", "qty": 1, "uom": "Nos", "rate": 40, "manual_rate": 1}]
		drafts.save(name, view["revision"], json.dumps({"lines": lines, "outcome": "Lead only", "party": None}))
		before = frappe.db.count("Quotation")
		self.assertEqual(frappe.db.get_value("Quotation Item", {"parent": self.quotation, "idx": 2}, "rate"), 0)
		result = self.confirm(name)
		self.assertEqual((result["quotation"], result["updated"], frappe.db.count("Quotation")), (self.quotation, True, before))
		doc = frappe.get_doc("Quotation", self.quotation)
		self.assertEqual([(r.item_name, r.qty, r.rate) for r in doc.items], [("Deck", 2, 500), ("Stairs, 3 steps", 2, 120), ("Paint", 1, 40)])
		self.assertEqual((doc.party_name, doc.docstatus, doc.net_total), (self.lead, 0, 1280))

	def test_a_request_is_not_handed_back_and_forth(self):
		self.ask()
		for expected in ("Done", "Not Available"):
			frappe.set_user("Guest")
			job = queue._claim()
			self.assertEqual(job["kind"], "Edit")
			reply = {"changes": [], "other_request": "Make it valid for a month", "question": None, "find_prices": False, "price_lines": [], "price_store": None}
			self.assertEqual(queue._complete(job["task"], job["grant"], json.dumps(reply))["status"], expected)
			if expected == "Done":
				# The other assistant sends it straight back.
				job = queue._claim()
				client = {"spoken_name": None, "match": "none", "doctype": None, "record": None, "phone": None, "email": None, "address": None,
					"city": None, "state": None, "pincode": None}
				entry = {"kind": "edit_quotation", "summary": "x", "client": client, "lines": [], "notes": None, "missing": [], "answer": None,
					"quotation": {"name": self.quotation, "instruction": "Make it valid for a month"}, "change": None, "memory": None}
				queue._complete(job["task"], job["grant"], json.dumps({"question": None, "tasks": [entry]}))
		self.assertEqual(queue._claim(), {})

	def test_one_dictation_cannot_make_endless_tasks(self):
		frappe.set_user(USER)
		name = api.send(secrets.token_hex(8), "x")["name"]
		for _i in range(queue.MAX_TASKS - 1):
			queue.enqueue(name)
		self.assertRaises(frappe.ValidationError, queue.enqueue, name)

	def test_asking_again_opens_the_same_review(self):
		_status, one, _task = self.ask()
		self.ask()
		self.assertEqual(frappe.db.count("Quote Draft", {"updates": self.quotation, "status": "Open"}), 1)
		self.assertTrue(one)

	def test_a_quotation_changed_meanwhile_is_not_overwritten(self):
		_status, name, _task = self.ask()
		frappe.db.set_value("Dictation Task", {"quote_draft": name}, "status", "Done")
		doc = frappe.get_doc("Quotation", self.quotation)
		doc.items[0].rate = 600
		doc.save()
		self.assertRaisesRegex(frappe.ValidationError, "was changed since", self.confirm, name)
		self.assertEqual(frappe.db.get_value("Quotation Item", {"parent": self.quotation, "idx": 1}, "rate"), 600)

	def test_what_cannot_be_changed_says_why(self):
		frappe.get_doc("Quotation", self.quotation).items  # still a draft
		for name, words in (("none", "not found"),):
			status, draft, task = self.ask(name)
			self.assertEqual((status, draft), ("Not Available", None))
			self.assertIn(words, frappe.db.get_value("Dictation Task", task, "error"))
		self.assertIn("not found", frappe.db.get_value("Dictation Task", self.ask(user=OTHER)[2], "error"))
		frappe.set_user("Administrator")
		frappe.db.set_value("Quotation", self.quotation, "docstatus", 1)
		self.assertIn("submitted", frappe.db.get_value("Dictation Task", self.ask()[2], "error"))
