import json
import secrets
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from desk_dictation import api
from desk_dictation.agent import gateway, manual, queue

USER = "dd-files@example.com"
OTHER = "dd-files-other@example.com"


def reply(*tasks, question=None):
	base = {"summary": "x", "client": None, "lines": [], "notes": None, "missing": [], "answer": None, "quotation": None, "change": None, "memory": None}
	return json.dumps({"question": question, "tasks": [{**base, **t} for t in tasks]})


class TestFiles(IntegrationTestCase):
	"""PDFs and answers. The gateway opens its own transactions, so this data is committed."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email, roles in ((USER, ("Sales User", "Sales Manager")), (OTHER, ("Employee",))):
			if not frappe.db.exists("User", email):
				user = frappe.new_doc("User")
				user.update({"email": email, "first_name": "Files", "send_welcome_email": 0})
				user.insert()
				user.add_roles(*roles)
		frappe.db.set_value("User", OTHER, "user_type", "System User")
		cls.customer = frappe.db.get_value("Customer", {"customer_name": "Files Client"}) or frappe.get_doc(
			{"doctype": "Customer", "customer_name": "Files Client", "customer_type": "Individual"}
		).insert().name
		cls.company = frappe.db.get_single_value("Global Defaults", "default_company")
		settings = frappe.get_doc("Dictation Settings")
		settings.update({"assistant_enabled": 1, "runner_token": secrets.token_urlsafe(32)})
		settings.save()
		frappe.db.commit()

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.delete("Dictation Task")
		frappe.db.commit()

	def tearDown(self):
		frappe.set_user("Administrator")

	def quotation(self, *rates):
		doc = frappe.new_doc("Quotation")
		doc.update({"quotation_to": "Customer", "party_name": self.customer, "company": self.company, "order_type": "Sales"})
		for i, rate in enumerate(rates or (100,), 1):
			doc.append("items", {"item_name": f"Part {i}", "qty": 1, "uom": "Nos", "conversion_factor": 1, "rate": rate})
		doc.insert()
		frappe.db.commit()
		return doc.name

	def job(self, user=USER):
		frappe.set_user(user)
		api.send(secrets.token_hex(8), "make me a pdf")
		frappe.set_user("Administrator")
		frappe.db.commit()
		job = queue._claim()
		frappe.db.commit()
		return job

	def call(self, job, tool, /, **arguments):
		result = gateway.call_tool(gateway._task_for_grant(job["grant"]), tool, arguments)
		self.assertEqual(frappe.session.user, "Administrator")
		return result["isError"], result["content"][0]["text"]

	def files(self, name):
		return frappe.get_all("File", {"attached_to_doctype": "Quotation", "attached_to_name": name}, ["name", "file_url", "is_private", "owner"])

	def pdf(self, job, name):
		return self.call(job, "make_pdf", doctype="Quotation", name=name)

	def test_real_pdf_is_attached_once_and_listed(self):
		name = self.quotation()
		job = self.job()
		error, text = self.pdf(job, name)
		self.assertFalse(error, text)
		self.assertFalse(self.pdf(job, name)[0])
		[file] = self.files(name)
		self.assertEqual((file.is_private, file.owner), (1, USER))
		self.assertTrue(frappe.get_doc("File", file.name).get_content(encodings=[]).startswith(b"%PDF"))
		self.assertEqual(queue._complete(job["task"], job["grant"], reply({"kind": "pdf"}))["status"], "Done")
		frappe.set_user(USER)
		[done] = api.my_tasks()["done"]
		self.assertEqual(done["files"][0]["url"], file.file_url)

	def test_held_until_the_user_accepts(self):
		name = self.quotation(100, 0)
		job = self.job()
		error, text = self.pdf(job, name)
		self.assertFalse(error)
		self.assertIn("Line 2: Part 2", text)
		self.assertEqual(self.files(name), [])
		queue._complete(job["task"], job["grant"], reply({"kind": "pdf"}))
		frappe.set_user(OTHER)
		self.assertRaises(frappe.DoesNotExistError, api.make_held_pdf, job["task"], "Quotation", name)
		frappe.set_user(USER)
		self.assertEqual(api.my_tasks()["held"][0]["name"], job["task"])
		self.assertRaises(frappe.DoesNotExistError, api.make_held_pdf, job["task"], "Customer", self.customer)
		made = api.make_held_pdf(job["task"], "Quotation", name)
		self.assertEqual(api.make_held_pdf(job["task"], "Quotation", name)["url"], made["url"])
		self.assertEqual(len(self.files(name)), 1)
		self.assertEqual(api.my_tasks()["held"], [])

	def test_refused_without_permission_and_for_blocked_records(self):
		name = self.quotation()
		job = self.job(OTHER)
		self.assertTrue(self.pdf(job, name)[0])
		job = self.job()
		for doctype, record in (("User", USER), ("Dictation Task", job["task"]), ("Quotation", "none"), ("Nothing", "x")):
			self.assertTrue(self.call(job, "make_pdf", doctype=doctype, name=record)[0], doctype)
		self.assertTrue(self.call(job, "make_pdf", doctype="Quotation", name=["like", "%"])[0])
		self.assertEqual(self.files(name), [])

	def test_failure_leaves_nothing_behind(self):
		name = self.quotation()
		job = self.job()
		with patch("frappe.db.set_value", side_effect=ValueError), patch("frappe.get_print", return_value=b"%PDF-1.4 x"):
			self.assertTrue(self.pdf(job, name)[0])
		self.assertEqual(self.files(name), [])
		self.assertEqual(queue._complete(job["task"], job["grant"], reply({"kind": "pdf"}))["status"], "Failed")

	def test_only_new_dictations_get_the_tool(self):
		name = self.quotation()
		job = self.job()
		frappe.db.set_value("Dictation Task", job["task"], "kind", "Edit")
		self.assertTrue(self.pdf(job, name)[0])
		self.assertTrue(self.call(job, "search_manual", query="quotation")[0])

	def test_manual(self):
		for question, page in (
			("how do I make a quotation", "erpnext/quotation"),
			("how do I record a payment from a customer", "erpnext/payment-entry"),
			("how do I create a sales invoice", "erpnext/sales-invoice"),
			("where are the PDFs made by dictation", "desk-dictation"),
			("how do I build an estimate room by room", "desk-dictation"),
			("set up a letter head", "erpnext/letter-head"),
		):
			self.assertIn(page, [r["page"] for r in manual.search(question)][:5], question)
		job = self.job()
		self.assertIn("Valid Till", self.call(job, "read_manual", page="erpnext/quotation")[1])
		for page in ("../hooks", "erpnext/../../hooks", "/etc/passwd", "erpnext/LICENSE", ""):
			self.assertTrue(self.call(job, "read_manual", page=page)[0], page)

	def test_answers(self):
		answer = {"asked": "How?", "table": None, "records": [], "reports": [], "text": "Open it.", "pages": ["erpnext/quotation", "made/up"], "covered": True}
		job = self.job()
		self.assertEqual(queue._complete(job["task"], job["grant"], reply({"kind": "explain", "answer": answer}))["status"], "Done")
		frappe.set_user(USER)
		[done] = api.my_tasks()["done"]
		self.assertEqual([p["url"] for p in done["answers"][0]["pages"]], ["https://docs.frappe.io/erpnext/quotation"])
		self.assertTrue(done["answers"][0]["covered"])
		self.assertEqual(api.dismiss(done["name"]), {"status": "Discarded"})
		self.assertEqual(api.my_tasks()["done"], [])
		[previous] = api.chat(done["name"])
		self.assertEqual(previous["answers"], done["answers"])
		frappe.set_user("Administrator")
		# Without a real page it is marked as not covered.
		job = self.job()
		queue._complete(job["task"], job["grant"], reply({"kind": "explain", "answer": {**answer, "pages": ["made/up"]}}))
		self.assertFalse(json.loads(frappe.db.get_value("Dictation Task", job["task"], "answers"))[0]["covered"])
		job = self.job()
		self.assertEqual(queue._complete(job["task"], job["grant"], reply({"kind": "explain"}))["status"], "Not Available")
