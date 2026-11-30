"""Quote Drafts: what the user reviews before anything is created in ERPNext."""

import json
import secrets

import frappe
from frappe import _
from frappe.utils import cint, flt, strip_html

from desk_dictation import photos
from desk_dictation.quotes.prices import add_prices
from desk_dictation.retention import clear_finished

CONTACT = {"contact_name": 140, "phone": 40, "email": 140, "address": 480, "city": 140, "state": 140, "pincode": 20, "notes": 4000}
LINE = ("description", "item", "qty", "uom", "rate")
OUTCOMES = ("Lead only", "Lead and estimate", "Estimate for existing client")
MAX_LINES = 100


def make_drafts(task: str, dictation: str, owner: str, tasks: list[dict]) -> list[str]:
	"""One draft for each lead or estimate. Called with the AI's checked reply."""
	names = []
	for entry in tasks:
		if entry["kind"] not in ("lead", "lead_and_estimate", "estimate"):
			continue
		client = entry["client"] or {}
		party = client.get("record") if client.get("match") != "none" else None
		if entry["kind"] == "lead":
			outcome = "Lead only"
		else:
			outcome = "Estimate for existing client" if party else "Lead and estimate"
		doc = frappe.new_doc("Quote Draft")
		doc.update(
			{
				"status": "Open",
				"title": entry["summary"][:140],
				"outcome": outcome,
				"dictation_task": task,
				"dictation": dictation,
				"contact_name": (client.get("spoken_name") or "")[:140],
				"party_type": client.get("doctype") if party else None,
				"party": party,
				"party_confirmed": int(bool(party) and client.get("match") == "certain"),
				"missing": "\n".join(entry["missing"])[:1000],
				"lines": json.dumps(
					[
						clean_line({**line, "uom": line["unit"], "rate": None, "id": secrets.token_hex(4)})
						for line in entry["lines"][:MAX_LINES]
					]
				),
			}
		)
		for field in ("phone", "email", "address", "city", "state", "pincode"):
			doc.set(field, (client.get(field) or "")[: CONTACT[field]])
		doc.notes = (entry["notes"] or "")[: CONTACT["notes"]]
		doc.owner = owner
		doc.insert(ignore_permissions=True)
		if doc.owner != owner:
			doc.db_set("owner", owner, update_modified=False)
		names.append(doc.name)
	photos.to_drafts(dictation, names)
	return names


def clean_line(line: dict) -> dict:
	def number(value):
		if value in (None, ""):
			return None
		value = flt(value)
		return value if 0 <= value <= 1_000_000_000 else None

	uom = line.get("uom")
	return {
		"id": str(line.get("id") or secrets.token_hex(4))[:20],
		"description": strip_html(str(line.get("description") or ""))[:500],
		"item": str(line.get("item") or "")[:140] or None,
		"qty": number(line.get("qty")),
		"uom": str(uom)[:140] if uom and frappe.db.exists("UOM", uom) else None,
		"rate": number(line.get("rate")),
		"manual_rate": int(bool(line.get("manual_rate"))),
	}


def load(name: str, for_update=False, open_only=True):
	"""The draft, if it belongs to this user."""
	row = frappe.db.get_value("Quote Draft", name, ["owner", "status"], as_dict=True, for_update=for_update)
	if not row or row.owner != frappe.session.user or frappe.session.user == "Guest":
		frappe.throw(_("Not found"), frappe.DoesNotExistError)
	if open_only and row.status != "Open":
		frappe.throw(_("This draft is already {0}").format(_(row.status).lower()))
	return frappe.get_doc("Quote Draft", name)


def busy_edit(name: str):
	return frappe.db.exists("Dictation Task", {"quote_draft": name, "kind": ("in", ("Edit", "Scope")), "status": ("in", ("Queued", "Processing"))})


def check_revision(doc, revision):
	if cint(revision) != cint(doc.revision):
		frappe.throw(_("This draft changed somewhere else. It has been reloaded."), frappe.TimestampMismatchError)


def view(doc) -> dict:
	lines = add_prices(doc, json.loads(doc.lines or "[]"))
	from desk_dictation.quotes import research
	from desk_dictation.rooms.room import for_quote

	out = {k: doc.get(k) for k in (
		"name", "status", "title", "outcome", "party_type", "party", "party_confirmed", "revision", "lead", "quotation", "updates", *CONTACT,
	)}
	last_edit = json.loads(doc.last_edit) if doc.last_edit else None
	siblings = frappe.get_all(
		"Quote Draft", {"dictation": doc.dictation, "owner": doc.owner, "status": "Open"}, pluck="name", order_by="creation"
	) if doc.dictation else [doc.name]
	rooms = for_quote(doc.name)
	task = frappe.db.get_value(
		"Dictation Task", {"quote_draft": doc.name, "kind": ("in", ("Edit", "Scope")), "status": ("!=", "Discarded")},
		["name", "kind", "dictation", "status", "question", "error", "conversation"], order_by="creation desc", as_dict=True,
	)
	if task:
		task.update(quote_draft=doc.name, turn=len(json.loads(task.pop("conversation") or "[]")))
	out.update(
		lines=lines,
		party_title=_party_title(doc),
		missing=[m for m in (doc.missing or "").split("\n") if m],
		text="\n\n".join(text for text in [*_said(doc), *rooms["said"]] if text),
		rooms=rooms["rooms"],
		open_items=rooms["open_items"],
		photos=photos.of("Quote Draft", doc.name),
		room_photos=[{"title": t, "photos": p} for t, p in photos.for_quote(doc.name) if t],
		changed=[c["path"] for c in last_edit] if last_edit else [],
		offers=research.for_view(doc, lines),
		**research.state(doc),
		busy=bool(busy_edit(doc.name)),
		edit=task,
		siblings=siblings,
		currency=frappe.db.get_value("Company", default_company(), "default_currency") if default_company() else None,
	)
	return out


def _said(doc) -> list[str]:
	"""The dictation, and the answers given before this draft was made."""
	if not doc.dictation:
		return []
	conversation = frappe.db.get_value("Dictation Task", doc.dictation_task, "conversation")
	answers = [turn["answer"] for turn in json.loads(conversation or "[]")]
	return [frappe.db.get_value("Dictation", doc.dictation, "text") or "", *answers]


def _party_title(doc):
	if not doc.party:
		return None
	field = "customer_name" if doc.party_type == "Customer" else "lead_name"
	return frappe.db.get_value(doc.party_type, doc.party, field) or doc.party


def default_company():
	return frappe.defaults.get_user_default("Company") or frappe.db.get_single_value("Global Defaults", "default_company")


@frappe.whitelist()
def get(name: str):
	return view(load(name, open_only=False))


@frappe.whitelist(methods=["POST"])
def save(name: str, revision: int, values: str):
	doc = load(name, for_update=True)
	if busy_edit(name):
		frappe.throw(_("Wait for the dictated change to finish"))
	check_revision(doc, revision)
	apply_values(doc, json.loads(values))
	return view(store(doc))


def apply_values(doc, values: dict):
	for field, limit in CONTACT.items():
		if field in values:
			doc.set(field, strip_html(str(values[field] or ""))[:limit])
	if doc.updates:
		# It stays the same client's quotation.
		values = {k: v for k, v in values.items() if k == "lines"}
	if values.get("outcome") in OUTCOMES:
		doc.outcome = values["outcome"]
	if "party" in values:
		party_type, party = values.get("party_type"), values.get("party")
		if not party:
			doc.update({"party": None, "party_type": None, "party_confirmed": 0})
		elif party_type in ("Lead", "Customer") and frappe.db.exists(party_type, party):
			frappe.has_permission(party_type, "read", doc=party, throw=True)
			doc.update({"party": party, "party_type": party_type, "party_confirmed": 1})
	if "lines" in values:
		doc.lines = json.dumps([clean_line(line) for line in values["lines"][:MAX_LINES]])


def store(doc):
	doc.revision = cint(doc.revision) + 1
	doc.save(ignore_permissions=True)
	return doc


@frappe.whitelist(methods=["POST"])
def discard(name: str):
	doc = load(name, for_update=True)
	doc.status = "Discarded"
	store(doc)
	photos.delete("Quote Draft", doc.name)
	for room in frappe.get_all("Room Walkthrough", {"quote_draft": doc.name}, pluck="name"):
		photos.delete("Room Walkthrough", room)
	finish_task(doc)
	return {"next": next_draft(doc)}


def next_draft(doc):
	if not doc.dictation:
		return None
	return frappe.db.get_value(
		"Quote Draft", {"dictation": doc.dictation, "owner": doc.owner, "status": "Open"}, "name", order_by="creation"
	)


def finish_task(doc):
	if doc.dictation_task and not frappe.db.exists("Quote Draft", {"dictation_task": doc.dictation_task, "status": "Open"}):
		done = frappe.db.exists("Quote Draft", {"dictation_task": doc.dictation_task, "status": "Confirmed"})
		frappe.db.set_value("Dictation Task", doc.dictation_task, "status", "Done" if done else "Discarded")
	clear_finished()


# --- dictated edits -------------------------------------------------------


def draft_for_ai(name: str) -> dict:
	doc = frappe.get_doc("Quote Draft", name)
	from desk_dictation.quotes import research

	lines = json.loads(doc.lines or "[]")
	offers = research.offers(doc)
	return {
		**{k: doc.get(k) for k in CONTACT},
		"lines": [
			{"number": i, **{k: line[k] for k in ("id", *LINE)},
				**({"found_price": offers[line["id"]]["price"], "found_at": offers[line["id"]]["store"]} if line["id"] in offers else {})}
			for i, line in enumerate(lines, 1)
		],
	}


def apply_edit(name: str, changes: list[dict], said: str) -> int:
	"""Apply the AI's changes and remember each one, so it can be shown and undone."""
	doc = frappe.get_doc("Quote Draft", name, for_update=True)
	if doc.status != "Open":
		return 0
	lines = {line["id"]: line for line in json.loads(doc.lines or "[]")}
	new_ids, log = {}, []
	from desk_dictation.quotes import research

	offers = research.offers(doc)
	for change in changes[:50]:
		op, field, value = change["op"], change["field"], change["value"]
		line_id = new_ids.get(change["line"], change["line"])
		if op == "set" and field in CONTACT:
			before, after = doc.get(field) or "", strip_html(value or "")[: CONTACT[field]]
			if before != after:
				doc.set(field, after)
				log.append({"path": field, "before": before, "after": after})
		elif op == "add_line" and len(lines) < MAX_LINES:
			line = clean_line({"description": value if field == "description" else ""})
			new_ids[change["line"]], lines[line["id"]] = line["id"], line
			log.append({"path": line["id"], "before": None, "after": line})
		elif op == "remove_line" and line_id in lines:
			order = list(lines).index(line_id)
			log.append({"path": line_id, "before": lines.pop(line_id), "after": None, "order": order})
		elif op == "use_found_price" and line_id in lines:
			offer = offers.get(line_id)
			if offer and offer["open"] and not lines[line_id]["manual_rate"]:
				updated = {**lines[line_id], "rate": offer["rate"], "manual_rate": 1}
				log.append({"path": f"{line_id}.rate", "before": lines[line_id], "after": updated})
				lines[line_id] = updated
		elif op == "set_line" and line_id in lines and field in LINE:
			line = lines[line_id]
			if field == "rate" and value is not None and not _number_was_said(value, said):
				continue
			if field == "item" and value and not frappe.db.exists("Item", value):
				continue
			updated = clean_line({**line, field: value})
			if field == "rate":
				updated["manual_rate"] = int(updated["rate"] is not None)
			elif field in ("item", "uom", "qty") and not line["manual_rate"]:
				updated["rate"] = None
			if updated != line:
				if added := next((e for e in log if e["path"] == line_id and e["before"] is None), None):
					added["after"] = updated
				else:
					log.append({"path": f"{line_id}.{field}", "before": line, "after": updated})
				lines[line_id] = updated
	if log:
		doc.lines = json.dumps(list(lines.values()))
		doc.last_edit = json.dumps(log)
		store(doc)
	return len(log)


def _number_was_said(value: str, said: str) -> bool:
	"""A price is accepted only if its number is in what the user said."""
	import re

	numbers = {flt(n.replace(",", "")) for n in re.findall(r"\d[\d,]*\.?\d*", said)}
	return flt(value) in numbers


@frappe.whitelist(methods=["POST"])
def undo(name: str, revision: int):
	"""Undo the last dictated edit. Values changed by hand since then are kept."""
	doc = load(name, for_update=True)
	check_revision(doc, revision)
	lines = json.loads(doc.lines or "[]")
	kept = 0
	for entry in reversed(json.loads(doc.last_edit or "[]")):
		path, before, after = entry["path"], entry["before"], entry["after"]
		if path in CONTACT:
			if (doc.get(path) or "") == after:
				doc.set(path, before)
			else:
				kept += 1
			continue
		line_id, _dot, field = path.partition(".")
		index = next((i for i, line in enumerate(lines) if line["id"] == line_id), None)
		if after is None:
			lines.insert(min(entry.get("order", len(lines)), len(lines)), before)
		elif index is None:
			kept += 1
		elif before is None:
			same = all(lines[index][k] == after[k] for k in ("description", "item", "qty", "uom"))
			if same:
				lines.pop(index)
			else:
				kept += 1
		elif lines[index][field] == after[field]:
			lines[index][field] = before[field]
			if field == "rate":
				lines[index]["manual_rate"] = before["manual_rate"]
		else:
			kept += 1
	doc.lines, doc.last_edit = json.dumps(lines), None
	return {**view(store(doc)), "kept": kept}
