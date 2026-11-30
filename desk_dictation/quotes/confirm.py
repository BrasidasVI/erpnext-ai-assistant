"""Confirm: the only place a reviewed draft becomes ERPNext records."""

import difflib
import json
import re

import frappe
from frappe import _
from frappe.utils import add_days, add_months, cint, escape_html, flt, nowdate, strip_html

from desk_dictation import photos
from desk_dictation.quotes import draft as drafts
from desk_dictation.quotes import reopen
from desk_dictation.quotes.prices import list_price


@frappe.whitelist(methods=["POST"])
def confirm(name: str, revision: int, create_anyway: bool = False, unpriced_ok: bool = False, reviewed: str = "{}"):
	# The row lock makes a second tap wait, then return what the first one made.
	doc = drafts.load(name, for_update=True, open_only=False)
	if doc.status == "Confirmed":
		return _result(doc)
	if doc.status != "Open":
		frappe.throw(_("This draft was discarded"))
	if drafts.busy_edit(name):
		frappe.throw(_("Wait for the dictated change to finish"))
	drafts.check_revision(doc, revision)

	lines = json.loads(doc.lines or "[]")
	if problems := _problems(doc, lines):
		return {"status": "incomplete", "problems": problems}
	if doc.outcome != "Estimate for existing client" and not create_anyway:
		if matches := possible_clients(doc):
			return {"status": "possible_client", "matches": matches}
	if doc.outcome != "Lead only":
		# What the user saw against what ERPNext says now.
		seen, changed = json.loads(reviewed), []
		for number, line in enumerate(lines, 1):
			if line["item"] and not line["manual_rate"]:
				line["rate"] = list_price(doc, line)
				if flt(seen.get(line["id"])) != flt(line["rate"]):
					changed.append({"line": number, "was": seen.get(line["id"]), "now": line["rate"]})
		if changed:
			return {"status": "price_changed", "changes": changed, "draft": drafts.view(doc)}
		if not unpriced_ok and (unpriced := _unpriced(lines)):
			return {"status": "unpriced", "lines": unpriced}

	if doc.updates:
		doc.quotation = reopen.apply(doc, lines)
		photos.to_records(doc)
		doc.status = "Confirmed"
		drafts.store(doc)
		drafts.finish_task(doc)
		return _result(doc)
	# Normal ERPNext permissions and validation. Any error undoes the whole request.
	if doc.outcome != "Estimate for existing client":
		doc.lead = _make_lead(doc)
	address = _make_address(doc)
	if doc.outcome != "Lead only":
		doc.quotation = _make_quotation(doc, lines, address)
	photos.to_records(doc)
	doc.status = "Confirmed"
	drafts.store(doc)
	drafts.finish_task(doc)
	return _result(doc)


def _result(doc):
	return {"status": "confirmed", "lead": doc.lead, "quotation": doc.quotation, "updated": bool(doc.updates), "next": drafts.next_draft(doc)}


def _problems(doc, lines) -> list[str]:
	out = []
	if doc.outcome == "Estimate for existing client":
		if not doc.party:
			out.append(_("Choose the client"))
		elif not doc.party_confirmed:
			out.append(_("Check that this is the right client"))
	elif not (doc.contact_name or "").strip():
		out.append(_("Enter a name"))
	if doc.outcome != "Lead only":
		if not drafts.default_company():
			out.append(_("Finish the ERPNext setup wizard first: there is no company"))
		if not lines:
			out.append(_("Add at least one line"))
		for number, line in enumerate(lines, 1):
			if not line["description"] and not line["item"]:
				out.append(_("Line {0} needs a description").format(number))
			if not line["qty"]:
				out.append(_("Line {0} needs a quantity").format(number))
			if not line["item"] and not line["uom"]:
				out.append(_("Line {0} needs a unit").format(number))
	return out


def _unpriced(lines) -> list[str]:
	return [
		_("Line {0}: {1}").format(number, line["description"] or line["item"])
		for number, line in enumerate(lines, 1)
		if not flt(line["rate"])
	]


def possible_clients(doc) -> list[dict]:
	"""Existing leads and clients that could be this person. Only ones the user may see."""
	digits = re.sub(r"\D", "", doc.phone or "")[-10:]
	name = (doc.contact_name or "").casefold().strip()
	email = (doc.email or "").casefold().strip()
	found = []
	for doctype, title in (("Customer", "customer_name"), ("Lead", "lead_name")):
		if not frappe.has_permission(doctype, "read"):
			continue
		fields = ["name", title, "email_id", "mobile_no"] + (["phone"] if doctype == "Lead" else [])
		for row in frappe.get_list(doctype, fields=fields, limit=5000):
			other = (row.get(title) or "").casefold()
			phones = [re.sub(r"\D", "", row.get(f) or "")[-10:] for f in ("mobile_no", "phone")]
			if email and email == (row.email_id or "").casefold():
				why = _("same email")
			elif len(digits) >= 7 and digits in phones:
				why = _("same phone")
			elif name and difflib.SequenceMatcher(None, name, other).ratio() >= 0.85:
				why = _("similar name")
			else:
				continue
			found.append({"doctype": doctype, "name": row.name, "title": row.get(title) or row.name, "why": why})
	return found[:10]


ADDRESS = ("address", "city", "state", "pincode")


def _comment(doc, record):
	# Without a city ERPNext cannot save an address, so it is kept as a comment.
	address = "" if can_save_address(doc) else ", ".join(filter(None, (doc.get(f) for f in ADDRESS)))
	for label, text in ((_("Address as dictated"), address), (_("Notes as dictated"), doc.notes)):
		if text:
			record.add_comment("Comment", f"{label}: {escape_html(text)}")


def can_save_address(doc) -> bool:
	return bool((doc.address or "").strip() and (doc.city or "").strip() and _country())


def _country():
	company = drafts.default_company()
	return (company and frappe.get_cached_value("Company", company, "country")) or frappe.db.get_default("country")


def _plain(*parts) -> str:
	return re.sub(r"[^a-z0-9]", "", "".join(p or "" for p in parts).lower())


def _make_address(doc):
	"""The dictated address as an ERPNext Address of the lead or client. One they already have is reused."""
	if not can_save_address(doc):
		return None
	doctype, name = (doc.party_type, doc.party) if doc.outcome == "Estimate for existing client" else ("Lead", doc.lead)
	frappe.has_permission(doctype, "read", doc=name, throw=True)
	linked = frappe.get_all(
		"Dynamic Link", {"parenttype": "Address", "link_doctype": doctype, "link_name": name}, pluck="parent"
	)
	existing = frappe.get_list(
		"Address", {"name": ("in", linked), "disabled": 0}, ["name", "address_type", "address_line1", "address_line2", "city"]
	) if linked else []
	for row in existing:
		if _plain(row.address_line1, row.address_line2, row.city) == _plain(doc.address, doc.city):
			return row
	lines = [line.strip() for line in doc.address.split("\n") if line.strip()]
	first, rest = lines[0], ", ".join(lines[1:])
	if len(first) > 140:
		first, rest = first[:140], " ".join(filter(None, (first[140:], rest)))
	address = frappe.new_doc("Address")
	address.update(
		{
			"address_title": (_client_title(doc) or name)[:100],
			# A client who has an address keeps it for billing; this one is where the work is.
			"address_type": "Shipping" if existing else "Billing",
			"is_primary_address": int(not existing),
			"address_line1": first,
			"address_line2": rest[:140] or None,
			"city": doc.city.strip(),
			"state": doc.state or None,
			"pincode": doc.pincode or None,
			"country": _country(),
			"links": [{"link_doctype": doctype, "link_name": name}],
		}
	)
	return address.insert()


def _billing_address(quotation):
	linked = frappe.get_all(
		"Dynamic Link",
		{"parenttype": "Address", "link_doctype": quotation.quotation_to, "link_name": quotation.party_name}, pluck="parent",
	)
	rows = frappe.get_all(
		"Address", {"name": ("in", linked), "disabled": 0}, ["name", "address_type", "is_primary_address"], order_by="creation"
	)
	rows.sort(key=lambda row: (not row.is_primary_address, row.address_type != "Billing", row.address_type == "Shipping"))
	return rows[0].name if rows else None


def _client_title(doc):
	return doc.contact_name if doc.outcome != "Estimate for existing client" else drafts._party_title(doc)


def _make_lead(doc) -> str:
	lead = frappe.new_doc("Lead")
	lead.update({"lead_name": doc.contact_name, "email_id": doc.email or None, "mobile_no": doc.phone or None})
	lead.insert()
	_comment(doc, lead)
	return lead.name


def _add_taxes(quotation):
	"""ERPNext's own form adds the default tax in the browser, so do the same here."""
	from erpnext.controllers.accounts_controller import get_default_taxes_and_charges

	if quotation.get("taxes"):
		return
	if not quotation.taxes_and_charges:
		default = get_default_taxes_and_charges("Sales Taxes and Charges Template", company=quotation.company) or {}
		quotation.taxes_and_charges = default.get("taxes_and_charges")
	quotation.append_taxes_from_master()


def _valid_till():
	"""ERPNext's own form adds this in the browser too."""
	days = cint(frappe.db.get_single_value("CRM Settings", "default_valid_till"))
	return add_days(nowdate(), days) if days > 0 else add_months(nowdate(), 1)


def split_name(text: str) -> tuple[str, str]:
	"""A line's name, and what does not fit in it. Nothing is said twice."""
	if len(text) <= 140:
		return text, ""
	start = text[:141]
	cut = max(start.rfind(end) for end in (". ", "; ", ": ", "\n"))
	cut = cut + 1 if cut >= 20 else start.rfind(" ")
	if cut <= 0:
		cut = 140
	return text[:cut].strip(), text[cut:].strip()


def _make_quotation(doc, lines, address=None) -> str:
	existing = doc.outcome == "Estimate for existing client"
	quotation = frappe.new_doc("Quotation")
	quotation.update(
		{
			"quotation_to": doc.party_type if existing else "Lead",
			"party_name": doc.party if existing else doc.lead,
			"company": drafts.default_company(),
			"order_type": "Sales",
			"transaction_date": nowdate(),
			"valid_till": _valid_till(),
		}
	)
	frappe.has_permission(quotation.quotation_to, "read", doc=quotation.party_name, throw=True)
	for line in lines:
		quotation.append("items", quotation_row(line))
	quotation.run_method("set_missing_values")
	if address:
		if address.address_type == "Shipping":
			quotation.shipping_address_name = address.name
		# With several addresses and none marked as primary, ERPNext would pick any of them.
		quotation.customer_address = _billing_address(quotation) or address.name
		quotation.run_method("set_customer_address")
	set_rates(quotation, lines)
	_add_taxes(quotation)
	quotation.run_method("calculate_taxes_and_totals")
	quotation.insert()
	if existing:
		_comment(doc, quotation)
	return quotation.name


def quotation_row(line: dict) -> dict:
	row = {"qty": line["qty"], "uom": line["uom"], "rate": flt(line["rate"])}
	if line["item"]:
		row["item_code"] = line["item"]
	else:
		row["conversion_factor"] = 1
		row["item_name"], rest = split_name(line["description"])
		line = {**line, "description": rest}
	if line["description"]:
		row["description"] = escape_html(line["description"])
	return row


def set_rates(quotation, lines: list[dict]):
	"""The rates the user reviewed win over anything filled in."""
	for row, line in zip(quotation.items, lines, strict=True):
		row.rate = flt(line["rate"])
		if not row.price_list_rate or line["manual_rate"]:
			row.price_list_rate = row.rate
		# The name and the description print one under the other.
		if strip_html(row.description or "").strip().casefold() == (row.item_name or "").strip().casefold():
			row.description = None
		row.discount_percentage = row.discount_amount = row.margin_rate_or_amount = 0
	quotation.ignore_pricing_rule = 1
