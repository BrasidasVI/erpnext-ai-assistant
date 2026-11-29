"""PDFs made from ERPNext records, and the check for lines without a price."""

import json

import frappe
from frappe import _
from frappe.utils import cint, flt, now_datetime, strip_html

BYPASS_SECONDS = 300


def unpriced(doc) -> list[str]:
	"""Lines of a quotation that would show as 0.00. A line given away on purpose does not count."""
	if doc.doctype != "Quotation":
		return []
	out = []
	for row in doc.items:
		on_purpose = row.get("is_free_item") or (flt(row.price_list_rate) and flt(row.discount_percentage) == 100)
		if not flt(row.rate) and not on_purpose:
			text = strip_html(row.item_name or row.description or "").strip()
			out.append(_("Line {0}: {1}").format(row.idx, text[:120]))
	return out


# --- submitting -----------------------------------------------------------


def _bypass_key(name: str) -> str:
	return f"desk_dictation:unpriced:{frappe.session.user}:{name}"


@frappe.whitelist()
def unpriced_lines(name: str):
	doc = frappe.get_doc("Quotation", name)
	doc.check_permission("read")
	return unpriced(doc)


@frappe.whitelist(methods=["POST"])
def submit_unpriced(name: str, lines: str):
	"""The user saw these lines listed and wants to submit anyway."""
	frappe.get_doc("Quotation", name).check_permission("submit")
	frappe.cache.set_value(_bypass_key(name), json.loads(lines), expires_in_sec=BYPASS_SECONDS)


def before_submit_quotation(doc, method=None):
	"""Checked here as well as on the form, so no way of submitting misses it."""
	lines = unpriced(doc)
	# Only the lines that were listed are allowed through.
	if lines and frappe.cache.get_value(_bypass_key(doc.name)) != lines:
		frappe.throw("<br>".join([_("Open the quotation to submit it without these prices:"), *map(frappe.utils.escape_html, lines)]),
			title=_("Not priced"))


# --- PDFs -----------------------------------------------------------------


def make_pdf(doctype: str, name: str, allow_unpriced=False) -> dict:
	"""Print the record with its default format and attach the file to it, as the current user."""
	doc = frappe.get_doc(doctype, name)
	for permission in ("read", "print", "write"):
		doc.check_permission(permission)
	made = {
		"doctype": doctype,
		"name": doc.name,
		"title": str(doc.get_title() or doc.name)[:140],
		"modified": str(doc.modified),
	}
	# A submitted quotation was already let through.
	if cint(doc.docstatus) == 0 and not allow_unpriced and (lines := unpriced(doc)):
		return {**made, "held": lines}
	content = frappe.get_print(doctype, doc.name, doc=doc, as_pdf=True)
	file = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": f"{doc.name} {now_datetime():%Y-%m-%d %H%M}.pdf".replace("/", "-"),
			"attached_to_doctype": doctype,
			"attached_to_name": doc.name,
			"is_private": 1,
			"content": content,
		}
	).insert()
	return {**made, "file": file.name, "file_name": file.file_name, "url": file.file_url}
