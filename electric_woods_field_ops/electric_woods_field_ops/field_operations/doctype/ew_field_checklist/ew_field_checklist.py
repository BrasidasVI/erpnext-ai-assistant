import json
from uuid import uuid4
import frappe
from frappe.model.document import Document
from frappe.utils import now_datetime
from electric_woods_field_ops.validation import FINAL, child_values, fail, manager, validate_capture, visible

FIELDS = "question_id section category scope_action wording guidance kind choices mandatory depends_id depends_value".split()


class EWFieldChecklist(Document):
	def validate(self):
		self.project = frappe.db.get_value("EW Site Visit", self.visit, "project")
		before = self.get_doc_before_save()
		if before:
			if any(self.get(k) != before.get(k) for k in ("visit", "template", "snapshot", "revises", "room_id", "related_room")):
				fail("The visit, template and captured question version are fixed.")
			if before.status in FINAL and not (before.status == "Completed" and self.status == "Reviewed" and manager()):
				fail("This completed checklist is locked. Start a new checklist for a revision.")
			if before.status in FINAL and (any(self.has_value_changed(k) for k in ("answers","room_name","responsible","outstanding")) or any(child_values(self,k) != child_values(before,k) for k in ("attachments","measurements"))):
				fail("Review cannot alter completed capture.")
		else:
			self.room_id = self.name
			if self.related_room:
				room = frappe.get_doc("EW Field Checklist", self.related_room)
				room.check_permission("read")
				if room.visit != self.visit:
					fail("Select a room from the same site visit.")
				self.room_id = room.room_id
			if self.revises:
				prior = frappe.get_doc("EW Field Checklist", self.revises)
				prior.check_permission("read")
				frappe.db.get_value(prior.doctype, prior.name, "name", for_update=True)
				if frappe.db.exists(prior.doctype, {"revises":prior.name}):
					fail("This checklist already has a revision.")
				if prior.visit != self.visit or prior.template != self.template or prior.status not in FINAL:
					fail("Revise a completed checklist in the same visit.")
				self.room_id = prior.room_id
			template = frappe.get_doc("EW Checklist Template", self.template)
			template.check_permission("read")
			frappe.get_doc("EW Site Visit", self.visit).check_permission("write")
			if template.state != "Active" and not self.revises:
				fail("Choose an active checklist template.")
			self.snapshot = prior.snapshot if self.revises else json.dumps([{k: row.get(k) for k in FIELDS} for row in template.questions])
		if self.status == "Reviewed" and (not manager() or not before or before.status != "Completed"):
			fail("A field manager must review a completed checklist.")
		self.completed_at = before.completed_at if before else None
		if self.status in FINAL and not self.completed_at:
			self.completed_at = now_datetime()
		validate_capture(self, json.loads(self.snapshot))
		ids = set()
		for row in self.measurements:
			row.measurement_id = row.measurement_id or uuid4().hex
			if row.measurement_id in ids:
				fail("Each measurement needs a distinct ID.")
			ids.add(row.measurement_id)
		answers = json.loads(self.answers or "{}")
		items = [self.outstanding] if self.outstanding else []
		shown = set()
		for q in json.loads(self.snapshot):
			key = q["question_id"]
			if visible(q, answers, shown):
				shown.add(key)
				value = answers.get(key)
				if value in ("Unknown", "To verify") or (q["category"] == "Unresolved Items" and value and value not in ("Done", "N/A", "Not Applicable")):
					items.append(q["wording"] + ": " + str(value))
		self.open_items = "\n".join(items)
