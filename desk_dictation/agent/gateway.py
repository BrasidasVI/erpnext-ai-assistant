"""The only way the AI can see ERPNext: a small MCP server with read tools, plus one that makes PDFs.

Each call needs a task's short-lived grant and runs as the person who dictated. Every tool but make_pdf
runs in a read-only database transaction. It reuses Frappe's own MCP read tools, so Frappe's MCP server can
stay switched off.
"""

import hashlib
import json

import frappe
import jsonschema
from frappe.permissions import SYSTEM_USER_ROLE
from frappe.utils import now_datetime
from frappe.utils.response import json_handler
from werkzeug.wrappers import Response

from desk_dictation import changes, documents, memory, photos
from desk_dictation.agent import data, manual
from desk_dictation.files import make_pdf
from desk_dictation.quotes import shopping

PROTOCOL = "2025-11-25"
READ_TOOLS = ("search_doctypes", "get_doctype_schema", "list_documents", "get_document", "count_documents")
SCREEN_TOOL = {
	"name": "get_screen_context",
	"description": "The page and record that were open when the user started dictating.",
	"inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
	"annotations": {"readOnlyHint": True},
}
SEARCH_MANUAL = {
	"name": "search_manual",
	"description": "Search ERPNext's manual and this app's help. Returns page names for read_manual.",
	"inputSchema": {
		"type": "object", "properties": {"query": {"type": "string", "maxLength": 200}},
		"required": ["query"], "additionalProperties": False,
	},
	"annotations": {"readOnlyHint": True},
}
READ_MANUAL = {
	"name": "read_manual",
	"description": "Read one page found with search_manual.",
	"inputSchema": {
		"type": "object", "properties": {"page": {"type": "string", "maxLength": 200}},
		"required": ["page"], "additionalProperties": False,
	},
	"annotations": {"readOnlyHint": True},
}
MAKE_PDF = {
	"name": "make_pdf",
	"description": "Make a PDF of one existing record and attach it there. The user gets a link. Only when they asked for a "
	"PDF, printout or file of it.",
	"inputSchema": {
		"type": "object", "properties": {"doctype": {"type": "string"}, "name": {"type": "string"}},
		"required": ["doctype", "name"], "additionalProperties": False,
	},
	"annotations": {"readOnlyHint": False, "destructiveHint": False, "idempotentHint": True},
}
GET_PHOTO = {
	"name": "get_photo",
	"description": "See one of the photos the user sent with this request. The request says how many there are.",
	"inputSchema": {
		"type": "object", "properties": {"number": {"type": "integer", "minimum": 1}},
		"required": ["number"], "additionalProperties": False,
	},
	"annotations": {"readOnlyHint": True},
}
SEARCH_PRODUCTS = {
	"name": "search_products",
	"description": "Search stores for a product and its price. Use a short product name with its size, as you would type it "
	"into a store's search box.",
	"inputSchema": {
		"type": "object", "properties": {
			"query": {"type": "string", "maxLength": 120},
			"other_stores": {"type": "boolean", "description": "Search many stores instead of the usual one"},
		},
		"required": ["query"], "additionalProperties": False,
	},
	"annotations": {"readOnlyHint": True},
}
READ_FILE = {
	"name": "read_file",
	"description": "Read the text of a file the user sent with this request: PDF, Word, Excel, CSV or text. Long ones come in parts.",
	"inputSchema": {
		"type": "object", "properties": {"number": {"type": "integer", "minimum": 1}, "part": {"type": "integer", "minimum": 1}},
		"required": ["number"], "additionalProperties": False,
	},
	"annotations": {"readOnlyHint": True},
}
SEARCH_DOCUMENTS = {
	"name": "search_documents",
	"description": "Search the text of files attached to records, such as plans, specifications, supplier price lists and contracts.",
	"inputSchema": {
		"type": "object", "properties": {"query": {"type": "string", "maxLength": 200}},
		"required": ["query"], "additionalProperties": False,
	},
	"annotations": {"readOnlyHint": True},
}
READ_DOCUMENT = {
	"name": "read_document",
	"description": "Read one file found with search_documents. Long ones come in parts.",
	"inputSchema": {
		"type": "object", "properties": {"document": {"type": "string"}, "part": {"type": "integer", "minimum": 1}},
		"required": ["document"], "additionalProperties": False,
	},
	"annotations": {"readOnlyHint": True},
}
READ_INSTRUCTION = {
	"name": "read_instruction",
	"description": "Read one of the user's saved instructions, by the id in square brackets.",
	"inputSchema": {
		"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"], "additionalProperties": False,
	},
	"annotations": {"readOnlyHint": True},
}
CHECK_CHANGE = {
	"name": "check_change",
	"description": "Check a change before you return it. Saves nothing. Read the record with get_document first.",
	"inputSchema": {
		"type": "object", "additionalProperties": False, "required": ["action", "doctype"],
		"properties": {
			"action": {"type": "string", "enum": ["update", "create", "comment"]}, "doctype": {"type": "string"},
			"name": {"type": ["string", "null"]}, "values": changes.VALUES, "comment": {"type": ["string", "null"]},
			"rows": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["table", "row", "remove", "values"],
				"properties": {"table": {"type": "string"}, "row": {"type": ["string", "null"]}, "remove": {"type": "boolean"}, "values": changes.VALUES}}},
		},
	},
	"annotations": {"readOnlyHint": True},
}
# Questions and PDFs are asked for in a new dictation.
INTAKE_TOOLS = {t["name"]: t for t in (SEARCH_MANUAL, READ_MANUAL, MAKE_PDF, SEARCH_DOCUMENTS, READ_DOCUMENT, CHECK_CHANGE)} | data.TOOLS
MAX_PDFS = 5
MAX_LIST = 50
MAX_REPLY = 60_000
# Accounts, credentials, logs and this app's own records. Record types with a password field are
# refused as well.
BLOCKED_MODULES = {"Integrations", "Email", "Desk Dictation", "Social"}
BLOCKED = {
	"User", "User Permission", "Session Default Settings", "DefaultValue", "Access Log", "Activity Log",
	"API Request Log", "Error Log", "Version", "Deleted Document", "Data Import", "Prepared Report",
	"Server Script", "Client Script", "System Settings", "Log Settings", "Scheduled Job Log", "File",
	"System Console", "Recorder", "Route History", "Communication", "Singles",
}


class Refused(Exception):
	pass


def hash_grant(grant: str) -> str:
	return hashlib.sha256(grant.encode()).hexdigest()


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
def mcp():
	request = frappe.request
	if request.method != "POST":
		return _reply(None, 405)
	task = _task_for_grant(request.headers.get("X-Dictation-Grant") or "")
	if not task:
		return _reply({"error": "invalid grant"}, 401)
	payload = request.get_json(silent=True)
	if not isinstance(payload, dict) or not isinstance(payload.get("method"), str):
		return _reply({"error": "bad request"}, 400)
	if "id" not in payload:
		return _reply(None, 202)
	params = payload.get("params") or {}
	body = {"jsonrpc": "2.0", "id": payload["id"]}
	method = payload["method"]
	if method == "initialize":
		body["result"] = {
			"protocolVersion": PROTOCOL,
			"capabilities": {"tools": {"listChanged": False}},
			"serverInfo": {"name": "erp", "version": "1"},
		}
	elif method == "ping":
		body["result"] = {}
	elif method == "tools/list":
		body["result"] = {"tools": _listed(task)}
	elif method == "tools/call" and isinstance(params, dict):
		body["result"] = call_tool(task, params.get("name"), params.get("arguments") or {})
	else:
		body["error"] = {"code": -32601, "message": "Not available"}
	return _reply(body)


def _task_for_grant(grant: str):
	if len(grant) < 32:
		return None
	return frappe.db.get_value(
		"Dictation Task",
		{"grant_hash": hash_grant(grant), "status": "Processing", "grant_expires": (">", now_datetime())},
		["name", "owner", "dictation", "kind", "quote_draft", "room", "receipt", "input", "conversation", "follows", "passes"],
		as_dict=True,
	)


def _listed(task) -> list:
	if task.kind in ("Price", "Receipt"):
		return list(_extra(task).values())
	return [t.definition() for t in _tools().values()] + [SCREEN_TOOL, *_extra(task).values()]


def _extra(task) -> dict:
	if task.kind == "Price":
		return {"search_products": SEARCH_PRODUCTS} if shopping.available() else {}
	tools = dict(INTAKE_TOOLS) if (task.kind or "Intake") == "Intake" else {}
	if task.kind != "Receipt":
		tools["read_instruction"] = READ_INSTRUCTION
		if documents.for_task(task):
			tools["read_file"] = READ_FILE
	if photos.for_task(task) or task.kind == "Receipt":
		tools["get_photo"] = GET_PHOTO
	return tools


def _tools() -> dict:
	from frappe.mcp import tools

	return {t.name: t for t in tools.registry() if t.name in READ_TOOLS}


def call_tool(task, name, arguments) -> dict:
	tools = _tools()
	if {"Price": "search_products", "Receipt": "get_photo"}.get(task.kind, name) != name:
		return _error("This tool is not available")
	if task.kind == "Price":
		if not shopping.available():
			return _error("No searches are left this month. Use the web.")
		if not isinstance(arguments, dict):
			return _error("Invalid arguments")
		return _text(shopping.for_task(task.name, arguments.get("query"), bool(arguments.get("other_stores"))))
	if name != "get_screen_context" and name not in tools and name not in _extra(task):
		return _error("This tool is not available")
	if not isinstance(arguments, dict):
		return _error("Invalid arguments")
	before = frappe.session.user
	made = None
	if name == "make_pdf":
		frappe.db.savepoint("make_pdf")
	try:
		if not frappe.db.get_value("User", task.owner, "enabled"):
			raise Refused("Not permitted")
		if name == "make_pdf":
			# The one tool that writes: a file on a record this user can already print and change.
			frappe.set_user(task.owner)
			made = _make_pdf(task, arguments)
			return made
		with frappe.db.read_only():
			frappe.set_user(task.owner)
			if SYSTEM_USER_ROLE not in frappe.get_roles():
				raise Refused("Not permitted")
			if name == "get_screen_context":
				value = frappe.db.get_value(
					"Dictation", task.dictation, ["route", "screen_doctype", "screen_name"], as_dict=True
				)
				result = _text(value or {})
			elif name == "get_photo":
				return _photo(task, arguments.get("number"))
			elif name == "search_manual":
				result = _text(manual.search(str(arguments.get("query") or "")[:200]))
			elif name == "read_manual":
				page = manual.read(str(arguments.get("page") or ""))
				result = _text(page) if page else _error("No such page")
			elif name in EXTRA_READS:
				result = EXTRA_READS[name](task, arguments)
			elif name in data.TOOLS:
				result = _text(data.call(name, arguments))
			else:
				_check(name, arguments)
				result = _run(tools[name], arguments)
				if name in ("get_document", "list_documents") and not result["isError"]:
					rows = [arguments] if name == "get_document" else json.loads(result["content"][0]["text"]).get("documents", [])
					for row in rows:
						if row.get("name"):
							changes.saw(task.name, arguments.get("doctype"), str(row["name"]))
	except (Refused, changes.Refused, ValueError) as error:
		result = _error(str(error))
	except frappe.PermissionError:
		result = _error("Not permitted")
	except frappe.DoesNotExistError:
		result = _error("Not found")
	except Exception:
		# Details could contain data the user may not see.
		result = _error("The tool failed. Check the arguments.")
	finally:
		if name == "make_pdf" and made is None:
			frappe.db.rollback(save_point="make_pdf")
		frappe.set_user(before)
		frappe.clear_messages()
	if len(json.dumps(result)) > MAX_REPLY:
		return _error("Too much data. Ask for fewer records or fields.")
	if (task.kind or "Intake") == "Intake" and not result["isError"]:
		data.remember(task.name, result["content"][0]["text"])
	return result


def _make_pdf(task, arguments) -> dict:
	doctype, name = arguments.get("doctype"), arguments.get("name")
	if SYSTEM_USER_ROLE not in frappe.get_roles() or not isinstance(name, str):
		raise Refused("Not permitted")
	_check("get_document", {"doctype": doctype})
	if not frappe.db.exists(doctype, name):
		raise frappe.DoesNotExistError
	# The lock makes a second call for the same record wait, then find the first one's file.
	files = json.loads(frappe.db.get_value("Dictation Task", task.name, "files", for_update=True) or "[]")
	modified = str(frappe.db.get_value(doctype, name, "modified"))
	done = next((f for f in files if (f["doctype"], f["name"], f["modified"]) == (doctype, name, modified)), None)
	if not done:
		if len(files) >= MAX_PDFS:
			raise Refused("Too many PDFs in one dictation")
		done = make_pdf(doctype, name)
		files = [f for f in files if (f["doctype"], f["name"]) != (doctype, name)] + [done]
		frappe.db.set_value("Dictation Task", task.name, "files", json.dumps(files), update_modified=False)
	if done.get("held"):
		return _text({"status": "held", "why": "These lines have no price. The user is asked whether to go ahead.", "lines": done["held"]})
	return _text({"status": "made", "file_name": done["file_name"], "attached_to": [doctype, name]})


def _read_file(task, arguments):
	found, number = documents.for_task(task), arguments.get("number")
	if not isinstance(number, int) or not 1 <= number <= len(found):
		raise Refused("No such file")
	changes.read_file(task.name)
	return _text({"file_name": found[number - 1].file_name, **documents.part(documents.text_of(found[number - 1].name), arguments.get("part"))})


def _read_document(task, arguments):
	changes.read_file(task.name)
	page = documents.read(arguments.get("document"), arguments.get("part"))
	return _text(page) if page else _error("No such document")


def _search_documents(task, arguments):
	changes.read_file(task.name)
	return _text(documents.search(str(arguments.get("query") or "")[:200]))


def _read_instruction(task, arguments):
	found = memory.read(task.owner, arguments.get("id"))
	return _text(found) if found else _error("No such instruction")


def _check_change(task, arguments):
	change = {"name": None, "values": [], "rows": [], "comment": None, **arguments}
	shape = {**CHECK_CHANGE["inputSchema"], "required": ["action", "doctype", "values", "rows"]}
	try:
		jsonschema.validate(change, shape)
	except jsonschema.ValidationError as error:
		raise Refused(f"Invalid change: {error.message[:200]}") from None
	changes.check(change, task.name)
	return _text({"ok": True})


EXTRA_READS = {
	"read_file": _read_file, "read_document": _read_document, "search_documents": _search_documents, "read_instruction": _read_instruction,
	"check_change": _check_change,
}


def _photo(task, number) -> dict:
	if task.kind == "Receipt":
		from desk_dictation import receipts

		found = receipts.images(task.receipt)
	else:
		found = photos.for_task(task)
	if not isinstance(number, int) or not 1 <= number <= len(found):
		raise Refused("No such photo")
	try:
		data = receipts.image(task.receipt, number) if task.kind == "Receipt" else photos.small_copy(found[number - 1].name)
	except (OSError, SyntaxError):
		raise Refused("This photo cannot be read") from None
	return {"content": [{"type": "image", "data": data, "mimeType": "image/jpeg"}], "isError": False}


def _run(tool, arguments) -> dict:
	from frappe.mcp.tools import call

	if tool.name == "search_doctypes":
		arguments = {**arguments, "limit": min(int(arguments.get("limit") or MAX_LIST), MAX_LIST)}
	result = call({"name": tool.name, "arguments": arguments})
	# One copy of the data is enough.
	result.pop("structuredContent", None)
	if tool.name == "get_document" and not result.get("isError"):
		result["content"] = result["content"][:1]
	return result


def _check(name: str, arguments: dict):
	if name == "search_doctypes":
		return
	doctype = arguments.get("doctype")
	if not isinstance(doctype, str) or not frappe.db.exists("DocType", doctype):
		raise Refused("Unknown record type")
	meta = frappe.get_meta(doctype)
	if doctype in BLOCKED or meta.module in BLOCKED_MODULES or meta.istable or meta.get("is_virtual"):
		raise Refused("This record type is not available")
	for child in [meta, *[frappe.get_meta(f.options) for f in meta.get_table_fields()]]:
		if any(f.fieldtype == "Password" for f in child.fields):
			raise Refused("This record type is not available")
	if name in ("get_doctype_schema", "get_document"):
		return
	allowed = {f.fieldname for f in meta.fields if f.fieldtype not in frappe.model.no_value_fields}
	allowed |= {"name", "owner", "creation", "modified", "modified_by", "docstatus", "idx"}
	_check_filters(arguments.get("filters"), allowed)
	if name == "list_documents":
		# Plain field names only: no joins, functions or other tables.
		for field in arguments.get("fields") or []:
			if field not in allowed and field != "*":
				raise Refused(f"Unknown field: {str(field)[:60]}")
		if order := arguments.get("order_by"):
			for part in str(order).split(","):
				words = part.split()
				if not words or words[0] not in allowed or len(words) > 2 or (
					len(words) == 2 and words[1].lower() not in ("asc", "desc")
				):
					raise Refused("Unsupported order_by")
		limit = arguments.get("limit", 20)
		if not isinstance(limit, int) or limit > MAX_LIST:
			raise Refused(f"limit can be at most {MAX_LIST}")


def _check_filters(filters, allowed: set):
	if not filters:
		return
	if isinstance(filters, dict):
		conditions = [
			[field, *value] if isinstance(value, list) and len(value) == 2 else [field, "=", value]
			for field, value in filters.items()
		]
	elif isinstance(filters, list):
		conditions = filters
	else:
		raise Refused("Unsupported filters")
	operators = {"=", "!=", "like", "not like", "in", "not in", ">", "<", ">=", "<=", "is", "between"}
	for condition in conditions:
		if (
			not isinstance(condition, list)
			or len(condition) != 3
			or condition[0] not in allowed
			or str(condition[1]).lower() not in operators
			or not _plain(condition[2])
		):
			raise Refused('Use filters like {"field": value} or [["field", "like", "%text%"]]')


def _plain(value) -> bool:
	if isinstance(value, list):
		return all(isinstance(v, str | int | float | bool | None) for v in value)
	return isinstance(value, str | int | float | bool | None)


def _text(value) -> dict:
	return {"content": [{"type": "text", "text": json.dumps(value, default=json_handler)}], "isError": False}


def _error(message: str) -> dict:
	return {"content": [{"type": "text", "text": message}], "isError": True}


def _reply(body, status=200):
	return Response(
		json.dumps(body, default=json_handler) if body is not None else "",
		status=status,
		mimetype="application/json",
	)
