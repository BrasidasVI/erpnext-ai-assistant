import frappe
from frappe import _

from desk_dictation.agent.queue import enqueue
from desk_dictation.providers import SpeechConfig, TranscriptionError, get_provider

MAX_AUDIO_BYTES = 15 * 1024 * 1024
MAX_TEXT = 20_000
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
		frappe.local.response.http_status_code = 502
		return {"error": str(error)}
	return {"text": text}


@frappe.whitelist(methods=["POST"])
def send(client_id: str, text: str, route: str = "", screen_doctype: str = "", screen_name: str = ""):
	"""Save the reviewed text and queue it if the assistant is on. Sending a client_id again is harmless."""
	_require_desk_user()
	text = (text or "").strip()
	if not text:
		frappe.throw(_("There is no text to send"))
	if len(text) > MAX_TEXT:
		frappe.throw(_("The text is too long"))
	if not client_id or len(client_id) > 64:
		frappe.throw(_("Invalid request"))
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
	if frappe.get_cached_doc("Dictation Settings").assistant_enabled:
		draft = screen_name if screen_doctype == "Quote Draft" else None
		if draft and frappe.db.get_value("Quote Draft", {"name": draft, "owner": frappe.session.user, "status": "Open"}):
			enqueue(doc.name, kind="Edit", quote_draft=draft)
		else:
			enqueue(doc.name)
	return _sent(doc.name)


def _sent(name: str) -> dict:
	task = frappe.db.get_value("Dictation Task", {"dictation": name}, "name", order_by="creation")
	return {"name": name, "task": task}


@frappe.whitelist()
def task_status(dictation: str):
	"""How the tasks from one dictation are going. Only the sender can ask."""
	_require_desk_user()
	mine = {"dictation": dictation, "owner": frappe.session.user}
	tasks = frappe.get_all(
		"Dictation Task", mine, ["name", "kind", "status", "summary", "question", "error"], order_by="creation"
	)
	drafts = frappe.get_all("Quote Draft", {**mine, "status": "Open"}, pluck="name", order_by="creation")
	return {"tasks": tasks, "drafts": drafts}
