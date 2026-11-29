import frappe
from frappe.utils import getdate


def make_company():
	"""Run ERPNext's setup wizard with made-up values."""
	from frappe.desk.page.setup_wizard.setup_wizard import setup_complete

	year = getdate().year
	setup_complete(
		{
			"currency": "CAD", "full_name": "Test User", "company_name": "Test Company", "company_abbr": "TC",
			"timezone": "America/Edmonton", "country": "Canada", "language": "English",
			"fy_start_date": f"{year}-01-01", "fy_end_date": f"{year}-12-31",
			"chart_of_accounts": "Standard", "domains": ["Services"], "email": "setup@example.com",
		}
	)
	frappe.db.commit()
	print("company:", frappe.get_all("Company", pluck="name"))
