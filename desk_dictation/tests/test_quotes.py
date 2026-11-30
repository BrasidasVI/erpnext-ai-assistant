import json
import secrets
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_months, getdate

from desk_dictation import api, files
from desk_dictation.agent import queue
from desk_dictation.quotes import confirm as confirming
from desk_dictation.quotes import draft as drafts

USER = "dd-quote@example.com"
OTHER = "dd-quote-other@example.com"


def entry(kind="lead_and_estimate", name="Jordan Lee", lines=None, **client):
	base = {"spoken_name": name, "match": "none", "doctype": None, "record": None, "phone": None, "email": None, "address": None, "city": None, "state": None, "pincode": None}
	return {
		"kind": kind, "summary": f"Quote for {name}", "client": {**base, **client}, "notes": None, "missing": ["email"],
		"lines": lines if lines is not None else [
			{"description": "Deck boards", "qty": 20, "unit": "Nos", "item": "DD-TREX"},
			{"description": "Remove old deck", "qty": 1, "unit": "Nos", "item": None},
		],
	}


def change(op, line=None, field=None, value=None):
	return {"op": op, "line": line, "field": field, "value": value}


class TestQuotes(IntegrationTestCase):
	"""Needs a site with a company: dev/test.sh makes one."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email in (USER, OTHER):
			if not frappe.db.exists("User", email):
				user = frappe.new_doc("User")
				user.update({"email": email, "first_name": "Quote", "send_welcome_email": 0})
				for role in ("Sales User", "Sales Manager", "Stock User", "Item Manager"):
					user.append("roles", {"role": role})
				user.insert()
		cls.price_list = frappe.db.get_single_value("Selling Settings", "selling_price_list")
		if not frappe.db.exists("Item", "DD-TREX"):
			frappe.get_doc({"doctype": "Item", "item_code": "DD-TREX", "item_name": "Trex", "item_group": "All Item Groups",
				"stock_uom": "Nos", "is_stock_item": 0}).insert()
		cls.price = frappe.db.get_value("Item Price", {"item_code": "DD-TREX", "price_list": cls.price_list})
		if not cls.price:
			cls.price = frappe.get_doc({"doctype": "Item Price", "item_code": "DD-TREX", "price_list": cls.price_list,
				"price_list_rate": 42}).insert().name
		for name in ("Hendricks Roofing",):
			if not frappe.db.exists("Customer", {"customer_name": name}):
				frappe.get_doc({"doctype": "Customer", "customer_name": name, "customer_type": "Company"}).insert()
		cls.customer = frappe.db.get_value("Customer", {"customer_name": "Hendricks Roofing"})

	def setUp(self):
		frappe.set_user(USER)
		frappe.db.set_value("Item Price", self.price, "price_list_rate", 42)

	def tearDown(self):
		frappe.set_user("Administrator")

	def make(self, *entries):
		name = api.send(secrets.token_hex(8), "said 12.50 and 20")["name"]
		task = queue.enqueue(name)
		return drafts.make_drafts(task, name, USER, list(entries or [entry()]))

	def confirm(self, name, **kwargs):
		view = drafts.get(name)
		kwargs.setdefault("create_anyway", True)
		kwargs.setdefault("unpriced_ok", True)
		reviewed = json.dumps({line["id"]: line["rate"] for line in view["lines"]})
		return confirming.confirm(name, view["revision"], reviewed=reviewed, **kwargs)

	def save(self, name, **values):
		return drafts.save(name, drafts.get(name)["revision"], json.dumps(values))

	def counts(self):
		return frappe.db.count("Lead"), frappe.db.count("Quotation")

	def test_lead_and_estimate(self):
		[name] = self.make()
		view = drafts.get(name)
		self.assertEqual([line["rate"] for line in view["lines"]], [42, None])
		result = self.confirm(name)
		quotation = frappe.get_doc("Quotation", result["quotation"])
		self.assertEqual((quotation.docstatus, quotation.quotation_to, quotation.party_name), (0, "Lead", result["lead"]))
		self.assertEqual([(r.qty, r.rate) for r in quotation.items], [(20, 42), (1, 0)])
		self.assertEqual(quotation.owner, USER)

	def test_unpriced_lines_are_listed_and_can_be_accepted(self):
		[name] = self.make()
		before = self.counts()
		result = self.confirm(name, unpriced_ok=False)
		self.assertEqual((result["status"], result["lines"]), ("unpriced", ["Line 2: Remove old deck"]))
		self.assertEqual(self.counts(), before)
		quotation = frappe.get_doc("Quotation", self.confirm(name)["quotation"])
		# Submitting is checked again, however it is done.
		self.assertRaisesRegex(frappe.ValidationError, "Remove old deck", quotation.submit)
		quotation.reload()
		files.submit_unpriced(quotation.name, json.dumps(["Line 1: something else"]))
		self.assertRaises(frappe.ValidationError, quotation.submit)
		quotation.reload()
		files.submit_unpriced(quotation.name, json.dumps(files.unpriced_lines(quotation.name)))
		quotation.submit()
		self.assertEqual(quotation.docstatus, 1)

	def test_priced_quotation_submits_and_a_gift_is_not_unpriced(self):
		[name] = self.make(entry(lines=[{"description": "Deck boards", "qty": 2, "unit": "Nos", "item": "DD-TREX"}]))
		self.assertEqual(self.confirm(name, unpriced_ok=False)["status"], "confirmed")
		quotation = frappe.get_doc("Quotation", drafts.get(name)["quotation"])
		quotation.items[0].update({"discount_percentage": 100, "rate": 0})
		quotation.save()
		self.assertEqual((quotation.items[0].rate, files.unpriced(quotation)), (0, []))
		quotation.submit()

	def test_line_text_is_not_repeated(self):
		long = "Supply and install cabinets. " + "Includes soft close hinges and crown moulding on every box. " * 4
		lines = [{"description": d, "qty": 1, "unit": "Nos", "item": i} for d, i in (("Remove old deck", None), (long, None), ("Trex", "DD-TREX"))]
		[name] = self.make(entry(lines=lines))
		rows = frappe.get_doc("Quotation", self.confirm(name)["quotation"]).items
		self.assertEqual((rows[0].item_name, rows[0].description or ""), ("Remove old deck", ""))
		self.assertEqual(f"{rows[1].item_name} {rows[1].description}", long.strip())
		self.assertLessEqual(len(rows[1].item_name), 140)
		self.assertEqual(rows[2].description or "", "")
		for text in ("x" * 300, "word " * 60, "a. b", "First part\nsecond " + "y" * 200):
			start, rest = confirming.split_name(text)
			self.assertEqual((start + rest).replace(" ", "").replace("\n", ""), text.replace(" ", "").replace("\n", ""))
			self.assertLessEqual(len(start), 140)

	def test_valid_till_follows_the_site_default(self):
		frappe.db.set_single_value("CRM Settings", "default_valid_till", "45")
		try:
			[name] = self.make()
			quotation = frappe.get_doc("Quotation", self.confirm(name)["quotation"])
			self.assertEqual((quotation.valid_till - quotation.transaction_date).days, 45)
		finally:
			frappe.db.set_single_value("CRM Settings", "default_valid_till", "")
		[name] = self.make()
		quotation = frappe.get_doc("Quotation", self.confirm(name)["quotation"])
		self.assertEqual(quotation.valid_till, getdate(add_months(quotation.transaction_date, 1)))

	def test_dictated_address_becomes_an_address(self):
		where = {"address": "12 Elm St\nUnit 4", "city": "Edmonton", "state": "Alberta", "pincode": "T5J 0N3"}
		[name] = self.make(entry(**where))
		result = self.confirm(name)
		quotation = frappe.get_doc("Quotation", result["quotation"])
		address = frappe.get_doc("Address", quotation.customer_address)
		self.assertEqual((address.address_line1, address.address_line2, address.city, address.pincode, address.address_type),
			("12 Elm St", "Unit 4", "Edmonton", "T5J 0N3", "Billing"))
		self.assertTrue(address.has_link("Lead", result["lead"]) and address.country)
		self.assertIn("12 Elm St", quotation.address_display)
		comments = {"reference_doctype": "Quotation", "reference_name": quotation.name, "comment_type": "Comment"}
		self.assertFalse(frappe.db.exists("Comment", {**comments, "content": ("like", "%Elm%")}))

		def count():
			return frappe.db.count("Dynamic Link", {"parenttype": "Address", "link_doctype": "Lead", "link_name": result["lead"]})

		existing = {"doctype": "Lead", "record": result["lead"], "match": "certain"}
		# Said again for the same client: reused, however it is punctuated.
		[name] = self.make(entry("estimate", **existing, address="12 Elm St., unit 4", city="edmonton"))
		self.assertEqual(frappe.db.get_value("Quotation", self.confirm(name)["quotation"], "customer_address"), address.name)
		self.assertEqual(count(), 1)
		# Another place: the billing address stays.
		[name] = self.make(entry("estimate", **existing, address="9 Lake Rd", city="Canmore"))
		other = frappe.get_doc("Quotation", self.confirm(name)["quotation"])
		self.assertEqual(other.customer_address, address.name)
		self.assertIn("9 Lake Rd", other.shipping_address)
		# Even when nothing is marked as primary.
		frappe.db.set_value("Address", address.name, "is_primary_address", 0)
		for where in ({"address": "9 Lake Rd", "city": "Canmore"}, {"address": "3 Hill St", "city": "Banff"}):
			[name] = self.make(entry("estimate", **existing, **where))
			self.assertEqual(frappe.db.get_value("Quotation", self.confirm(name)["quotation"], "customer_address"), address.name)
		self.assertEqual(count(), 3)

	def test_address_without_a_city_is_kept_as_a_comment(self):
		[name] = self.make(entry("lead", lines=[], address="12 Elm St"))
		before = frappe.db.count("Address")
		lead = self.confirm(name)["lead"]
		self.assertEqual(frappe.db.count("Address"), before)
		self.assertTrue(frappe.db.exists("Comment", {"reference_name": lead, "content": ("like", "%12 Elm St%")}))

	def test_lead_only_with_an_address(self):
		[name] = self.make(entry("lead", lines=[], address="1 Oak Ave", city="Calgary"))
		lead = self.confirm(name)["lead"]
		self.assertEqual(frappe.db.count("Dynamic Link", {"parenttype": "Address", "link_doctype": "Lead", "link_name": lead}), 1)

	def test_lead_only(self):
		[name] = self.make(entry("lead", lines=[]))
		before = self.counts()
		result = self.confirm(name)
		self.assertIsNone(result["quotation"])
		self.assertEqual(self.counts(), (before[0] + 1, before[1]))

	def test_existing_client(self):
		[name] = self.make(entry("estimate", doctype="Customer", record=self.customer, match="certain"))
		before = self.counts()
		result = self.confirm(name)
		self.assertIsNone(result["lead"])
		self.assertEqual(self.counts(), (before[0], before[1] + 1))
		self.assertEqual(frappe.db.get_value("Quotation", result["quotation"], "party_name"), self.customer)

	def test_uncertain_client_must_be_checked(self):
		[name] = self.make(entry("estimate", doctype="Customer", record=self.customer, match="possible"))
		self.assertEqual(self.confirm(name)["status"], "incomplete")
		self.save(name, party_type="Customer", party=self.customer)
		self.assertEqual(self.confirm(name)["status"], "confirmed")

	def test_switching_outcome_keeps_everything(self):
		[name] = self.make()
		before = drafts.get(name)
		for outcome in ("Lead only", "Estimate for existing client", "Lead and estimate"):
			after = self.save(name, outcome=outcome)
		for key in ("lines", "contact_name", "phone", "notes"):
			self.assertEqual(before[key], after[key])

	def test_nothing_before_confirm_and_double_tap_makes_one(self):
		before = self.counts()
		[name] = self.make()
		self.save(name, phone="780-555-0100")
		self.assertEqual(self.counts(), before)
		revision = drafts.get(name)["revision"]
		first = self.confirm(name)
		self.assertEqual(confirming.confirm(name, revision, create_anyway=True), first)
		self.assertEqual(self.counts(), (before[0] + 1, before[1] + 1))

	def test_failure_makes_nothing(self):
		[name] = self.make()
		before = self.counts()
		frappe.db.savepoint("dd")
		with patch.object(confirming, "_make_quotation", side_effect=frappe.ValidationError):
			self.assertRaises(frappe.ValidationError, self.confirm, name)
		# A failed request is rolled back by Frappe.
		frappe.db.rollback(save_point="dd")
		self.assertEqual(self.counts(), before)
		self.assertEqual(drafts.get(name)["status"], "Open")

	def test_missing_values_stay_blank_and_block(self):
		[name] = self.make(entry(lines=[{"description": "Posts", "qty": None, "unit": None, "item": None}]))
		line = drafts.get(name)["lines"][0]
		self.assertEqual((line["qty"], line["uom"], line["rate"]), (None, None, None))
		self.assertEqual(len(self.confirm(name)["problems"]), 2)

	def test_price_change_is_flagged_before_creating(self):
		[name] = self.make()
		view = drafts.get(name)
		reviewed = json.dumps({line["id"]: line["rate"] for line in view["lines"]})
		frappe.db.set_value("Item Price", self.price, "price_list_rate", 50)
		before = self.counts()
		result = confirming.confirm(name, view["revision"], create_anyway=True, reviewed=reviewed)
		self.assertEqual((result["status"], result["changes"][0]["now"]), ("price_changed", 50))
		self.assertEqual(self.counts(), before)
		self.assertEqual(self.confirm(name)["status"], "confirmed")

	def test_typed_price_is_kept(self):
		[name] = self.make()
		lines = drafts.get(name)["lines"]
		lines[0].update(rate=39.5, manual_rate=1)
		self.save(name, lines=lines)
		result = self.confirm(name)
		self.assertEqual(frappe.get_doc("Quotation", result["quotation"]).items[0].rate, 39.5)

	def test_possible_duplicate_is_asked_about(self):
		lead = frappe.get_doc({"doctype": "Lead", "lead_name": "Zed Q", "mobile_no": "(780) 555-0177", "email_id": "zed@example.com"}).insert()
		for fields in ({"name": "Zedd Q"}, {"name": "X", "phone": "780 555 0177"}, {"name": "X", "email": "ZED@example.com"}):
			[name] = self.make(entry(**fields))
			before = self.counts()
			result = self.confirm(name, create_anyway=False)
			self.assertEqual(result["status"], "possible_client", fields)
			self.assertIn(lead.name, [m["name"] for m in result["matches"]])
			self.assertEqual(self.counts(), before)

	def test_stale_page_cannot_overwrite(self):
		[name] = self.make()
		revision = drafts.get(name)["revision"]
		self.save(name, notes="newer")
		self.assertRaises(frappe.TimestampMismatchError, drafts.save, name, revision, json.dumps({"notes": "old"}))
		self.assertRaises(frappe.TimestampMismatchError, confirming.confirm, name, revision)

	def test_other_users_cannot_touch_a_draft(self):
		[name] = self.make()
		frappe.set_user(OTHER)
		for call in (lambda: drafts.get(name), lambda: drafts.save(name, 0, "{}"), lambda: drafts.discard(name),
			lambda: drafts.undo(name, 0), lambda: confirming.confirm(name, 0)):
			self.assertRaises(frappe.DoesNotExistError, call)

	def test_confirm_needs_erpnext_permission(self):
		[name] = self.make()
		user = frappe.get_doc("User", USER)
		with self.set_user("Administrator"):
			user.remove_roles("Sales User", "Sales Manager")
		before = self.counts()
		try:
			self.assertRaises(frappe.PermissionError, self.confirm, name)
			self.assertEqual(self.counts(), before)
		finally:
			with self.set_user("Administrator"):
				user.add_roles("Sales User", "Sales Manager")

	def test_dictated_edit_highlight_and_undo(self):
		[name] = self.make()
		start = drafts.get(name)
		one, two = (line["id"] for line in start["lines"])
		drafts.apply_edit(name, [
			change("set", field="phone", value="780-555-0101"),
			change("set_line", one, "qty", "24"),
			change("remove_line", two),
			change("add_line", "new1", "description", "Railing"),
			change("set_line", "new1", "qty", "3"),
		], "")
		view = drafts.get(name)
		self.assertEqual([(line["description"], line["qty"]) for line in view["lines"]], [("Deck boards", 24), ("Railing", 3)])
		self.assertIn("phone", view["changed"])
		# A value changed by hand afterwards survives Undo.
		lines = view["lines"]
		lines[0]["qty"] = 30
		self.save(name, lines=lines)
		undone = drafts.undo(name, drafts.get(name)["revision"])
		self.assertEqual(undone["kept"], 1)
		self.assertEqual([(line["description"], line["qty"]) for line in undone["lines"]], [("Deck boards", 30), ("Remove old deck", 1)])
		self.assertEqual(undone["phone"], "")

	def test_dictated_edit_keeps_manual_values(self):
		[name] = self.make()
		self.save(name, notes="Gate code 12", phone="780-555-0000")
		drafts.apply_edit(name, [change("set", field="email", value="a@example.com")], "")
		view = drafts.get(name)
		self.assertEqual((view["notes"], view["phone"], view["email"]), ("Gate code 12", "780-555-0000", "a@example.com"))

	def test_ai_cannot_invent_a_price_or_item(self):
		[name] = self.make()
		line = drafts.get(name)["lines"][1]["id"]
		drafts.apply_edit(name, [change("set_line", line, "rate", "999"), change("set_line", line, "item", "NOPE")], "make it twelve fifty")
		self.assertEqual(drafts.get(name)["lines"][1]["rate"], None)
		drafts.apply_edit(name, [change("set_line", line, "rate", "12.5")], "make it $12.50")
		self.assertEqual(drafts.get(name)["lines"][1]["rate"], 12.5)

	def test_unclear_edit_changes_nothing_until_answered(self):
		[name] = self.make()
		sent = api.send(secrets.token_hex(8), "make it cheaper")
		sent["task"] = queue.enqueue(sent["name"], kind="Edit", quote_draft=name)
		line = drafts.get(name)["lines"][0]["id"]
		changes = [change("set_line", line, "rate", "35")]
		frappe.set_user("Administrator")
		for reply in ({"question": "What price?", "other_request": "also a new lead", "find_prices": False, "price_store": None, "price_lines": [], "changes": changes},
			{"question": None, "other_request": "also a new lead", "find_prices": False, "price_store": None, "price_lines": [], "changes": changes}):
			frappe.db.set_value("Dictation Task", sent["task"], {"status": "Processing", "grant_hash": "h" * 64})
			row = frappe.db.get_value("Dictation Task", sent["task"],
				["name", "owner", "dictation", "kind", "quote_draft", "input", "conversation"], as_dict=True)
			queue._complete_edit(sent["task"], row, reply)
			frappe.set_user(USER)
			view = drafts.get(name)
			if reply["question"]:
				self.assertEqual((view["lines"][0]["rate"], view["edit"]["question"]), (42, "What price?"))
				self.assertEqual(frappe.db.count("Dictation Task", {"dictation": sent["name"]}), 1)
				api.answer(sent["task"], 0, "35 each")
			else:
				# The price was said in the answer, so it is accepted.
				self.assertEqual(view["lines"][0]["rate"], 35)
				self.assertEqual(frappe.db.count("Dictation Task", {"dictation": sent["name"]}), 2)
			frappe.set_user("Administrator")

	def test_finished_draft_cannot_be_changed_by_an_answer(self):
		[name] = self.make()
		sent = api.send(secrets.token_hex(8), "make it cheaper")
		sent["task"] = queue.enqueue(sent["name"], kind="Edit", quote_draft=name)
		frappe.db.set_value("Dictation Task", sent["task"], {"status": "Needs Input", "question": "?"})
		drafts.discard(name)
		self.assertRaises(frappe.ValidationError, api.answer, sent["task"], 0, "35")

	def test_default_tax_is_added(self):
		template = frappe.db.get_value("Sales Taxes and Charges Template", {"is_default": 1, "company": drafts.default_company()})
		self.assertTrue(template)
		[name] = self.make()
		quotation = frappe.get_doc("Quotation", self.confirm(name)["quotation"])
		self.assertEqual((quotation.taxes_and_charges, quotation.total), (template, 840))
		self.assertEqual((quotation.total_taxes_and_charges, quotation.grand_total), (42, 882))

	def test_edit_is_locked_while_running(self):
		[name] = self.make()
		doc = frappe.get_doc("Quote Draft", name)
		queue.enqueue(doc.dictation, kind="Edit", quote_draft=name)
		self.assertTrue(drafts.get(name)["busy"])
		self.assertRaises(frappe.ValidationError, self.save, name, notes="x")
		self.assertRaises(frappe.ValidationError, self.confirm, name)

	def test_several_drafts(self):
		first, second = self.make(entry(name="Ann A"), entry("lead", name="Bob B", lines=[]))
		self.assertEqual(len(drafts.get(first)["siblings"]), 2)
		result = self.confirm(first)
		self.assertEqual(result["next"], second)
		task = frappe.db.get_value("Quote Draft", second, "dictation_task")
		self.assertNotEqual(frappe.db.get_value("Dictation Task", task, "status"), "Done")
		drafts.discard(second)
		self.assertEqual(frappe.db.get_value("Dictation Task", task, "status"), "Done")
