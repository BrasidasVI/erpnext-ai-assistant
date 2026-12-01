"""One dictated room: filled from what was said, reviewed, then added to an estimate."""

import json
import re
from hashlib import sha256

import frappe
from frappe import _
from frappe.utils import cint, strip_html

from desk_dictation import photos
from desk_dictation.quotes import draft as drafts
from desk_dictation.retention import clear_finished
from desk_dictation.rooms import questions, rules

STATES = ("", "verify", "na")
MAX_ANSWER = 2000
SMALL = (
	"zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
	"seventeen eighteen nineteen"
).split()
TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}


def make(template: str, dictation: str | None, text: str, *, name: str | None = None):
	"""A room with every topic blank. The topics are copied, so editing them later changes nothing here."""
	rows = questions.rows(template)
	doc = frappe.new_doc("Room Walkthrough")
	doc.update(
		{
			"status": "Open", "title": template, "template": template, "dictation": dictation, "said": text,
			"answers": json.dumps(
				[
					{
						"id": f"q{i}", "section": row.section, "label": row.label,
						"choices": [c for c in (row.choices or "").split("\n") if c],
						"answer": "", "state": "", "source": "", "check": 0,
					}
					for i, row in enumerate(rows, 1)
				]
			),
		}
	)
	return doc.insert(ignore_permissions=True, set_name=name, ignore_if_duplicate=bool(name))


@frappe.whitelist(methods=["POST"])
def start(template: str, client_id: str):
	"""Start an editable room without a transcription or an assistant task."""
	frappe.has_permission("Room Template", "read", throw=True)
	if not re.fullmatch(r"[0-9a-f]{32}", client_id):
		frappe.throw(_("Invalid request"))
	name = sha256(f"{frappe.session.user}\n{template}\n{client_id}".encode()).hexdigest()[:32]
	if not frappe.db.exists("Room Walkthrough", name):
		if not frappe.db.exists("Room Template", {"name": template, "disabled": 0}):
			frappe.throw(_("This room type is no longer available"))
		make(template, None, "", name=name)
	return {"name": load(name, open_only=False).name}


def load(name: str, for_update=False, open_only=True):
	row = frappe.db.get_value("Room Walkthrough", name, ["owner", "status"], as_dict=True, for_update=for_update)
	if not row or row.owner != frappe.session.user or frappe.session.user == "Guest":
		frappe.throw(_("Not found"), frappe.DoesNotExistError)
	if open_only and row.status != "Open":
		frappe.throw(_("This room is already {0}").format(_(row.status).lower()))
	return frappe.get_doc("Room Walkthrough", name)


def busy(name: str):
	return frappe.db.exists("Dictation Task", {"room": name, "kind": "Room", "status": ("in", ("Queued", "Processing"))})


def view(doc) -> dict:
	answers = json.loads(doc.answers or "[]")
	task = frappe.db.get_value(
		"Dictation Task", {"room": doc.name, "kind": "Room", "status": ("!=", "Discarded")},
		["name", "status", "error"], order_by="creation desc", as_dict=True,
	)
	out = {k: doc.get(k) for k in ("name", "status", "title", "template", "notes", "said", "revision", "quote_draft")}
	out.update(
		answers=answers, conflicts=rules.conflicts(answers), busy=bool(busy(doc.name)), task=task,
		photos=photos.of("Room Walkthrough", doc.name),
		changed=json.loads(doc.changed or "[]"), can_undo=bool(doc.before_edit),
	)
	return out


def store(doc):
	doc.revision = cint(doc.revision) + 1
	doc.save(ignore_permissions=True)
	return doc


def _check(doc, revision):
	if busy(doc.name):
		frappe.throw(_("Wait for the dictation to finish"))
	if cint(revision) != cint(doc.revision):
		frappe.throw(_("This room changed somewhere else. It has been reloaded."), frappe.TimestampMismatchError)


@frappe.whitelist()
def get(name: str):
	return view(load(name, open_only=False))


@frappe.whitelist(methods=["POST"])
def save(name: str, revision: int, values: str):
	doc = load(name, for_update=True)
	_check(doc, revision)
	values = json.loads(values)
	for field, limit in (("title", 140), ("notes", 4000)):
		if field in values:
			doc.set(field, strip_html(str(values[field] or ""))[:limit])
	doc.title = doc.title or doc.template
	answers = json.loads(doc.answers or "[]")
	for answer in answers:
		new = values.get("answers", {}).get(answer["id"])
		if not new:
			continue
		text = strip_html(str(new.get("answer") or "")).strip()[:MAX_ANSWER]
		state = new.get("state") if new.get("state") in STATES else ""
		if text != answer["answer"] or state != answer["state"]:
			answer.update(answer=text, state=state, source="typed", check=0)
	rules.apply(answers)
	doc.answers = json.dumps(answers)
	doc.before_edit = doc.changed = None
	return view(store(doc))


@frappe.whitelist(methods=["POST"])
def undo(name: str, revision: int):
	"""Take back the last dictated change. Only until something else is edited."""
	doc = load(name, for_update=True)
	_check(doc, revision)
	if not doc.before_edit:
		frappe.throw(_("There is nothing to undo"))
	before = json.loads(doc.before_edit)
	doc.update({"answers": json.dumps(before["answers"]), "notes": before["notes"], "title": before["title"], "said": before["said"]})
	doc.before_edit = doc.changed = None
	return view(store(doc))


@frappe.whitelist(methods=["POST"])
def discard(name: str):
	doc = load(name, for_update=True)
	doc.status = "Discarded"
	store(doc)
	photos.delete("Room Walkthrough", doc.name)
	_finish(doc, "Discarded")
	return {"status": doc.status}


def _finish(doc, status):
	for task in frappe.get_all("Dictation Task", {"room": doc.name, "kind": "Room"}, pluck="name"):
		frappe.db.set_value("Dictation Task", task, {"status": status, "grant_hash": None})
	clear_finished()


# --- from the assistant ------------------------------------------------------


def for_ai(name: str) -> dict:
	doc = frappe.get_doc("Room Walkthrough", name)
	return {
		"room_type": doc.template,
		"room_name": doc.title,
		"notes": doc.notes,
		"topics": [
			{k: a[k] for k in ("id", "section", "label", "choices", "answer", "state")}
			for a in json.loads(doc.answers or "[]")
		],
	}


def numbers(text: str) -> set[str]:
	"""Numbers in the text, with words such as "twenty one" counted too."""
	found = {f"{float(n.replace(',', '')):g}" for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text or "")}
	words = re.findall(r"[a-z]+", (text or "").lower())
	for i, word in enumerate(words):
		if word in SMALL:
			found.add(str(SMALL.index(word)))
		elif word in TENS:
			found.add(str(TENS[word]))
			if i + 1 < len(words) and words[i + 1] in SMALL[1:10]:
				found.add(str(TENS[word] + SMALL.index(words[i + 1])))
	return found


def apply_ai(name: str, data: dict, text: str, first: bool) -> int:
	"""Put the assistant's reply into the room. Topics it did not mention keep what they have."""
	doc = frappe.get_doc("Room Walkthrough", name, for_update=True)
	if doc.status != "Open":
		return 0
	answers = json.loads(doc.answers or "[]")
	before = {"answers": json.loads(doc.answers or "[]"), "notes": doc.notes, "title": doc.title, "said": doc.said}
	if not first:
		doc.said = f"{doc.said or ''}\n\n{text}".strip()
	spoken = numbers(doc.said)
	by_id = {a["id"]: a for a in answers}
	for new in data["answers"]:
		answer = by_id.get(new["id"])
		if not answer:
			continue
		value = strip_html(new["answer"] or "").strip()[:MAX_ANSWER]
		state = {"verify": "verify", "not_applicable": "na"}.get(new["state"], "")
		answer.update(
			answer=value, state=state, source="said" if value or state else "",
			# A number that was not said, such as a converted or misheard one, is pointed out.
			check=int(not numbers(value) <= spoken),
		)
	rules.apply(answers)
	if title := strip_html(data["room_name"] or "").strip()[:140]:
		doc.title = title[0].upper() + title[1:]
	if data["notes"]:
		notes = strip_html(data["notes"]).strip()
		doc.notes = (notes if first else f"{doc.notes or ''}\n{notes}".strip())[:4000]
	if data["client"] and not json.loads(doc.client or "null"):
		doc.client = json.dumps(data["client"])
	doc.answers = json.dumps(answers)
	changed = [a["id"] for a, old in zip(answers, before["answers"], strict=True) if a != old]
	doc.changed = None if first else json.dumps(changed)
	doc.before_edit = None if first else json.dumps(before)
	store(doc)
	return len(changed)


# --- into an estimate --------------------------------------------------------


@frappe.whitelist()
def open_estimates():
	"""This user's unfinished estimates that a room can be added to."""
	rows = frappe.get_all(
		"Quote Draft", {"owner": frappe.session.user, "status": "Open", "outcome": ("!=", "Lead only"), "updates": ("is", "not set")},
		["name", "title", "contact_name", "party_type", "party"], order_by="modified desc", limit=20,
	)
	for row in rows:
		row["rooms"] = frappe.get_all("Room Walkthrough", {"quote_draft": row.name, "status": "Confirmed"}, pluck="title", order_by="creation")
		row["label"] = drafts._party_title(row) or row.contact_name or row.title
	return rows


@frappe.whitelist(methods=["POST"])
def confirm(name: str, revision: int, quote_draft: str | None = None):
	"""The reviewed room joins an estimate. The assistant then turns it into quote lines, also to be reviewed."""
	from desk_dictation.agent.queue import enqueue

	doc = load(name, for_update=True, open_only=False)
	if doc.status == "Confirmed":
		return {"quote_draft": doc.quote_draft}
	if doc.status != "Open":
		frappe.throw(_("This room was discarded"))
	_check(doc, revision)
	if quote_draft:
		quote = drafts.load(quote_draft, for_update=True)
		if quote.outcome == "Lead only":
			frappe.throw(_("That draft is for a lead only"))
	else:
		quote = _new_quote(doc)
	doc.status, doc.quote_draft = "Confirmed", quote.name
	doc.before_edit = doc.changed = None
	text = scope_text(doc) if frappe.get_cached_doc("Dictation Settings").assistant_enabled else ""
	if text and not doc.dictation:
		# The reviewed scope is the source for a room that did not start with dictation.
		doc.dictation = frappe.get_doc({"doctype": "Dictation", "text": text, "status": "Sent"}).insert(
			ignore_permissions=True
		).name
	store(doc)
	_finish(doc, "Done")
	if text:
		enqueue(doc.dictation, kind="Scope", quote_draft=quote.name, text=text, room=doc.name)
	return {"quote_draft": quote.name}


def _new_quote(doc):
	client = json.loads(doc.client or "null") or {}
	party = client.get("record") if client.get("match") in ("certain", "possible") else None
	party_type = client.get("doctype") if party else None
	certain = client.get("match") == "certain"
	if doc.dictation and not party and not client.get("spoken_name"):
		# Nobody was named, so offer the client whose record was open. It still has to be confirmed.
		screen = frappe.db.get_value("Dictation", doc.dictation, ["screen_doctype", "screen_name"], as_dict=True) or {}
		doctype, record = screen.get("screen_doctype"), screen.get("screen_name")
		if doctype == "Opportunity" and frappe.db.exists(doctype, record) and frappe.has_permission(doctype, "read", doc=record):
			doctype, record = frappe.db.get_value(doctype, record, ["opportunity_from", "party_name"])
		if doctype in ("Lead", "Customer") and frappe.db.exists(doctype, record):
			if frappe.has_permission(doctype, "read", doc=record):
				party_type, party, certain = doctype, record, False
	quote = frappe.new_doc("Quote Draft")
	quote.update(
		{
			"status": "Open", "title": _("Estimate: {0}").format(doc.title)[:140],
			"outcome": "Estimate for existing client" if party else "Lead and estimate",
			"contact_name": (client.get("spoken_name") or "")[:140],
			"party_type": party_type, "party": party, "party_confirmed": int(bool(party) and certain), "lines": "[]",
		}
	)
	for field in ("phone", "email", "address", "city", "state", "pincode"):
		quote.set(field, (client.get(field) or "")[: drafts.CONTACT[field]])
	return quote.insert(ignore_permissions=True)


def scope_text(doc) -> str:
	"""The reviewed answers as plain text, for the assistant."""
	out = [f"Room: {doc.title} ({doc.template})"]
	for answer in json.loads(doc.answers or "[]"):
		if answer["state"] == "na" or not (answer["answer"] or answer["state"]):
			continue
		mark = " [to verify]" if answer["state"] == "verify" else ""
		out.append(f"{answer['section']} / {answer['label']}: {answer['answer']}{mark}")
	if doc.notes:
		out.append(f"Notes: {doc.notes}")
	return "\n".join(out) if len(out) > 1 else ""


def add_lines(room: str, quote_draft: str, lines: list[dict]) -> int:
	doc = frappe.get_doc("Room Walkthrough", room)
	quote = frappe.get_doc("Quote Draft", quote_draft, for_update=True)
	if quote.status != "Open":
		return 0
	reviewed = numbers(scope_text(doc))
	current = json.loads(quote.lines or "[]")
	added = 0
	for line in lines[: drafts.MAX_LINES - len(current)]:
		qty = line["qty"]
		if qty is not None and qty != 1 and f"{float(qty):g}" not in reviewed:
			qty = None  # not in the reviewed room, so leave it for the user
		item = line["item"]
		if item and not (frappe.db.exists("Item", item) and frappe.has_permission("Item", "read", doc=item, user=quote.owner)):
			item = None
		current.append(
			drafts.clean_line({"description": f"{doc.title}: {line['description']}", "qty": qty, "uom": line["unit"], "item": item})
		)
		added += 1
	quote.lines, quote.last_edit = json.dumps(current), None
	drafts.store(quote)
	return added


def for_quote(quote_draft: str) -> dict:
	"""What a quote shows about its rooms."""
	rooms = frappe.get_all(
		"Room Walkthrough", {"quote_draft": quote_draft, "status": "Confirmed"},
		["name", "title", "said", "answers"], order_by="creation",
	)
	open_items = [
		f"{room.title}: {a['label']}" + (f" ({a['answer']})" if a["answer"] else "")
		for room in rooms for a in json.loads(room.answers or "[]") if a["state"] == "verify"
	]
	return {
		"rooms": [{"name": r.name, "title": r.title} for r in rooms],
		"open_items": open_items,
		"said": [f"{r.title}: {r.said}" for r in rooms if r.said],
	}
