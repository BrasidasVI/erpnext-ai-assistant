import json
import re
from datetime import date
from fractions import Fraction
from uuid import uuid4

import frappe
from frappe import _

CATEGORIES = ("Existing Conditions", "Proposed Conditions", "Scope of Work", "Unresolved Items", "Supporting Documentation")
CHOICE = {"Single selection", "Dropdown", "Multiple selection"}
BOOLEAN = "Yes / No / NA / Unknown"
FINAL = {"Completed", "Reviewed"}


def fail(message):
	frappe.throw(_(message))


def manager():
	return frappe.session.user == "Administrator" or "EW Field Manager" in frappe.get_roles()


def options(question):
	if question.get("kind") == BOOLEAN:
		return ["Yes", "No", "Not Applicable", "Unknown"]
	return (question.get("choices") or "").splitlines()


def validate_questions(doc):
	seen = {}
	for row in doc.questions:
		row.question_id = row.question_id or uuid4().hex
		if row.question_id in seen or not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", row.question_id):
			fail("Question IDs must be unique letters, digits, underscores or hyphens.")
		if row.depends_id:
			parent = seen.get(row.depends_id)
			if not parent or row.depends_value not in options(parent):
				fail("Visibility must match an option from an earlier choice question.")
		values = options(row)
		if row.kind in CHOICE and (not values or any(not v.strip() for v in values) or len(set(values)) != len(values)):
			fail("Enter distinct, nonempty options on separate lines.")
		seen[row.question_id] = row
	if doc.state == "Active" and not seen:
		fail("An active template needs questions.")


def measurement(value, unit=None):
	# Compound feet and inches are stored as an exact count in the chosen unit.
	compound = re.fullmatch(r"""(\d+)[′']\s*(\d+(?:\s+\d+/[1-9]\d*)?|\d+/[1-9]\d*)[″"]""", value or "")
	if compound:
		if unit not in {"ft","in"}:
			fail("Choose feet or inches for a compound imperial reading.")
		inches = sum(Fraction(p) for p in compound[2].split())
		if inches >= 12:
			fail("Use fewer than twelve inches after the feet mark.")
		total = Fraction(compound[1]) * 12 + inches
		return measurement(str(total / 12 if unit == "ft" else total), unit)

	if not re.fullmatch(r"(?:\d+\s+)?\d+/[1-9]\d*|\d+(?:\.\d+)?", value or ""):
		fail("Enter a measurement as a decimal or a fraction such as 7 3/8.")
	result = sum(Fraction(part) for part in value.split())
	return {"value": float(result), "numerator": result.numerator, "denominator": result.denominator}


def visible(q, answers, visible_ids):
	key = q.get("depends_id")
	if not key:
		return True
	value = answers.get(key)
	return key in visible_ids and (q["depends_value"] in value if isinstance(value, list) else value == q["depends_value"])


def validate_capture(doc, questions):
	answers = json.loads(doc.answers or "{}")
	index = {q["question_id"]: q for q in questions}
	if not isinstance(answers, dict) or answers.keys() - index.keys():
		fail("Answers must belong to this checklist.")
	linked = set()
	for row in doc.measurements:
		measurement(row.amount, row.unit)
		if row.question_id and index.get(row.question_id, {}).get("kind") != "Measurement":
			fail("Select a measurement question from this checklist.")
		linked.add(row.question_id)
	from .markup import parse_marks
	for row in doc.attachments:
		if parse_marks(row.photo_markup) and not photo_type(row.file_url):
			fail("Markup requires a JPEG, PNG or WebP photograph.")
		if row.question_id and index.get(row.question_id, {}).get("kind") != "Photograph":
			fail("Select a photograph question from this checklist.")
		attachment_for(doc, row.file_url)
		if row.question_id and not photo_type(row.file_url):
			fail("Photograph questions require a JPEG, PNG or WebP file.")
		linked.add(row.question_id)
	shown = set()
	for key, q in index.items():
		value = answers.get(key)
		kind = q["kind"]
		if visible(q, answers, shown):
			shown.add(key)
		if value is None or value == "" or value == []:
			if doc.status in FINAL and key in shown and q["mandatory"] and key not in linked:
				fail("Complete the required question: " + q["wording"])
			continue
		if kind == "Checkbox":
			valid = type(value) is bool
		elif kind == "Multiple selection":
			valid = isinstance(value, list) and all(v in options(q) for v in value) and len(value) == len(set(value))
		elif kind in CHOICE or kind == BOOLEAN:
			valid = value in options(q)
		elif kind == "Date":
			try:
				valid = date.fromisoformat(value).isoformat() == value
			except (TypeError, ValueError):
				valid = False
		else:
			valid = kind in {"Short text", "Long text"} and isinstance(value, str)
		if not valid:
			fail("Invalid answer for " + q["wording"])


def photo_type(url):
	from pathlib import PurePosixPath
	return {".jpeg": "image/jpeg", ".jpg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}.get(PurePosixPath(url).suffix.lower())


def file_for(room, url):
	if not url or not url.startswith("/private/files/"):
		fail("Choose a private file attached to this room.")
	name = frappe.db.get_value("File", dict(attached_to_doctype="EW Field Checklist", attached_to_name=room, file_url=url, is_private=1), "name")
	if not name:
		fail("The file must belong to this room.")
	return frappe.get_doc("File", name)


def child_values(doc, field):
	return [{f.fieldname: r.get(f.fieldname) for f in r.meta.fields} for r in doc.get(field)]


def attachment_for(room, url):
	"""Revisions can retain an earlier checklist's file without duplicating the bytes."""
	current = room
	while current:
		if frappe.db.exists("File", dict(attached_to_doctype="EW Field Checklist", attached_to_name=current.name, file_url=url, is_private=1)):
			return file_for(current.name, url)
		current = frappe.get_doc("EW Field Checklist", current.revises) if current.revises else None
	fail("The file must belong to this room or its previous revision.")
