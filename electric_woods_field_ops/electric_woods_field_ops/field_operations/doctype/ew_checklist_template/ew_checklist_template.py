from frappe.model.document import Document
from electric_woods_field_ops.validation import child_values, fail, validate_questions


class EWChecklistTemplate(Document):
	def validate(self):
		before = self.get_doc_before_save()
		if before and before.state != "Draft":
			if self.state == "Draft" or before.title != self.title or before.previous_version != self.previous_version or child_values(self, "questions") != child_values(before, "questions"):
				fail("Duplicate the template to revise its questions.")
		validate_questions(self)
