"""Text of files: the ones sent with a request, and a search over the ones attached to records.

Flow's extraction does the reading, on this server. Nothing is sent anywhere until the assistant reads a part.
"""

import io
import re
from pathlib import Path

import frappe
from frappe.utils import cint

from desk_dictation import photos

MAX_BYTES = 15 * 1024 * 1024
MAX_TEXT = 400_000
MAX_OCR_PAGES = 10
PART = 15_000
# Not records: work in progress, and what this app keeps for itself.
NOT_SEARCHED = {"Dictation", "Quote Draft", "Room Walkthrough", "Store Receipt"}


def is_document(name: str) -> bool:
	return Path(name or "").suffix.lower() in photos.DOCUMENTS


def for_task(task) -> list[dict]:
	return [f for f in photos.sent_with(task) if is_document(f["file_name"])][:10]


# --- reading ----------------------------------------------------------------


def _docx(data: bytes) -> str:
	"""Flow's reader leaves out tables."""
	from docx import Document
	from docx.table import Table

	out = []
	for block in Document(io.BytesIO(data)).iter_inner_content():
		if isinstance(block, Table):
			out += [" | ".join(cell.text.strip().replace("\n", " ") for cell in row.cells) for row in block.rows]
		elif block.text.strip():
			out.append(block.text.strip())
	return "\n".join(out)


def _extract(file) -> str:
	from frappe.flow.knowledge.extract import extract_file

	if cint(file.file_size) > MAX_BYTES:
		raise ValueError("The file is too large")
	suffix = Path(file.file_name).suffix.lower()
	text = _docx(file.get_content(encodings=[])) if suffix == ".docx" else extract_file(file, max_ocr_pages=MAX_OCR_PAGES)
	return text.replace("\x00", "")[:MAX_TEXT]


def text_of(name: str) -> str:
	"""From the index. A file that is not in it is read now, and kept for an hour: the AI's calls cannot write."""
	row = frappe.db.get_value("Document Text", {"file": name}, ["text", "status"], as_dict=True)
	if row and row.status != "Failed":
		return row.text or ""
	if row:
		raise ValueError("This file could not be read")
	key = f"dd_file_text:{name}"
	text = frappe.cache.get_value(key)
	if text is None:
		text = _extract(frappe.get_doc("File", name))
		frappe.cache.set_value(key, text, expires_in_sec=3600)
	return text


def index(name: str):
	if frappe.db.exists("Document Text", {"file": name}) or not frappe.db.exists("File", name):
		return
	file = frappe.get_doc("File", name)
	values = {"doctype": "Document Text", "file": name, "file_name": file.file_name}
	try:
		text = _extract(file)
		values.update(status="Read" if text.strip() else "No Text", text=text)
	except Exception:
		# A broken or locked file is not an error of ours.
		values["status"] = "Failed"
		frappe.clear_messages()
	frappe.get_doc(values).insert(ignore_permissions=True, ignore_if_duplicate=True)


def part(text: str, number) -> dict:
	count = max(1, -(-len(text) // PART))
	number = min(max(cint(number) or 1, 1), count)
	return {"part": number, "parts": count, "text": text[(number - 1) * PART : number * PART]}


def on_file(doc, method=None):
	if method == "on_trash":
		for row in frappe.get_all("Document Text", {"file": doc.name}, pluck="name"):
			frappe.delete_doc("Document Text", row, ignore_permissions=True, force=True)
	elif not doc.is_folder and is_document(doc.file_name) and doc.attached_to_doctype not in NOT_SEARCHED:
		frappe.enqueue("desk_dictation.documents.index", queue="long", name=doc.name, enqueue_after_commit=True)


def catch_up():
	"""Daily: files from before this app, and any that were missed."""
	known = set(frappe.get_all("Document Text", pluck="file"))
	rows = frappe.get_all("File", {"is_folder": 0}, ["name", "file_name", "attached_to_doctype"], order_by="creation desc")
	left = [r for r in rows if r.name not in known and is_document(r.file_name) and r.attached_to_doctype not in NOT_SEARCHED]
	for row in left[:200]:
		index(row.name)
		frappe.db.commit()


# --- searching --------------------------------------------------------------


def _file(name: str):
	"""A file the assistant may read for this user: theirs to read, and on a record it may read."""
	from desk_dictation.agent.gateway import Refused, _check

	row = frappe.db.exists("File", str(name or "")) and frappe.get_doc("File", str(name))
	if not row or row.is_folder or not is_document(row.file_name) or not frappe.has_permission("File", "read", doc=row):
		return None
	if row.attached_to_doctype:
		if row.attached_to_doctype in NOT_SEARCHED:
			return None
		try:
			_check("get_document", {"doctype": row.attached_to_doctype})
		except Refused:
			return None
		if not frappe.has_permission(row.attached_to_doctype, "read", doc=row.attached_to_name):
			return None
	elif row.owner != frappe.session.user:
		return None
	return row


def search(query: str, limit=8) -> list[dict]:
	words = list(dict.fromkeys(w for w in re.findall(r"[\w.]+", (query or "").lower()) if len(w) > 1))[:8]
	if not words:
		return []
	table = frappe.qb.DocType("Document Text")
	match = None
	for word in words:
		like = f"%{word.replace('%', '').replace('_', chr(92) + '_')}%"
		term = table.text.like(like) | table.file_name.like(like)
		match = term if match is None else match | term
	rows = frappe.qb.from_(table).select(table.file, table.file_name, table.text).where(match).limit(300).run(as_dict=True)
	scored = []
	for row in rows:
		text, name = (row.text or "").lower(), row.file_name.lower()
		hits = sum((w in text) + 2 * (w in name) for w in words)
		scored.append((hits, sum(min(text.count(w), 5) for w in words), row))
	scored.sort(key=lambda s: (-s[0], -s[1]))
	out = []
	for _hits, _count, row in scored:
		if len(out) == limit:
			break
		if file := _file(row.file):
			out.append({"document": file.name, "file_name": file.file_name, "attached_to": [file.attached_to_doctype, file.attached_to_name],
				"added": str(file.creation)[:10], "about": _snippet(row.text or "", words)})
	return out


def _snippet(text: str, words: list[str]) -> str:
	low = text.lower()
	at = min((i for i in (low.find(w) for w in words) if i >= 0), default=0)
	return " ".join(text[max(0, at - 120) : at + 280].split())


def read(name: str, number) -> dict | None:
	file = _file(name)
	return file and {"file_name": file.file_name, **part(text_of(file.name), number)}
