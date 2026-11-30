import frappe


def execute():
	"""Settings saved before these fields existed have them blank."""
	settings = frappe.get_doc("Dictation Settings")
	for field in ("price_research", "price_stores", "price_area", "price_days", "serpapi_limit"):
		if not settings.get(field):
			settings.set(field, settings.meta.get_field(field).default)
	settings.flags.ignore_permissions = True
	settings.save()
