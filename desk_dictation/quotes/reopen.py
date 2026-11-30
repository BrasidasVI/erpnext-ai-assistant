"""A draft Quotation that already exists, opened for review again. Confirm then updates it."""

import json

import frappe
from frappe import _
from frappe.utils import flt, strip_html

from desk_dictation.quotes import draft as drafts


def check(tasks: list[dict], user: str) -> list[str]:
	"""Turns a change that cannot be made into one that is not available, and says why."""
	reasons = []
	for entry in tasks:
		if entry["kind"] != "edit_quotation":
			continue
		name = (entry["quotation"] or {}).get("name")
		state = frappe.db.get_value("Quotation", name, "docstatus") if name else None
		if state is None or not frappe.has_permission("Quotation", "read", doc=name, user=user):
			reason = _("The quotation was not found")
		elif state != 0:
			reason = _("{0} is submitted or cancelled, so it cannot be changed here").format(name)
		elif not frappe.has_permission("Quotation", "write", doc=name, user=user):
			reason = _("You may not change {0}").format(name)
		elif frappe.db.get_value("Quotation", name, "quotation_to") not in ("Lead", "Customer"):
			reason = _("{0} is not for a lead or a client").format(name)
		else:
			continue
		entry["kind"] = "change_record"
		reasons.append(reason)
	return reasons


def make(quotation: str, owner: str, dictation: str, task: str) -> str:
	"""One open draft for each quotation."""
	if name := frappe.db.get_value("Quote Draft", {"updates": quotation, "status": "Open", "owner": owner}):
		return name
	source = frappe.get_doc("Quotation", quotation)
	lines = []
	for row in source.items:
		line = {"id": row.name, "description": row_text(row), "item": row.item_code, "qty": row.qty, "uom": row.uom,
			"rate": flt(row.rate) or None, "manual_rate": int(bool(flt(row.rate)))}
		lines.append(drafts.clean_line(line))
	doc = frappe.new_doc("Quote Draft")
	doc.update(
		{
			"status": "Open", "title": _("Change {0}").format(quotation), "outcome": "Estimate for existing client", "dictation": dictation,
			"dictation_task": task, "party_type": source.quotation_to, "party": source.party_name, "party_confirmed": 1,
			"lines": json.dumps(lines), "updates": quotation, "updates_modified": str(source.modified),
		}
	)
	doc.owner = owner
	doc.insert(ignore_permissions=True)
	if doc.owner != owner:
		doc.db_set("owner", owner, update_modified=False)
	return doc.name


def row_text(row) -> str:
	name, more = strip_html(row.item_name or "").strip(), strip_html(row.description or "").strip()
	return name if not more or more == name else f"{name} {more}"


def apply(doc, lines: list[dict]) -> str:
	"""Called by Confirm, as the user. ERPNext's own rules and permissions apply."""
	from desk_dictation.quotes.confirm import quotation_row, set_rates

	quotation = frappe.get_doc("Quotation", doc.updates, for_update=True)
	if quotation.docstatus != 0:
		frappe.throw(_("{0} is not a draft any more").format(doc.updates))
	if str(quotation.modified) != doc.updates_modified:
		frappe.throw(_("{0} was changed since this review was opened. Discard this review and ask again.").format(doc.updates))
	rows = {row.name: row for row in quotation.items}
	keep = []
	for line in lines:
		row = rows.get(line["id"])
		if row:
			if line["description"] and line["description"] != drafts.clean_line({"description": row_text(row)})["description"]:
				new = quotation_row(line)
				row.update({"item_name": new.get("item_name", row.item_name), "description": new.get("description")})
			row.qty = line["qty"]
			if line["uom"] and line["uom"] != row.uom:
				row.update({"uom": line["uom"], "conversion_factor": 1 if not row.item_code else row.conversion_factor})
		else:
			row = quotation.append("items", quotation_row(line))
		keep.append(row)
	quotation.set("items", keep)
	for idx, row in enumerate(quotation.items, 1):
		row.idx = idx
	quotation.run_method("set_missing_values")
	set_rates(quotation, lines)
	quotation.run_method("calculate_taxes_and_totals")
	quotation.save()
	return quotation.name
