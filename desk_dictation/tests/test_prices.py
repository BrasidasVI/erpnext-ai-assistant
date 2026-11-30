import json
import secrets
from datetime import timedelta
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime

from desk_dictation import api
from desk_dictation.agent import gateway, queue
from desk_dictation.quotes import draft as drafts
from desk_dictation.quotes import research
from desk_dictation.tests.test_quotes import change, entry

USER = "dd-prices@example.com"
OTHER = "dd-prices-other@example.com"


def found(line, **kwargs):
	return {"line": line, "record": None, "product": "PT 2x10x8", "store": "Home Depot", "price": 25.48, "currency": "CAD",
		"unit": "each", "url": "https://www.homedepot.ca/p/1", "source": "search", "note": None, "shopping": None, **kwargs}


class TestPrices(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email in (USER, OTHER):
			if not frappe.db.exists("User", email):
				user = frappe.new_doc("User")
				user.update({"email": email, "first_name": "Prices", "send_welcome_email": 0})
				user.insert()
				user.add_roles("Sales User", "Sales Manager", "Stock User")
		cls.settings(assistant_enabled=1, runner_token=secrets.token_urlsafe(32))

	@classmethod
	def settings(cls, **values):
		frappe.set_user("Administrator")
		settings = frappe.get_doc("Dictation Settings")
		settings.update({"price_research": "Automatically", "price_days": 30, "price_markup": 0, **values})
		settings.save()
		frappe.clear_document_cache("Dictation Settings", "Dictation Settings")
		frappe.set_user(USER)

	def setUp(self):
		frappe.set_user("Administrator")
		frappe.db.delete("Dictation Task")
		frappe.db.delete("Found Price")
		self.settings()

	def tearDown(self):
		frappe.set_user("Administrator")

	def draft(self, *texts):
		sent = api.send(secrets.token_hex(8), "a quote")
		job = queue._claim()
		lines = [{"description": t, "qty": 1, "unit": "Nos", "item": None} for t in texts or ("2x10 x 8 pressure treated lumber",)]
		reply = {"question": None, "tasks": [{**entry(lines=lines), "answer": None}]}
		for field in ("city", "state", "pincode"):
			reply["tasks"][0]["client"].setdefault(field, None)
		frappe.set_user("Guest")  # as the runner is
		self.assertEqual(queue._complete(job["task"], job["grant"], json.dumps(reply))["status"], "Needs Review")
		frappe.set_user(USER)
		return frappe.db.get_value("Quote Draft", {"dictation": sent["name"]})

	def line(self, name, index=0):
		return drafts.get(name)["lines"][index]["id"]

	def finish(self, job, *prices, checked=()):
		frappe.set_user("Guest")
		try:
			return queue._complete(job["task"], job["grant"], json.dumps({"prices": list(prices)}), checked=json.dumps(list(checked)))
		finally:
			frappe.set_user(USER)

	def test_search_starts_by_itself_and_is_kept_apart(self):
		name = self.draft()
		self.assertEqual(queue._claim(), {})  # ordinary work does not wait behind it
		self.assertTrue(drafts.get(name)["searching"])
		job = queue._claim(prices=True)
		self.assertTrue(job["web"])
		self.assertNotIn("Jordan", job["text"] + job["prompt"])
		data = json.loads(job["text"])
		self.assertEqual((data["currency"], data["lines"][0]["description"]), (research._currency(), "2x10 x 8 pressure treated lumber"))
		task = gateway._task_for_grant(job["grant"])
		for tool in ("list_documents", "get_screen_context", "make_pdf", "search_manual"):
			self.assertTrue(gateway.call_tool(task, tool, {"doctype": "Lead"})["isError"], tool)

	def test_found_price_is_offered_saved_and_used_only_when_asked(self):
		self.settings(price_markup=10)
		name = self.draft()
		line, currency = self.line(name), research._currency()
		revision = drafts.get(name)["revision"]
		self.finish(queue._claim(prices=True), found(line, currency=currency), checked=[line])
		view = drafts.get(name)
		self.assertEqual((view["revision"], view["lines"][0]["rate"], view["searching"]), (revision, None, False))
		offer = view["offers"][line]
		self.assertEqual((offer["price"], offer["rate"], offer["checked"], offer["fresh"]), (25.48, 28.03, 1, True))
		self.assertEqual((offer["store"], offer["source"]), ("Home Depot", "Search result"))
		self.assertTrue(offer["found_on"])
		view = research.use_found(name, view["revision"], json.dumps([line, "zz"]))
		self.assertEqual((view["lines"][0]["rate"], view["offers"]), (28.03, {}))

	def test_saved_price_is_used_before_searching(self):
		name = self.draft()
		self.finish(queue._claim(prices=True), found(self.line(name), currency=research._currency()))
		again = self.draft("Pressure treated lumber, 2 x 10 x 8")  # other words, same product
		self.assertEqual(queue._claim(prices=True), {})
		self.assertEqual(len(drafts.get(again)["offers"]), 1)
		self.assertEqual(frappe.db.count("Found Price"), 1)
		# An old one is looked up again, but is still suggested to the search.
		frappe.db.set_value("Found Price", {"store": "Home Depot"}, "found_on", now_datetime() - timedelta(days=31))
		third = self.draft()
		job = queue._claim(prices=True)
		[saved] = json.loads(job["text"])["lines"][0]["saved"]
		self.assertFalse(saved["fresh"])
		self.finish(job, found(self.line(third), record=saved["record"], price=None))
		self.assertFalse(drafts.get(third)["offers"][self.line(third)]["fresh"])

	def test_google_shopping_comes_first_and_only_the_choice_is_the_ais(self):
		listed = [{"title": "PT 2x10x8", "store": "Rona", "price": 24.1, "link": "https://g.ca/1"}]
		with patch.object(research.shopping, "available", return_value=True), patch.object(research.shopping, "search", return_value=listed), \
			patch.object(frappe, "enqueue") as later:
			name = self.draft()
			self.assertEqual(queue._claim(prices=True), {})  # not before the lookups are done
			self.assertTrue(drafts.get(name)["searching"])
			research.prepare(later.call_args.kwargs["task"])
		job = queue._claim(prices=True)
		self.assertEqual(json.loads(job["text"])["lines"][0]["shopping"], listed)
		line = self.line(name)
		self.finish(job, found(line, shopping=0, price=1.0, store="Fake", url="https://fake.ca"), found(line, shopping=7))
		offer = drafts.get(name)["offers"][line]
		self.assertEqual((offer["price"], offer["store"], offer["source"], offer["checked"]), (24.1, "Rona", "Google Shopping", 1))

	def test_saved_page_is_read_again_without_ai(self):
		name = self.draft()
		self.finish(queue._claim(prices=True), found(self.line(name), source="page", currency=research._currency()))
		frappe.db.set_value("Found Price", {"store": "Home Depot"}, "found_on", now_datetime() - timedelta(days=40))
		with patch.object(research.shopping, "page_price", return_value=26.0), patch.object(frappe, "enqueue") as later:
			again = self.draft()
			research.prepare(later.call_args.kwargs["task"])
		self.assertEqual(queue._claim(prices=True), {})
		self.assertEqual(drafts.get(again)["offers"][self.line(again)]["price"], 26.0)
		self.assertEqual(frappe.db.count("Found Price"), 2)

	def test_bad_results_are_dropped(self):
		name = self.draft("Post one", "Post two")
		one, currency = self.line(name), research._currency()
		other = frappe.get_doc({"doctype": "Found Price", "product": "Unrelated thing", "price": 5, "found_on": now_datetime()})
		other.insert(ignore_permissions=True)
		bad = [found(one, currency=currency, **kw) for kw in (
			{"price": 0}, {"price": -4}, {"price": 10**7}, {"price": None}, {"url": "javascript:alert(1)"}, {"url": None}, {"url": "http://x.ca"},
			{"record": other.name}, {"record": "none"},
		)] + [found(one, currency="XXX"), found("not-a-line", currency=currency)]
		self.finish(queue._claim(prices=True), *bad)
		self.assertEqual((drafts.get(name)["offers"], frappe.db.count("Found Price")), ({}, 1))
		self.assertIn("0 of 2", frappe.db.get_value("Dictation Task", {"quote_draft": name, "kind": "Price"}, "summary"))

	def test_settings(self):
		self.settings(price_research="When asked")
		name = self.draft()
		self.assertEqual(queue._claim(prices=True), {})
		self.assertEqual(research.find(name)["started"], 1)
		self.assertEqual(research.find(name)["started"], 0)  # already searching
		self.settings(price_research="Never")
		self.assertEqual(research.find(self.draft("Glue"))["started"], 0)

	def test_asking_by_voice(self):
		self.settings(price_research="When asked")
		name = self.draft("2x10 x 8 pressure treated lumber", "Deck screws")
		api.send(secrets.token_hex(8), "look up prices at Rona", screen_doctype="Quote Draft", screen_name=name)
		job = queue._claim()
		first = self.line(name)
		frappe.set_user("Guest")
		queue._complete(job["task"], job["grant"], json.dumps({"changes": [], "other_request": None, "question": None,
			"find_prices": True, "price_store": "Rona", "price_lines": [first]}))
		frappe.set_user(USER)
		job = queue._claim(prices=True)
		self.assertEqual(json.loads(job["text"])["stores"], "Rona")
		self.assertEqual(len(json.loads(job["text"])["lines"]), 1)
		line = self.line(name)
		self.finish(job, found(line, currency=research._currency()))
		self.assertEqual(drafts.draft_for_ai(name)["lines"][0]["found_price"], 25.48)
		drafts.apply_edit(name, [change("use_found_price", line)], "use that price")
		view = drafts.get(name)
		self.assertEqual(view["lines"][0]["rate"], 25.48)
		self.assertIsNone(drafts.undo(name, view["revision"])["lines"][0]["rate"])

	def test_catalog_prices_are_not_searched(self):
		frappe.set_user("Administrator")
		if not frappe.db.exists("Item", "DD-PRICED"):
			frappe.get_doc({"doctype": "Item", "item_code": "DD-PRICED", "item_group": "All Item Groups", "stock_uom": "Nos", "is_stock_item": 0}).insert()
			price_list = frappe.db.get_single_value("Selling Settings", "selling_price_list")
			frappe.get_doc({"doctype": "Item Price", "item_code": "DD-PRICED", "price_list": price_list, "price_list_rate": 9}).insert()
		frappe.set_user(USER)
		name = self.draft()
		queue._claim(prices=True)
		doc = frappe.get_doc("Quote Draft", name)
		doc.lines = json.dumps([drafts.clean_line({"description": "x", "item": "DD-PRICED", "qty": 1, "uom": "Nos"})])
		frappe.set_user("Guest")
		self.assertEqual(research.unpriced(doc), [])
		self.assertEqual(frappe.session.user, "Guest")

	def test_others_cannot_use_it(self):
		name = self.draft()
		frappe.set_user(OTHER)
		for call in (lambda: research.find(name), lambda: research.progress(name), lambda: research.use_found(name, 0, "[]")):
			self.assertRaises(frappe.DoesNotExistError, call)
