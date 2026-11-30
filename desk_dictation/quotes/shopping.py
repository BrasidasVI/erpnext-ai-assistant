"""Product searches through SerpApi, and re-reading a saved store page. Plain code: no AI decides what is fetched."""

import ipaddress
import json
import re
import socket
from urllib.parse import urljoin, urlsplit
from urllib.robotparser import RobotFileParser

import frappe
import requests
from frappe.utils import cint, flt, now_datetime

SERPAPI = "https://serpapi.com/search.json"
AGENT = "price-check"
MAX_PAGE = 3_000_000


def _settings():
	return frappe.get_cached_doc("Dictation Settings")


def _key() -> str:
	return _settings().get_password("serpapi_key", raise_exception=False) or ""


ACCOUNT = "https://serpapi.com/account.json"
LEFT = "desk_dictation:serpapi_left"
CACHE_SECONDS = 7 * 24 * 3600


def left() -> int:
	"""Searches left this month: the smaller of this site's own limit and what SerpApi says."""
	if not _key():
		return 0
	own = (cint(_settings().serpapi_limit) or 250) - used()
	theirs = frappe.cache.get_value(LEFT)
	if theirs is None:
		# Asking costs nothing.
		try:
			theirs = requests.get(ACCOUNT, params={"api_key": _key()}, timeout=15).json().get("total_searches_left")
		except (requests.RequestException, ValueError, AttributeError):
			theirs = None
		theirs = cint(theirs) if theirs is not None else own
		frappe.cache.set_value(LEFT, theirs, expires_in_sec=300)
	return max(0, min(own, theirs))


def available() -> bool:
	return left() > 0


def used() -> int:
	month, _sep, count = (frappe.db.get_single_value("Dictation Settings", "serpapi_used") or "").partition(": ")
	return cint(count) if month == f"{now_datetime():%Y-%m}" else 0


def _count():
	theirs = frappe.cache.get_value(LEFT)
	if theirs is not None:
		frappe.cache.set_value(LEFT, max(0, cint(theirs) - 1), expires_in_sec=300)
	frappe.db.set_single_value("Dictation Settings", "serpapi_used", f"{now_datetime():%Y-%m}: {used() + 1}", update_modified=False)


def search(text: str) -> tuple[list, str]:
	"""New products for sale in the area, as Google lists them, and what went wrong."""
	if not available():
		return [], "No SerpApi searches left this month"
	params = {"engine": "google_shopping", "q": text[:200], "gl": "ca", "hl": "en", "google_domain": "google.ca", "api_key": _key()}
	if area := (_settings().price_area or "").strip():
		params["location"] = area
	data = _get(params)
	if "error" in data and "location" in str(data["error"]).lower():
		data = _get({k: v for k, v in params.items() if k != "location"})
	return results(data), _problem(data)


def search_home_depot(text: str) -> tuple[list, str]:
	store = (_settings().home_depot_store or "").strip()
	if not store.isdigit():
		return [], ""
	if not available():
		return [], "No SerpApi searches left this month"
	data = _get({"engine": "home_depot", "country": "ca", "store": store, "q": text[:200], "api_key": _key()})
	return home_depot_results(data), _problem(data)


def _problem(data: dict) -> str:
	if data.get("error"):
		return str(data["error"])[:200].replace(_key() or "\0", "")
	return "" if data else "SerpApi could not be reached"


def home_depot_results(data: dict) -> list[dict]:
	out = []
	for row in data.get("products") or []:
		price, link = flt(row.get("price")), str(row.get("link") or "")
		if not price or row.get("currency") not in (None, "CAD") or not link.startswith("https://"):
			continue
		stock = row.get("stock_information") or {}
		title = " ".join(filter(None, (row.get("brand"), row.get("title"))))
		out.append({"title": title[:140], "store": "Home Depot Canada", "price": price, "link": link[:500],
			"stock": str(stock.get("store_stock_status") or "")[:40], "source": "Home Depot"})
		if len(out) == 10:
			break
	return out


MAX_SEARCHES = 24


def _cached(source: str, query: str, find) -> tuple[list, str, bool]:
	"""The same words within a week cost nothing."""
	key = f"desk_dictation:search:{source}:{_settings().home_depot_store}:{_settings().price_area}:{query.lower()}"
	if (saved := frappe.cache.get_value(key)) is not None:
		return saved, "", True
	rows, problem = find(query)
	if not problem:
		frappe.cache.set_value(key, rows, expires_in_sec=CACHE_SECONDS)
	return rows, problem, False


def for_task(task: str, query: str, other_stores=False) -> list[dict]:
	"""What the AI's search tool returns. Every search and result is kept in the task's log."""
	query = " ".join(str(query or "").split())[:120]
	log = json.loads(frappe.db.get_value("Dictation Task", task, "log", for_update=True) or "[]")
	if not query or len(log) >= MAX_SEARCHES:
		return []
	out, entry = [], {"at": str(now_datetime())[:19], "query": query, "searched": []}
	# One search is enough unless Home Depot has nothing, or other stores were asked for.
	sources = [("Google Shopping", search)]
	if (_settings().home_depot_store or "").strip() and not other_stores:
		sources.insert(0, ("Home Depot", search_home_depot))
	for name, find in sources:
		if out:
			break
		rows, problem, cached = _cached(name, query, find)
		entry["searched"].append({"source": name, "results": len(rows), "problem": problem, "cached": cached})
		out += [{**row, "source": name} for row in rows]
	for number, row in enumerate(out, 1):
		row["id"] = f"s{len(log) + 1}.{number}"
	entry["results"] = out
	frappe.db.set_value("Dictation Task", task, "log", json.dumps([*log, entry]), update_modified=False)
	return [{k: v for k, v in row.items() if k != "link"} for row in out]


def picked(task: str, result_id: str):
	"""The result as it was listed, or None."""
	log = json.loads(frappe.db.get_value("Dictation Task", task, "log") or "[]")
	return next((row for entry in log for row in entry.get("results", []) if row["id"] == result_id), None)


def _get(params: dict) -> dict:
	_count()
	# The key is in the request, so nothing about a failure is logged.
	try:
		response = requests.get(SERPAPI, params=params, timeout=40)
		data = response.json()
	except (requests.RequestException, ValueError):
		return {}
	return data if isinstance(data, dict) else {}


def results(data: dict) -> list[dict]:
	out = []
	rows = list(data.get("shopping_results") or [])
	for group in data.get("categorized_shopping_results") or []:
		rows += group.get("shopping_results") or []
	for row in rows:
		price, shown = flt(row.get("extracted_price")), str(row.get("price") or "")
		link = str(row.get("product_link") or row.get("link") or "")
		if not price or row.get("second_hand_condition") or not re.match(r"^(C(A)?\$|\$)", shown) or not link.startswith("https://"):
			continue
		out.append({"title": str(row.get("title") or "")[:140], "store": str(row.get("source") or "")[:140], "price": price, "link": link[:500]})
		if len(out) == 12:
			break
	return out


# --- reading a saved page again -------------------------------------------


def _public(url: str) -> bool:
	parts = urlsplit(url)
	if parts.scheme != "https" or not parts.hostname or parts.port not in (None, 443):
		return False
	try:
		found = {info[4][0] for info in socket.getaddrinfo(parts.hostname, 443)}
	except OSError:
		return False
	return bool(found) and all(ipaddress.ip_address(a).is_global for a in found)


def _fetch(url: str):
	"""One ordinary request. A refusal is final: nothing here tries to look like a person."""
	for _step in range(4):
		if not _public(url):
			return None
		try:
			with requests.get(url, headers={"User-Agent": AGENT}, timeout=20, allow_redirects=False, stream=True) as response:
				if response.is_redirect:
					url = urljoin(url, response.headers.get("Location", ""))
					continue
				if response.status_code != 200:
					return None
				return response.raw.read(MAX_PAGE, decode_content=True).decode(response.encoding or "utf-8", "replace")
		except requests.RequestException:
			return None
	return None


def allowed(url: str) -> bool:
	rules = _fetch(urljoin(url, "/robots.txt"))
	if rules is None:
		return False
	parser = RobotFileParser()
	parser.parse(rules.splitlines())
	return parser.can_fetch(AGENT, url)


def page_price(url: str, currency: str):
	"""The price in the page's own product data, or None. Only when there is exactly one."""
	if not _public(url) or not allowed(url):
		return None
	return price_in(_fetch(url) or "", currency)


def price_in(page: str, currency: str):
	prices = set()

	def walk(node):
		if isinstance(node, list):
			for item in node:
				walk(item)
		elif isinstance(node, dict):
			if "price" in node and node.get("priceCurrency") == currency:
				try:
					prices.add(round(float(str(node["price"]).replace(",", "")), 2))
				except ValueError:
					pass
			for value in node.values():
				walk(value)

	for block in re.findall(r'<script[^>]*application/ld\+json[^>]*>(.*?)</script>', page, flags=re.S | re.I):
		try:
			walk(json.loads(block))
		except ValueError:
			continue
	prices.discard(0)
	return prices.pop() if len(prices) == 1 else None
