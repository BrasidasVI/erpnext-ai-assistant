import base64
import json
from electric_woods_field_ops.report import pdf
from frappe.model.document import Document
from electric_woods_field_ops.packages import snapshot
from electric_woods_field_ops.validation import fail


class EWVisitPackage(Document):
	def validate(self):
		if not self.is_new():
			fail("Save a new package revision.")
		self.payload = snapshot(self)
		data = json.loads(self.payload)
		visit = data["visit"]
		self.file_refs = "\n".join(sorted({f["file_id"] for f in visit["documents"] + [e for r in visit["rooms"] for e in r["evidence"]]}))
		self.issued_pdf = base64.b64encode(pdf(data)).decode("ascii")
		self.room_pdfs = json.dumps({
			room["checklist_id"]: self.issued_pdf if len(visit["rooms"]) == 1 else
			base64.b64encode(pdf({**data, "visit": {**visit, "rooms": [room]}})).decode("ascii")
			for room in visit["rooms"]
		})
