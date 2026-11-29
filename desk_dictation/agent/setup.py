import os

import frappe


def enable():
	"""Turn the assistant on with the token in the RUNNER_TOKEN environment variable (see dev/runner.sh)."""
	settings = frappe.get_doc("Dictation Settings")
	settings.assistant_enabled = 1
	settings.runner_token = os.environ["RUNNER_TOKEN"]
	settings.save()
