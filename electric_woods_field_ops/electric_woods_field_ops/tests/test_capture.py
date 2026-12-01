import json
from io import BytesIO

import frappe
from frappe.tests import IntegrationTestCase
from PIL import Image
from electric_woods_field_ops.markup import marked_image, parse_marks
from electric_woods_field_ops.packages import export_package
from electric_woods_field_ops.revisions import revise
from electric_woods_field_ops.validation import measurement


def create(doctype, **values):
	return frappe.get_doc(dict(doctype=doctype, **values)).insert()


def question(key, kind, **values):
	return dict(question_id=key, section="Walkthrough", category="Scope of Work", wording=key, kind=kind, **values)


class TestFieldCapture(IntegrationTestCase):
	def setUp(self):
		frappe.set_user("Administrator")
		self.visit = create("EW Site Visit", title="Fictional walkthrough")
		self.template = create("EW Checklist Template",title="Fictional room",state="Active",
			questions=[question("layout","Dropdown",choices="Keep\nMove"), question("reason","Long text",mandatory=1,
			depends_id="layout",depends_value="Move"),question("floor","Measurement"),question("glass","Short text")])

	def room(self, label="Bathroom"):
		return create("EW Field Checklist", visit=self.visit.name, room_name=label,template=self.template.name,responsible="Administrator")

	def package(self, stage="Draft"):
		return create("EW Visit Package",visit=self.visit.name,stage=stage)

	def test_validation_and_visibility(self):
		room = self.room()
		room.answers = '{"layout":"Move"}'
		room.save()
		room.status = "Completed"
		with self.assertRaises(frappe.ValidationError):
			room.save()
		room.reload()
		room.status = "Completed"
		room.answers = '{"layout":"Keep"}'
		room.save()
		self.assertTrue(room.completed_at)
		self.assertEqual(measurement("7 3/8")["numerator"],59)
		self.assertEqual(measurement('5\' 3 1/2"', "in")["value"],63.5)
		self.assertEqual(measurement("0")["value"], 0)
		for invalid in ["","-1","3/0","guess"]:
			with self.assertRaises(frappe.ValidationError):
				measurement(invalid)

	def test_revision_and_exports(self):
		room = self.room()
		room.append("measurements",dict(feature="Wall A",dimension="Width",amount="60 1/8",unit="in",
			source="Measured",category="Existing Conditions",question_id="floor"))
		room.save()
		image = BytesIO()
		Image.new("RGB",(40,30),"white").save(image,"PNG")
		file = create("File",file_name="test-field-photo.png",content=image.getvalue(),is_private=1,
			attached_to_doctype=room.doctype,attached_to_name=room.name)
		marks = [dict(tool="text", color="#ffffff", text="Tap", at=[0.2, 0.2])]
		room.append("attachments",dict(file_url=file.file_url,caption="Overview",in_report=1,photo_markup=json.dumps(marks)))
		room.status = "Completed"
		room.save()
		other = self.room("Bedroom")
		other.status = "Completed"
		other.save()
		p = self.package("Reviewed")
		data = json.loads(p.payload)
		self.assertEqual(len(data["visit"]["rooms"]),2)
		r = data["visit"]["rooms"][0]
		self.assertEqual(r["evidence"][0]["markup"], marks)
		self.assertEqual(r["measurements"][0]["numerator"],481)
		self.assertIsNone(r["categories"]["Scope of Work"][-1]["answer"])
		self.package("Ready for Estimating")
		for fmt in ["json","pdf","csv"]:
			export_package(p.name,fmt,room.name)
			out = frappe.local.response.filecontent
			self.assertTrue(out.startswith({"pdf":b"%PDF","csv":b"visit_id","json":b"{"}[fmt]))
		new = frappe.get_doc(room.doctype,revise(room.name))
		self.assertEqual(new.room_id,room.room_id)
		self.assertEqual(new.attachments[0].file_url,file.file_url)
		self.assertEqual(json.loads(new.attachments[0].photo_markup), marks)
		new.measurements[0].amount = "48"
		new.status = "Completed"
		new.save()
		self.assertEqual(json.loads(self.package().payload)["visit"]["rooms"][-1]["measurements"][0]["value"],48)
		self.assertEqual(frappe.get_doc(p.doctype,p.name).payload,p.payload)
		self.template.state = "Archived"
		self.template.save()
		self.template.questions[0].wording = "Changed"
		with self.assertRaises(frappe.ValidationError):
			self.template.save()

	def test_photo_markup(self):
		for background, ink in [("black", "#ffffff"), ("white", "#111111")]:
			image = BytesIO()
			Image.new("RGB", (300, 200), background).save(image, "PNG")
			marks = [dict(tool="pen", color="#e53935", points=[[0.1,0.5],[0.9,0.5]]),
				dict(tool="text", color=ink, text="Drain", at=[0.1,0.1])]
			rendered = Image.open(BytesIO(marked_image(image.getvalue(), parse_marks(json.dumps(marks)))))
			self.assertEqual(rendered.getpixel((150,100))[:3], (229,57,53))
			self.assertGreater(len(rendered.crop((28,18,90,45)).getcolors()), 1)
			marks[0]["points"] = [[-1, 0]]
			with self.assertRaises(frappe.ValidationError):
				parse_marks(json.dumps(marks))

	def test_permissions(self):
		room = self.room()
		with self.assertRaises(frappe.ValidationError):
			create("File",file_name="field-public.txt",content="synthetic",is_private=0,attached_to_doctype=room.doctype,attached_to_name=room.name)
		p = self.package()
		frappe.set_user("Guest")
		try:
			with self.assertRaises(frappe.PermissionError):
				export_package(p.name)
			self.assertFalse(frappe.has_permission(room.doctype,"read",room))
		finally:
			frappe.set_user("Administrator")

	def test_review_must_match_saved_visit(self):
		room = self.room()
		room.status = "Completed"
		room.save()
		self.package("Reviewed")
		self.visit.notes = "New access information"
		self.visit.save()
		with self.assertRaises(frappe.ValidationError):
			self.package("Ready for Estimating")
		review = self.package("Reviewed")
		ready = self.package("Ready for Estimating")
		self.assertGreater(ready.revision,review.revision)
		export_package(ready.name,"pdf")
		pdf = frappe.local.response.filecontent
		export_package(ready.name,"pdf")
		self.assertEqual(frappe.local.response.filecontent,pdf)

	def test_field_role_can_capture_but_cannot_release(self):
		user = create("User",email="synthetic-field-worker@example.invalid",first_name="Field worker",
			send_welcome_email=0,roles=[dict(role="EW Field Worker")])
		frappe.set_user(user.name)
		try:
			room = self.room()
			room.status = "Completed"
			room.save()
			self.package("Draft")
			with self.assertRaises(frappe.ValidationError):
				self.package("Reviewed")
			self.assertFalse(frappe.has_permission("EW Checklist Template", "write"))
		finally:
			frappe.set_user("Administrator")

	def test_multiple_checklists_for_one_room(self):
		room = self.room()
		check = create(room.doctype, visit=self.visit.name,room_name="Bathroom inspection",related_room=room.name,
			template=self.template.name,responsible="Administrator")
		self.assertEqual(check.room_id,room.room_id)
		data = json.loads(self.package().payload)["visit"]["rooms"]
		self.assertEqual({r["room_id"] for r in data},{room.room_id})
		self.assertEqual(len({r["checklist_id"] for r in data}),2)

	def test_explicit_verification_choice_is_outstanding(self):
		template = create("EW Checklist Template", title="Synthetic verification", state="Active",
			questions=[question("action", "Dropdown", choices="Keep\nTo verify")])
		room = create("EW Field Checklist", visit=self.visit.name,room_name="Synthetic room",
			template=template.name,responsible="Administrator",answers='{"action":"To verify"}')
		self.assertIn("action: To verify", room.open_items)
		room.answers = '{"action":"Keep"}'
		room.save()
		self.assertFalse(room.open_items)
