"""Google Shopping through SerpApi, and re-reading a saved store page. Plain code: no AI decides what is fetched."""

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


def available() -> bool:
	return bool(_key()) and used() < (cint(_settings().serpapi_limit) or 250)


def used() -> int:
	month, _sep, count = (frappe.db.get_single_value("Dictation Settings", "serpapi_used") or "").partition(": ")
	return cint(count) if month == f"{now_datetime():%Y-%m}" else 0


def _count():
	frappe.db.set_single_value("Dictation Settings", "serpapi_used", f"{now_datetime():%Y-%m}: {used() + 1}", update_modified=False)


def search(text: str) -> list[dict]:
	"""New products for sale in the area, as Google lists them."""
	if not available():
		return []
	params = {"engine": "google_shopping", "q": text[:200], "gl": "ca", "hl": "en", "google_domain": "google.ca", "api_key": _key()}
	if area := (_settings().price_area or "").strip():
		params["location"] = area
	data = _get(params)
	if "error" in data and "location" in str(data["error"]).lower():
		data = _get({k: v for k, v in params.items() if k != "location"})
	return results(data)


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
