"""Prices come from ERPNext's price lists, never from the AI."""

import frappe
from frappe.utils import flt, nowdate


def add_prices(doc, lines: list[dict]) -> list[dict]:
	"""Fill in rates for catalog items. A rate typed by the user is left alone."""
	for line in lines:
		if line["item"] and not line["manual_rate"]:
			line["rate"] = list_price(doc, line)
		elif not line["manual_rate"]:
			line["rate"] = None
	return lines


def list_price(doc, line: dict):
	"""What ERPNext would charge this client, or None."""
	from desk_dictation.quotes.draft import default_company

	company = default_company()
	if not company or not frappe.has_permission("Item", "read", doc=line["item"]):
		return None
	from erpnext.stock.get_item_details import get_item_details

	customer = doc.party if doc.party_type == "Customer" and doc.outcome == "Estimate for existing client" else None
	currency = frappe.get_cached_value("Company", company, "default_currency")
	price_list = (
		(customer and frappe.db.get_value("Customer", customer, "default_price_list"))
		or frappe.db.get_single_value("Selling Settings", "selling_price_list")
	)
	if not price_list:
		return None
	ctx = {
		"doctype": "Quotation",
		"item_code": line["item"],
		"company": company,
		"customer": customer,
		"quotation_to": "Customer" if customer else "Lead",
		"currency": currency,
		"conversion_rate": 1,
		"selling_price_list": price_list,
		"price_list": price_list,
		"price_list_currency": currency,
		"plc_conversion_rate": 1,
		"qty": flt(line["qty"]) or 1,
		"uom": line["uom"],
		"transaction_date": nowdate(),
	}
	try:
		details = get_item_details(frappe._dict(ctx))
	except frappe.ValidationError:
		frappe.clear_messages()
		return None
	rate = flt(details.get("price_list_rate"))
	if not rate:
		return None
	if details.get("pricing_rules"):
		rate = flt(details.get("rate")) or rate * (1 - flt(details.get("discount_percentage")) / 100) - flt(
			details.get("discount_amount")
		)
	return flt(rate, 2)
