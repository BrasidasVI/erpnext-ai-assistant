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
from desk_dictation.quotes import shopping

MAX_LINES = 12
WAITING = ("Queued", "Processing")
STOP = set("a an and at by each for from in mm of on or per the to with x".split())


def settings():
	return frappe.get_cached_doc("Dictation Settings")


def words(text: str) -> set:
	text = re.sub(r"(\d)\s*[x×]\s*(?=\d)", r"\1x", (text or "").lower())
	# Receipts and stores shorten these.
	text = re.sub(r"pressure[\s-]*treated", "pt", text)
	text = re.sub(r"(\d)\s*-?(inch|in|feet|foot|ft|pack|pk|pcs|pc|ct)\b", r"\1 ", text)
	found = {w.strip("./") for w in re.findall(r"[a-z0-9./]+", text)}
	return {w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in found if w and w not in STOP}


def match_key(text: str) -> str:
	return " ".join(sorted(words(text)))[:140]


def _fresh(row) -> bool:
	days = cint(settings().price_days)
	return days > 0 and get_datetime(row["found_on"]) > now_datetime() - timedelta(days=days)


FIELDS = ["name", "product", "asked_for", "store", "price", "currency", "unit", "found_on", "source", "checked", "url", "note", "item", "receipt", "times_checked"]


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
		rows = [r for r in frappe.get_all("Found Price", found, FIELDS, order_by="found_on desc", limit=20) if _fresh(r)]
		if rows:
			# What was really paid beats what was read on the web.
			return next((r for r in rows if r.source == "Receipt"), rows[0])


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
	return [{**line, "description": material(line["description"])} for line in lines if line["rate"] is None and (line["description"] or line["item"])]


def material(description: str) -> str:
	"""The product without what it is used for: "2x10x8 lumber - stair stringers" is priced as the lumber."""
	product, dash, use = (description or "").rpartition(" - ")
	return product if dash and not re.search(r"\d", use) and len(words(product)) > 1 else description or ""


def start(name: str, owner: str, asked=False, store=None, only=None) -> int:
	"""Fill in what is saved, then queue a search for the rest. Returns how many lines are being searched for."""
	from desk_dictation.agent.queue import enqueue

	doc = frappe.get_doc("Quote Draft", name, for_update=True)
	if doc.status != "Open" or doc.outcome == "Lead only":
		return 0
	found, left = json.loads(doc.found or "{}"), []
	tried = found.setdefault("tried", {})
	for line in unpriced(doc):
		if only and line["id"] not in only:
			continue
		# A named store is a reason to look again.
		row = None if store else exact(line)
		if row:
			found[line["id"]] = row.name
		elif asked or (line["id"] not in found and tried.get(line["id"]) != match_key(line["description"])):
			left.append(line)
	mode = settings().price_research or "Automatically"
	running = {"quote_draft": name, "kind": "Price", "status": ("in", WAITING)}
	stop = mode == "Never" or (mode == "When asked" and not asked) or not settings().assistant_enabled or not doc.dictation
	left = [] if stop or frappe.db.exists("Dictation Task", running) else left[:MAX_LINES]
	# Looked for once, unless the words change or the user asks again.
	tried.update({line["id"]: match_key(line["description"]) for line in left})
	doc.db_set("found", json.dumps(found), update_modified=False)
	if not left:
		return 0
	request = {"lines": [{"id": l["id"], "description": l["description"] or l["item"], "unit": l["uom"]} for l in left],
		"store": (store or "")[:140]}
	task = enqueue(doc.dictation, kind="Price", quote_draft=name, text=json.dumps(request), owner=owner)
	values = {"summary": _("Looking up {0} price(s)").format(len(left))}
	if any(_old_page(line) for line in left):
		# Not offered to the runner until those pages have been read again.
		values["status"] = "Processing"
		frappe.enqueue("desk_dictation.quotes.research.prepare", queue="default", task=task, enqueue_after_commit=True)
	frappe.db.set_value("Dictation Task", task, values)
	return len(left)


def _old_page(line: dict):
	"""A saved price that is out of date, from a store page that can be read again."""
	key = match_key(line["description"])
	rows = frappe.get_all("Found Price", {"match_key": key, "source": "Store page"}, FIELDS, order_by="found_on desc", limit=1) if key else []
	return rows[0] if rows and rows[0].url else None


def prepare(task: str):
	"""Read saved store pages again. The AI only gets what is left."""
	row = frappe.db.get_value("Dictation Task", task, ["status", "input", "quote_draft"], as_dict=True)
	if not row or row.status != "Processing":
		return
	try:
		request, left = json.loads(row.input), []
		for line in request["lines"]:
			old = None if request["store"] else _old_page(line)
			price = old and shopping.page_price(old.url, old.currency)
			if price:
				record = _record({**old, "price": price}, line, "Store page", True)
				_offer(row.quote_draft, line["id"], record)
				continue
			left.append(line)
		request["lines"] = left
		values = {"input": json.dumps(request), "status": "Queued"}
		if not left:
			values.update(status="Done", summary=_("Saved prices checked again"))
		frappe.db.set_value("Dictation Task", task, values)
	except Exception:
		frappe.db.rollback()
		frappe.db.set_value("Dictation Task", task, "status", "Queued")
		frappe.log_error(title="Price lookup")


def _offer(draft: str, line_id: str, record: str):
	found = json.loads(frappe.db.get_value("Quote Draft", draft, "found", for_update=True) or "{}")
	frappe.db.set_value("Quote Draft", draft, "found", json.dumps({**found, line_id: record}), update_modified=False)


def _record(entry: dict, line: dict, source: str, checked: bool, found_on=None, **more) -> str:
	"""Save a price. The same price from the same place only gets a new time; a different one is a new entry."""
	text = lambda field, limit: strip_html(str(entry.get(field) or ""))[:limit]
	url, price, found_on = str(entry.get("url") or "")[:500], flt(entry["price"], 2), found_on or now_datetime()
	store = text("store", 140) or urlsplit(url).netloc
	if source != "Receipt":
		same = {"match_key": match_key(line["description"]), "store": store, "source": source, "url": url}
		last = frappe.get_all("Found Price", same, ["name", "price", "times_checked"], order_by="found_on desc", limit=1)
		if last and flt(last[0].price, 2) == price:
			values = {"found_on": found_on, "checked": int(checked), "times_checked": cint(last[0].times_checked) + 1}
			frappe.db.set_value("Found Price", last[0].name, values)
			return last[0].name
	return frappe.get_doc(
		{
			"doctype": "Found Price", "product": text("product", 140) or line["description"][:140], "asked_for": line["description"],
			"store": store, "price": price, "currency": entry["currency"], "unit": text("unit", 140), "found_on": found_on,
			"source": source, "checked": int(checked), "url": url, "note": text("note", 500), "match_key": match_key(line["description"]),
			"times_checked": 1, **more,
		}
	).insert(ignore_permissions=True).name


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
	return {**data, "stores": stores, "area": conf.price_area or "Canada", "currency": _currency(), "searches_left": shopping.left(), "today": str(now_datetime())[:10]}


def _currency():
	company = drafts.default_company()
	return (company and frappe.get_cached_value("Company", company, "default_currency")) or "CAD"


def complete(name: str, request: str, prices: list[dict], task: str) -> int:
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
		if entry["shopping"] is not None:
			# Only the choice is the AI's: the price, store and link are as Google listed them.
			if row := shopping.picked(task, entry["shopping"]):
				chosen = {**row, "product": row["title"], "url": row["link"], "currency": currency, "unit": entry["unit"], "note": entry["note"]}
				found[line["id"]], count = _record(chosen, line, row["source"], True), count + 1
			continue
		price, url = flt(entry["price"]), str(entry["url"] or "")
		parts = urlsplit(url)
		if not 0 < price < 100_000 or parts.scheme != "https" or not parts.netloc or entry["currency"] != currency:
			continue
		source = "Store page" if entry["source"] == "page" else "Search result"
		found[line["id"]] = _record(entry, line, source, entry.get("seen") is True)
		count += 1
	doc.db_set("found", json.dumps(found), update_modified=False)
	return count


def log_choices(task: str, request: str, prices: list[dict], found: dict):
	"""Adds what was decided for each line to the log, so it can be read later."""
	asked = {line["id"]: line["description"] for line in json.loads(request)["lines"]}
	log = json.loads(frappe.db.get_value("Dictation Task", task, "log") or "[]")
	rows = [
		{"line": asked[e["line"]], "found": bool(found.get(e["line"])), "price": e["price"], "store": e["store"],
			"how": "saved price" if e["record"] else "product search" if e["shopping"] else e["source"] or "", "note": (e["note"] or "")[:500]}
		for e in prices if e["line"] in asked
	]
	frappe.db.set_value("Dictation Task", task, "log", json.dumps([*log, {"at": str(now_datetime())[:19], "choices": rows}]), update_modified=False)


def for_view(doc, lines: list[dict]) -> dict:
	"""What each line's material costs at the store. Open ones have no price on the quote yet."""
	found = json.loads(doc.found or "{}")
	names = [found[l["id"]] for l in lines if l["id"] in found]
	rows = {r.name: r for r in frappe.get_all("Found Price", {"name": ("in", names)}, FIELDS)} if names else {}
	markup = flt(settings().price_markup)
	out = {}
	for line in lines:
		row = rows.get(found.get(line["id"]))
		if row:
			out[line["id"]] = {**row, "open": line["rate"] is None, "fresh": _fresh(row), "rate": flt(row.price * (1 + markup / 100), 2), "markup": markup,
				"same_unit": not row.unit or not line["uom"] or _same_unit(row.unit, line["uom"])}
	return out


EACH = {"each", "ea", "nos", "unit", "piece", "pc", "board", "length"}


def _same_unit(one: str, two: str) -> bool:
	# "each (2x6x8 ft)" is each.
	one, two = one.lower().split("(")[0].strip(), two.lower().strip()
	return one == two or (one in EACH and two in EACH) or two in one.split()


def state(doc) -> dict:
	task = frappe.db.get_value(
		"Dictation Task", {"quote_draft": doc.name, "kind": "Price"}, ["name", "status", "summary", "error"],
		order_by="creation desc", as_dict=True,
	)
	done = task and task.status == "Done"
	return {"searching": bool(task and task.status in WAITING), "failed": task.error if task and task.status == "Failed" else None,
		"searches_left": shopping.left() if shopping._key() else None,
		"log_task": task.name if done else None, "log_summary": task.summary if done else None}


def use(doc, line_ids: list[str], markup: float | None = None) -> list[str]:
	"""Put found prices on lines, at cost or marked up. Returns the lines that changed. The caller stores the draft."""
	lines, found, changed = json.loads(doc.lines or "[]"), offers(doc), []
	for line in lines:
		offer = found.get(line["id"])
		if line["id"] in line_ids and offer and offer["open"]:
			rate = offer["rate"] if markup is None else flt(offer["price"] * (1 + markup / 100), 2)
			line.update(rate=rate, manual_rate=1)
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
def find_new(name: str):
	"""Lines were typed, and nothing has been typed for a while."""
	drafts.load(name)
	return {"started": start(name, frappe.session.user)}


@frappe.whitelist(methods=["POST"])
def use_found(name: str, revision: int, lines: str, markup: float | None = None):
	if markup is not None and not 0 <= flt(markup) <= 1000:
		frappe.throw(_("The markup must be between 0 and 1000%"))
	doc = drafts.load(name, for_update=True)
	if drafts.busy_edit(name):
		frappe.throw(_("Wait for the dictated change to finish"))
	drafts.check_revision(doc, revision)
	use(doc, json.loads(lines), None if markup is None else flt(markup))
	return drafts.view(drafts.store(doc))


@frappe.whitelist()
def progress(name: str):
	"""Light enough to ask often while a search runs."""
	doc = drafts.load(name, open_only=False)
	return {**state(doc), "offers": offers(doc)}
