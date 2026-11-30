import base64
import io
import json
import secrets
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, nowdate
from PIL import Image

from desk_dictation import api, receipts
from desk_dictation.agent import gateway, queue
from desk_dictation.quotes import research, shopping

USER = "dd-receipts@example.com"
OTHER = "dd-receipts-other@example.com"
TEXT = ["HOME DEPOT 7140", "2X10X8 PT SIENNA 3 25.48 76.44", "DECK SCREWS 500 1 34.29 34.29", "SUBTOTAL 110.73", "GST 5.54", "TOTAL 116.27"]


def pdf(lines) -> bytes:
	"""A one-page PDF with real text."""
	text = "BT /F1 12 Tf 50 750 Td 16 TL " + " ".join(f"({line}) Tj T*" for line in lines) + " ET"
	parts = [
		"<< /Type /Catalog /Pages 2 0 R >>", "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
		"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
		f"<< /Length {len(text)} >>\nstream\n{text}\nendstream", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
	]
	out, offsets = "%PDF-1.4\n", []
	for number, part in enumerate(parts, 1):
		offsets.append(len(out))
		out += f"{number} 0 obj\n{part}\nendobj\n"
	start = len(out)
	out += "xref\n0 6\n0000000000 65535 f \n" + "".join(f"{o:010d} 00000 n \n" for o in offsets)
	return (out + f"trailer << /Size 6 /Root 1 0 R >>\nstartxref\n{start}\n%%EOF").encode()


def picture(kind="JPEG") -> bytes:
	out = io.BytesIO()
	Image.new("RGB", (400, 600), tuple(secrets.token_bytes(3))).save(out, kind)
	return out.getvalue()


def reply(**kwargs):
	line = {"sku": None, "unit": None, "kind": "item"}
	return {"is_receipt": True, "store": "Home Depot", "date": nowdate(), "number": "R1", "currency": None, "subtotal": 110.73, "tax": 5.54,
		"total": 116.27, "note": None, "lines": [
			{**line, "description": "2X10X8 PT SIENNA", "qty": 3, "price": 25.48, "amount": 76.44},
			{**line, "description": "DECK SCREWS 500", "qty": 1, "price": 34.29, "amount": 34.29}], **kwargs}


class TestReceipts(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for email in (USER, OTHER):
			if not frappe.db.exists("User", email):
				user = frappe.new_doc("User")
				user.update({"email": email, "first_name": "Receipts", "send_welcome_email": 0})
				user.insert()
				user.add_roles("Sales User")

	def setUp(self):
		frappe.set_user("Administrator")
		for doctype in ("Dictation Task", "Found Price", "Store Receipt"):
			frappe.db.delete(doctype)
		settings = frappe.get_doc("Dictation Settings")
		settings.update({"assistant_enabled": 1, "runner_token": secrets.token_urlsafe(32), "price_days": 30, "receipts_user": USER, "receipts_from": "", "receipts_expense": 0})
		settings.save()
		frappe.set_user(USER)

	def tearDown(self):
		frappe.set_user("Administrator")

	def upload(self, content, name):
		return frappe.get_doc({"doctype": "File", "file_name": name, "is_private": 1, "content": content}).insert().name

	def add(self, content=None, name="receipt.pdf"):
		return receipts.add(json.dumps([self.upload(content or pdf(TEXT), name)]))["name"]

	def job(self):
		frappe.set_user("Guest")
		job = queue._claim()
		frappe.set_user(USER)
		return job

	def finish(self, job, data=None):
		frappe.set_user("Guest")
		queue._complete(job["task"], job["grant"], json.dumps(data or reply()))
		frappe.set_user(USER)

	def read(self, data=None, **kwargs):
		name = self.add(**kwargs)
		self.finish(self.job(), data)
		return frappe.get_doc("Store Receipt", name)

	def test_pdf_text_is_read_checked_and_saved_as_paid(self):
		name = self.add()
		job = self.job()
		self.assertIn("2X10X8 PT SIENNA", job["text"])
		self.assertEqual((job["photos"], job["kind"]), (0, "Receipt"))
		self.finish(job)
		doc = frappe.get_doc("Store Receipt", name)
		self.assertEqual((doc.status, doc.problems or "", len(doc.lines)), ("Needs Review", "", 2))
		self.assertEqual(api.my_tasks()["receipts"][0]["name"], name)
		receipts.confirm(name)
		receipts.confirm(name)
		rows = frappe.get_all("Found Price", ["product", "price", "source", "checked", "receipt", "found_on"], order_by="price")
		self.assertEqual([(r.price, r.source, r.checked, r.receipt) for r in rows], [(25.48, "Receipt", 1, name), (34.29, "Receipt", 1, name)])
		self.assertEqual(getdate(rows[0].found_on), getdate())
		self.assertFalse(frappe.db.get_value("Dictation Task", job["task"], "input"))

	def test_photos_and_scanned_pdfs_are_seen_as_pictures(self):
		for content, name in ((picture(), "a.jpg"), (picture("PDF"), "scan.pdf")):
			self.add(content, name)
			job = self.job()
			self.assertEqual(job["photos"], 1)
			task = gateway._task_for_grant(job["grant"])
			frappe.db.commit()  # the gateway reads in its own transaction
			block = gateway.call_tool(task, "get_photo", {"number": 1})["content"][0]
			self.assertEqual(Image.open(io.BytesIO(base64.b64decode(block["data"]))).format, "JPEG")
			for tool, arguments in (("list_documents", {"doctype": "Lead"}), ("make_pdf", {}), ("get_screen_context", {}), ("get_photo", {"number": 2})):
				self.assertTrue(gateway.call_tool(task, tool, arguments)["isError"], tool)
			self.assertEqual([t["name"] for t in gateway._listed(task)], ["get_photo"])
			self.finish(job)

	def test_damaged_pdf_does_not_stop_it(self):
		# Frappe refuses most of them at upload.
		with patch.object(receipts, "_pdf", return_value=b"%PDF-1.4 broken"):
			self.add()
			self.assertEqual((self.job()["kind"], receipts.text_of(frappe.db.get_value("Store Receipt", {}))), ("Receipt", ""))

	def test_arithmetic_and_invented_numbers_are_flagged(self):
		data = reply(subtotal=100, total=120, date=add_days(nowdate(), 5))
		data["lines"][0].update(amount=99.99, price=99.99)
		problems = self.read(data).problems
		for part in ("add up to", "Subtotal and tax", "Line 1: quantity", "Line 1: this amount is not", "No date"):
			self.assertIn(part, problems)

	def test_copy_is_flagged(self):
		self.read()
		self.assertIn("Looks like a copy", self.read().problems)

	def test_not_a_receipt_and_nothing_saved_from_discounts(self):
		self.assertEqual(self.read({**reply(), "is_receipt": False, "lines": [], "note": "A flyer"}).status, "Not a Receipt")
		data = reply(number="R2")
		for kind, line in zip(("discount", "fee"), data["lines"], strict=True):
			line["kind"] = kind
		doc = self.read(data, content=pdf([*TEXT, "x"]))
		receipts.confirm(doc.name)
		self.assertEqual(frappe.db.count("Found Price"), 0)

	def test_what_was_paid_wins_and_differences_are_listed(self):
		line = {"id": "a", "description": "2x10x8 pt lumber sienna", "item": None}
		entry = {"product": "2x10x8 PT Sienna", "store": "Home Depot", "price": 19.99, "currency": research._currency(), "unit": "each", "url": "https://x.ca/1"}
		research._record(entry, line, "Google Shopping", True)
		doc = self.read()
		[row] = receipts.confirm(doc.name)["changes"]
		self.assertEqual((row["paid"], row["price"]), (25.48, 19.99))
		frappe.db.set_value("Found Price", {"source": "Receipt", "price": 25.48}, "match_key", research.match_key(line["description"]))
		self.assertEqual(research.exact(line)["source"], "Receipt")

	def test_sizes_must_agree(self):
		alike = lambda a, b: receipts._alike(research.words(a), research.words(b))
		self.assertTrue(alike("2X10X8 PT SIENNA", "2 x 10 x 8 PT Sienna wood"))
		self.assertTrue(alike("2X10X8 PT SIENNA", "2x10 x 8 ft pressure-treated lumber for stringers"))
		self.assertTrue(alike("DECK SCREW 3IN 500PK", "Exterior deck screws, 3 in., box of 500"))
		self.assertFalse(alike("2X10X8 PT SIENNA", "2x6x8 PT Sienna"))
		self.assertFalse(alike("DECK SCREWS 500", "Deck screws 1000"))

	def test_draft_expense(self):
		frappe.set_user("Administrator")
		frappe.get_doc("User", USER).add_roles("Accounts User", "Accounts Manager", "Purchase Manager", "Purchase Master Manager")
		company = frappe.db.get_single_value("Global Defaults", "default_company")
		if not frappe.db.exists("Account", {"company": company, "account_name": "DD GST"}):
			parent = frappe.db.get_value("Account", {"company": company, "account_type": "Tax", "is_group": 1}) or frappe.db.get_value(
				"Account", {"company": company, "root_type": "Liability", "is_group": 1, "parent_account": ("is", "set")})
			frappe.get_doc({"doctype": "Account", "account_name": "DD GST", "company": company, "parent_account": parent, "account_type": "Tax"}).insert()
			account = frappe.db.get_value("Account", {"company": company, "account_name": "DD GST"})
			frappe.get_doc({"doctype": "Purchase Taxes and Charges Template", "title": "DD GST 5", "company": company, "taxes": [
				{"charge_type": "On Net Total", "account_head": account, "rate": 5, "description": "GST", "category": "Total", "add_deduct_tax": "Add"}]}).insert()
		frappe.db.set_single_value("Dictation Settings", "receipts_expense", 1)
		frappe.clear_document_cache("Dictation Settings", "Dictation Settings")
		frappe.set_user(USER)
		data = reply(store="Sample Centre #7123", subtotal=105.73, tax=5.29, total=111.02)
		data["lines"].append({"description": "PRO DISCOUNT", "sku": None, "qty": 1, "unit": None, "price": 0, "amount": -5, "kind": "discount"})
		doc = self.read(data)
		result = receipts.confirm(doc.name)
		self.assertIsNone(result["problem"], result)
		invoice = frappe.get_doc("Purchase Invoice", result["expense"])
		self.assertEqual((invoice.docstatus, invoice.supplier, invoice.bill_no, round(invoice.grand_total, 2)), (0, "Sample Centre", "R1", 111.02))
		self.assertEqual(len(frappe.get_all("File", {"attached_to_doctype": "Purchase Invoice", "attached_to_name": invoice.name})), 1)
		self.assertEqual(receipts.confirm(doc.name)["expense"], invoice.name)
		# A return is left to the user; prices are still saved.
		data = reply(number="R9")
		data["lines"][0]["kind"] = "return"
		other = self.read(data, content=pdf([*TEXT, "other"]))
		result = receipts.confirm(other.name)
		self.assertIn("returned", result["problem"])
		self.assertIsNone(result["expense"])

	def test_no_permission_still_saves_prices(self):
		frappe.db.set_single_value("Dictation Settings", "receipts_expense", 1)
		frappe.clear_document_cache("Dictation Settings", "Dictation Settings")
		doc = self.read(reply(store=f"Shop {secrets.token_hex(3)}", tax=0, total=110.73))
		with patch.object(receipts, "_purchase_invoice", side_effect=frappe.PermissionError("no")):
			result = receipts.confirm(doc.name)
		self.assertIn("not made", result["problem"])
		self.assertEqual(frappe.db.count("Found Price", {"receipt": doc.name}), 2)

	def test_others_cannot_touch_it(self):
		doc = self.read()
		upload = self.upload(picture(), "mine.jpg")
		frappe.set_user(OTHER)
		for call in (receipts.confirm, receipts.discard, receipts.read_again, receipts.what_changes):
			self.assertRaises(frappe.PermissionError, call, doc.name)
		self.assertRaises(frappe.ValidationError, receipts.add, json.dumps([upload]))
		self.assertEqual(api.my_tasks()["receipts"], [])

	def test_email_with_pdf(self):
		from frappe.email.receive import InboundMail

		frappe.set_user("Administrator")
		if not frappe.db.exists("Email Account", "DD Receipts"):
			frappe.get_doc({"doctype": "Email Account", "name": "DD Receipts", "email_account_name": "DD Receipts", "email_id": "receipts@example.com",
				"append_to": "Store Receipt", "attachment_limit": 10}).db_insert()
		account = frappe.get_doc("Email Account", "DD Receipts")
		body = base64.b64encode(pdf(TEXT)).decode()
		mail = "\r\n".join([
			"From: Home Depot <no-reply@e.homedepot.ca>", "To: receipts@example.com", "Subject: Your receipt", f"Message-ID: <{secrets.token_hex(6)}@x>",
			"Date: Sun, 29 Nov 2026 10:00:00 +0000", "MIME-Version: 1.0", 'Content-Type: multipart/mixed; boundary="b"', "", "--b",
			"Content-Type: text/html", "", "<p>Thank you. Order W123</p>", "--b", 'Content-Type: application/pdf; name="r.pdf"',
			"Content-Transfer-Encoding: base64", 'Content-Disposition: attachment; filename="r.pdf"', "", body, "--b--", "",
		])
		InboundMail(mail.encode(), account).process()
		name = frappe.db.get_value("Store Receipt", {"subject": "Your receipt"})
		self.assertTrue(name)
		frappe.get_doc("Dictation Settings").db_set("receipts_from", "rona.ca")
		frappe.clear_document_cache("Dictation Settings", "Dictation Settings")
		self.assertFalse(receipts._accepted("Home Depot <no-reply@e.homedepot.ca>", "rona.ca\nnothomedepot.ca"))
		self.assertTrue(receipts._accepted("Home Depot <no-reply@e.homedepot.ca>", "@homedepot.ca"))
		frappe.get_doc("Dictation Settings").db_set("receipts_from", "")
		frappe.clear_document_cache("Dictation Settings", "Dictation Settings")
		receipts.pick_up()
		doc = frappe.get_doc("Store Receipt", name)
		self.assertEqual((doc.status, doc.owner, doc.source), ("Reading", USER, "Email"))
		frappe.set_user(USER)
		job = self.job()
		self.assertIn("2X10X8 PT SIENNA", job["text"])
		self.assertIn("Order W123", job["text"])


class TestShopping(IntegrationTestCase):
	def test_results_are_cleaned(self):
		rows = [
			{"title": "PT 2x10x8", "source": "Home Depot", "price": "$25.48", "extracted_price": 25.48, "product_link": "https://g.ca/1"},
			{"title": "used", "source": "x", "price": "$1.00", "extracted_price": 1, "product_link": "https://g.ca/2", "second_hand_condition": "used"},
			{"title": "us", "source": "x", "price": "US$9.00", "extracted_price": 9, "product_link": "https://g.ca/3"},
			{"title": "bad link", "source": "x", "price": "$9.00", "extracted_price": 9, "product_link": "javascript:1"},
			{"title": "no price", "source": "x"},
		]
		self.assertEqual([r["title"] for r in shopping.results({"shopping_results": rows})], ["PT 2x10x8"])
		self.assertEqual(shopping.results({"error": "x"}), [])

	def key(self, **values):
		settings = frappe.get_doc("Dictation Settings")
		settings.update({"serpapi_key": "k" * 20, "serpapi_limit": 2, "serpapi_used": "", "home_depot_store": "", **values})
		settings.save()
		frappe.clear_document_cache("Dictation Settings", "Dictation Settings")
		frappe.cache.delete_value(shopping.LEFT)

	def tearDown(self):
		self.key(serpapi_key="")

	def test_monthly_limit_and_what_serpapi_says(self):
		self.key()
		with patch.object(shopping.requests, "get") as get:
			get.return_value.json.return_value = {"total_searches_left": 100, "shopping_results": []}
			for _n in range(4):
				shopping.search("boards")
			self.assertEqual(sum(call.args[0] == shopping.SERPAPI for call in get.call_args_list), 2)
			frappe.db.set_single_value("Dictation Settings", "serpapi_used", "2020-01: 99")
			self.assertEqual(shopping.left(), 2)  # a new month
			frappe.cache.delete_value(shopping.LEFT)
			get.return_value.json.return_value = {"total_searches_left": 1}
			self.assertEqual(shopping.left(), 1)  # used elsewhere
			shopping.search("boards")
			self.assertFalse(shopping.available())
		self.key(serpapi_key="")
		self.assertFalse(shopping.available())

	def test_the_same_search_costs_nothing_for_a_week(self):
		self.key(serpapi_limit=50)
		words = f"boards {secrets.token_hex(4)}"
		row = {"title": "B", "source": "S", "price": "$5.00", "extracted_price": 5, "product_link": "https://g.ca/1"}
		task = frappe.get_doc({"doctype": "Dictation Task", "status": "Processing", "kind": "Price"}).insert(ignore_permissions=True).name
		with patch.object(shopping.requests, "get") as get:
			get.return_value.json.return_value = {"total_searches_left": 100, "shopping_results": [row]}
			one, two = shopping.for_task(task, words), shopping.for_task(task, words.upper())
			self.assertEqual(sum(call.args[0] == shopping.SERPAPI for call in get.call_args_list), 1)
		self.assertEqual((one[0]["price"], two[0]["price"]), (5, 5))
		self.assertTrue(json.loads(frappe.db.get_value("Dictation Task", task, "log"))[1]["searched"][0]["cached"])

	def test_home_depot_results(self):
		rows = [{"title": "2x10", "brand": "PT", "price": 25.75, "currency": "CAD", "link": "https://hd.ca/1", "stock_information": {"store_stock_status": "In Stock"}},
			{"title": "usd", "price": 5, "currency": "USD", "link": "https://hd.ca/2"}, {"title": "none", "link": "https://hd.ca/3"}]
		self.assertEqual([(r["title"], r["stock"]) for r in shopping.home_depot_results({"products": rows})], [("PT 2x10", "In Stock")])

	def test_only_public_addresses(self):
		for url in ("http://example.com", "https://127.0.0.1/", "https://localhost/", "https://10.0.0.5/", "https://169.254.169.254/x", "https://db/", "file:///etc/passwd", "https://example.com:8443/"):
			self.assertFalse(shopping._public(url), url)

	def test_one_clear_price_in_the_page(self):
		page = lambda *offers: '<script type="application/ld+json">' + json.dumps({"@type": "Product", "offers": list(offers)}) + "</script>"
		offer = lambda price, currency="CAD": {"@type": "Offer", "price": price, "priceCurrency": currency}
		self.assertEqual(shopping.price_in(page(offer("1,025.48")), "CAD"), 1025.48)
		for bad in (page(), page(offer(1), offer(2)), page(offer(5, "USD")), "<script type='application/ld+json'>{bad</script>", ""):
			self.assertIsNone(shopping.price_in(bad, "CAD"))

	def test_same_price_again_only_gets_a_new_time(self):
		frappe.db.delete("Found Price")
		line = {"description": "Boards"}
		entry = {"product": "B", "store": "S", "price": 5, "currency": "CAD", "unit": "each", "url": "https://s.ca/1"}
		one = research._record(entry, line, "Store page", True)
		frappe.db.set_value("Found Price", one, "found_on", "2020-01-01 00:00:00")
		self.assertEqual(research._record(entry, line, "Store page", True), one)
		row = frappe.db.get_value("Found Price", one, ["found_on", "times_checked"], as_dict=True)
		self.assertEqual((row.found_on.year > 2020, row.times_checked), (True, 2))
		self.assertNotEqual(research._record({**entry, "price": 6}, line, "Store page", True), one)
		self.assertEqual(frappe.db.count("Found Price"), 2)
