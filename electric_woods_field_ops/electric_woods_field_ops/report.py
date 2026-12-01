import base64
import hashlib
from html import escape
from pathlib import Path

import frappe
from weasyprint import HTML
from .markup import marked_image
from .validation import fail


def show(value):
	if value is None or value == "" or value == []:
		return "Unanswered"
	if isinstance(value, list):
		return ", ".join(show(i) for i in value)
	return escape(str(value))


def line(label, value):
	return f"<p><b>{show(label)}</b> &nbsp; {show(value)}</p>"


def attachment(entry):
	meta = line("File", entry["filename"]) + line("Caption", entry["caption"])
	meta += f'<small>File {show(entry["file_id"])}</small>'
	if entry["question_id"]:
		meta += f' <small>Question {show(entry["question_id"])}</small>'
	if entry["selected"] and entry["image_type"]:
		file = frappe.get_doc("File", entry["file_id"])
		content = file.get_content()
		if hashlib.sha256(content).hexdigest() != entry["sha256"]:
			fail("The saved photograph differs from the issued revision.")
		image_type = entry["image_type"]
		if entry.get("markup"):
			content = marked_image(content, entry["markup"])
			image_type = "image/png"
		src = base64.b64encode(content).decode("ascii")
		meta += f'<img class="photo" alt="Site photograph" src="data:{image_type};base64,{src}">'
	return "<figure>" + meta + "</figure>"


STYLE = """
@page {size:Letter; margin:0.75in 0.70in 0.75in 0.88in;
 @bottom-right {content:counter(page) " / " counter(pages);font:9pt sans-serif;color:#3a3a3a}}
body {font:11pt/1.35 sans-serif;color:#1f1f1f;margin:0}
h1,h2 {border-bottom:1pt solid #c9a14a;padding-bottom:5pt}
h2 {break-before:page;font-size:16pt}
h3 {background:#f7f5ee;padding:5pt;font-size:13pt}
h1,h2,h3,h4 {break-after:avoid}
p {margin:0 0 6pt;white-space:pre-wrap;overflow-wrap:anywhere}
small {font:8pt/1.2 sans-serif;color:#555;overflow-wrap:anywhere}
figure {margin:8pt 0;break-inside:avoid}
.photo {display:block;max-width:100%;max-height:4in;margin-top:4pt}
.question {break-inside:avoid;margin:8pt 0}
.question p {margin:2pt 0}
.measure {break-inside:avoid;padding:5pt 0;border-bottom:0.5pt solid #d9d4c9}
dl {display:grid;grid-template-columns:1.25in auto;gap:4pt 10pt}dt {font-weight:bold}dd {margin:0}
"""


def fields(record, labels):
	return "<dl>" + "".join(f"<dt>{show(label)}</dt><dd>{show(record[key])}</dd>" for key, label in labels) + "</dl>"


def room_html(room, number):
	parts = [f'<h2>{number}. {show(room["room_name"])}</h2>',
		fields(room, [("status","Checklist status"),("responsible","Responsible"),("completed_at","Completed"),("modified","Last saved"),("outstanding","Outstanding items")]),
		f'<small>Room {show(room["room_id"])} · Checklist {show(room["checklist_id"])} · Template {show(room["template_id"])} · Revises {show(room["revises"])}</small>']
	for group, questions in room["categories"].items():
		parts.append(f"<h3>{show(group)}</h3>")
		for q in questions:
			value = q["answer"]
			if q["kind"] == "Measurement":
				value = [f'{r["feature"]}, {r["dimension"]} {r["entered"]} {r["unit"]}' for r in room["measurements"] if r["question_id"] == q["question_id"]]
			if q["kind"] == "Photograph":
				value = [r["filename"] for r in room["evidence"] if r["question_id"] == q["question_id"]]
			visibility = "" if q["visible"] else " · Hidden by condition"
			parts.append(f'<div class="question"><small>{show(q["section"])} · {show(q["question_id"])}{visibility}</small><p><b>{show(q["wording"])}</b></p><p>{show(value)}</p></div>')
	if room["measurements"]:
		parts.append("<h3>Measurement register</h3>")
	for m in room["measurements"]:
		parts.append(f'<div class="measure"><b>{show(m["feature"])} / {show(m["dimension"])}</b> &nbsp; {show(m["entered"])} {show(m["unit"])}<br>{show(m["category"])} · {show(m["source"])}<br><small>Measurement {show(m["id"])} · Question {show(m["question_id"])}</small></div>')
	if room["evidence"]:
		parts.append("<h3>Photographs and supporting documents</h3>")
		parts.extend(attachment(f) for f in room["evidence"])
	return "".join(parts)


def pdf(data):
	visit = data["visit"]
	logo = (Path(__file__).parent / "public" / "field-operations-logo.png").read_bytes()
	parts = ["<style>"+STYLE+"</style>", '<img style="width:1in" alt="Electric Woods" src="data:image/png;base64,'+base64.b64encode(logo).decode("ascii")+'">',
		f'<h1>{show(visit["title"])}</h1>', line("Site-visit package", f'Revision {data["revision"]} · {data["stage"]}'),
		fields(visit, [("visit_id","Visit ID"),("visit_date","Walkthrough"),("project_id","Project ID"),("customer_id","Customer ID"),("lead_id","Lead ID"),("project_scope","Project scope"),("unresolved","Open decisions"),("notes","Visit notes")]),
		fields(data, [("package_id","Package ID"),("schema_version","Schema"),("issued_at","Saved at"),("issued_by","Saved by"),("revision_notes","Revision notes")]), "<h3>Rooms and checklists</h3>"]
	for room in visit["rooms"]:
		parts.append(line(room["room_name"],room["status"]))
	parts.extend(attachment(f) for f in visit["documents"])
	parts.extend(room_html(room, i) for i, room in enumerate(visit["rooms"], 1))
	return HTML(string="".join(parts)).write_pdf()
