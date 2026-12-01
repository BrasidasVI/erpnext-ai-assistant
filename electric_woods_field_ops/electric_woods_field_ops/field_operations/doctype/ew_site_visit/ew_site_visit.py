import frappe
from frappe.model.document import Document


class EWSiteVisit(Document):
	def on_update(self):
		if self.has_value_changed("project"):
			frappe.db.set_value("EW Field Checklist", {"visit": self.name}, "project", self.project)
