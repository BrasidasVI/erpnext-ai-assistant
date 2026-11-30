"""Which AI model works for whom. The runner says what it offers; each user picks from that."""

import json

import frappe
from frappe import _
from frappe.utils import now_datetime, time_diff_in_seconds

OFFER = "desk_dictation:runner"
# A task can take 4 minutes, and the runner does not call in meanwhile.
ONLINE_SECONDS = 330


def heard_from(offer):
	"""Called with each claim. The runner is trusted, but what it sends is still cut to size."""
	try:
		offer = json.loads(offer or "{}")
		clean = {"provider": str(offer["provider"])[:40], "at": str(now_datetime())}
		for field in ("models", "efforts"):
			clean[field] = [{"id": str(o["id"])[:80], "label": str(o["label"])[:80], "note": str(o.get("note") or "")[:80]}
				for o in offer[field][:20]]
		for field in ("model", "effort"):
			clean[field] = str(offer.get(field) or "")[:80]
	except (ValueError, KeyError, TypeError, AttributeError):
		return
	frappe.cache.set_value(OFFER, clean)


def _offer() -> dict:
	return frappe.cache.get_value(OFFER) or {}


def _key(field: str, provider: str) -> str:
	return f"dd_{field}_{provider}"


def choice(user: str) -> dict:
	"""The user's model and effort, if still offered. Otherwise the runner's own default."""
	offer = _offer()
	out = {}
	for field, options in (("model", "models"), ("effort", "efforts")):
		wanted = offer and frappe.defaults.get_user_default(_key(field, offer["provider"]), user)
		out[field] = wanted if any(o["id"] == wanted for o in offer.get(options, [])) else offer.get(field, "")
	return out


@frappe.whitelist()
def options():
	from desk_dictation.api import _require_desk_user

	_require_desk_user()
	offer = _offer()
	online = bool(offer) and time_diff_in_seconds(now_datetime(), offer["at"]) < ONLINE_SECONDS
	lists = {k: offer.get(k, []) for k in ("models", "efforts")}
	return {"enabled": bool(frappe.get_cached_doc("Dictation Settings").assistant_enabled), "online": online,
		"provider": offer.get("provider", ""), **lists, **choice(frappe.session.user)}


@frappe.whitelist(methods=["POST"])
def choose(field: str, value: str):
	from desk_dictation.api import _require_desk_user

	_require_desk_user()
	offer = _offer()
	lists = {"model": "models", "effort": "efforts"}
	if field not in lists or not any(o["id"] == value for o in offer.get(lists[field], [])):
		frappe.throw(_("This choice is not offered any more"))
	frappe.defaults.set_user_default(_key(field, offer["provider"]), value)
	return options()
