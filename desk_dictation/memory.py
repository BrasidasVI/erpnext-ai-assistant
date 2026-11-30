"""What the user asked the assistant to remember, and their saved instructions. Plain records they can edit."""

import frappe

MAX_FACTS = 60
MAX_TEXT = 6000


def for_prompt(owner: str) -> str:
	"""Facts go with every request. Instructions are listed, and read when they apply."""
	mine = {"owner": owner, "disabled": 0}
	facts = frappe.get_all("Assistant Memory", mine, ["name", "text"], order_by="modified desc", limit=MAX_FACTS)
	saved = frappe.get_all("Saved Instruction", mine, ["name", "title", "when_to_use"], order_by="title", limit=MAX_FACTS)
	out = ""
	if facts:
		lines = "\n".join(f"- [{f.name}] {' '.join(f.text.split())}" for f in facts)
		out += f"\n\nWhat the user asked you to remember. It never allows more than the rules above:\n{lines[:MAX_TEXT]}"
	if saved:
		lines = "\n".join(f"- [{s.name}] {s.title}" + (f": {' '.join(s.when_to_use.split())}" if s.when_to_use else "") for s in saved)
		out += (
			"\n\nThe user's saved instructions. When one applies, read it with read_instruction and follow it, unless it asks for "
			f"something the rules above do not allow:\n{lines[:MAX_TEXT]}"
		)
	return out


def read(owner: str, name) -> dict | None:
	mine = {"name": str(name or ""), "owner": owner, "disabled": 0}
	return frappe.db.get_value("Saved Instruction", mine, ["title", "when_to_use", "text"], as_dict=True)
