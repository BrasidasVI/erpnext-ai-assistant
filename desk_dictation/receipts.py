"""Store receipts, photographed, uploaded or emailed. The AI reads them; the user confirms; prices paid are saved."""

import io
import json
import re
from datetime import datetime, time, timedelta
from pathlib import Path

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, getdate, now_datetime, strip_html

from desk_dictation import photos
from desk_dictation.quotes import research

MAX_FILES = 10
MAX_PAGES = 4
MAX_TEXT = 15_000
EMAILS_A_DAY = 50
KINDS = {"item": "Item", "discount": "Discount", "fee": "Fee", "return": "Return"}


def files(name: str) -> list[dict]:
	"""Its own files, and those of the email it came from."""
	held_by = [("Store Receipt", name)]
	emails = {"reference_doctype": "Store Receipt", "reference_name": name, "sent_or_received": "Received"}
	held_by += [("Communication", c) for c in frappe.get_all("Communication", emails, pluck="name", order_by="creation", limit=3)]
	out = []
	for doctype, held in held_by:
		found = {"attached_to_doctype": doctype, "attached_to_name": held}
		out += frappe.get_all("File", found, ["name", "file_name", "file_url", "content_hash"], order_by="creation")
	return [f for f in out if Path(f.file_name or "").suffix.lower() in (*photos.TYPES, ".pdf")][:MAX_FILES]


def _pdf(file: str) -> bytes:
	return frappe.get_doc("File", file).get_content(encodings=[])


def _pdf_pages(file: str) -> list[str]:
	"""The text of each page. A scanned page has next to none."""
	import pdfplumber

	try:
		with pdfplumber.open(io.BytesIO(_pdf(file))) as pdf:
			return [(page.extract_text() or "") for page in pdf.pages[:MAX_PAGES]]
	except Exception:
		# Damaged or locked: it is looked at as a picture, if it can be.
		return [""]


def text_of(name: str) -> str:
	parts = []
	for file in files(name):
		if file.file_name.lower().endswith(".pdf"):
			parts += [f"[{file.file_name}]\n{page}" for page in _pdf_pages(file.name) if len(page.strip()) > 40]
	emails = {"reference_doctype": "Store Receipt", "reference_name": name, "sent_or_received": "Received"}
	for content in frappe.get_all("Communication", emails, pluck="content", limit=3):
		spaced = re.sub(r"</(tr|p|div|li|h\d)>|<br\s*/?>", "\n", content or "", flags=re.I)
		spaced = re.sub(r"<(style|script)\b.*?</\1>", " ", spaced, flags=re.S | re.I)
		spaced = re.sub(r"</t[dh]>", "  ", spaced, flags=re.I)
		parts.append("[email]\n" + re.sub(r"\n\s*\n+", "\n", strip_html(spaced)))
	return "\n\n".join(parts)[:MAX_TEXT]


def images(name: str) -> list[tuple]:
	"""Photos, and PDF pages that have no text to read."""
	out = []
	for file in files(name):
		if file.file_name.lower().endswith(".pdf"):
			out += [(file.name, i) for i, page in enumerate(_pdf_pages(file.name)) if len(page.strip()) <= 40]
		else:
			out.append((file.name, None))
	return out[:MAX_FILES]


def image(name: str, number: int) -> str:
	import base64

	file, page = images(name)[number - 1]
	if page is None:
		return photos.small_copy(file, 1600)
	import pypdfium2

	document = pypdfium2.PdfDocument(_pdf(file))
	out = io.BytesIO()
	document[page].render(scale=2).to_pil().convert("RGB").save(out, "JPEG", quality=80)
	return base64.b64encode(out.getvalue()).decode()


# --- arriving ---------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def add(uploads: str):
	"""Photos or a PDF of one receipt, already uploaded by this user."""
	names = json.loads(uploads)
	if not isinstance(names, list) or not 0 < len(names) <= MAX_FILES:
		frappe.throw(_("Choose the receipt's photos or file"))
	doc = frappe.new_doc("Store Receipt")
	doc.insert()
	for upload in names:
		mine = {"name": str(upload), "owner": frappe.session.user, "is_private": 1, "attached_to_doctype": ("is", "not set")}
		file_name = frappe.db.get_value("File", mine, "file_name", for_update=True)
		if not file_name or Path(file_name).suffix.lower() not in (*photos.TYPES, ".pdf"):
			frappe.throw(_("A photo or file is missing. Add it again."))
		photos._move(str(upload), "Store Receipt", doc.name)
	read(doc.name, frappe.session.user)
	return {"name": doc.name}


def pick_up():
	"""Every few minutes: emailed receipts that have arrived. The email's files are saved after the receipt is."""
	settings = frappe.get_cached_doc("Dictation Settings")
	today = {"source": "Email", "status": ("!=", "New"), "creation": (">", now_datetime() - timedelta(days=1))}
	left = EMAILS_A_DAY - frappe.db.count("Store Receipt", today)
	for row in frappe.get_all("Store Receipt", {"status": "New", "sender": ("is", "set")}, ["name", "sender"], order_by="creation", limit=max(0, left)):
		if not _accepted(row.sender, settings.receipts_from):
			frappe.db.set_value("Store Receipt", row.name, {"status": "Discarded", "source": "Email", "note": _("Sender is not on the list")})
			continue
		user = settings.receipts_user
		if not user or not frappe.db.get_value("User", user, "enabled"):
			continue
		frappe.db.set_value("Store Receipt", row.name, {"owner": user, "source": "Email"}, update_modified=False)
		read(row.name, user)
	# A lookup whose background job was lost.
	lost = {"kind": "Price", "status": "Processing", "grant_expires": ("is", "not set"), "modified": ("<", now_datetime() - timedelta(minutes=10))}
	for task in frappe.get_all("Dictation Task", lost, pluck="name"):
		frappe.db.set_value("Dictation Task", task, "status", "Queued")


def _accepted(sender: str, listed: str) -> bool:
	listed = [line.strip().lower().lstrip("@") for line in (listed or "").splitlines() if line.strip()]
	address = (re.search(r"[^\s<>]+@[^\s<>]+", sender or "") or [""])[0].lower()
	return not listed or any(address == item or address.endswith(("@" + item, "." + item)) for item in listed)


def read(name: str, owner: str):
	from desk_dictation.agent.queue import enqueue

	if not frappe.get_cached_doc("Dictation Settings").assistant_enabled:
		return
	if frappe.db.exists("Dictation Task", {"receipt": name, "status": ("in", ("Queued", "Processing"))}):
		return
	frappe.db.set_value("Store Receipt", name, {"status": "Reading", "file_hash": " ".join(f.content_hash or "" for f in files(name))[:500]})
	task = enqueue(None, kind="Receipt", text=text_of(name) or " ", owner=owner, receipt=name)
	frappe.db.set_value("Dictation Task", task, "summary", _("Reading a receipt"))


# --- from the assistant ------------------------------------------------------


def complete(name: str, data: dict, text: str):
	doc = frappe.get_doc("Store Receipt", name, for_update=True)
	if doc.status != "Reading":
		return
	if not data["is_receipt"]:
		doc.status, doc.note = "Not a Receipt", strip_html(data["note"] or "")[:500]
		return doc.save(ignore_permissions=True)
	clean = lambda value, limit: strip_html(str(value or ""))[:limit]
	try:
		date = getdate(data["date"]) if data["date"] else None
	except Exception:
		date = None
	if date and date > getdate():
		date = None
	doc.update(
		{
			"status": "Needs Review", "store": clean(data["store"], 140), "receipt_date": date, "number": clean(data["number"], 140),
			"currency": data["currency"] if data["currency"] and frappe.db.exists("Currency", data["currency"]) else None,
			"subtotal": flt(data["subtotal"]), "tax": flt(data["tax"]), "total": flt(data["total"]), "note": clean(data["note"], 500),
		}
	)
	doc.set("lines", [])
	for line in data["lines"][:200]:
		doc.append("lines", {"description": clean(line["description"], 140), "sku": clean(line["sku"], 140), "qty": flt(line["qty"]) or 1,
			"unit": clean(line["unit"], 40), "price": flt(line["price"]), "amount": flt(line["amount"]), "kind": KINDS[line["kind"]],
			"currency": doc.currency})
	doc.problems = "\n".join(problems(doc, text))
	doc.save(ignore_permissions=True)


def problems(doc, text="") -> list[str]:
	"""Arithmetic the AI cannot argue with, and numbers that are not on the receipt."""
	out, near = [], lambda a, b: abs(flt(a) - flt(b)) <= 0.02
	if not doc.store:
		out.append(_("No store name"))
	if not doc.receipt_date:
		out.append(_("No date"))
	if doc.currency and doc.currency != research._currency():
		out.append(_("The currency is {0}").format(doc.currency))
	lines = sum(flt(line.amount) for line in doc.lines)
	if doc.subtotal and not near(lines, doc.subtotal):
		out.append(_("The lines add up to {0}, not the subtotal {1}").format(f"{lines:.2f}", f"{flt(doc.subtotal):.2f}"))
	if doc.total and doc.subtotal and not near(flt(doc.subtotal) + flt(doc.tax), doc.total):
		out.append(_("Subtotal and tax do not add up to the total"))
	numbers = {n.replace(",", "") for n in re.findall(r"\d[\d,]*\.\d\d", text or "")}
	for line in doc.lines:
		if line.kind == "Item" and not near(flt(line.qty) * flt(line.price), line.amount):
			out.append(_("Line {0}: quantity times price is not the amount").format(line.idx))
		if numbers and f"{abs(flt(line.amount)):.2f}" not in numbers and f"{abs(flt(line.price)):.2f}" not in numbers:
			out.append(_("Line {0}: this amount is not in the receipt's text").format(line.idx))
	if copy := _duplicate(doc):
		out.append(_("Looks like a copy of {0}").format(copy))
	return out


def _duplicate(doc):
	others = {"name": ("!=", doc.name), "status": ("in", ("Needs Review", "Confirmed"))}
	if doc.file_hash and (same := frappe.db.get_value("Store Receipt", {**others, "file_hash": doc.file_hash})):
		return same
	if doc.number and doc.total:
		return frappe.db.get_value("Store Receipt", {**others, "store": doc.store, "number": doc.number, "total": doc.total})


# --- confirming ---------------------------------------------------------------


@frappe.whitelist(methods=["POST"])
def confirm(name: str):
	doc = frappe.get_doc("Store Receipt", name, for_update=True)
	doc.check_permission("write")
	if doc.status == "Confirmed":
		return {"changes": changes(doc), "expense": doc.expense, "problem": None}
	if doc.status != "Needs Review":
		frappe.throw(_("This receipt is not ready to confirm"))
	if not doc.store or not doc.receipt_date:
		frappe.throw(_("Enter the store and the date first"))
	if doc.currency and doc.currency != research._currency():
		frappe.throw(_("Only receipts in {0} can be saved as prices").format(research._currency()))
	paid = get_datetime(datetime.combine(getdate(doc.receipt_date), time(12)))
	for line in doc.lines:
		# Discounts, fees and returns are not prices. A price is per unit, as paid.
		if line.kind != "Item" or not line.description or flt(line.price) <= 0:
			continue
		entry = {"product": line.description, "store": doc.store, "price": line.price, "currency": research._currency(), "unit": line.unit}
		research._record(entry, {"description": line.description}, "Receipt", True, min(paid, now_datetime()), receipt=doc.name, sku=line.sku)
	doc.status, doc.problems = "Confirmed", None
	problem = _expense(doc)
	doc.save()
	_clear_text(doc.name)
	return {"changes": changes(doc), "expense": doc.expense, "problem": problem}


def _expense(doc):
	"""A draft Purchase Invoice. If it cannot be made, the prices are still saved and the reason is shown."""
	settings = frappe.get_cached_doc("Dictation Settings")
	if not settings.receipts_expense or doc.expense:
		return None
	if any(line.kind == "Return" for line in doc.lines):
		return _("The receipt has returned goods, so enter the expense by hand")
	frappe.db.savepoint("receipt_expense")
	try:
		invoice = _purchase_invoice(doc, settings)
	except (frappe.ValidationError, frappe.PermissionError, frappe.DoesNotExistError) as error:
		frappe.db.rollback(save_point="receipt_expense")
		frappe.clear_messages()
		return _("The expense was not made: {0}").format(strip_html(str(error))[:200] or _("not permitted"))
	doc.expense = invoice.name
	if doc.total and abs(flt(invoice.grand_total) - flt(doc.total)) > 0.02:
		return _("Check the expense: it comes to {0}, and the receipt to {1}").format(f"{invoice.grand_total:.2f}", f"{doc.total:.2f}")


def _purchase_invoice(doc, settings):
	from desk_dictation.quotes.draft import default_company

	company = default_company()
	invoice = frappe.new_doc("Purchase Invoice")
	invoice.update(
		{"supplier": _supplier(doc.store), "company": company, "set_posting_time": 1, "posting_date": doc.receipt_date, "due_date": doc.receipt_date,
			"bill_no": doc.number or None, "bill_date": doc.receipt_date, "ignore_pricing_rule": 1, "remarks": _("From receipt {0}").format(doc.name)}
	)
	account = frappe.get_cached_value("Company", company, "default_expense_account")
	for line in doc.lines:
		if line.kind in ("Item", "Fee") and flt(line.amount) > 0:
			uom = line.unit if line.unit and frappe.db.exists("UOM", line.unit) else "Nos"
			qty = flt(line.qty) or 1
			invoice.append("items", {"item_name": line.description or _("Item"), "qty": qty, "uom": uom, "stock_uom": uom, "conversion_factor": 1,
				"rate": flt(line.amount) / qty, "expense_account": account})
	discount = -sum(flt(line.amount) for line in doc.lines if line.kind == "Discount")
	invoice.run_method("set_missing_values")
	invoice.set("taxes", [])
	invoice.taxes_and_charges = None
	if flt(doc.tax):
		if not (head := _tax_account(doc, company)):
			frappe.throw(_("No purchase tax template matches the tax on the receipt"))
		invoice.append("taxes", {"charge_type": "Actual", "account_head": head, "description": _("Tax on receipt"), "tax_amount": flt(doc.tax),
			"category": "Total", "add_deduct_tax": "Add"})
	if discount > 0:
		invoice.update({"apply_discount_on": "Net Total", "discount_amount": discount})
	if settings.receipts_paid_with:
		paid_from = frappe.db.get_value("Mode of Payment Account", {"parent": settings.receipts_paid_with, "company": company}, "default_account")
		if paid_from:
			invoice.update({"is_paid": 1, "mode_of_payment": settings.receipts_paid_with, "cash_bank_account": paid_from})
	invoice.run_method("calculate_taxes_and_totals")
	if invoice.is_paid:
		invoice.paid_amount = invoice.base_paid_amount = invoice.rounded_total or invoice.grand_total
	invoice.insert()
	for file in files(doc.name):
		frappe.get_doc("File", file.name).create_attachment_copy("Purchase Invoice", invoice.name, ignore_permissions=True)
	return invoice


def _supplier(store: str) -> str:
	# Receipts print the branch after the name.
	name = re.sub(r"\s*#\s*\d+.*$", "", store).strip() or store
	if found := frappe.db.get_value("Supplier", {"supplier_name": name}):
		return found
	supplier = frappe.new_doc("Supplier")
	supplier.supplier_name = name
	supplier.supplier_group = frappe.db.get_single_value("Buying Settings", "supplier_group") or frappe.db.get_value("Supplier Group", {"is_group": 0})
	return supplier.insert().name


def _tax_account(doc, company: str):
	"""From the default purchase tax template, or the one whose rate is the receipt's."""
	found = {"company": company, "disabled": 0}
	templates = frappe.get_all("Purchase Taxes and Charges Template", found, ["name", "is_default"], order_by="is_default desc, creation")
	rate = flt(doc.tax) / flt(doc.subtotal) * 100 if flt(doc.subtotal) else 0
	for template in templates:
		rows = frappe.get_all("Purchase Taxes and Charges", {"parent": template.name}, ["account_head", "rate"], order_by="idx")
		if rows and (template.is_default or abs(sum(flt(r.rate) for r in rows) - rate) < 0.2):
			return rows[0].account_head


@frappe.whitelist(methods=["POST"])
def discard(name: str):
	doc = frappe.get_doc("Store Receipt", name, for_update=True)
	doc.check_permission("write")
	if doc.status == "Confirmed":
		frappe.throw(_("This receipt is already confirmed"))
	doc.status = "Discarded"
	doc.save()
	_clear_text(doc.name)


@frappe.whitelist(methods=["POST"])
def read_again(name: str):
	doc = frappe.get_doc("Store Receipt", name)
	doc.check_permission("write")
	if doc.status in ("Confirmed", "Reading"):
		frappe.throw(_("This receipt cannot be read again now"))
	read(name, doc.owner)


def _clear_text(name: str):
	for task in frappe.get_all("Dictation Task", {"receipt": name, "status": ("not in", ("Queued", "Processing"))}, pluck="name"):
		frappe.db.set_value("Dictation Task", task, {"input": None, "result": None, "status": "Done"}, update_modified=False)


@frappe.whitelist()
def what_changes(name: str):
	doc = frappe.get_doc("Store Receipt", name)
	doc.check_permission("read")
	return changes(doc)


def changes(doc) -> list[dict]:
	"""Where what was paid differs from what was read on the web, or is more than a draft quotation charges."""
	out = []
	found = frappe.get_all("Found Price", {"source": ("!=", "Receipt")}, ["name", "product", "asked_for", "store", "price", "found_on"], order_by="found_on desc", limit=1000)
	quotes = frappe.get_list(
		"Quotation", {"docstatus": 0}, ["name", "customer_name"], order_by="modified desc", limit=50
	) if frappe.has_permission("Quotation", "read") else []
	names = {q.name: q.customer_name for q in quotes}
	rows = frappe.get_all("Quotation Item", {"parent": ("in", list(names))}, ["parent", "item_name", "rate"]) if names else []
	for line in doc.lines:
		if line.kind != "Item" or flt(line.price) <= 0:
			continue
		paid, seen = research.words(line.description), set()
		for row in found:
			if row.store not in seen and _alike(paid, research.words(f"{row.asked_for} {row.product}")) and abs(flt(row.price) - flt(line.price)) > 0.02 * flt(line.price):
				seen.add(row.store)
				out.append({"line": line.description, "paid": flt(line.price), "what": _("Web price at {0}").format(row.store), "price": flt(row.price), "link": ["Found Price", row.name]})
		for row in rows:
			if flt(row.rate) and flt(row.rate) < flt(line.price) and _alike(paid, research.words(row.item_name)):
				out.append({"line": line.description, "paid": flt(line.price), "what": _("Draft quotation for {0}").format(names[row.parent]), "price": flt(row.rate), "link": ["Quotation", row.parent]})
	return out[:30]


def _alike(one: set, two: set) -> bool:
	"""Receipts shorten names, so most of the shorter one has to match, and every size must."""
	sizes = lambda words: {w for w in words if re.search(r"\d", w)}
	if not one or not two or (sizes(one) and sizes(two) and not (sizes(one) <= sizes(two) or sizes(two) <= sizes(one))):
		return False
	return len(one & two) / min(len(one), len(two)) >= 0.6
