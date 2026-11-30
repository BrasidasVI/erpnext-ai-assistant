import json

import frappe
from frappe import _
from frappe.utils import cint

from desk_dictation import changes
from desk_dictation import photos as pictures
from desk_dictation.agent.queue import NOT_AVAILABLE, enqueue, turns
from desk_dictation.files import make_pdf
from desk_dictation.providers import SpeechConfig, TranscriptionError, get_provider
from desk_dictation.retention import clear_finished
from desk_dictation.rooms import room as rooms

MAX_AUDIO_BYTES = 15 * 1024 * 1024
MAX_TEXT = 60_000
MAX_ANSWER = 5_000
MAX_QUESTIONS = 10
TASK_FIELDS = [
	"name", "dictation", "kind", "status", "summary", "question", "error", "quote_draft", "room", "conversation", "result", "creation",
	"files", "answers", "model", "log",
]
AUDIO_TYPES = {"audio/webm", "audio/mp4", "audio/ogg", "audio/wav"}


def _require_desk_user():
	if (
		frappe.session.user == "Guest"
		or frappe.get_cached_value("User", frappe.session.user, "user_type") != "System User"
	):
		frappe.throw(_("Not permitted"), frappe.PermissionError)


@frappe.whitelist(methods=["POST"])
def transcribe():
	"""Audio in, text out. The audio is not saved."""
	_require_desk_user()
	upload = frappe.request.files.get("audio")
	if not upload:
		frappe.throw(_("No audio received"))
	content_type = (upload.mimetype or "").lower()
	if content_type not in AUDIO_TYPES:
		frappe.throw(_("Unsupported audio type"))
	audio = upload.stream.read(MAX_AUDIO_BYTES + 1)
	if not audio:
		frappe.throw(_("The recording is empty"))
	if len(audio) > MAX_AUDIO_BYTES:
		frappe.throw(_("The recording is too long"))

	settings = frappe.get_cached_doc("Dictation Settings")
	config = SpeechConfig(
		url=settings.server_url or "",
		model=settings.model or "",
		api_key=settings.get_password("api_key", raise_exception=False) or "",
		language=settings.language or "",
		vocabulary=settings.vocabulary or "",
		timeout=settings.timeout or 100,
	)
	# The wait below can be long. Do not hold a database transaction open for it.
	frappe.db.rollback()
	try:
		text = get_provider(settings.provider, config).transcribe(audio, content_type)
	except TranscriptionError as error:
		# No traceback logging here: it could record the audio or the API key.
		frappe.local.response.http_status_code = 422 if error.unreadable else 502
		return {"error": str(error)}
	return {"text": text}


@frappe.whitelist(methods=["POST"])
def send(
	client_id: str, text: str, route: str = "", screen_doctype: str = "", screen_name: str = "", room_template: str = "",
	photos: str = "[]", follows: str = "",
):
	"""Save the reviewed text and queue it if the assistant is on. Sending a client_id again is harmless."""
	_require_desk_user()
	text = (text or "").strip()
	if not text:
		frappe.throw(_("There is no text to send"))
	if len(text) > MAX_TEXT:
		frappe.throw(_("The text is too long"))
	if not client_id or len(client_id) > 64:
		frappe.throw(_("Invalid request"))
	if room_template and not frappe.db.exists("Room Template", room_template):
		frappe.throw(_("This room type no longer exists"))
	existing = {"client_id": client_id, "owner": frappe.session.user}
	if name := frappe.db.get_value("Dictation", existing):
		return _sent(name)
	doc = frappe.new_doc("Dictation")
	doc.update({"client_id": client_id, "text": text, "route": (route or "")[:500], "status": "Sent"})
	doc.update({"screen_doctype": (screen_doctype or "")[:140], "screen_name": (screen_name or "")[:140]})
	try:
		doc.insert(ignore_permissions=True)
	except frappe.UniqueValidationError:
		# A simultaneous second tap saved it first.
		frappe.db.rollback()
		name = frappe.db.get_value("Dictation", existing)
		if not name:
			raise
		frappe.clear_messages()
		return _sent(name)
	room = rooms.make(room_template, doc.name, text).name if room_template else None
	mine = {"name": screen_name, "owner": frappe.session.user, "status": "Open"}
	on_room = not room and screen_doctype == "Room Walkthrough" and frappe.db.get_value("Room Walkthrough", mine)
	on_draft = not room and screen_doctype == "Quote Draft" and frappe.db.get_value("Quote Draft", mine)
	if uploads := json.loads(photos or "[]"):
		target = ("Room Walkthrough", room or on_room) if room or on_room else ("Quote Draft", on_draft)
		pictures.claim(uploads, *(target if target[1] else ("Dictation", doc.name)))
	if frappe.get_cached_doc("Dictation Settings").assistant_enabled:
		room = room or on_room or None
		draft = on_draft
		if room:
			task = enqueue(doc.name, kind="Room", room=room)
			if room_template:
				frappe.db.set_value("Room Walkthrough", room, "dictation_task", task)
		elif draft:
			enqueue(doc.name, kind="Edit", quote_draft=draft, follows=_turn(follows))
		else:
			enqueue(doc.name, follows=_turn(follows))
	return _sent(doc.name)


def _turn(task: str):
	"""A task of this user that can be followed up, else nothing."""
	return frappe.db.get_value("Dictation Task", {"name": task, "owner": frappe.session.user, "kind": "Intake"}) if task else None


def _sent(name: str) -> dict:
	task = frappe.db.get_value("Dictation Task", {"dictation": name}, "name", order_by="creation")
	room = frappe.db.get_value("Room Walkthrough", {"dictation": name}, "name")
	return {"name": name, "task": task, "room": room}


@frappe.whitelist()
def task_status(dictation: str):
	"""How the tasks from one dictation are going. Only the sender can ask."""
	_require_desk_user()
	mine = {"dictation": dictation, "owner": frappe.session.user}
	# Looking up prices goes on beside the review.
	tasks = frappe.get_all("Dictation Task", {**mine, "kind": ("!=", "Price")}, TASK_FIELDS, order_by="creation")
	drafts = frappe.get_all("Quote Draft", {**mine, "status": "Open"}, pluck="name", order_by="creation")
	rooms_open = frappe.get_all("Room Walkthrough", {**mine, "status": "Open"}, ["name", "title"])
	return {"tasks": [_task_view(t) for t in tasks], "drafts": drafts, "rooms": rooms_open}


def _task_view(task) -> dict:
	items = []
	if (task.kind or "Intake") == "Intake" and task.status not in ("Queued", "Processing"):
		for entry in (json.loads(task.result or "{}") or {}).get("tasks", []):
			done = entry["kind"] not in NOT_AVAILABLE and (entry["kind"] != "pdf" or task.files)
			items.append({"summary": entry["summary"], "available": bool(done), "kind": entry["kind"]})
	turn = len(json.loads(task.conversation or "[]"))
	shown = ("name", "dictation", "kind", "status", "summary", "question", "error", "quote_draft", "room", "creation", "model")
	return {**{k: task.get(k) for k in shown}, "items": items, "turn": turn, "has_log": bool(task.log), "notes": _notes(task),
		"photos": len(pictures.of("Dictation", task.dictation)) if (task.kind or "Intake") == "Intake" else 0,
		"files": json.loads(task.files or "[]"), "answers": json.loads(task.answers or "[]"),
		"changes": changes.views({"task": task.name}) if (task.kind or "Intake") == "Intake" else []}


@frappe.whitelist()
def chat(task: str):
	"""A chat up to this task, to show it again."""
	_require_desk_user()
	if not _turn(task):
		frappe.throw(_("Not found"), frappe.DoesNotExistError)
	names = [row.name for row in turns(task)]
	rows = frappe.get_all("Dictation Task", {"name": ("in", names), "owner": frappe.session.user}, TASK_FIELDS)
	return sorted((_task_view(row) for row in rows), key=lambda row: names.index(row["name"]))


@frappe.whitelist()
def my_tasks():
	"""Everything the signed-in user still has to deal with, and what finished recently."""
	_require_desk_user()
	mine = {"owner": frappe.session.user}
	open_statuses = ("Queued", "Processing", "Needs Input", "Failed", "Not Available")
	waiting = frappe.get_all(
		"Dictation Task", {**mine, "status": ("in", open_statuses)}, TASK_FIELDS, order_by="creation desc", limit=100
	)
	done = frappe.get_all(
		"Dictation Task", {**mine, "status": "Done"}, TASK_FIELDS, order_by="modified desc", limit=10
	)
	drafts = frappe.get_all(
		"Quote Draft", {**mine, "status": "Open"}, ["name", "title", "outcome", "contact_name", "creation"],
		order_by="creation desc", limit=100,
	)
	rooms_open = frappe.get_all(
		"Room Walkthrough", {**mine, "status": "Open"}, ["name", "title", "template", "creation"],
		order_by="creation desc", limit=100,
	)
	# Dictations with a draft still to review, and something else that is done or cannot be done yet.
	review = frappe.get_all(
		"Dictation Task", {**mine, "status": "Needs Review"}, TASK_FIELDS, order_by="creation desc", limit=100
	)
	partly = [t for t in map(_task_view, review) if t["files"] or t["answers"] or any(not i["available"] for i in t["items"])]
	held = frappe.get_all(
		"Dictation Task", {**mine, "status": ("not in", ("Discarded", *open_statuses)), "files": ("like", '%"held"%')},
		TASK_FIELDS, order_by="creation desc", limit=20,
	)
	receipts = frappe.get_all(
		"Store Receipt", {**mine, "status": ("in", ("Needs Review", "Not a Receipt"))},
		["name", "store", "total", "receipt_date", "status", "problems", "creation"], order_by="creation desc", limit=50,
	)
	changed = changes.views({"status": ("in", ("Waiting", "Applied", "Failed"))}, limit=100)
	return {"changes": changed, "receipts": receipts, "held": [_task_view(t) for t in held], "tasks": [_task_view(t) for t in waiting], "drafts": drafts, "rooms": rooms_open, "partly": partly, "done": [_task_view(t) for t in done]}


def _own_task(name: str):
	"""The task, locked, if it belongs to this user."""
	_require_desk_user()
	fields = ["name", "owner", "status", "kind", "quote_draft", "room", "receipt", "dictation", "question", "conversation"]
	row = frappe.db.get_value("Dictation Task", name, fields, as_dict=True, for_update=True)
	if not row or row.owner != frappe.session.user:
		frappe.throw(_("Not found"), frappe.DoesNotExistError)
	return row


def _requeue(row, **values):
	if row.kind == "Room" and frappe.db.get_value("Room Walkthrough", row.room, "status") != "Open":
		frappe.throw(_("This room is already finished, so it cannot be changed here"))
	if row.kind in ("Edit", "Scope", "Price") and frappe.db.get_value("Quote Draft", row.quote_draft, "status") != "Open":
		frappe.throw(_("This quote is already finished, so it cannot be changed here"))
	if row.kind == "Receipt":
		frappe.db.set_value("Store Receipt", row.receipt, "status", "Reading")
	values.update(status="Queued", attempts=0, question=None, error=None, grant_hash=None)
	frappe.db.set_value("Dictation Task", row.name, values)
	return {"name": row.dictation, "task": row.name}


@frappe.whitelist(methods=["POST"])
def answer(task: str, turn: int, text: str):
	"""Answer the task's question and carry on with it. Sending the same answer again is harmless."""
	row = _own_task(task)
	text = (text or "").strip()
	if not text:
		frappe.throw(_("There is no text to send"))
	if len(text) > MAX_ANSWER:
		frappe.throw(_("The text is too long"))
	conversation, turn = json.loads(row.conversation or "[]"), cint(turn)
	if 0 <= turn < len(conversation) and conversation[turn]["answer"] == text:
		return {"name": row.dictation, "task": row.name}
	if turn != len(conversation) or row.status != "Needs Input":
		frappe.throw(_("This question has already been answered"))
	if len(conversation) >= MAX_QUESTIONS:
		frappe.throw(_("Too many questions. Dictate it again with more detail."))
	conversation.append({"question": row.question, "answer": text})
	return _requeue(row, conversation=json.dumps(conversation))


@frappe.whitelist(methods=["POST"])
def retry(task: str):
	row = _own_task(task)
	if row.status != "Failed":
		frappe.throw(_("Only a failed task can be tried again"))
	return _requeue(row)


@frappe.whitelist(methods=["POST"])
def dismiss(task: str):
	"""Take a task off the list. The record and the dictation stay."""
	row = _own_task(task)
	if row.status not in ("Needs Input", "Failed", "Not Available", "Done"):
		frappe.throw(_("This task cannot be dismissed now"))
	frappe.db.set_value("Dictation Task", row.name, {"status": "Discarded"})
	# Photos still on the dictation joined no draft, and the user was told they go too.
	if row.dictation and not frappe.db.exists("Dictation Task", {"dictation": row.dictation, "status": ("not in", ("Discarded", "Done"))}):
		pictures.delete("Dictation", row.dictation)
	clear_finished()
	return {"status": "Discarded"}


@frappe.whitelist(methods=["POST"])
def make_held_pdf(task: str, doctype: str, name: str):
	"""The user saw which lines have no price and wants the PDF anyway."""
	_own_task(task)
	files = json.loads(frappe.db.get_value("Dictation Task", task, "files") or "[]")
	index = next((i for i, f in enumerate(files) if (f["doctype"], f["name"]) == (doctype, name)), None)
	if index is None:
		frappe.throw(_("Not found"), frappe.DoesNotExistError)
	if files[index].get("held"):
		files[index] = make_pdf(doctype, name, allow_unpriced=True)
		frappe.db.set_value("Dictation Task", task, "files", json.dumps(files), update_modified=False)
	return files[index]


def _notes(task) -> list[str]:
	"""Why something was not done, in the assistant's words."""
	if task.status != "Not Available":
		return []
	entries = (json.loads(task.result or "{}") or {}).get("tasks", [])
	return [e["notes"] for e in entries if e.get("notes") and e["kind"] in NOT_AVAILABLE]


@frappe.whitelist()
def task_log(task: str):
	"""What was searched for, what came back and what was chosen."""
	_require_desk_user()
	row = frappe.db.get_value("Dictation Task", task, ["owner", "log"], as_dict=True)
	if not row or row.owner != frappe.session.user:
		frappe.throw(_("Not found"), frappe.DoesNotExistError)
	return json.loads(row.log or "[]")
