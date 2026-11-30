import io
import json
import secrets

import frappe
from frappe.tests import IntegrationTestCase

from desk_dictation import api, changes, documents, memory
from desk_dictation.agent import gateway, queue
from desk_dictation.quotes import research

USER = "dd-changes@example.com"
OTHER = "dd-changes-other@example.com"


def entry(**more):
	base = {"kind": "change_record", "summary": "Change it", "client": None, "lines": [], "notes": None, "missing": [], "answer": None,
		"quotation": None, "change": None, "memory": None}
	return {**base, **more}


def change(doctype, name, action="update", rows=None, comment=None, **values):
	values = [{"field": f, "value": v} for f, v in values.items()]
	return {"action": action, "doctype": doctype, "name": name, "values": values, "rows": rows or [], "comment": comment}


class TestChanges(IntegrationTestCase):
	"""Changes, memory and files. The gateway opens its own transactions, so this data is committed."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email, roles in ((USER, ("Sales User", "Sales Manager", "Projects User", "Item Manager")), (OTHER, ("Employee",))):
			if not frappe.db.exists("User", email):
				user = frappe.new_doc("User")
				user.update({"email": email, "first_name": "Changes", "send_welcome_email": 0})
				user.insert()
				user.add_roles(*roles)
		frappe.db.set_value("User", OTHER, "user_type", "System User")
		settings = frappe.get_doc("Dictation Settings")
		settings.update({"assistant_enabled": 1, "runner_token": secrets.token_urlsafe(32), "price_research": "Never"})
		settings.save()
		frappe.db.commit()

	def setUp(self):
		frappe.set_user("Administrator")
		for doctype in ("Dictation Task", "Record Change", "Assistant Memory", "Saved Instruction"):
			frappe.db.delete(doctype)
		self.lead = frappe.get_doc({"doctype": "Lead", "lead_name": "Change Lead", "job_title": "Owner", "lead_owner": None}).insert().name
		frappe.db.commit()

	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.commit()

	def job(self, text="change it", user=USER, photos="[]"):
		frappe.set_user(user)
		api.send(secrets.token_hex(8), text, "/desk", photos=photos)
		frappe.set_user("Administrator")
		frappe.db.commit()
		job = queue._claim()
		frappe.db.commit()
		return job

	def call(self, job, tool, /, **arguments):
		result = gateway.call_tool(gateway._task_for_grant(job["grant"]), tool, arguments)
		return result["isError"], result["content"][0]["text"]

	def read(self, job, doctype, name):
		error, text = self.call(job, "get_document", doctype=doctype, name=name)
		self.assertFalse(error, text)

	def finish(self, job, *entries):
		frappe.set_user("Guest")
		queue._complete(job["task"], job["grant"], json.dumps({"question": None, "tasks": list(entries)}))
		self.assertEqual(frappe.session.user, "Guest")
		frappe.set_user(USER)
		return changes.views({"task": job["task"]})

	def make(self, proposal, text="change it", user=USER, read=True, **more):
		job = self.job(text, user)
		if read and proposal["name"]:
			self.read(job, proposal["doctype"], proposal["name"])
		return self.finish(job, entry(change=proposal, **more))[0]

	def value(self, field, doctype="Lead", name=None):
		return frappe.db.get_value(doctype, name or self.lead, field)

	def test_change_and_undo(self):
		made = self.make(change("Lead", self.lead, job_title="Foreman", mobile_no="780 555 0199"))
		self.assertEqual((made["status"], self.value("job_title"), self.value("mobile_no")), ("Applied", "Foreman", "780 555 0199"))
		self.assertIn({"label": "Job Title", "before": "Owner", "after": "Foreman"}, [{k: d[k] for k in ("label", "before", "after")} for d in made["diff"]])
		self.assertEqual(self.value("modified_by"), USER)
		self.assertEqual([c["name"] for c in api.my_tasks()["changes"]], [made["name"]])
		out = changes.undo(made["name"])
		self.assertEqual((out["status"], out["kept"], self.value("job_title"), self.value("mobile_no") or ""), ("Undone", 0, "Owner", ""))
		self.assertRaises(frappe.ValidationError, changes.undo, made["name"])

	def test_undo_keeps_what_was_changed_since(self):
		made = self.make(change("Lead", self.lead, job_title="Foreman", mobile_no="780 555 0199"))
		doc = frappe.get_doc("Lead", self.lead)
		doc.job_title = "Boss"
		doc.save(ignore_permissions=True)
		out = changes.undo(made["name"])
		self.assertEqual((out["kept"], self.value("job_title"), self.value("mobile_no") or ""), (1, "Boss", ""))

	def test_checked_can_still_be_undone(self):
		made = self.make(change("Lead", self.lead, job_title="Foreman"))
		changes.checked(json.dumps([made["name"]]))
		self.assertEqual(api.my_tasks()["changes"], [])
		changes.undo(made["name"])
		self.assertEqual(self.value("job_title"), "Owner")

	def test_a_record_changed_meanwhile_is_not_overwritten(self):
		job = self.job()
		self.read(job, "Lead", self.lead)
		doc = frappe.get_doc("Lead", self.lead)
		doc.job_title = "Boss"
		doc.save()
		frappe.db.commit()
		made = self.finish(job, entry(change=change("Lead", self.lead, job_title="Foreman")))[0]
		self.assertEqual((made["status"], self.value("job_title")), ("Failed", "Boss"))
		self.assertIn("changed since", made["reason"])

	def test_it_must_have_been_read(self):
		made = self.make(change("Lead", self.lead, job_title="Foreman"), read=False)
		self.assertEqual((made["status"], self.value("job_title")), ("Waiting", "Owner"))
		# A list counts as reading.
		job = self.job()
		self.call(job, "list_documents", doctype="Lead", filters={"name": self.lead}, fields=["name", "job_title"])
		made = self.finish(job, entry(change=change("Lead", self.lead, job_title="Foreman")))[0]
		self.assertEqual((made["status"], self.value("job_title")), ("Applied", "Foreman"))

	def test_refused(self):
		job = self.job(user="Administrator")
		self.read(job, "Lead", self.lead)
		customer = frappe.get_doc({"doctype": "Customer", "customer_name": "Refuse Client", "customer_type": "Individual"}).insert().name
		frappe.db.commit()
		self.read(job, "Customer", customer)
		for bad in (
			{"action": "update", "doctype": "User", "name": "Administrator", "values": [{"field": "first_name", "value": "x"}]},
			{"action": "update", "doctype": "System Settings", "name": "System Settings", "values": [{"field": "app_name", "value": "x"}]},
			{"action": "create", "doctype": "Custom Field", "values": [{"field": "fieldname", "value": "x"}]},
			{"action": "create", "doctype": "Server Script", "values": [{"field": "script", "value": "x"}]},
			{"action": "create", "doctype": "Payment Entry", "values": [{"field": "paid_amount", "value": "5"}]},
			{"action": "create", "doctype": "Sales Invoice", "values": [{"field": "remarks", "value": "x"}]},
			{"action": "update", "doctype": "Dictation Settings", "name": "Dictation Settings", "values": [{"field": "price_stores", "value": "x"}]},
			{"action": "update", "doctype": "Assistant Memory", "name": "x", "values": [{"field": "text", "value": "x"}]},
			*(
				{"action": "update", "doctype": "Lead", "name": self.lead, "values": [{"field": f, "value": v}]}
				for f, v in (("docstatus", "1"), ("owner", OTHER), ("nope", "x"), ("status", "Made up"), ("lead_owner", OTHER), ("naming_series", "x"),
					("lead_name`", "x"), ("no_of_employees", "x"))
			),
			{"action": "update", "doctype": "Customer", "name": customer, "values": [], "rows": [
				{"table": "portal_users", "row": None, "remove": False, "values": [{"field": "user", "value": OTHER}]}]},
			{"action": "update", "doctype": "Lead", "name": self.lead, "values": []},
			{"action": "delete", "doctype": "Lead", "name": self.lead, "values": []},
			{"action": "comment", "doctype": "Lead", "name": self.lead, "comment": " "},
		):
			self.assertTrue(self.call(job, "check_change", **bad)[0], bad)
		good = {"action": "update", "doctype": "Lead", "name": self.lead, "values": [{"field": "job_title", "value": "x"}]}
		self.assertFalse(self.call(job, "check_change", **good)[0])
		self.assertEqual(self.value("job_title"), "Owner")

	def test_submitted_records_are_left_alone(self):
		quotation = frappe.new_doc("Quotation")
		quotation.update({"quotation_to": "Lead", "party_name": self.lead, "order_type": "Sales"})
		quotation.append("items", {"item_name": "Deck", "qty": 1, "uom": "Nos", "conversion_factor": 1, "rate": 5})
		quotation.insert()
		quotation.submit()
		frappe.db.commit()
		made = self.make(change("Quotation", quotation.name, valid_till="2030-01-31"))
		self.assertEqual(made["status"], "Failed")

	def test_permissions(self):
		job = self.job(user=OTHER)
		changes.saw(job["task"], "Lead", self.lead)
		frappe.set_user("Guest")
		queue._complete(job["task"], job["grant"], json.dumps({"question": None, "tasks": [entry(change=change("Lead", self.lead, job_title="x"))]}))
		frappe.set_user(OTHER)
		[made] = changes.views({"task": job["task"]})
		self.assertEqual((made["status"], self.value("job_title")), ("Failed", "Owner"))
		frappe.set_user(USER)
		for call in (changes.apply, changes.discard, changes.undo):
			self.assertRaises(frappe.DoesNotExistError, call, made["name"])
		self.assertRaises(frappe.DoesNotExistError, changes.checked, json.dumps([made["name"]]))

	def test_new_records_wait(self):
		made = self.make(change("Task", None, "create", subject="Order lumber", exp_end_date="2030-01-31"))
		self.assertEqual((made["status"], frappe.db.count("Task", {"subject": "Order lumber"})), ("Waiting", 0))
		made = changes.apply(made["name"])
		self.assertEqual((made["status"], self.value("subject", "Task", made["record"])), ("Applied", "Order lumber"))
		frappe.set_user("Administrator")
		frappe.db.set_value("Record Change", made["name"], "owner", "Administrator")
		changes.undo(made["name"])
		self.assertFalse(frappe.db.exists("Task", made["record"]))

	def test_a_made_record_that_was_changed_is_not_deleted(self):
		made = changes.apply(self.make(change("ToDo", None, "create", description="Call back"))["name"])
		doc = frappe.get_doc("ToDo", made["record"])
		doc.priority = "High"
		doc.save()
		self.assertRaises(frappe.ValidationError, changes.undo, made["name"])
		self.assertTrue(frappe.db.exists("ToDo", made["record"]))

	def test_held(self):
		made = self.make(change("Lead", self.lead, annual_revenue="5000"))
		self.assertEqual((made["status"], self.value("annual_revenue")), ("Waiting", 0))
		self.assertEqual(self.make(change("Lead", self.lead, annual_revenue="5000"), text="revenue is 5,000")["status"], "Applied")
		# Many at once.
		job = self.job()
		self.read(job, "Lead", self.lead)
		made = self.finish(job, *[entry(change=change("Lead", self.lead, job_title=f"x{i}")) for i in range(6)])
		self.assertEqual({m["status"] for m in made}, {"Waiting"})
		changes.discard(made[0]["name"])
		self.assertRaises(frappe.ValidationError, changes.apply, made[0]["name"])
		# After reading a file.
		job = self.job()
		self.read(job, "Lead", self.lead)
		self.call(job, "search_documents", query="lead")
		self.assertEqual(self.finish(job, entry(change=change("Lead", self.lead, job_title="y")))[0]["status"], "Waiting")
		# When saving it could send a message.
		frappe.set_user("Administrator")
		note = frappe.get_doc({"doctype": "Notification", "name": "dd test", "subject": "x", "document_type": "Lead", "event": "Save", "channel": "Email",
			"message": "x", "enabled": 1, "recipients": [{"receiver_by_role": "Sales User"}]}).insert()
		made = self.make(change("Lead", self.lead, job_title="z"))
		self.assertEqual(made["status"], "Waiting")
		note.delete(ignore_permissions=True)

	def test_lists_inside_a_record(self):
		contact = frappe.get_doc({"doctype": "Contact", "first_name": "Pat", "phone_nos": [{"phone": "780 555 0001", "is_primary_mobile_no": 1}]}).insert()
		customer = frappe.get_doc({"doctype": "Customer", "customer_name": "Row Client", "customer_type": "Individual"}).insert()
		contact.append("links", {"link_doctype": "Customer", "link_name": customer.name})
		contact.save()
		customer.customer_primary_contact = contact.name
		customer.save()
		frappe.db.commit()
		row = contact.phone_nos[0].name
		rows = [{"table": "phone_nos", "row": row, "remove": False, "values": [{"field": "phone", "value": "780 555 0002"}]}]
		made = self.make(change("Contact", contact.name, rows=rows))
		self.assertEqual((made["status"], made["reason"]), ("Applied", None))
		self.assertEqual((self.value("mobile_no", "Contact", contact.name), self.value("mobile_no", "Customer", customer.name)), ("780 555 0002",) * 2)
		changes.undo(made["name"])
		self.assertEqual((self.value("mobile_no", "Contact", contact.name), self.value("mobile_no", "Customer", customer.name)), ("780 555 0001",) * 2)
		made = self.make(change("Contact", contact.name, rows=[{"table": "email_ids", "row": None, "remove": False, "values": [{"field": "email_id", "value": "pat@example.com"}]}]))
		self.assertEqual((made["status"], self.value("email_id", "Contact", contact.name)), ("Applied", "pat@example.com"))
		changes.undo(made["name"])
		self.assertFalse(self.value("email_id", "Contact", contact.name))
		made = self.make(change("Contact", contact.name, rows=[{"table": "phone_nos", "row": row, "remove": True, "values": []}]))
		self.assertEqual(made["status"], "Waiting")
		made = changes.apply(made["name"])
		self.assertEqual((made["status"], frappe.db.count("Contact Phone", {"parent": contact.name})), ("Applied", 0))
		changes.undo(made["name"])
		self.assertEqual(self.value("mobile_no", "Contact", contact.name), "780 555 0001")

	def test_comment(self):
		made = self.make(change("Lead", self.lead, "comment", comment="Gate code <b>later</b>"))
		comment = frappe.get_all("Comment", {"reference_name": self.lead, "comment_type": "Comment"}, ["name", "content"])
		self.assertEqual((made["status"], len(comment)), ("Applied", 1))
		self.assertNotIn("<b>", comment[0].content)
		changes.undo(made["name"])
		self.assertFalse(frappe.db.exists("Comment", comment[0].name))

	def test_prepared_actions_do_nothing(self):
		made = self.make(change("Lead", self.lead, "prepare"), kind="prepare", notes="Delete it there.")
		self.assertEqual((made["status"], made["record"]), ("Waiting", self.lead))
		self.assertIn("Delete it there.", made["reason"])
		self.assertRaises(frappe.ValidationError, changes.apply, made["name"])
		self.assertTrue(frappe.db.exists("Lead", self.lead))

	def test_erpnext_refusing_leaves_nothing_behind(self):
		made = self.make(change("Lead", self.lead, email_id="not an email", job_title="x"))
		self.assertEqual((made["status"], self.value("job_title")), ("Failed", "Owner"))
		self.assertTrue(made["reason"])

	# --- memory ---------------------------------------------------------------

	def remember(self, kind="remember", **more):
		return entry(kind=kind, memory={"store": "memory", "name": None, "title": None, "when_to_use": None, "text": None, **more})

	def test_memory(self):
		[made] = self.finish(self.job(), self.remember(text="Round totals to the nearest five dollars"))
		self.assertEqual(made["status"], "Applied")
		job = self.job()
		self.assertIn("nearest five dollars", job["prompt"])
		self.finish(job, self.remember(name=made["record"], text="Never round"))
		job = self.job()
		self.assertIn("Never round", job["prompt"])
		self.assertNotIn("nearest five", job["prompt"])
		self.assertNotIn("Never round", self.job(user=OTHER)["prompt"])
		[gone] = self.finish(self.job(), self.remember("forget", name=made["record"]))
		self.assertNotIn("Never round", memory.for_prompt(USER))
		changes.undo(gone["name"])
		self.assertIn("Never round", memory.for_prompt(USER))

	def test_instructions(self):
		saved = self.remember(store="instruction", title="How I write quotes", when_to_use="Any quote", text="Start with demolition.")
		[made] = self.finish(self.job(), saved)
		job = self.job()
		self.assertIn("How I write quotes", job["prompt"])
		self.assertNotIn("demolition", job["prompt"])
		self.assertIn("demolition", self.call(job, "read_instruction", id=made["record"])[1])
		self.assertTrue(self.call(self.job(user=OTHER), "read_instruction", id=made["record"])[0])
		# Not for lookups that read the web, or for receipts.
		task = gateway._task_for_grant(job["grant"])
		for kind in ("Price", "Receipt"):
			self.assertTrue(gateway.call_tool(frappe._dict({**task, "kind": kind}), "read_instruction", {"id": made["record"]})["isError"])

	# --- files ----------------------------------------------------------------

	def file(self, name, content, user=USER, **more):
		frappe.set_user(user)
		doc = frappe.get_doc({"doctype": "File", "file_name": name, "is_private": 1, "content": content, **more}).insert(ignore_permissions=True)
		frappe.set_user("Administrator")
		frappe.db.commit()
		return doc.name

	def test_files_sent_with_a_request(self):
		from docx import Document
		from openpyxl import Workbook

		from desk_dictation.tests.test_receipts import pdf

		word, sheet = Document(), Workbook()
		word.add_paragraph("Scope of work")
		word.add_table(1, 2).rows[0].cells[1].text = "Cedar soffit"
		sheet.active.append(["Cedar post", 31.5])
		streams = []
		for book in (word, sheet):
			out = io.BytesIO()
			book.save(out)
			streams.append(out.getvalue())
		names = [self.file("a.docx", streams[0]), self.file("b.xlsx", streams[1]), self.file("c.pdf", pdf(["Invoice 5561"])), self.file("d.csv", b"x,y\n1,2")]
		job = self.job(photos=json.dumps(names))
		self.assertEqual((len(job["files"]), job["photos"]), (4, 0))
		read = [self.call(job, "read_file", number=i)[1] for i in range(1, 5)]
		self.assertIn("Cedar soffit", read[0])
		self.assertIn("31.5", read[1])
		self.assertIn("Invoice 5561", read[2])
		self.assertIn("1,2", read[3])
		for number in (0, 5, "1"):
			self.assertTrue(self.call(job, "read_file", number=number)[0])
		self.assertTrue(self.call(self.job(), "read_file", number=1)[0])
		self.assertFalse(frappe.db.exists("Document Text", {"file": names[0]}))

	def test_broken_file(self):
		job = self.job(photos=json.dumps([self.file("broken.docx", b"not a Word file at all")]))
		self.assertTrue(self.call(job, "read_file", number=1)[0])

	def test_long_files_come_in_parts(self):
		job = self.job(photos=json.dumps([self.file("long.txt", ("word " * 8000).encode())]))
		page = json.loads(self.call(job, "read_file", number=1, part=2)[1])
		self.assertEqual((page["part"], page["parts"]), (2, 3))

	def test_document_search(self):
		name = self.file("soffit spec.txt", b"The zzsoffit must be cedar.", attached_to_doctype="Lead", attached_to_name=self.lead)
		hidden = self.file("zzsoffit.txt", b"zzsoffit hidden", attached_to_doctype="System Settings", attached_to_name="System Settings")
		sent = self.file("zzsoffit2.txt", b"zzsoffit sent", user=USER)
		for file in (name, hidden, sent):
			documents.index(file)
		frappe.db.commit()
		job = self.job()
		found = json.loads(self.call(job, "search_documents", query="zzsoffit cedar")[1])
		self.assertEqual({f["document"] for f in found}, {name, sent})
		self.assertIn("cedar", self.call(job, "read_document", document=name)[1])
		self.assertTrue(self.call(job, "read_document", document=hidden)[0])
		other = self.job(user=OTHER)
		self.assertEqual(json.loads(self.call(other, "search_documents", query="zzsoffit")[1]), [])
		self.assertTrue(self.call(other, "read_document", document=name)[0])
		frappe.delete_doc("File", name)
		self.assertFalse(frappe.db.exists("Document Text", {"file": name}))

	def test_what_a_material_is_for_is_left_out_of_its_price_search(self):
		for text, product in (
			("2x10x8 pressure-treated lumber - stair stringers", "2x10x8 pressure-treated lumber"),
			("Trex decking - 12 ft boards", "Trex decking - 12 ft boards"), ("Deck", "Deck"), ("Deck - stairs", "Deck - stairs"),
		):
			self.assertEqual(research.material(text), product)
