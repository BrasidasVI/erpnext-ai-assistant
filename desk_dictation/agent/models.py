"""Which AI model works for whom. The runner says what it offers; each user picks from that."""

import json

import frappe
from frappe import _
from frappe.utils import now_datetime, time_diff_in_seconds

OFFER = "desk_dictation:runner"
# A task can take 4 minutes, and the runner does not call in meanwhile.
ONLINE_SECONDS = 330


def _option(option: dict) -> dict:
	return {"id": str(option["id"]), "label": str(option["label"])[:80], "note": str(option.get("note") or "")[:80]}


def heard_from(offer):
	"""Called with each claim. The runner is trusted, but what it sends is still cut to size."""
	try:
		offer = json.loads(offer or "{}")
		clean = {"provider": str(offer["provider"])[:40], "at": str(now_datetime())}
		clean["models"] = []
		for option in offer["models"]:
			model = _option(option)
			if "efforts" in option:
				model.update(efforts=[_option(e) for e in option["efforts"]], effort=str(option.get("effort") or ""))
			clean["models"].append(model)
		clean["efforts"] = [_option(e) for e in offer.get("efforts", [])]
		for field in ("model", "effort"):
			clean[field] = str(offer.get(field) or "")
	except (ValueError, KeyError, TypeError, AttributeError):
		return
	frappe.cache.set_value(OFFER, clean)
	return clean


def _offer() -> dict:
	return frappe.cache.get_value(OFFER) or {}


def _key(field: str, provider: str) -> str:
	return f"dd_{field}_{provider}"


def _efforts(offer: dict, model: str) -> list:
	selected = next((o for o in offer.get("models", []) if o["id"] == model), {})
	return selected.get("efforts", offer.get("efforts", []))


def choice(user: str, offer: dict | None = None) -> dict:
	"""The user's model and effort, if still offered. Otherwise the runner's own default."""
	offer = _offer() if offer is None else offer
	if not offer:
		return {"model": "", "effort": ""}
	wanted_model = frappe.defaults.get_user_default(_key("model", offer["provider"]), user)
	selected = next((o for o in offer["models"] if o["id"] == wanted_model), None)
	model = selected["id"] if selected else offer["model"]
	efforts = _efforts(offer, model)
	wanted_effort = frappe.defaults.get_user_default(_key("effort", offer["provider"]), user)
	default = offer["effort"] if model == offer["model"] else selected.get("effort", offer["effort"])
	effort = next((e["id"] for e in efforts if e["id"] == wanted_effort), default)
	return {"model": model, "effort": effort}


@frappe.whitelist()
def options():
	from desk_dictation.api import _require_desk_user

	_require_desk_user()
	return _options(_offer())


def _options(offer: dict):
	online = bool(offer) and time_diff_in_seconds(now_datetime(), offer["at"]) < ONLINE_SECONDS
	selected = choice(frappe.session.user, offer)
	models = [_option(o) for o in offer.get("models", [])]
	return {"enabled": bool(frappe.get_cached_doc("Dictation Settings").assistant_enabled), "online": online,
		"provider": offer.get("provider", ""), "models": models, "efforts": _efforts(offer, selected["model"]), **selected}


@frappe.whitelist(methods=["POST"])
def choose(field: str, value: str):
	from desk_dictation.api import _require_desk_user

	_require_desk_user()
	offer = _offer()
	lists = {"model": offer.get("models", []), "effort": _efforts(offer, choice(frappe.session.user, offer)["model"])}
	if not any(o["id"] == value for o in lists.get(field, [])):
		frappe.throw(_("This choice is not offered any more"))
	frappe.defaults.set_user_default(_key(field, offer["provider"]), value)
	return _options(offer)
