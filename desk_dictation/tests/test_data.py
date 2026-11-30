import json
import secrets

import frappe
from frappe.tests import IntegrationTestCase

from desk_dictation import api
from desk_dictation.agent import data, gateway, queue

USER = "dd-data@example.com"
OTHER = "dd-data-other@example.com"
ANSWER = {"asked": "How much is quoted?", "text": "x", "pages": [], "covered": True, "table": None, "records": [], "reports": []}


class TestData(IntegrationTestCase):
	"""Questions about the user's data, and chats. The gateway opens its own transactions, so this data is committed."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email, roles in ((USER, ("Sales User", "Sales Manager", "Accounts User")), (OTHER, ("Employee",))):
			if not frappe.db.exists("User", email):
				user = frappe.new_doc("User")
				user.update({"email": email, "first_name": "Data", "send_welcome_email": 0})
				user.insert()
				user.add_roles(*roles)
		frappe.db.set_value("User", OTHER, "user_type", "System User")
		cls.company = frappe.db.get_single_value("Global Defaults", "default_company")
		cls.customer = frappe.db.get_value("Customer", {"customer_name": "Data Client"}) or frappe.get_doc(
			{"doctype": "Customer", "customer_name": "Data Client", "customer_type": "Individual"}
		).insert().name
		cls.quotations = []
		for rate in (1234.5, 800):
			doc = frappe.new_doc("Quotation")
			doc.update({"quotation_to": "Customer", "party_name": cls.customer, "company": cls.company, "order_type": "Sales"})
			doc.append("items", {"item_name": "Deck", "qty": 1, "uom": "Nos", "conversion_factor": 1, "rate": rate})
			cls.quotations.append(doc.insert().name)
		settings = frappe.get_doc("Dictation Settings")
		settings.update({"assistant_enabled": 1, "runner_token": secrets.token_urlsafe(32)})
		settings.save()
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		for name in cls.quotations:
			frappe.delete_doc("Quotation", name, force=True)
		frappe.db.commit()
		super().tearDownClass()

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.delete("Dictation Task")
		frappe.db.commit()

	def tearDown(self):
		frappe.set_user("Administrator")

	def job(self, user=USER, text="how much is quoted", follows=""):
		frappe.set_user(user)
		api.send(secrets.token_hex(8), text, "/desk", follows=follows)
		frappe.set_user("Administrator")
		frappe.db.commit()
		job = queue._claim()
		frappe.db.commit()
		return job

	def call(self, job, tool, /, **arguments):
		result = gateway.call_tool(gateway._task_for_grant(job["grant"]), tool, arguments)
		text = result["content"][0]["text"]
		return result["isError"], text if result["isError"] else json.loads(text)

	def answer(self, job, **answer):
		task = {"kind": "data", "summary": "Quoted total", "client": None, "lines": [], "notes": None, "missing": [],
			"quotation": None, "change": None, "memory": None, "answer": {**ANSWER, **answer}}
		queue._complete(job["task"], job["grant"], json.dumps({"question": None, "tasks": [task]}))
		doc = frappe.get_doc("Dictation Task", job["task"])
		return doc, json.loads(doc.answers or "[]")

	def mine(self):
		return {"party_name": self.customer}

	def test_totals(self):
		job = self.job()
		error, out = self.call(job, "total_records", doctype="Quotation", total="sum", field="base_net_total", filters=self.mine())
		self.assertEqual((error, out), (False, {"value": 2034.5, "records": 2}))
		error, out = self.call(job, "total_records", doctype="Quotation", total="count", group_by="party_name", filters=self.mine())
		self.assertEqual(out["rows"], [{"party_name": self.customer, "value": 2, "records": 2, "title": "Data Client"}])
		self.assertEqual(self.call(job, "total_records", doctype="Quotation", total="max", field="base_net_total", filters=self.mine())[1]["value"], 1234.5)

	def test_total_tricks_are_refused(self):
		job = self.job()
		for bad in (
			{"doctype": "User", "total": "count"},
			{"doctype": "Dictation Task", "total": "count"},
			{"doctype": "Quotation Item", "total": "count"},
			{"doctype": "Quotation", "total": "sum", "field": "party_name"},
			{"doctype": "Quotation", "total": "sum", "field": "sleep(5)"},
			{"doctype": "Quotation", "total": "sleep", "field": "base_net_total"},
			{"doctype": "Quotation", "total": "count", "group_by": "party_name, sleep(5)"},
			{"doctype": "Quotation", "total": "count", "group_by": "`tabUser`.name"},
			{"doctype": "Quotation", "total": "count", "filters": [["User", "name", "like", "%"]]},
			{"doctype": "Quotation", "total": "count", "filters": "1=1"},
		):
			self.assertTrue(self.call(job, "total_records", **bad)[0], bad)

	def test_permissions(self):
		job = self.job(OTHER)
		error, out = self.call(job, "total_records", doctype="Quotation", total="count")
		self.assertTrue(error or not out["value"])
		self.assertTrue(self.call(job, "run_report", report_name="Accounts Receivable", filters={"company": self.company})[0])
		self.assertEqual(self.call(job, "find_reports", query="receivable"), (False, []))

	def test_reports(self):
		job = self.job()
		error, found = self.call(job, "find_reports", query="accounts receivable")
		self.assertIn("Accounts Receivable", [r["name"] for r in found])
		error, out = self.call(job, "run_report", report_name="Accounts Receivable", filters={"company": self.company, "report_date": "2026-11-29"})
		self.assertFalse(error, out)
		self.assertIn("columns", out)

	def test_only_reports_that_came_with_erpnext(self):
		name = "DD Custom Report"
		if not frappe.db.exists("Report", name):
			frappe.get_doc({"doctype": "Report", "report_name": name, "ref_doctype": "Quotation", "report_type": "Query Report",
				"is_standard": "No", "query": "select name from tabUser"}).insert()
			frappe.db.commit()
		job = self.job("Administrator")
		self.assertTrue(self.call(job, "run_report", report_name=name)[0])
		self.assertNotIn(name, [r["name"] for r in self.call(job, "find_reports", query="custom")[1]])
		# On records the assistant may not read.
		for row in frappe.get_all("Report", {"ref_doctype": ("in", ("User", "Error Log", "Access Log"))}, pluck="name"):
			self.assertTrue(self.call(job, "run_report", report_name=row)[0], row)
		frappe.delete_doc("Report", name)
		frappe.db.commit()

	def test_answer_is_checked(self):
		job = self.job(text="how much over 700")
		self.call(job, "total_records", doctype="Quotation", total="sum", field="base_net_total", filters=self.mine())
		doc, [answer] = self.answer(
			job, text="$2,034.50 quoted, of which 5,555 is new. 3 over 700, since 2025.",
			records=[{"doctype": "Quotation", "name": self.quotations[0]}, {"doctype": "Quotation", "name": "NOT-REAL"}, {"doctype": "Nope", "name": "x"}],
			reports=[{"name": "Accounts Receivable", "filters": '{"company": "x"}'}, {"name": "Made Up", "filters": "{"}],
			table={"columns": ["Client", "Total"], "rows": [["Data Client", "2,034.50"], ["short"]]},
		)
		self.assertEqual((doc.status, answer["kind"], answer["unseen"]), ("Done", "data", [5555.0]))
		self.assertEqual([(r["doctype"], r["name"]) for r in answer["records"]], [("Quotation", self.quotations[0])])
		self.assertEqual(answer["reports"], [{"name": "Accounts Receivable", "filters": {"company": "x"}}])
		self.assertEqual(answer["table"]["rows"][1], ["short", ""])
		# What was asked is deleted, the answer stays.
		self.assertEqual(frappe.db.get_value("Dictation", doc.dictation, "text"), "")

	def test_records_the_user_cannot_read_are_dropped(self):
		job = self.job(OTHER)
		_doc, [answer] = self.answer(job, records=[{"doctype": "Quotation", "name": self.quotations[0]}])
		self.assertEqual(answer["records"], [])

	def test_chat(self):
		first = self.job()
		self.assertEqual(first["context"]["company"], self.company)
		self.answer(first, text="Two.", records=[{"doctype": "Quotation", "name": self.quotations[0]}])
		second = self.job(text="and the biggest?", follows=first["task"])
		[turn] = second["history"]
		self.assertEqual((turn["asked"], turn["result"][0]["text"]), ("How much is quoted?", "Two."))
		self.assertEqual(turn["records"], [["Quotation", self.quotations[0]]])
		self.answer(second, asked="Which is the biggest?", text="The first.")
		third = self.job(text="open it", follows=second["task"])
		self.assertEqual(len(third["history"]), 2)
		self.assertEqual(frappe.db.get_value("Dictation Task", third["task"], "chat"), first["task"])
		frappe.set_user(USER)
		self.assertEqual([t["name"] for t in api.chat(second["task"])], [first["task"], second["task"]])
		frappe.set_user(OTHER)
		self.assertRaises(frappe.DoesNotExistError, api.chat, second["task"])
		frappe.set_user("Administrator")
		# Another user's task is not followed.
		self.assertNotIn("history", self.job(OTHER, "and?", follows=first["task"]))
		self.assertNotIn("history", self.job())

	def test_tools_are_only_for_new_requests(self):
		job = self.job()
		for kind in ("Edit", "Room", "Scope", "Price", "Receipt"):
			frappe.db.set_value("Dictation Task", job["task"], "kind", kind)
			for name in data.TOOLS:
				self.assertTrue(self.call(job, name, doctype="Quotation", total="count", query="x", report_name="Accounts Receivable")[0], (kind, name))
