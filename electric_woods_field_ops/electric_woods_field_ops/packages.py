import base64
import csv
import hashlib
import io
import json

import frappe
from frappe import _
from frappe.utils import now
from .validation import CATEGORIES, FINAL, attachment_for, fail, manager, measurement, photo_type, visible


def evidence(file, caption=None, selected=False, question=None):
	content = file.get_content()
	if isinstance(content, str):
		content = content.encode()
	return dict(file_id=file.name, filename=file.file_name, url=file.file_url, caption=caption, question_id=question,
		selected=bool(selected), image_type=photo_type(file.file_url), sha256=hashlib.sha256(content).hexdigest())


def room_record(room):
	values = json.loads(room.answers or "{}")
	grouped = {k: [] for k in CATEGORIES}
	shown = set()
	for q in json.loads(room.snapshot):
		key = q["question_id"]
		active = visible(q, values, shown)
		if active:
			shown.add(key)
		grouped[q["category"]].append({**q, "visible": active, "answer": values.get(key)})
	measures = []
	for m in room.measurements:
		measures.append(dict(id=m.measurement_id or m.name, feature=m.feature, dimension=m.dimension, category=m.category,
			unit=m.unit, source=m.source, entered=m.amount, question_id=m.question_id, **measurement(m.amount, m.unit)))
	files = []
	for row in room.attachments:
		entry = evidence(attachment_for(room, row.file_url), row.caption, row.in_report, row.question_id)
		if row.photo_markup:
			entry["markup"] = json.loads(row.photo_markup)
		files.append(entry)
	tracked = {f["file_id"] for f in files}
	for name in frappe.get_all("File", filters=dict(attached_to_doctype=room.doctype, attached_to_name=room.name, is_private=1), pluck="name", order_by="creation, name"):
		if name not in tracked:
			files.append(evidence(frappe.get_doc("File", name)))
	return dict(room_id=room.room_id, checklist_id=room.name, room_name=room.room_name, template_id=room.template,
		revises=room.revises, status=room.status, responsible=room.responsible, completed_at=room.completed_at,
		modified=room.modified, outstanding=room.open_items, categories=grouped, measurements=measures, evidence=files)


def snapshot(package):
	# Serialize revision allocation across concurrent package requests for this visit.
	frappe.db.get_value("EW Site Visit", package.visit, "name", for_update=True)
	visit = frappe.get_doc("EW Site Visit", package.visit)
	visit.check_permission("write")
	if package.stage != "Draft" and not manager():
		fail("A field manager must review or release a visit package.")
	names = frappe.get_all("EW Field Checklist", filters={"visit": visit.name}, pluck="name", order_by="creation, name")
	rooms = []
	for name in names:
		room = frappe.get_doc("EW Field Checklist", name)
		room.check_permission("read")
		rooms.append(room_record(room))
	superseded = {r["revises"] for r in rooms}
	current = [r for r in rooms if r["checklist_id"] not in superseded]
	if package.stage != "Draft" and (not current or any(r["status"] not in FINAL for r in current)):
		fail("Complete each current checklist before reviewing the package.")
	prior = frappe.db.get_value("EW Visit Package", {"visit": visit.name}, ["revision","stage","payload"], as_dict=True, order_by="revision desc")
	package.revision = (prior.revision if prior else 0) + 1
	# The internal package carries stable ERP links. It is available to the field team only.
	files = [evidence(frappe.get_doc("File", n)) for n in frappe.get_all("File", filters=dict(attached_to_doctype=visit.doctype, attached_to_name=visit.name, is_private=1), pluck="name", order_by="creation, name")]
	body = dict(visit_id=visit.name, title=visit.title, project_id=visit.project, customer_id=visit.customer, lead_id=visit.lead,
		visit_date=visit.visit_date, project_scope=visit.project_scope, unresolved=visit.unresolved, notes=visit.notes,
		documents=files, rooms=current)
	body = json.loads(json.dumps(body, default=str))
	if package.stage == "Ready for Estimating" and (not prior or prior.stage != "Reviewed" or json.loads(prior.payload)["visit"] != body):
		fail("Save a reviewed revision of the current visit before releasing it.")
	return json.dumps(dict(schema_version="1.0", package_id=package.name, revision=package.revision, stage=package.stage,
		issued_at=now(), issued_by=frappe.session.user, revision_notes=package.review_notes, visit=body), ensure_ascii=False)


@frappe.whitelist()
def export_package(name, format="json", checklist=None):
	doc = frappe.get_doc("EW Visit Package", name)
	doc.check_permission("read")
	data = json.loads(doc.payload)
	if checklist:
		data["visit"]["rooms"] = [r for r in data["visit"]["rooms"] if r["checklist_id"] == checklist]
		if not data["visit"]["rooms"]:
			fail("This checklist is outside the selected package.")
	if format == "pdf":
		from .report import pdf
		stored = json.loads(doc.room_pdfs or "{}").get(checklist) if checklist else doc.issued_pdf
		content = base64.b64decode(stored) if stored else pdf(data)
	elif format == "json":
		content = json.dumps(data, ensure_ascii=False, indent=2).encode()
	elif format == "csv":
		out = io.StringIO()
		writer = csv.writer(out)
		writer.writerow(["visit_id","revision","room_id","checklist_id","category","question_id","question","visible","answer_json"])
		for room in data["visit"]["rooms"]:
			for group, rows in room["categories"].items():
				for q in rows:
					writer.writerow([data["visit"]["visit_id"],doc.revision,room["room_id"],room["checklist_id"],group,q["question_id"],
						("'" if q["wording"].lstrip().startswith(("=","+","-","@")) else "")+q["wording"],q["visible"],json.dumps(q["answer"], ensure_ascii=False)])
		content = out.getvalue().encode()
	else:
		fail("Choose PDF, JSON or CSV.")
	frappe.local.response.update(filename=f"{doc.name}-r{doc.revision}{'-'+checklist if checklist else ''}.{format}", filecontent=content, type="download")
