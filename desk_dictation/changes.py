"""Changes to existing records. The AI only proposes; this code checks, saves, and can undo.

A small change is saved at once and listed to check. Anything bigger or harder to judge waits for a tap. Sending,
submitting, cancelling, deleting and payments are never done here, only prepared.
"""

import json
import re

import frappe
from frappe import _
from frappe.utils import cint, escape_html, flt, get_datetime, getdate, strip_html

from desk_dictation.agent.data import title as title_of

MAX_AT_ONCE = 5
# What can be changed, and of those, what can be made.
RECORDS = {
	"Lead", "Opportunity", "Prospect", "Customer", "Supplier", "Contact", "Address", "Quotation", "Sales Order", "Sales Invoice",
	"Purchase Order", "Purchase Invoice", "Material Request", "Delivery Note", "Item", "Item Price", "Project", "Task", "Timesheet",
	"ToDo", "Event", "Note", "Issue",
}
CREATE = {"Opportunity", "Prospect", "Customer", "Supplier", "Contact", "Address", "Item", "Item Price", "Project", "Task", "ToDo", "Event", "Note", "Issue"}
# These always wait for a tap: money, or the books.
MONEY = {"Sales Order", "Sales Invoice", "Purchase Order", "Purchase Invoice", "Delivery Note", "Item Price", "Timesheet"}
OWN = {"Assistant Memory", "Saved Instruction"}
# Access, emails and calendars.
BLOCKED_FIELDS = {
	"owner", "docstatus", "amended_from", "naming_series", "workflow_state", "portal_users", "users", "user", "public", "collect_progress",
	"sync_with_google_calendar", "add_video_conferencing", "send_reminder", "is_system_generated", "letter_head", "script",
}
BLOCKED_TYPES = {"Password", "Code", "HTML", "HTML Editor", "Attach", "Attach Image", "Signature", "Button", "JSON", "Geolocation",
	"Read Only", "Table", "Table MultiSelect", "Dynamic Table", "Icon", "Image", "Fold", "Heading"}
NUMBERS = {"Currency", "Float", "Int", "Percent", "Long Int"}
SKIP = {"modified", "modified_by", "creation", "owner", "idx", "name", "doctype", "docstatus", "parent", "parentfield", "parenttype"}

VALUES = {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["field", "value"],
	"properties": {"field": {"type": "string"}, "value": {"type": ["string", "null"]}}}}


class Refused(Exception):
	pass


# --- what the AI read -------------------------------------------------------


def _key(task: str) -> str:
	return f"dd_read_records:{task}"


def saw(task: str, doctype: str, name: str):
	modified = frappe.db.get_value(doctype, name, "modified")
	frappe.cache.hset(_key(task), f"{doctype}:{name}", str(modified))
	frappe.cache.expire_key(_key(task), 3600)


def read_file(task: str):
	"""The task has read a file. What files say must not change records without a tap."""
	frappe.cache.set_value(f"dd_read_file:{task}", 1, expires_in_sec=3600)


# --- checking ---------------------------------------------------------------


def check(change: dict, task: str | None = None, own=False):
	"""Raises Refused, with a reason the AI can act on. Saves nothing. Runs as the user."""
	doctype, name, action = change["doctype"], change["name"], change["action"]
	if doctype not in (OWN if own else RECORDS):
		raise Refused(f"{doctype} cannot be changed here")
	if action == "create":
		if not own and doctype not in CREATE:
			raise Refused(f"A {doctype} cannot be made this way")
		if not frappe.has_permission(doctype, "create"):
			raise Refused(f"You may not make a {doctype}")
		doc = frappe.new_doc(doctype)
	else:
		if not name or not frappe.db.exists(doctype, name):
			raise Refused("No such record")
		doc = frappe.get_doc(doctype, name)
		if not frappe.has_permission(doctype, "read" if action in ("comment", "prepare") else "write", doc=doc):
			raise Refused("You may not change it" if action == "update" else "Not permitted")
		if task and not own and action != "prepare" and not frappe.cache.hget(_key(task), f"{doctype}:{name}"):
			raise Refused("Read it with get_document first")
	if action == "prepare":
		return doc
	if action == "comment":
		if not (change["comment"] or "").strip():
			raise Refused("The comment is empty")
		return doc
	if cint(doc.docstatus) != 0:
		raise Refused("It is submitted or cancelled, so it cannot be changed")
	if not change["values"] and not change["rows"]:
		raise Refused("Nothing to change")
	# Tried on a copy, in order: a link's type can be set by the value before it.
	for _step in _steps(doc, change):
		pass
	return frappe.new_doc(doctype) if action == "create" else frappe.get_doc(doctype, name)


def _steps(doc, change: dict):
	"""Puts the changes on the document in memory, and yields each one: field, value before, value after, list, row."""
	for entry in change["values"]:
		before, after = doc.get(entry["field"]), _value(doc, doc, entry)
		doc.set(entry["field"], after)
		yield doc.meta.get_field(entry["field"]), before, after, None, None
	for row in change["rows"]:
		child, table = _row(doc, row), doc.meta.get_field(row["table"])
		if row["remove"]:
			doc.remove(child)
			yield None, _describe(child.as_dict()), None, table, row
			continue
		for entry in row["values"]:
			before, after = child.get(entry["field"]) if row["row"] else None, _value(child, doc, entry)
			child.set(entry["field"], after)
			yield child.meta.get_field(entry["field"]), before, after, table, row
		if not row["row"]:
			doc.append(row["table"], child)


def _row(doc, row: dict):
	df = doc.meta.get_field(row["table"])
	if not df or df.fieldtype != "Table" or row["table"] in BLOCKED_FIELDS or df.read_only or df.permlevel:
		raise Refused(f"There is no list called {row['table'][:60]} that can be changed")
	if row["table"] in ("taxes", "payments", "payment_schedule", "advances"):
		raise Refused("Taxes and payments cannot be changed here")
	if doc.doctype == "Quotation" and row["table"] == "items":
		raise Refused("Use kind edit_quotation for a quotation's lines")
	if row["row"]:
		child = next((c for c in doc.get(row["table"]) if c.name == row["row"]), None)
		if not child:
			raise Refused(f"No row {row['row'][:60]} in {row['table']}")
		return child
	if row["remove"]:
		raise Refused("Name the row to remove")
	return frappe.new_doc(df.options, parent_doc=doc, parentfield=row["table"])


def _value(doc, parent, entry: dict):
	"""The value as its field needs it."""
	field, value = entry["field"], entry["value"]
	df = doc.meta.get_field(field)
	label = df.label if df else field[:60]
	if (
		not df or field in BLOCKED_FIELDS or df.fieldtype in BLOCKED_TYPES or df.fieldtype in frappe.model.no_value_fields
		or df.read_only or df.hidden or df.get("is_virtual") or (df.fetch_from and not df.fetch_if_empty)
	):
		raise Refused(f"{label} cannot be changed")
	if df.set_only_once and not doc.is_new():
		raise Refused(f"{label} cannot be changed after it is saved")
	if df.permlevel and df.permlevel not in parent.get_permlevel_access("write"):
		raise Refused(f"You may not change {label}")
	if value in (None, ""):
		if df.reqd:
			raise Refused(f"{label} cannot be empty")
		return 0 if df.fieldtype in (*NUMBERS, "Check") else None
	value = str(value).strip()
	if df.fieldtype == "Check":
		if value.lower() not in ("0", "1", "true", "false", "yes", "no"):
			raise Refused(f"{label} must be 0 or 1")
		return int(value.lower() in ("1", "true", "yes"))
	if df.fieldtype in NUMBERS:
		if not re.fullmatch(r"-?\d[\d,]*\.?\d*", value):
			raise Refused(f"{label} must be a number")
		number = flt(value.replace(",", ""))
		return int(number) if df.fieldtype in ("Int", "Long Int") else number
	if df.fieldtype in ("Date", "Datetime", "Time"):
		try:
			if df.fieldtype == "Time":
				return str(get_datetime(f"2000-01-01 {value}").time())
			return str(getdate(value) if df.fieldtype == "Date" else get_datetime(value))
		except Exception:
			raise Refused(f"{label} must be a {df.fieldtype.lower()} like 2026-01-31 or 2026-01-31 14:00") from None
	if df.fieldtype == "Select":
		options = [o.strip() for o in (df.options or "").split("\n") if o.strip()]
		if value not in options:
			raise Refused(f"{label} must be one of: {', '.join(options)[:400]}")
		return value
	if df.fieldtype in ("Link", "Dynamic Link"):
		target = df.options if df.fieldtype == "Link" else doc.get(df.options)
		if df.options == "User" or not target or not frappe.db.exists(target, value) or not frappe.has_permission(target, "read", doc=value):
			raise Refused(f"{label}: no {target} called {value[:80]}")
		return value
	if df.fieldtype in ("Text Editor", "Markdown Editor"):
		return escape_html(value[:20000]).replace("\n", "<br>") if df.fieldtype == "Text Editor" else strip_html(value)[:20000]
	return strip_html(value)[: cint(df.length) or (140 if df.fieldtype in ("Data", "Small Data") else 10000)]


def _why_wait(change: dict, doc, said: str, many: bool, task: str) -> str | None:
	if change["action"] == "create":
		return _("New record")
	if change["action"] == "comment":
		return None
	if doc.doctype in MONEY:
		return _("Money or the books")
	if many:
		return _("More than {0} records at once").format(MAX_AT_ONCE)
	if frappe.cache.get_value(f"dd_read_file:{task}"):
		return _("It may come from a file")
	numbers = {flt(n.replace(",", "")) for n in re.findall(r"\d[\d,]*\.?\d*", said)}
	for row in [{"doc": doc, "values": change["values"]}] + [{"doc": _row(doc, r), "values": r["values"]} for r in change["rows"]]:
		for entry in row["values"]:
			df = row["doc"].meta.get_field(entry["field"])
			if df and df.fieldtype in NUMBERS and entry["value"] and flt(str(entry["value"]).replace(",", "")) not in numbers:
				return _("{0} was not said: {1}").format(_(df.label), entry["value"])
	if any(row["remove"] for row in change["rows"]):
		return _("It removes a row")
	if frappe.get_all("Notification", {"document_type": doc.doctype, "enabled": 1, "channel": ("!=", "System Notification")}, limit=1):
		return _("Saving it may send a message")
	if frappe.get_all("Webhook", {"webhook_doctype": doc.doctype, "enabled": 1}, limit=1):
		return _("Saving it tells another system")


# --- from a finished task ---------------------------------------------------


def from_task(task: str, owner: str, entries: list[dict], said: str) -> list[str]:
	"""Save or hold each proposed change. Called with the AI's checked reply, by the runner, which has no user."""
	wanted = [e for e in entries if e["kind"] in ("change_record", "prepare", "remember", "forget")]
	many = sum(e["kind"] == "change_record" for e in wanted) > MAX_AT_ONCE
	before, names = frappe.session.user, []
	try:
		frappe.set_user(owner)
		for entry in wanted[:50]:
			own = entry["kind"] in ("remember", "forget")
			change = _memory_change(entry) if own else entry["change"]
			if change:
				change = {**change, "action": "prepare"} if entry["kind"] == "prepare" else change
				names.append(_one(task, entry, change, said, many, own))
	finally:
		frappe.set_user(before)
	return names


def _memory_change(entry: dict) -> dict | None:
	memory = entry["memory"]
	if not memory:
		return None
	doctype = "Saved Instruction" if memory["store"] == "instruction" else "Assistant Memory"
	base = {"doctype": doctype, "name": memory["name"], "rows": [], "comment": None}
	if entry["kind"] == "forget":
		return {**base, "action": "update", "values": [{"field": "disabled", "value": "1"}]}
	values = [{"field": "text", "value": memory["text"]}]
	if doctype == "Saved Instruction":
		values += [{"field": "title", "value": (memory["title"] or "")[:140]}, {"field": "when_to_use", "value": memory["when_to_use"]}]
	return {**base, "action": "update" if memory["name"] else "create", "values": values}


def _one(task, entry, change, said, many, own) -> str:
	record = frappe.new_doc("Record Change")
	record.update({
		"status": "Failed", "title": (entry["summary"] or "")[:140], "action": change["action"], "ref_doctype": str(change["doctype"])[:140],
		"ref_name": str(change["name"] or "")[:140], "proposal": json.dumps({**change, "own": own}), "task": task,
	})
	unread = False
	try:
		doc = check(change, own=own)
		if change["action"] != "create":
			seen = frappe.cache.hget(_key(task), f"{doc.doctype}:{doc.name}")
			unread = not seen
			record.seen_modified = (seen.decode() if isinstance(seen, bytes) else seen) or str(doc.modified)
		if change["action"] == "prepare":
			record.update({"status": "Waiting", "reason": _prepared(entry, change)})
		elif reason := (None if own else _("It was not read first") if unread else _why_wait(change, doc, said, many, task)):
			record.update({"status": "Waiting", "reason": reason, "diff": json.dumps(_preview(doc, change))})
		else:
			_save(record)
	except Refused as error:
		record.reason = str(error)[:500]
	record.insert(ignore_permissions=True)
	return record.name


def _prepared(entry, change) -> str:
	return _("Only you can do this. Open it and check it, then do it there.") + (f" {entry['notes'][:300]}" if entry["notes"] else "")


def _preview(doc, change) -> list[dict]:
	"""What would change, as asked. Nothing is saved."""
	out = []
	for df, before, after, table, _row in _steps(doc, change):
		label = " ".join(filter(None, (f"{_(table.label or table.fieldname)}:" if table else "", _(df.label) if df else "")))
		out.append({"label": label.rstrip(":") if not df else label, "before": "" if change["action"] == "create" else _show(before), "after": _show(after), "field": table.fieldname if table else df.fieldname})
	return out


def _save(record):
	"""Do it, as the user, with ERPNext's own checks. A failure leaves nothing behind."""
	change = json.loads(record.proposal)
	own = change["own"]
	frappe.db.savepoint("record_change")
	try:
		doc = check(change, own=own)
		if change["action"] != "create":
			locked = frappe.db.get_value(doc.doctype, doc.name, "modified", for_update=True)
			if str(locked) != record.seen_modified:
				raise Refused(_("It was changed since it was read. Ask again."))
		if change["action"] == "comment":
			comment = doc.add_comment("Comment", escape_html(change["comment"][:5000]).replace("\n", "<br>"))
			record.update({"diff": json.dumps([{"label": _("Comment"), "before": "", "after": change["comment"][:5000], "comment": comment.name}]), "saved_modified": ""})
		else:
			old = None if change["action"] == "create" else _snapshot(doc)
			for _step in _steps(doc, change):
				pass
			doc.insert() if change["action"] == "create" else doc.save()
			doc.reload()
			_refresh_customers(doc)
			record.update({"ref_name": doc.name, "diff": json.dumps(_diff(doc, old, _snapshot(doc))), "saved_modified": str(doc.modified)})
		record.update({"status": "Applied", "reason": None})
	except Exception as error:
		frappe.db.rollback(save_point="record_change")
		if not isinstance(error, (Refused, frappe.ValidationError, frappe.PermissionError, frappe.DoesNotExistError)):
			frappe.log_error(title="Record change")
		messages = [strip_html(str(m.get("message") or "")) for m in frappe.get_message_log() or []]
		record.update({"status": "Failed", "reason": (str(error).strip() or "; ".join(messages) or error.__class__.__name__)[:500]})
		frappe.clear_messages()


def _refresh_customers(doc):
	"""A customer shows its main contact's phone and email, as they were when the customer was last saved."""
	if doc.doctype != "Contact":
		return
	for name in frappe.get_all("Customer", {"customer_primary_contact": doc.name}, pluck="name"):
		if frappe.has_permission("Customer", "write", doc=name):
			frappe.get_doc("Customer", name).save()


# --- before and after -------------------------------------------------------


def _plain(doc) -> dict:
	fields = [df.fieldname for df in doc.meta.fields if df.fieldtype not in frappe.model.no_value_fields and df.fieldtype not in frappe.model.table_fields
		and not df.get("is_virtual") and df.fieldtype != "Password"]
	return json.loads(frappe.as_json({f: doc.get(f) for f in fields}))


def _snapshot(doc) -> dict:
	tables = {df.fieldname: {row.name: _plain(row) for row in doc.get(df.fieldname)} for df in doc.meta.get_table_fields()}
	return {"fields": _plain(doc), "tables": tables}


def _same(a, b) -> bool:
	return a == b or (a in (None, "", 0) and b in (None, "", 0))


def _show(value) -> str:
	return "" if value is None else strip_html(str(value))[:500]


def _describe(row: dict) -> str:
	return ", ".join(_show(v) for k, v in row.items() if v not in (None, "", 0, 0.0) and k not in SKIP and not isinstance(v, (dict, list)))[:300]


def _diff(doc, old: dict | None, new: dict) -> list[dict]:
	"""One entry for each value that is different, with what is needed to put it back."""
	out = []
	if old is None:
		values = {f: v for f, v in new["fields"].items() if v not in (None, "", 0) and not doc.meta.get_field(f).hidden and not doc.meta.get_field(f).read_only}
		return [{"label": _(doc.meta.get_field(f).label or f), "before": "", "after": _show(v), "field": f} for f, v in list(values.items())[:12]]

	def entry(meta, field, before, after, table=None, row=None):
		df = meta.get_field(field)
		prefix = f"{_(doc.meta.get_field(table).label or table)}: " if table else ""
		return {"label": prefix + _(df.label or field), "before": _show(before), "after": _show(after), "field": field, "table": table, "row": row,
			"was": before, "now": after, "hidden": int(bool(df.hidden or df.read_only))}

	for field, after in new["fields"].items():
		if not _same(old["fields"].get(field), after):
			out.append(entry(doc.meta, field, old["fields"].get(field), after))
	for table, rows in new["tables"].items():
		df, before = doc.meta.get_field(table), old["tables"].get(table, {})
		meta = frappe.get_meta(df.options)
		for name, row in rows.items():
			if name not in before:
				out.append({"label": _(df.label or table), "before": "", "after": _describe(row), "table": table, "row": name, "added": row})
				continue
			out += [entry(meta, f, before[name].get(f), v, table, name) for f, v in row.items() if not _same(before[name].get(f), v)]
		for name, row in before.items():
			if name not in rows:
				out.append({"label": _(df.label or table), "before": _describe(row), "after": "", "table": table, "row": name, "removed": row})
	return out


# --- what the user taps -----------------------------------------------------


def _own(name: str, *statuses):
	from desk_dictation.api import _require_desk_user

	_require_desk_user()
	row = frappe.db.get_value("Record Change", name, ["owner", "status"], as_dict=True, for_update=True)
	if not row or row.owner != frappe.session.user:
		frappe.throw(_("Not found"), frappe.DoesNotExistError)
	if row.status not in statuses:
		frappe.throw(_("This change is already {0}").format(_(row.status).lower()))
	return frappe.get_doc("Record Change", name)


@frappe.whitelist(methods=["POST"])
def apply(name: str):
	"""The user looked at a held change and wants it."""
	record = _own(name, "Waiting")
	if record.action == "prepare":
		frappe.throw(_("Open it and do it there"))
	_save(record)
	record.save(ignore_permissions=True)
	return view(record)


@frappe.whitelist(methods=["POST"])
def discard(name: str):
	record = _own(name, "Waiting", "Failed")
	record.db_set("status", "Discarded")
	return view(record)


@frappe.whitelist(methods=["POST"])
def checked(names: str):
	for name in json.loads(names)[:100]:
		record = _own(name, "Applied", "Checked", "Undone")
		if record.status == "Applied":
			record.db_set("status", "Checked")


@frappe.whitelist(methods=["POST"])
def undo(name: str):
	"""Put the old values back. A value changed by someone since then is kept."""
	record = _own(name, "Applied", "Checked")
	kept = 0
	if record.action == "comment":
		for entry in json.loads(record.diff):
			if frappe.db.exists("Comment", {"name": entry["comment"], "owner": frappe.session.user}):
				frappe.delete_doc("Comment", entry["comment"], ignore_permissions=True)
	elif record.action == "create":
		if frappe.db.exists(record.ref_doctype, record.ref_name):
			modified = frappe.db.get_value(record.ref_doctype, record.ref_name, "modified", for_update=True)
			if str(modified) != record.saved_modified:
				frappe.throw(_("{0} was changed since, so it is kept. Delete it yourself if it is not wanted.").format(record.ref_name))
			frappe.delete_doc(record.ref_doctype, record.ref_name)
	else:
		doc = frappe.get_doc(record.ref_doctype, record.ref_name, for_update=True)
		if cint(doc.docstatus) != 0:
			frappe.throw(_("{0} is submitted or cancelled, so it cannot be put back").format(doc.name))
		kept = _restore(doc, json.loads(record.diff))
		doc.save()
		doc.reload()
		_refresh_customers(doc)
	record.db_set("status", "Undone")
	return {**view(record), "kept": kept}


def _restore(doc, diff: list[dict]) -> int:
	kept, current = 0, _snapshot(doc)
	for entry in reversed(diff):
		table, row = entry.get("table"), entry.get("row")
		rows = {r.name: r for r in doc.get(table)} if table else {}
		if "added" in entry:
			if row in rows and all(_same(current["tables"][table][row].get(f), v) for f, v in entry["added"].items()):
				doc.remove(rows[row])
			elif row in rows:
				kept += 1
		elif "removed" in entry:
			doc.append(table, entry["removed"])
		else:
			target = rows.get(row) if table else doc
			now = (current["tables"][table].get(row, {}) if table else current["fields"]).get(entry["field"])
			if target is not None and _same(now, entry["now"]):
				target.set(entry["field"], entry["was"])
			elif not entry["hidden"]:
				kept += 1
	return kept


def view(record) -> dict:
	diff = [{k: e.get(k) for k in ("label", "before", "after", "field", "table", "row")} for e in json.loads(record.diff or "[]") if not e.get("hidden")]
	name = record.ref_name
	exists = bool(name and frappe.db.exists(record.ref_doctype, name))
	return {
		"name": record.name, "status": record.status, "title": record.title, "action": record.action, "doctype": record.ref_doctype,
		"record": name if exists else None, "record_title": (title_of(record.ref_doctype, name) if exists else None) or name, "reason": record.reason, "diff": diff,
	}


def views(filters: dict, limit=50) -> list[dict]:
	rows = frappe.get_all("Record Change", {**filters, "owner": frappe.session.user}, ["*"], order_by="creation", limit=limit)
	return [view(row) for row in rows]
