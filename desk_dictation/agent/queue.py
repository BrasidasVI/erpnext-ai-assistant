"""What the runner calls: take the next task, give back a result."""

import hmac
import json
import secrets
from datetime import timedelta
from pathlib import Path

import frappe
import jsonschema
from frappe import _
from frappe.utils import add_to_date, cint, now_datetime

from desk_dictation import changes, documents, memory, photos
from desk_dictation.agent import data as facts
from desk_dictation.agent import manual, models
from desk_dictation.quotes import reopen, research
from desk_dictation.quotes.draft import apply_edit, draft_for_ai, make_drafts
from desk_dictation.retention import clear_finished
from desk_dictation.rooms import room as rooms
from desk_dictation.rooms import rules

LEASE_MINUTES = 6
PRICE_LEASE_MINUTES = 13  # searching takes longer, and runs beside the other work
MAX_ATTEMPTS = 2
MAX_PASSES = 1  # how often one assistant may hand a request on to the other
MAX_TASKS = 40  # from one dictation, whatever goes wrong
HERE = Path(__file__).parent
NOT_AVAILABLE = {"unsupported"}
CHANGES = {"change_record", "prepare", "remember", "forget"}
DRAFTS = {"lead", "lead_and_estimate", "estimate", "edit_quotation"}

FILES = {
	"Intake": ("prompt.md", "schema.json"),
	"Edit": ("prompt_edit.md", "schema_edit.json"),
	"Room": ("prompt_room.md", "schema_room.json"),
	"Scope": ("prompt_scope.md", "schema_scope.json"),
	"Price": ("prompt_price.md", "schema_price.json"),
	"Receipt": ("prompt_receipt.md", "schema_receipt.json"),
}


def _schema(kind: str) -> dict:
	return json.loads((HERE / FILES[kind][1]).read_text())


def enqueue(dictation: str, kind="Intake", quote_draft=None, text=None, owner=None, room=None, receipt=None, follows=None, passes=0) -> str:
	if frappe.db.count("Dictation Task", {"dictation": dictation, "creation": (">", add_to_date(None, hours=-1))}) >= MAX_TASKS and dictation:
		frappe.throw("Too many tasks from one request")
	doc = frappe.new_doc("Dictation Task")
	doc.update({"dictation": dictation, "status": "Queued", "kind": kind, "quote_draft": quote_draft, "input": text, "room": room, "receipt": receipt, "follows": follows, "passes": passes})
	if follows:
		doc.chat = frappe.db.get_value("Dictation Task", follows, "chat") or follows
	if owner:
		doc.owner = owner
	doc.insert(ignore_permissions=True)
	if owner and doc.owner != owner:
		# The runner has no user, and Frappe makes whoever is asking the owner.
		doc.db_set("owner", owner, update_modified=False)
	return doc.name


def _require_runner():
	settings = frappe.get_cached_doc("Dictation Settings")
	expected = settings.get_password("runner_token", raise_exception=False) or ""
	given = frappe.get_request_header("X-Runner-Token") or ""
	if (
		not settings.assistant_enabled
		or len(expected) < 32
		or not hmac.compare_digest(expected.encode(), given.encode())
	):
		frappe.throw("Not permitted", frappe.PermissionError)


@frappe.whitelist(allow_guest=True, methods=["POST"])
def claim(offer: str | None = None, prices: int = 0):
	_require_runner()
	advertisement = models.heard_from(offer) if offer else None
	return _claim(bool(cint(prices)), advertisement)


def _claim(prices=False, offer=None):
	from desk_dictation.agent.gateway import hash_grant

	now = now_datetime()
	rows = frappe.db.sql(
		"""select name, owner, dictation, attempts, kind, quote_draft, room, receipt, input, conversation, follows, passes from `tabDictation Task`
		where (status = 'Queued' or (status = 'Processing' and grant_expires < %s))
		and (ifnull(kind, '') = 'Price') = %s order by creation limit 1 for update skip locked""",
		(now, int(prices)),
		as_dict=True,
	)
	if not rows:
		return {}
	row = rows[0]
	if row.attempts >= MAX_ATTEMPTS:
		_update(row.name, status="Failed", error="The AI runner did not finish.", grant_hash=None)
		return {}
	grant = secrets.token_urlsafe(32)
	_update(
		row.name,
		status="Processing",
		attempts=row.attempts + 1,
		grant_hash=hash_grant(grant),
		grant_expires=now + timedelta(minutes=PRICE_LEASE_MINUTES if prices else LEASE_MINUTES),
	)
	kind = row.kind or "Intake"
	job = {
		"task": row.name,
		"grant": grant,
		"text": row.input or frappe.db.get_value("Dictation", row.dictation, "text"),
		"conversation": json.loads(row.conversation or "[]"),
		"prompt": (HERE / FILES[kind][0]).read_text() + rules.for_prompt() + memory.for_prompt(row.owner),
		"schema": _schema(kind),
	}
	if kind == "Price":
		# Its grant opens one tool, the product search: text from the web never meets a tool that reads ERPNext.
		job.update(text=json.dumps(research.for_ai(row.input)), conversation=[], prompt=(HERE / FILES[kind][0]).read_text(), web=True)
	job["kind"] = kind
	job.update(models.choice(row.owner, offer))
	job["photos"] = len(photos.for_task(row))
	job["files"] = [f.file_name for f in documents.for_task(row)]
	if kind == "Receipt":
		from desk_dictation import receipts

		job.update(prompt=(HERE / FILES[kind][0]).read_text(), photos=len(receipts.images(row.receipt)), files=[])
	if kind == "Intake":
		job["context"] = facts.context(row.owner)
	if kind == "Intake" and row.follows:
		job["history"] = history(row.follows)
	if kind == "Edit":
		job["draft"] = draft_for_ai(row.quote_draft)
	elif kind == "Room":
		job["draft"] = rooms.for_ai(row.room)
	return job


@frappe.whitelist(allow_guest=True, methods=["POST"])
def complete(task: str, grant: str, result: str | None = None, error: str | None = None, model: str | None = None,
	checked: str | None = None):
	_require_runner()
	if model and frappe.db.get_value("Dictation Task", task, "status") == "Processing":
		frappe.db.set_value("Dictation Task", task, "model", str(model)[:140], update_modified=False)
	return _complete(task, grant, result, error, checked)


def _complete(task: str, grant: str, result: str | None = None, error: str | None = None, checked=None):
	from desk_dictation.agent.gateway import _task_for_grant

	row = _task_for_grant(grant)
	# A late reply from an earlier attempt must not replace a newer one.
	if not row or row.name != task:
		frappe.throw("Not permitted", frappe.PermissionError)
	if error or not result:
		_update(task, status="Failed", error=(error or "No result")[:500], grant_hash=None)
		if row.kind == "Receipt":
			frappe.db.set_value("Store Receipt", row.receipt, "status", "Failed")
		return {"status": "Failed"}
	try:
		if len(result) > 100_000:
			raise ValueError
		data = json.loads(result)
		jsonschema.validate(data, _schema(row.kind or "Intake"))
	except (ValueError, jsonschema.ValidationError):
		_update(task, status="Failed", error="The AI reply did not match the expected form.", grant_hash=None)
		return {"status": "Failed"}
	if row.kind == "Edit":
		return _complete_edit(task, row, data)
	if row.kind == "Price":
		seen = json.loads(checked or "[]")
		for entry in data["prices"]:
			entry["seen"] = entry["line"] in seen
		count = research.complete(row.quote_draft, row.input, data["prices"], task)
		found = json.loads(frappe.db.get_value("Quote Draft", row.quote_draft, "found") or "{}")
		research.log_choices(task, row.input, data["prices"], found)
		asked = len(json.loads(row.input)["lines"])
		_update(task, status="Done", summary=f"Prices found for {count} of {asked} line(s)", result=json.dumps(data, indent=1), grant_hash=None)
		return {"status": "Done"}
	if row.kind == "Receipt":
		from desk_dictation import receipts

		receipts.complete(row.receipt, data, row.input or "")
		status = frappe.db.get_value("Store Receipt", row.receipt, "status")
		summary = f"Receipt: {data['store'] or 'unknown store'}" if data["is_receipt"] else "Not a receipt"
		_update(task, status="Done", summary=summary[:140], result=None, grant_hash=None)
		return {"status": status}
	if row.kind == "Room":
		return _complete_room(task, row, data)
	if row.kind == "Scope":
		count = rooms.add_lines(row.room, row.quote_draft, data["lines"])
		title = frappe.db.get_value("Room Walkthrough", row.room, "title")
		_update(task, status="Done", summary=f"{title}: {count} quote line(s)", result=json.dumps(data, indent=1), grant_hash=None)
		research.start(row.quote_draft, row.owner)
		return {"status": "Done"}
	_check_records(data, row.owner)
	reasons = reopen.check(data["tasks"], row.owner)
	kinds = {t["kind"] for t in data["tasks"]}
	files = json.loads(frappe.db.get_value("Dictation Task", task, "files") or "[]")
	answers = _answers(data, row)
	error = "; ".join(reasons)[:500] or None
	if not data["question"] and kinds & CHANGES:
		said = row.input or frappe.db.get_value("Dictation", row.dictation, "text")
		said = "\n".join([said or "", *(turn["answer"] for turn in json.loads(row.conversation or "[]"))])
		changes.from_task(task, row.owner, data["tasks"], said)
	if data["question"]:
		status = "Needs Input"
	elif kinds & DRAFTS:
		status = "Needs Review"
	elif "pdf" in kinds and not files:
		status, error = "Failed", "The PDF was not made."
	elif (not kinds and not files) or kinds & NOT_AVAILABLE or (kinds & {"explain", "data"} and not answers):
		status = "Not Available"
	else:
		status = "Done"
	_update(
		task,
		status=status,
		question=data["question"],
		error=error,
		answers=json.dumps(answers) if answers else None,
		summary="; ".join(t["summary"] for t in data["tasks"])[:500],
		result=json.dumps(data, indent=1),
		grant_hash=None,
	)
	if status == "Needs Review":
		for name in make_drafts(task, row.dictation, row.owner, data["tasks"]):
			research.start(name, row.owner)
		for entry in data["tasks"]:
			if entry["kind"] == "edit_quotation":
				draft = reopen.make(entry["quotation"]["name"], row.owner, row.dictation, task)
				enqueue(row.dictation, kind="Edit", quote_draft=draft, text=entry["quotation"]["instruction"][:5000], owner=row.owner, passes=cint(row.passes))
	elif status == "Done":
		clear_finished()
	return {"status": status}


def _answers(data: dict, row) -> list[dict]:
	"""Answers with what they came from. Pages, records and reports that do not exist are dropped."""
	out = []
	for entry in data["tasks"]:
		answer = entry["answer"] or {}
		if entry["kind"] not in ("explain", "data") or not answer.get("text"):
			continue
		text = answer["text"][:6000]
		shown = {"kind": entry["kind"], "question": answer["asked"][:500] or entry["summary"], "text": text, "at": str(now_datetime())[:16]}
		if entry["kind"] == "explain":
			pages = [p for p in map(manual.source, answer["pages"]) if p]
			shown.update(pages=pages, covered=bool(pages) and answer["covered"])
		else:
			said = row.input or frappe.db.get_value("Dictation", row.dictation, "text")
			said = "\n".join([said or "", *(turn["answer"] for turn in json.loads(row.conversation or "[]"))])
			shown.update(pages=[], covered=answer["covered"], **facts.clean(row.name, {**answer, "text": text}, row.owner, said))
		out.append(shown)
	return out


def turns(task: str, limit=8) -> list:
	"""The chat up to and including this task, oldest first."""
	out, fields = [], ["name", "dictation", "owner", "follows", "summary", "status", "answers", "files", "question"]
	while task and len(out) < limit:
		row = frappe.db.get_value("Dictation Task", task, fields, as_dict=True)
		if not row or (out and row.owner != out[0].owner):
			break
		out.append(row)
		task = row.follows
	return out[::-1]


def history(task: str) -> list[dict]:
	"""Earlier turns for the AI: what was asked and what came of it. The words themselves are not kept."""
	out = []
	for row in turns(task):
		answers = json.loads(row.answers or "[]")
		made = []
		for draft in frappe.get_all("Quote Draft", {"dictation_task": row.name}, ["lead", "quotation", "status"]):
			made += [["Lead", draft.lead]] * bool(draft.lead) + [["Quotation", draft.quotation]] * bool(draft.quotation)
		made += [
			[c.ref_doctype, c.ref_name] for c in frappe.get_all("Record Change", {"task": row.name, "ref_name": ("!=", "")}, ["ref_doctype", "ref_name"])
		]
		made += [[f["doctype"], f["name"]] for f in json.loads(row.files or "[]")]
		for answer in answers:
			made += [[r["doctype"], r["name"]] for r in answer.get("records", [])]
		out.append({
			"asked": "; ".join(a["question"] for a in answers) or row.summary,
			"result": [{"text": a["text"][:2000], "table": a.get("table")} for a in answers] or row.status,
			"records": made[:30],
		})
	return out


def _complete_room(task, row, data):
	_check_records({"tasks": [{"client": data["client"], "lines": []}]}, row.owner)
	said = row.input or frappe.db.get_value("Dictation", row.dictation, "text")
	doc = frappe.db.get_value("Room Walkthrough", row.room, ["status", "dictation"], as_dict=True)
	first = doc.dictation == row.dictation
	count = rooms.apply_ai(row.room, data, said, first)
	title = frappe.db.get_value("Room Walkthrough", row.room, "title")
	if doc.status != "Open":
		status = "Discarded"
	else:
		status = "Needs Review" if first else "Done"
	_update(task, status=status, summary=f"{title}: {count} topic(s)", result=json.dumps(data, indent=1), grant_hash=None)
	return {"status": status}


def _complete_edit(task, row, data):
	if data["question"]:
		# Nothing is applied until it is answered, so the answer cannot apply a change twice.
		_update(task, status="Needs Input", question=data["question"], summary="Change to a quote draft",
			result=json.dumps(data, indent=1), grant_hash=None)
		return {"status": "Needs Input"}
	said = row.input or frappe.db.get_value("Dictation", row.dictation, "text")
	said = "\n".join([said, *(turn["answer"] for turn in json.loads(row.conversation or "[]"))])
	count = apply_edit(row.quote_draft, data["changes"], said)
	research.start(row.quote_draft, row.owner, asked=data["find_prices"], store=data["price_store"], only=data["price_lines"])
	status, error = "Done", None
	if other := (data["other_request"] or "").strip():
		if cint(row.passes) < MAX_PASSES:
			enqueue(row.dictation, text=other[:5000], owner=row.owner, follows=row.follows, passes=cint(row.passes) + 1)
		else:
			# It came from there. Handing it back and forth would never end.
			status, error = "Not Available", _("Not done: {0}").format(other[:400])
	_update(
		task,
		status=status,
		question=None,
		error=error,
		summary=f"{count} change(s) to a quote draft",
		result=json.dumps(data, indent=1),
		grant_hash=None,
	)
	return {"status": status}


def _check_records(data: dict, user: str):
	"""Drop records and items the AI named that do not exist or that the user cannot read."""

	def readable(doctype, name):
		return bool(
			name
			and frappe.db.exists(doctype, name)
			and frappe.has_permission(doctype, "read", doc=name, user=user)
		)

	for task in data["tasks"]:
		client = task["client"]
		if client and (client["record"] or client["match"] == "certain"):
			if client["doctype"] not in ("Lead", "Customer") or not readable(client["doctype"], client["record"]):
				client.update(match="none", doctype=None, record=None)
		for line in task["lines"]:
			if line["item"] and not readable("Item", line["item"]):
				line["item"] = None


def _update(task: str, **values):
	frappe.db.set_value("Dictation Task", task, values)
