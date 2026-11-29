import json

import frappe


def load(path: str):
	"""Add room types, topics and rules from JSON. What already exists is left as it is.

	{"rooms": [{"title", "sections": [[name, [[label, "choice, choice"], ...]], ...]}], "rules": [{...}]}
	"""
	with open(path) as file:
		data = json.load(file)
	position = frappe.db.count("Room Template")
	for room in data.get("rooms", []):
		if frappe.db.exists("Room Template", room["title"]):
			print("kept:", room["title"])
			continue
		position += 1
		frappe.get_doc({"doctype": "Room Template", "title": room["title"], "position": position}).insert()
		place = 0
		for section, questions in room["sections"]:
			for label, *choices in questions:
				place += 1
				frappe.get_doc(
					{"doctype": "Room Question", "template": room["title"], "section": section, "label": label,
					"choices": "\n".join(c.strip() for c in (choices[0] if choices else "").split(",") if c.strip()),
					"position": place}
				).insert()
		print("added:", room["title"], place)
	for rule in data.get("rules", []):
		if not frappe.db.exists("Estimate Rule", {"rule": rule["rule"]}):
			frappe.get_doc({"doctype": "Estimate Rule", **rule}).insert()
			print("added rule:", rule["rule"])
	frappe.db.commit()
