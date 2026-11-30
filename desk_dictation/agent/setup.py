import os

import frappe


def enable():
	"""Turn the assistant on with the token in the RUNNER_TOKEN environment variable (see dev/runner.sh)."""
	settings = frappe.get_doc("Dictation Settings")
	settings.assistant_enabled = 1
	settings.runner_token = os.environ["RUNNER_TOKEN"]
	settings.save()


def after_install():
	"""Sign-in opens My Tasks, unless this site already opens another app."""
	if not frappe.db.get_single_value("System Settings", "default_app"):
		frappe.db.set_single_value("System Settings", "default_app", "desk_dictation")


def before_uninstall():
	if frappe.db.get_single_value("System Settings", "default_app") == "desk_dictation":
		frappe.db.set_single_value("System Settings", "default_app", "")
