import json
import secrets
from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime

from desk_dictation import api
from desk_dictation.agent import gateway, queue

USER = "dd-agent@example.com"
OTHER = "dd-norole@example.com"


class TestAgent(IntegrationTestCase):
	"""The gateway opens its own transactions, so this data is committed."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email, roles in ((USER, ["Sales User", "System Manager"]), (OTHER, ["Employee"])):
			if not frappe.db.exists("User", email):
				user = frappe.new_doc("User")
				user.update({"email": email, "first_name": "Agent", "send_welcome_email": 0})
				for role in roles:
					user.append("roles", {"role": role})
				user.insert()
		# A desk role without access to leads.
		frappe.db.set_value("User", OTHER, "user_type", "System User")
		if not frappe.db.exists("Lead", {"lead_name": "Dana Test"}):
			frappe.get_doc({"doctype": "Lead", "lead_name": "Dana Test", "email_id": "dana@example.com"}).insert()
		cls.lead = frappe.db.get_value("Lead", {"lead_name": "Dana Test"})
		settings = frappe.get_doc("Dictation Settings")
		settings.assistant_enabled = 1
		settings.runner_token = secrets.token_urlsafe(32)
		settings.save()
		frappe.db.delete("Dictation Task")
		frappe.db.commit()

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.delete("Dictation Task")
		frappe.db.commit()

	def tearDown(self):
		frappe.set_user("Administrator")

	def job(self, user=USER, text="call Dana"):
		frappe.set_user(user)
		api.send(secrets.token_hex(8), text, "/desk/lead/x", "Lead", "LEAD-9")
		frappe.set_user("Administrator")
		frappe.db.commit()
		job = queue._claim()
		frappe.db.commit()
		return job

	def call(self, job, tool, /, **arguments):
		task = gateway._task_for_grant(job["grant"])
		result = gateway.call_tool(task, tool, arguments)
		self.assertEqual(frappe.session.user, "Administrator")
		return result["isError"], result["content"][0]["text"]

	def test_reads(self):
		job = self.job()
		error, text = self.call(
			job, "list_documents", doctype="Lead", fields=["name", "lead_name"], filters=[["lead_name", "like", "%Dana%"]]
		)
		self.assertFalse(error, text)
		self.assertIn(self.lead, text)
		self.assertFalse(self.call(job, "get_document", doctype="Lead", name=self.lead)[0])
		self.assertFalse(self.call(job, "count_documents", doctype="Lead", filters={"lead_name": "Dana Test"})[0])
		self.assertFalse(self.call(job, "get_doctype_schema", doctype="Lead")[0])
		self.assertFalse(self.call(job, "search_doctypes", query="Lead", limit=9999)[0])
		self.assertIn("LEAD-9", self.call(job, "get_screen_context")[1])

	def test_writes_and_methods_do_not_exist(self):
		job = self.job()
		before = frappe.db.count("Lead")
		for name, arguments in (
			("create_document", {"doctype": "Lead", "data": {"lead_name": "X"}}),
			("update_document", {"doctype": "Lead", "name": self.lead, "data": {"lead_name": "X"}}),
			("delete_document", {"doctype": "Lead", "name": self.lead}),
			("call_method", {"method": "frappe.ping"}),
			("call_document_method", {}),
			("search_methods", {"query": "x"}),
		):
			self.assertTrue(self.call(job, name, **arguments)[0], name)
		self.assertEqual(frappe.db.count("Lead"), before)
		self.assertEqual(frappe.db.get_value("Lead", self.lead, "lead_name"), "Dana Test")

	def test_database_refuses_writes_during_a_tool_call(self):
		job = self.job()

		def write(*_):
			frappe.db.set_value("Lead", self.lead, "lead_name", "Changed")
			frappe.db.commit()

		with patch.object(gateway, "_run", side_effect=write):
			self.assertTrue(self.call(job, "get_document", doctype="Lead", name=self.lead)[0])
		self.assertEqual(frappe.db.get_value("Lead", self.lead, "lead_name"), "Dana Test")
		# Writing works again afterwards.
		frappe.db.set_value("Lead", self.lead, "job_title", "Owner")
		frappe.db.commit()

	def test_secrets_are_refused_even_for_system_managers(self):
		job = self.job()
		for doctype in ("User", "Email Account", "Dictation Settings", "Dictation", "Social Login Key",
			"Connected App", "Token Cache", "OAuth Bearer Token", "System Settings", "Error Log", "File", "Version", "__Auth"):
			for name in ("list_documents", "get_doctype_schema", "count_documents"):
				self.assertTrue(self.call(job, name, doctype=doctype)[0], (name, doctype))
			self.assertTrue(self.call(job, "get_document", doctype=doctype, name=doctype)[0], doctype)

	def test_query_tricks_are_refused(self):
		job = self.job()
		for bad in (
			{"fields": ["lead_owner.api_key"]},
			{"fields": ["`tabUser`.api_key"]},
			{"fields": ["count(name)"]},
			{"fields": [{"SUB": "x"}]},
			{"filters": [["User", "api_key", "like", "%"]]},
			{"filters": {"lead_owner.api_key": ["like", "%"]}},
			{"filters": [["lead_name", "like", {"x": 1}]]},
			{"filters": [["lead_name", "descendants of", "x"]]},
			{"filters": "1=1"},
			{"order_by": "(select 1)"},
			{"order_by": "lead_owner.api_key desc"},
			{"limit": 100000},
		):
			self.assertTrue(self.call(job, "list_documents", doctype="Lead", **bad)[0], bad)

	def test_other_users_permissions_apply(self):
		job = self.job(OTHER)
		self.assertTrue(self.call(job, "get_document", doctype="Lead", name=self.lead)[0])
		error, text = self.call(job, "list_documents", doctype="Lead")
		self.assertTrue(error or self.lead not in text)

	def test_grants(self):
		job = self.job()
		self.assertIsNone(gateway._task_for_grant(""))
		self.assertIsNone(gateway._task_for_grant("x" * 43))
		self.assertNotIn(job["grant"], str(frappe.get_doc("Dictation Task", job["task"]).as_dict()))
		frappe.db.set_value("Dictation Task", job["task"], "grant_expires", now_datetime() - timedelta(seconds=1))
		self.assertIsNone(gateway._task_for_grant(job["grant"]))

	def test_complete(self):
		job = self.job()
		line = {"description": "Deck boards", "qty": 2, "unit": None, "item": "NOT-REAL"}
		client = {"spoken_name": "Dana", "match": "certain", "doctype": "Lead", "record": "NOT-REAL", "phone": None,
			"email": None, "address": None, "city": None, "state": None, "pincode": None}
		task = {"kind": "estimate", "summary": "Quote", "client": client, "lines": [line], "notes": None, "missing": [], "answer": None, "quotation": None, "change": None, "memory": None}
		result = json.dumps({"question": None, "tasks": [task]})
		self.assertEqual(queue._complete(job["task"], job["grant"], result)["status"], "Needs Review")
		doc = frappe.get_doc("Dictation Task", job["task"])
		saved = json.loads(doc.result)["tasks"][0]
		self.assertEqual((saved["client"]["match"], saved["client"]["record"], saved["lines"][0]["item"]), ("none", None, None))
		self.assertEqual(doc.owner, USER)
		# The grant ends with the task.
		self.assertRaises(frappe.PermissionError, queue._complete, job["task"], job["grant"], result)

	def test_bad_replies_fail_the_task(self):
		for bad in ("not json", "{}", json.dumps({"question": None, "tasks": [{"kind": "delete_everything"}]}), None):
			job = self.job()
			self.assertEqual(queue._complete(job["task"], job["grant"], bad)["status"], "Failed")

	def test_abandoned_task_is_retried_once(self):
		job = self.job()
		for expected in (job["task"], None):
			frappe.db.set_value("Dictation Task", job["task"], "grant_expires", now_datetime() - timedelta(seconds=1))
			self.assertEqual(queue._claim().get("task"), expected)
		self.assertEqual(frappe.db.get_value("Dictation Task", job["task"], "status"), "Failed")

	def ask(self, question="Which client?"):
		job = self.job()
		queue._complete(job["task"], job["grant"], json.dumps({"question": question, "tasks": []}))
		frappe.set_user(USER)
		return job["task"]

	def test_answer_continues_the_task(self):
		task = self.ask()
		reply = api.answer(task, 0, "Dana")
		self.assertEqual(reply["task"], task)
		self.assertEqual(api.answer(task, 0, "Dana"), reply)  # a second tap
		self.assertRaises(frappe.ValidationError, api.answer, task, 0, "Someone else")
		self.assertRaises(frappe.ValidationError, api.answer, task, 1, "Too early")
		frappe.set_user("Administrator")
		job = queue._claim()
		self.assertEqual((job["task"], job["text"]), (task, "call Dana"))
		self.assertEqual(job["conversation"], [{"question": "Which client?", "answer": "Dana"}])
		# A second question keeps the first answer.
		queue._complete(task, job["grant"], json.dumps({"question": "Which job?", "tasks": []}))
		frappe.set_user(USER)
		api.answer(task, 1, "The deck")
		frappe.set_user("Administrator")
		self.assertEqual(len(queue._claim()["conversation"]), 2)

	def test_answer_a_day_later(self):
		task = self.ask()
		frappe.db.set_value("Dictation Task", task, "grant_expires", now_datetime() - timedelta(days=1))
		api.answer(task, 0, "Dana")
		frappe.set_user("Administrator")
		self.assertEqual(queue._claim()["task"], task)

	def test_only_the_owner_can_act_on_a_task(self):
		task = self.ask()
		frappe.set_user(OTHER)
		for action in (lambda: api.answer(task, 0, "x"), lambda: api.retry(task), lambda: api.dismiss(task)):
			self.assertRaises(frappe.DoesNotExistError, action)
		self.assertEqual(api.my_tasks()["tasks"], [])

	def test_my_tasks_retry_and_dismiss(self):
		task = self.ask()
		[row] = api.my_tasks()["tasks"]
		self.assertEqual((row["name"], row["question"], row["turn"]), (task, "Which client?", 0))
		self.assertNotIn("result", row)
		self.assertRaises(frappe.ValidationError, api.retry, task)
		api.dismiss(task)
		self.assertEqual(api.my_tasks()["tasks"], [])
		self.assertRaises(frappe.ValidationError, api.answer, task, 0, "x")
		job = self.job()
		queue._complete(job["task"], job["grant"], error="It broke")
		frappe.set_user(USER)
		self.assertRaises(frappe.ValidationError, api.answer, job["task"], 0, "x")
		api.retry(job["task"])
		frappe.set_user("Administrator")
		self.assertEqual(queue._claim()["task"], job["task"])

	def test_mixed_dictation_lists_each_part(self):
		job = self.job()
		base = {"client": None, "lines": [], "notes": None, "missing": [], "answer": None, "quotation": None, "change": None, "memory": None}
		parts = [{**base, "kind": "lead", "summary": "New lead"}, {**base, "kind": "unsupported", "summary": "Text Sam"}]
		queue._complete(job["task"], job["grant"], json.dumps({"question": None, "tasks": parts}))
		frappe.set_user(USER)
		[row] = api.my_tasks()["partly"]
		self.assertEqual([i["available"] for i in row["items"]], [True, False])

	def test_runner_token(self):
		for token in ("", "wrong"):
			with patch.object(frappe, "get_request_header", return_value=token):
				self.assertRaises(frappe.PermissionError, queue.claim)
		token = frappe.get_doc("Dictation Settings").get_password("runner_token")
		with patch.object(frappe, "get_request_header", return_value=token):
			self.assertEqual(queue.claim(), {})
