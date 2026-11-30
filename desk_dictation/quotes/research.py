"""Prices for lines that have none: saved ones first, then the web.

A found price is what a store charges, so it is only offered. The user decides to use it.
"""

import json
import re
from datetime import timedelta
from urllib.parse import urlsplit

import frappe
from frappe import _
from frappe.utils import cint, flt, get_datetime, now_datetime, strip_html

from desk_dictation.quotes import draft as drafts

MAX_LINES = 12
WAITING = ("Queued", "Processing")
STOP = set("a an and at by each for from in mm of on or per the to with x".split())


def settings():
	return frappe.get_cached_doc("Dictation Settings")


def words(text: str) -> set:
	text = re.sub(r"(\d)\s*[x×]\s*(?=\d)", r"\1x", (text or "").lower())
	return {w for w in re.findall(r"[a-z0-9./]+", text) if w not in STOP and w.strip("./")}


def match_key(text: str) -> str:
	return " ".join(sorted(words(text)))[:140]


def _fresh(row) -> bool:
	days = cint(settings().price_days)
	return days > 0 and get_datetime(row["found_on"]) > now_datetime() - timedelta(days=days)


FIELDS = ["name", "product", "asked_for", "store", "price", "currency", "unit", "found_on", "source", "checked", "url", "note", "item"]


def candidates(line: dict, limit=5) -> list[dict]:
	"""Saved prices that could be for this line, best first."""
	wanted, rows = words(line["description"]), frappe.get_all("Found Price", fields=[*FIELDS, "match_key"], order_by="found_on desc", limit=2000)
	scored = []
	for row in rows:
		if line.get("item") and row.item == line["item"]:
			score = 2.0
		else:
			have = words(f"{row.asked_for} {row.product}")
			score = len(wanted & have) / len(wanted) if wanted else 0
		if score >= 0.5:
			scored.append((score, row))
	scored.sort(key=lambda pair: -pair[0])
	return [row for _score, row in scored[:limit]]


def exact(line: dict):
	"""A fresh saved price for the same words, or for the same catalog item. No AI needed."""
	key = match_key(line["description"])
	filters = [{"match_key": key}] if key else []
	if line.get("item"):
		filters.insert(0, {"item": line["item"]})
	for found in filters:
		rows = frappe.get_all("Found Price", found, FIELDS, order_by="found_on desc", limit=1)
		if rows and _fresh(rows[0]):
			return rows[0]


def priced_lines(doc) -> list[dict]:
	"""The lines with their catalog prices, as the owner may see them. The runner's requests have no user."""
	from desk_dictation.quotes.prices import add_prices

	before = frappe.session.user
	try:
		frappe.set_user(doc.owner)
		return add_prices(doc, json.loads(doc.lines or "[]"))
	finally:
		frappe.set_user(before)


def offers(doc) -> dict:
	return for_view(doc, priced_lines(doc))


def unpriced(doc) -> list[dict]:
	lines = priced_lines(doc)
	return [line for line in lines if line["rate"] is None and (line["description"] or line["item"])]


def start(name: str, owner: str, asked=False, store=None, only=None) -> int:
	"""Fill in what is saved, then queue a search for the rest. Returns how many lines are being searched for."""
	from desk_dictation.agent.queue import enqueue

	doc = frappe.get_doc("Quote Draft", name, for_update=True)
	if doc.status != "Open" or doc.outcome == "Lead only":
		return 0
	found, left = json.loads(doc.found or "{}"), []
	for line in unpriced(doc):
		if only and line["id"] not in only:
			continue
		# A named store is a reason to look again.
		row = None if store else exact(line)
		if row:
			found[line["id"]] = row.name
		elif asked or line["id"] not in found:
			left.append(line)
	doc.db_set("found", json.dumps(found), update_modified=False)
	mode = settings().price_research or "Automatically"
	if not left or mode == "Never" or (mode == "When asked" and not asked):
		return 0
	running = {"quote_draft": name, "kind": "Price", "status": ("in", WAITING)}
	if not settings().assistant_enabled or not doc.dictation or frappe.db.exists("Dictation Task", running):
		return 0
	left = left[:MAX_LINES]
	request = {"lines": [{"id": l["id"], "description": l["description"] or l["item"], "unit": l["uom"]} for l in left],
		"store": (store or "")[:140]}
	task = enqueue(doc.dictation, kind="Price", quote_draft=name, text=json.dumps(request), owner=owner)
	frappe.db.set_value("Dictation Task", task, "summary", _("Looking up {0} price(s)").format(len(left)))
	return len(left)


def for_ai(request: str) -> dict:
	"""What the search sees: line descriptions and saved prices. No client, quantity or record."""
	data, conf = json.loads(request), settings()
	for line in data["lines"]:
		saved = candidates(line)
		line["saved"] = [
			{"record": r.name, "product": r.product, "store": r.store, "price": r.price, "unit": r.unit, "found_on": str(r.found_on)[:10], "fresh": _fresh(r)}
			for r in saved
		]
	stores = data.pop("store") or conf.price_stores or "Home Depot Canada (homedepot.ca)"
	return {**data, "stores": stores, "area": conf.price_area or "Canada", "currency": _currency(), "today": str(now_datetime())[:10]}


def _currency():
	company = drafts.default_company()
	return (company and frappe.get_cached_value("Company", company, "default_currency")) or "CAD"


def complete(name: str, request: str, prices: list[dict]) -> int:
	"""Save what was found. Returns how many lines got a price."""
	doc = frappe.get_doc("Quote Draft", name, for_update=True)
	asked = {line["id"]: line for line in json.loads(request)["lines"]}
	found, count, currency = json.loads(doc.found or "{}"), 0, _currency()
	for entry in prices:
		line = asked.get(entry["line"])
		if not line:
			continue
		if entry["record"]:
			# Only a saved price that was offered for this very line.
			if entry["record"] in [r.name for r in candidates(line)]:
				found[line["id"]], count = entry["record"], count + 1
			continue
		price, url = flt(entry["price"]), str(entry["url"] or "")
		parts = urlsplit(url)
		if not 0 < price < 100_000 or parts.scheme != "https" or not parts.netloc or entry["currency"] != currency:
			continue
		text = lambda field, limit: strip_html(str(entry[field] or ""))[:limit]
		record = frappe.get_doc(
			{
				"doctype": "Found Price", "product": text("product", 140) or line["description"][:140], "asked_for": line["description"],
				"store": text("store", 140) or parts.netloc, "price": flt(price, 2), "currency": currency, "unit": text("unit", 140),
				"found_on": now_datetime(), "source": "Store page" if entry["source"] == "page" else "Search result",
				"checked": int(entry.get("seen") is True), "url": url[:500], "note": text("note", 500),
				"match_key": match_key(line["description"]),
			}
		).insert(ignore_permissions=True)
		found[line["id"]], count = record.name, count + 1
	doc.db_set("found", json.dumps(found), update_modified=False)
	return count


def for_view(doc, lines: list[dict]) -> dict:
	"""The found price of each unpriced line, and what it becomes with the markup."""
	found = json.loads(doc.found or "{}")
	names = [found[l["id"]] for l in lines if l["id"] in found]
	rows = {r.name: r for r in frappe.get_all("Found Price", {"name": ("in", names)}, FIELDS)} if names else {}
	markup = flt(settings().price_markup)
	out = {}
	for line in lines:
		row = rows.get(found.get(line["id"]))
		if row and line["rate"] is None:
			out[line["id"]] = {**row, "fresh": _fresh(row), "rate": flt(row.price * (1 + markup / 100), 2), "markup": markup,
				"same_unit": not row.unit or not line["uom"] or _same_unit(row.unit, line["uom"])}
	return out


EACH = {"each", "ea", "nos", "unit", "piece", "pc", "board", "length"}


def _same_unit(one: str, two: str) -> bool:
	one, two = one.lower().strip(), two.lower().strip()
	return one == two or (one in EACH and two in EACH) or two in one.split()


def state(doc) -> dict:
	task = frappe.db.get_value(
		"Dictation Task", {"quote_draft": doc.name, "kind": "Price"}, ["name", "status", "summary", "error"],
		order_by="creation desc", as_dict=True,
	)
	return {"searching": bool(task and task.status in WAITING), "failed": task.error if task and task.status == "Failed" else None}


def use(doc, line_ids: list[str]) -> list[str]:
	"""Put found prices on lines. Returns the lines that changed. The caller stores the draft."""
	lines, found, changed = json.loads(doc.lines or "[]"), offers(doc), []
	for line in lines:
		if line["id"] in line_ids and line["id"] in found:
			line.update(rate=found[line["id"]]["rate"], manual_rate=1)
			changed.append(line["id"])
	doc.lines = json.dumps(lines)
	return changed


@frappe.whitelist(methods=["POST"])
def find(name: str):
	"""The user tapped Find prices."""
	drafts.load(name)
	count = start(name, frappe.session.user, asked=True)
	return {**drafts.view(drafts.load(name)), "started": count}


@frappe.whitelist(methods=["POST"])
def use_found(name: str, revision: int, lines: str):
	doc = drafts.load(name, for_update=True)
	if drafts.busy_edit(name):
		frappe.throw(_("Wait for the dictated change to finish"))
	drafts.check_revision(doc, revision)
	use(doc, json.loads(lines))
	return drafts.view(drafts.store(doc))


@frappe.whitelist()
def progress(name: str):
	"""Light enough to ask often while a search runs."""
	doc = drafts.load(name, open_only=False)
	return {**state(doc), "offers": offers(doc)}
