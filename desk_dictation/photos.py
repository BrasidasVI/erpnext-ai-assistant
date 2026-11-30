"""Photos and files. ERPNext's own upload and File records hold them; this only moves them along with the work.

On the tablet -> a private File -> the dictation, room or quote draft -> the Lead or client and the Quotation.
The copies share one file on disk. The AI sees a smaller copy of the ones sent with its own task.
"""

import base64
import io
import json
from pathlib import Path

import frappe
from frappe import _

MAX_PHOTOS = 50
TYPES = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".heic", ".heif")
DOCUMENTS = (".pdf", ".docx", ".xlsx", ".csv", ".tsv", ".txt", ".md")
FIELDS = ["name", "file_name", "file_url"]
DRAFTS = ("Quote Draft", "Room Walkthrough")
# Where a Lead's or Opportunity's photos follow it when ERPNext makes the next record.
SOURCES = {
	"Opportunity": lambda doc: [(doc.opportunity_from, doc.party_name)],
	"Customer": lambda doc: [("Lead", doc.get("lead_name")), ("Opportunity", doc.get("opportunity_name"))],
	"Quotation": lambda doc: [("Opportunity", doc.get("opportunity")), (doc.quotation_to, doc.party_name)],
}


def _is_photo(name: str) -> bool:
	return Path(name or "").suffix.lower() in TYPES


def _is_ours(name: str) -> bool:
	return Path(name or "").suffix.lower() in (*TYPES, *DOCUMENTS)


def of(doctype: str, names) -> list[dict]:
	names = [names] if isinstance(names, str) else list(names)
	if not names:
		return []
	found = {"attached_to_doctype": doctype, "attached_to_name": ("in", names)}
	return [f for f in frappe.get_all("File", found, FIELDS, order_by="creation") if _is_ours(f.file_name)]


def claim(uploads: list, doctype: str, name: str):
	"""Attach what this user uploaded and nothing holds yet. The caller has checked the record."""
	if not isinstance(uploads, list) or len(uploads) > MAX_PHOTOS:
		frappe.throw(_("Too many photos"))
	for upload in uploads:
		file = frappe.db.get_value(
			"File", {"name": str(upload), "owner": frappe.session.user},
			["name", "is_private", "attached_to_doctype", "attached_to_name", "file_name"], as_dict=True, for_update=True,
		)
		if not file or not file.is_private or not _is_ours(file.file_name):
			frappe.throw(_("A photo is missing. Add it again."))
		if file.attached_to_doctype:
			if (file.attached_to_doctype, file.attached_to_name) == (doctype, name):
				continue
			frappe.throw(_("A photo is missing. Add it again."))
		_move(file.name, doctype, name)


def _move(file: str, doctype: str, name: str):
	frappe.db.set_value("File", file, {"attached_to_doctype": doctype, "attached_to_name": name})


def copy(photos: list[dict], doctype: str, name: str, title=None):
	"""Attach the photos to another record too. One that is already there is left alone."""
	there = set(frappe.get_all("File", {"attached_to_doctype": doctype, "attached_to_name": name}, pluck="file_url"))
	for number, photo in enumerate(photos, 1):
		if photo["file_url"] in there:
			continue
		there.add(photo["file_url"])
		file = frappe.get_doc("File", photo["name"])
		if title:
			file.file_name = f"{title} {number}{Path(photo['file_name']).suffix}".replace("/", "-")
		file.create_attachment_copy(doctype, name, ignore_permissions=True)


def to_drafts(dictation: str, names: list[str]):
	"""One dictation can make several drafts. Each gets the photos, to keep or remove."""
	photos = of("Dictation", dictation)
	for name in names[1:]:
		copy(photos, "Quote Draft", name)
	for photo in photos if names else []:
		_move(photo.name, "Quote Draft", names[0])


def for_quote(name: str) -> list[tuple]:
	"""Its own photos, then each confirmed room's, with the room's name."""
	rooms = frappe.get_all(
		"Room Walkthrough", {"quote_draft": name, "status": "Confirmed"}, ["name", "title"], order_by="creation"
	)
	groups = [(None, of("Quote Draft", name)), *((room.title, of("Room Walkthrough", room.name)) for room in rooms)]
	return [(title, photos) for title, photos in groups if photos]


def to_records(doc):
	"""Called by Confirm, after the records are made."""
	targets = [("Quotation", doc.quotation)] if doc.quotation else []
	if doc.outcome == "Estimate for existing client":
		if frappe.has_permission(doc.party_type, "write", doc=doc.party):
			targets.insert(0, (doc.party_type, doc.party))
	else:
		targets.insert(0, ("Lead", doc.lead))
	for title, photos in for_quote(doc.name):
		for target in targets:
			copy(photos, *target, title=title)


def carry_over(doc, method=None):
	"""ERPNext made this from a Lead or Opportunity: bring the photos. A Customer can have many jobs, so not from there."""
	for doctype, name in SOURCES[doc.doctype](doc):
		if doctype in ("Lead", "Opportunity") and name and frappe.has_permission(doctype, "read", doc=name):
			copy(of(doctype, name), doc.doctype, doc.name)


def delete(doctype: str, name: str):
	for photo in of(doctype, name):
		frappe.delete_doc("File", photo.name, ignore_permissions=True)


# --- for the assistant -----------------------------------------------------

MAX_AI = 10
AI_SIDE = 1024


def for_task(task) -> list[dict]:
	return [f for f in sent_with(task) if _is_photo(f["file_name"])][:MAX_AI]


def sent_with(task) -> list[dict]:
	"""What came with this task, and nothing else."""
	where = {
		"Intake": ("Dictation", task.dictation),
		"Edit": ("Quote Draft", task.quote_draft),
		"Room": ("Room Walkthrough", task.room),
	}.get(task.kind or "Intake")
	return of(*where) if where and where[1] else []


def small_copy(file: str, side=AI_SIDE) -> str:
	"""The photo as a small JPEG, in base64."""
	from PIL import Image, ImageOps

	with Image.open(io.BytesIO(frappe.get_doc("File", file).get_content(encodings=[]))) as image:
		image.draft("RGB", (side, side))
		image = ImageOps.exif_transpose(image).convert("RGB")
		image.thumbnail((side, side))
		out = io.BytesIO()
		image.save(out, "JPEG", quality=75)
	return base64.b64encode(out.getvalue()).decode()


# --- pages -----------------------------------------------------------------


def _own(doctype: str, name: str):
	if doctype not in DRAFTS:
		frappe.throw(_("Not found"), frappe.DoesNotExistError)
	row = frappe.db.get_value(doctype, name, ["owner", "status"], as_dict=True)
	if not row or row.owner != frappe.session.user or row.status != "Open":
		frappe.throw(_("Not found"), frappe.DoesNotExistError)


@frappe.whitelist(methods=["POST"])
def attach(doctype: str, name: str, uploads: str):
	_own(doctype, name)
	claim(json.loads(uploads), doctype, name)
	return of(doctype, name)


@frappe.whitelist(methods=["POST"])
def remove(doctype: str, name: str, file: str):
	_own(doctype, name)
	if frappe.db.exists("File", {"name": file, "attached_to_doctype": doctype, "attached_to_name": name}):
		frappe.delete_doc("File", file, ignore_permissions=True)
	return of(doctype, name)


@frappe.whitelist(methods=["POST"])
def forget(uploads: str):
	"""Delete photos that were uploaded but never sent."""
	for upload in json.loads(uploads)[:MAX_PHOTOS]:
		mine = {"name": str(upload), "owner": frappe.session.user, "attached_to_doctype": ("is", "not set"), "is_private": 1}
		if frappe.db.exists("File", mine):
			frappe.delete_doc("File", str(upload), ignore_permissions=True)
