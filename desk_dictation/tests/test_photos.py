import base64
import io
import json
import secrets

import frappe
from frappe.tests import IntegrationTestCase
from PIL import Image

from desk_dictation import api, photos
from desk_dictation.agent import gateway
from desk_dictation.quotes import confirm as confirming
from desk_dictation.quotes import draft as drafts
from desk_dictation.rooms import room as rooms
from desk_dictation.tests.test_quotes import entry

USER = "dd-photos@example.com"
OTHER = "dd-photos-other@example.com"
LINES = [{"description": "Remove old deck", "qty": 1, "unit": "Nos", "item": None}]


class TestPhotos(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email in (USER, OTHER):
			if not frappe.db.exists("User", email):
				user = frappe.new_doc("User")
				user.update({"email": email, "first_name": "Photos", "send_welcome_email": 0})
				user.insert()
				user.add_roles("Sales User", "Sales Manager")
		if not frappe.db.exists("Room Template", "Photo Room"):
			frappe.get_doc({"doctype": "Room Template", "title": "Photo Room", "position": 99}).insert()
			frappe.get_doc({"doctype": "Room Question", "template": "Photo Room", "section": "A", "label": "Size", "position": 1}).insert()
		settings = frappe.get_doc("Dictation Settings")
		settings.update({"assistant_enabled": 1, "runner_token": secrets.token_urlsafe(32)})
		settings.save()

	def setUp(self):
		frappe.set_user(USER)

	def tearDown(self):
		frappe.set_user("Administrator")

	def upload(self, private=1, name=None):
		out = io.BytesIO()
		Image.new("RGB", (9, 9), tuple(secrets.token_bytes(3))).save(out, "PNG")
		# Unique, so that two photos never share a file by accident.
		content = out.getvalue() + secrets.token_bytes(8)
		return frappe.get_doc({"doctype": "File", "file_name": name or "photo.png", "is_private": private, "content": content}).insert().name

	def send(self, *uploads, **kwargs):
		return api.send(secrets.token_hex(8), "a quote", photos=json.dumps(uploads), **kwargs)

	def names(self, doctype, name):
		return [p.file_name for p in photos.of(doctype, name)]

	def confirm(self, name):
		view = drafts.get(name)
		return confirming.confirm(name, view["revision"], create_anyway=True, unpriced_ok=True,
			reviewed=json.dumps({line["id"]: line["rate"] for line in view["lines"]}))

	def test_from_dictation_to_lead_and_quotation(self):
		first, second = self.upload(), self.upload()
		sent = self.send(first, second)
		self.assertEqual(len(photos.of("Dictation", sent["name"])), 2)
		[name] = drafts.make_drafts(sent["task"], sent["name"], USER, [entry(lines=LINES)])
		self.assertEqual(len(drafts.get(name)["photos"]), 2)
		self.assertEqual(photos.of("Dictation", sent["name"]), [])
		self.assertEqual(len(photos.remove("Quote Draft", name, first)), 1)
		result = self.confirm(name)
		for doctype, record in (("Lead", result["lead"]), ("Quotation", result["quotation"])):
			self.assertEqual(len(self.names(doctype, record)), 1, doctype)
		lead, quotation = (photos.of(d, result[k])[0] for d, k in (("Lead", "lead"), ("Quotation", "quotation")))
		self.assertEqual(lead.file_url, quotation.file_url)
		# Removing one copy keeps the other readable.
		frappe.delete_doc("File", lead.name, ignore_permissions=True)
		self.assertTrue(frappe.get_doc("File", quotation.name).get_content(encodings=[]).startswith(b"\x89PNG"))

	def test_every_draft_of_a_dictation_gets_the_photos(self):
		sent = self.send(self.upload())
		made = drafts.make_drafts(sent["task"], sent["name"], USER, [entry(lines=LINES), entry("lead", name="Al B", lines=[])])
		self.assertEqual([len(drafts.get(name)["photos"]) for name in made], [1, 1])

	def test_room_photos_are_named_after_the_room(self):
		sent = self.send(self.upload(), self.upload(), room_template="Photo Room")
		view = rooms.get(sent["room"])
		self.assertEqual(len(view["photos"]), 2)
		frappe.db.set_value("Dictation Task", sent["task"], "status", "Done")
		view = rooms.save(sent["room"], view["revision"], json.dumps({"title": "Main bath"}))
		quote = rooms.confirm(sent["room"], view["revision"])["quote_draft"]
		frappe.db.set_value("Dictation Task", {"quote_draft": quote}, "status", "Done")
		self.assertEqual([g["title"] for g in drafts.get(quote)["room_photos"]], ["Main bath"])
		line = {"id": "a", "description": "Tile", "qty": 1, "uom": "Nos"}
		drafts.save(quote, drafts.get(quote)["revision"], json.dumps({"contact_name": "Photo Client", "lines": [line]}))
		result = self.confirm(quote)
		self.assertEqual(self.names("Lead", result["lead"]), ["Main bath 1.png", "Main bath 2.png"])
		self.assertEqual(self.names("Quotation", result["quotation"]), ["Main bath 1.png", "Main bath 2.png"])

	def test_photos_sent_while_reviewing_join_that_draft(self):
		sent = self.send()
		[name] = drafts.make_drafts(sent["task"], sent["name"], USER, [entry(lines=LINES)])
		self.send(self.upload(), screen_doctype="Quote Draft", screen_name=name)
		self.assertEqual(len(photos.of("Quote Draft", name)), 1)
		photos.attach("Quote Draft", name, json.dumps([self.upload()]))
		self.assertEqual(len(photos.of("Quote Draft", name)), 2)

	def test_only_own_unused_private_photos_can_be_attached(self):
		mine, public, text = self.upload(), self.upload(private=0), self.upload(name="notes.zip")
		used = self.upload()
		self.send(used)
		frappe.set_user(OTHER)
		theirs = self.upload()
		self.assertRaises(frappe.ValidationError, self.send, mine)
		photos.forget(json.dumps([mine]))
		frappe.set_user(USER)
		self.assertTrue(frappe.db.exists("File", mine))
		for bad in (public, text, used, theirs, "none", ["like", "%"]):
			self.assertRaises(frappe.ValidationError, self.send, bad)
		photos.forget(json.dumps([mine, used]))
		self.assertFalse(frappe.db.exists("File", mine))
		self.assertTrue(frappe.db.exists("File", used))

	def test_others_cannot_change_a_drafts_photos(self):
		sent = self.send(self.upload())
		[name] = drafts.make_drafts(sent["task"], sent["name"], USER, [entry(lines=LINES)])
		[photo] = photos.of("Quote Draft", name)
		frappe.set_user(OTHER)
		upload = self.upload()
		for call in (
			lambda: photos.remove("Quote Draft", name, photo.name),
			lambda: photos.attach("Quote Draft", name, json.dumps([upload])),
			lambda: photos.attach("Lead", "x", json.dumps([upload])),
		):
			self.assertRaises(frappe.DoesNotExistError, call)
		frappe.set_user(USER)
		self.assertEqual(len(photos.of("Quote Draft", name)), 1)

	def test_sending_again_is_harmless(self):
		upload, client_id = self.upload(), secrets.token_hex(8)
		one = api.send(client_id, "a quote", photos=json.dumps([upload]))
		self.assertEqual(api.send(client_id, "a quote", photos=json.dumps([upload]))["name"], one["name"])
		self.assertEqual(len(photos.of("Dictation", one["name"])), 1)

	def test_lead_photos_follow_to_what_erpnext_makes_from_it(self):
		from erpnext.crm.doctype.lead.lead import make_customer, make_opportunity

		lead = frappe.get_doc({"doctype": "Lead", "lead_name": "Photo Lead"}).insert()
		photos.claim([self.upload()], "Lead", lead.name)
		opportunity = make_opportunity(lead.name).insert()
		customer = make_customer(lead.name).insert()
		self.assertEqual(len(photos.of("Opportunity", opportunity.name)), 1)
		self.assertEqual(len(photos.of("Customer", customer.name)), 1)

	def task(self, sent):
		return frappe.get_doc("Dictation Task", sent["task"])

	def test_the_ai_sees_only_the_photos_of_its_task(self):
		other = self.send(self.upload())
		sent = self.send(self.upload(), self.upload(name="broken.heic"))
		empty = self.send()
		frappe.db.commit()  # the gateway reads in its own transaction
		task = self.task(sent)
		self.assertEqual(len(photos.for_task(task)), 2)
		result = gateway.call_tool(task, "get_photo", {"number": 1})
		image = Image.open(io.BytesIO(base64.b64decode(result["content"][0]["data"])))
		self.assertEqual((result["content"][0]["type"], image.format, max(image.size)), ("image", "JPEG", 9))
		for number in (0, 3, -1, "1", None, True and 99):
			self.assertTrue(gateway.call_tool(task, "get_photo", {"number": number})["isError"], number)
		for doctype in ("File", "Dictation", "Quote Draft"):
			self.assertTrue(gateway.call_tool(task, "list_documents", {"doctype": doctype})["isError"], doctype)
		self.assertTrue(gateway.call_tool(self.task(empty), "get_photo", {"number": 1})["isError"])
		task.kind = "Scope"
		self.assertTrue(gateway.call_tool(task, "get_photo", {"number": 1})["isError"])
		self.assertEqual(len(photos.of("Dictation", other["name"])), 1)

	def test_large_photos_are_shrunk_for_the_ai(self):
		out = io.BytesIO()
		Image.new("RGB", (3000, 1500), "peru").save(out, "JPEG")
		file = frappe.get_doc({"doctype": "File", "file_name": "big.jpg", "is_private": 1, "content": out.getvalue()}).insert().name
		image = Image.open(io.BytesIO(base64.b64decode(photos.small_copy(file))))
		self.assertEqual(image.size, (1024, 512))

	def test_discarding_deletes_the_photos(self):
		sent = self.send(self.upload())
		one, two = drafts.make_drafts(sent["task"], sent["name"], USER, [entry(lines=LINES), entry(lines=LINES, name="Al B")])
		drafts.discard(one)
		self.assertEqual((photos.of("Quote Draft", one), len(photos.of("Quote Draft", two))), ([], 1))
		self.assertTrue(frappe.get_doc("File", photos.of("Quote Draft", two)[0].name).get_content(encodings=[]))
		room = self.send(self.upload(), room_template="Photo Room")["room"]
		rooms.discard(room)
		self.assertEqual(photos.of("Room Walkthrough", room), [])

	def test_discarding_a_quote_deletes_its_rooms_photos(self):
		sent = self.send(self.upload(), room_template="Photo Room")
		frappe.db.set_value("Dictation Task", sent["task"], "status", "Done")
		quote = rooms.confirm(sent["room"], rooms.get(sent["room"])["revision"])["quote_draft"]
		drafts.discard(quote)
		self.assertEqual(photos.of("Room Walkthrough", sent["room"]), [])

	def test_dismissing_deletes_photos_that_joined_no_draft(self):
		sent = self.send(self.upload())
		frappe.db.set_value("Dictation Task", sent["task"], "status", "Not Available")
		api.dismiss(sent["task"])
		self.assertEqual(photos.of("Dictation", sent["name"]), [])
