import json
from pathlib import Path

import frappe

SCOPE = ["Bathroom renovation", "Kitchen renovation", "Additional room renovation", "Basement renovation", "Whole-home renovation"]
QC = ["Preconstruction readiness", "Site preparation and protection", "Demolition", "Framing", "Plumbing rough-in", "Electrical rough-in", "Insulation", "Drywall", "Waterproofing", "Tile installation", "Cabinet installation", "Finishing", "Final quality inspection", "Deficiency walkthrough", "Project handover", "Warranty inspection"]


def install():
	for title in SCOPE + QC:
		if frappe.db.exists("EW Checklist Template", {"title": title}):
			continue
		purpose = "Scope capture" if title in SCOPE else "Construction and QC"
		prompts = [("Existing Conditions","Existing conditions"),("Proposed Conditions","Proposed conditions"),("Scope of Work","Work to carry out"),("Unresolved Items","Decisions and verification"),("Supporting Documentation","Site notes")] if title in SCOPE else [
			("Existing Conditions","Inspection observations"), ("Unresolved Items","Deficiencies and follow-up"), ("Supporting Documentation","Evidence and inspection notes")]
		frappe.get_doc(dict(doctype="EW Checklist Template",title=title,purpose=purpose,state="Draft",questions=[
			dict(section=title,category=category,wording=wording,kind="Long text") for category,wording in prompts])).insert()


def import_drafts(path):
	"""Administrator-only bench operation. Existing templates and revisions are preserved."""
	for draft in json.loads(Path(path).read_text()):
		if not frappe.db.exists("EW Checklist Template", {"title":draft["title"]}):
			frappe.get_doc(dict(doctype="EW Checklist Template", title=draft["title"],purpose=draft["purpose"],
				state="Draft", questions=draft["questions"])).insert()


def can_open(*args):
	return frappe.has_permission("EW Site Visit", "read")


def backfill_measurement_ids():
	frappe.db.sql("update `tabEW Measurement` set measurement_id = name where coalesce(measurement_id, '') = ''")
