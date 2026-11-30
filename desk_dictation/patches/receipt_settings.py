import frappe


def execute():
	frappe.db.set_single_value("Dictation Settings", "receipts_expense", 1)
	if not frappe.db.get_single_value("Dictation Settings", "serpapi_limit"):
		frappe.db.set_single_value("Dictation Settings", "serpapi_limit", 250)
