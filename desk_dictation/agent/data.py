"""Answers about the user's own data: report and totals tools, and a check of the numbers that come back.

Called by the gateway, as the user and in a read-only transaction.
"""

import json
import re

import frappe
from frappe.model import get_permitted_fields, numeric_fieldtypes
from frappe.utils import nowdate

MAX_ROWS = 100
MAX_GROUPS = 50
MAX_TABLE = 50
SUMS = ("count", "sum", "avg", "min", "max")

FIND_REPORTS = {
	"name": "find_reports",
	"description": "Find ERPNext reports by words, such as 'receivable' or 'sales', or by the record type they cover.",
	"inputSchema": {
		"type": "object", "properties": {"query": {"type": "string", "maxLength": 100}},
		"required": ["query"], "additionalProperties": False,
	},
	"annotations": {"readOnlyHint": True},
}
RUN_REPORT = {
	"name": "run_report",
	"description": "Run a report found with find_reports. A filter left out takes the report's own default. A failed or "
	"empty run lists the filters. Returns the columns, the row count, the total row if there is one, and up to limit rows.",
	"inputSchema": {
		"type": "object", "properties": {
			"report_name": {"type": "string"}, "filters": {"type": "object"},
			"limit": {"type": "integer", "minimum": 1, "maximum": MAX_ROWS},
		},
		"required": ["report_name"], "additionalProperties": False,
	},
	"annotations": {"readOnlyHint": True},
}
TOTAL_RECORDS = {
	"name": "total_records",
	"description": "Count records, or add up a number field, over every matching record. Use this for any total, average or "
	"ranking; never add up a list yourself. group_by gives one row for each value, biggest first.",
	"inputSchema": {
		"type": "object", "properties": {
			"doctype": {"type": "string"},
			"total": {"type": "string", "enum": list(SUMS)},
			"field": {"type": "string", "description": "The number field. Not for count."},
			"group_by": {"type": "string"},
			"filters": {"description": 'Like {"status": "Open"} or [["grand_total", ">", 500]]'},
		},
		"required": ["doctype", "total"], "additionalProperties": False,
	},
	"annotations": {"readOnlyHint": True},
}
TOOLS = {t["name"]: t for t in (FIND_REPORTS, RUN_REPORT, TOTAL_RECORDS)}


def call(name: str, arguments: dict):
	return {"find_reports": find_reports, "run_report": run_report, "total_records": total_records}[name](arguments)


def _allowed(report) -> bool:
	"""A report that came with ERPNext, on records the assistant may read."""
	from desk_dictation.agent.gateway import Refused, _check

	try:
		_check("get_document", {"doctype": report.ref_doctype})
	except Refused:
		return False
	return report.is_standard == "Yes" and report.report_type in ("Script Report", "Query Report") and not report.disabled


def find_reports(arguments: dict) -> list[dict]:
	words = re.findall(r"\w+", str(arguments.get("query") or "").lower())[:8]
	rows = frappe.get_all(
		"Report", {"disabled": 0, "is_standard": "Yes"}, ["name", "ref_doctype", "report_type", "is_standard", "disabled"], order_by="name"
	)
	scored = []
	for row in rows:
		text = f"{row.name} {row.ref_doctype}".lower()
		if (score := sum(w.rstrip("s") in text for w in words)) and _allowed(row):
			scored.append((-score, row))
	scored.sort(key=lambda pair: pair[0])
	found = [r for _score, r in scored if frappe.get_doc("Report", r.name).is_permitted() and frappe.has_permission(r.ref_doctype, "report")]
	return [{"name": r.name, "about": r.ref_doctype} for r in found[:15]]


def run_report(arguments: dict) -> dict:
	from frappe.flow.lib.tool import ToolContext
	from frappe.flow.tools import builtins

	from desk_dictation.agent.gateway import Refused

	name, filters = arguments.get("report_name"), arguments.get("filters") or {}
	row = isinstance(name, str) and frappe.db.get_value(
		"Report", name, ["name", "ref_doctype", "report_type", "is_standard", "disabled"], as_dict=True
	)
	if not row or not _allowed(row):
		raise Refused("This report is not available")
	if not isinstance(filters, dict) or "prepared_report_name" in filters:
		raise Refused("Unsupported filters")
	limit = min(max(int(arguments.get("limit") or 20), 1), MAX_ROWS)
	context = ToolContext(session_id="", agent="", user=frappe.session.user)
	try:
		# Flow's own function, which checks the user's permissions.
		return builtins.run_report.func(report_name=name, filters=filters, limit=limit, ctx=context)
	except ValueError as error:
		raise Refused(str(error)[:1500]) from None


def total_records(arguments: dict) -> dict:
	from desk_dictation.agent.gateway import Refused, _check, _check_filters

	doctype, total = arguments.get("doctype"), arguments.get("total")
	_check("get_document", {"doctype": doctype})
	if total not in SUMS:
		raise Refused("Unknown total")
	meta = frappe.get_meta(doctype)
	if meta.issingle:
		raise Refused("This record type has only one record")
	fields = set(get_permitted_fields(doctype, ignore_virtual=True)) | {"name", "owner", "creation", "modified", "docstatus"}
	_check_filters(arguments.get("filters"), fields)
	field, group = arguments.get("field"), arguments.get("group_by")
	if total != "count":
		df = field in fields and meta.get_field(field)
		if not df or df.fieldtype not in (*numeric_fieldtypes, "Duration") or (df.fieldtype == "Check"):
			raise Refused("field must be a number field of this record type")
	if group and group not in fields:
		raise Refused("Unknown group_by field")
	query = {"filters": arguments.get("filters") or {}, "order_by": None}
	value = {"COUNT": "name", "as": "value"} if total == "count" else {total.upper(): field, "as": "value"}
	if not group:
		rows = frappe.get_list(doctype, fields=[value, {"COUNT": "name", "as": "records"}], limit=1, **query)
		return {"value": rows[0].value if rows else 0, "records": rows[0].records if rows else 0}
	rows = frappe.get_list(doctype, fields=[group, value, {"COUNT": "name", "as": "records"}], group_by=group, limit=2000, **query)
	rows.sort(key=lambda row: -(row.value or 0))
	link, count = meta.get_field(group), len(rows)
	for row in rows[:MAX_GROUPS]:
		if not row[group] or not link or link.fieldtype not in ("Link", "Dynamic Link"):
			break
		doctype = link.options
		if link.fieldtype == "Dynamic Link":
			doctype = frappe.db.get_value(meta.name, {group: row[group]}, link.options)
		row["title"] = title(doctype, row[group])
	return {"groups": count, "rows": rows[:MAX_GROUPS]}


def title(doctype: str, name: str) -> str | None:
	"""What people call a record, if this user may read it."""
	field = frappe.get_meta(doctype).get_title_field()
	if field == "name" or not frappe.has_permission(doctype, "read", doc=name):
		return None
	return frappe.db.get_value(doctype, name, field)


def context(user: str) -> dict:
	"""What a question about "this month" or "my money" needs."""
	from desk_dictation.quotes.draft import default_company

	company = frappe.defaults.get_user_default("Company", user) or default_company()
	return {"today": nowdate(), "company": company, "currency": company and frappe.get_cached_value("Company", company, "default_currency")}


# --- checking an answer -----------------------------------------------------


def _numbers(text: str) -> set:
	"""Numbers worth checking. Small whole ones and years are in dates and counts everywhere."""
	found = set()
	for number in re.findall(r"\d[\d,]*(?:\.\d+)?", text or ""):
		value = round(float(number.replace(",", "")), 2)
		if value >= 32 and not (value.is_integer() and 1900 <= value <= 2100):
			found.add(value)
	return found


def _key(task: str) -> str:
	return f"dd_seen_numbers:{task}"


def remember(task: str, text: str):
	"""The numbers the AI was shown, until its answer is checked."""
	if numbers := _numbers(text):
		frappe.cache.sadd(_key(task), *(str(n) for n in numbers))
		frappe.cache.expire_key(_key(task), 3600)


def unseen(task: str, shown: str, said: str) -> list[float]:
	"""Numbers in an answer that were in nothing the AI read, nor in what was asked."""
	seen = {float(n) for n in (v.decode() if isinstance(v, bytes) else v for v in frappe.cache.smembers(_key(task)))}
	return sorted(_numbers(shown) - seen - _numbers(said))


def clean(task: str, answer: dict, user: str, said: str) -> dict:
	"""The parts of a data answer that can be shown: only records and reports the user can open."""
	records, reports = [], []
	for row in answer["records"][:MAX_TABLE]:
		doctype, name = row["doctype"], row["name"]
		if frappe.db.exists("DocType", doctype) and frappe.db.exists(doctype, name) and frappe.has_permission(doctype, "read", doc=name, user=user):
			field = frappe.get_meta(doctype).get_title_field()
			label = frappe.db.get_value(doctype, name, field) if field != "name" else None
			url = frappe.db.get_value("File", name, "file_url") if doctype == "File" else None
			records.append({"doctype": doctype, "name": name, "title": str(label or "")[:140], "url": url})
	for row in answer["reports"][:5]:
		try:
			filters = json.loads(row["filters"] or "{}")
		except ValueError:
			filters = {}
		if frappe.db.exists("Report", row["name"]):
			reports.append({"name": row["name"], "filters": filters if isinstance(filters, dict) else {}})
	table = answer["table"]
	if table:
		width = min(len(table["columns"]), 8)
		table = {"columns": [str(c)[:80] for c in table["columns"][:width]],
			"rows": [[str(c)[:200] for c in row[:width]] + [""] * (width - len(row)) for row in table["rows"][:MAX_TABLE]]} if width else None
	shown = answer["text"] + " " + json.dumps(table or {})
	return {"records": records, "reports": reports, "table": table, "unseen": unseen(task, shown, said)[:10]}
