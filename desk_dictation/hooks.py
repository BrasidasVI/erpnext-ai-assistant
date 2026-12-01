from pathlib import Path

app_name = "desk_dictation"
app_title = "AI Assistant"
app_publisher = "Desk Dictation contributors"
app_description = "Voice and AI assistant for ERPNext"
app_license = "gpl-3.0"
required_apps = ["erpnext"]

_public = Path(__file__).parent / "public"


def _asset(path: str) -> str:
	# The file time changes the URL, so browsers and Cloudflare fetch an edited file.
	# Frappe caches hooks: run dev/reload.sh after an edit.
	return f"/assets/desk_dictation/{path}?v={int((_public / path).stat().st_mtime)}"


app_include_js = [
	_asset(f"js/{name}.js")
	for name in ("files", "changes", "photos", "my_tasks", "recorder", "estimate", "desk_dictation", "desktop")
]
app_include_css = [_asset("css/desk_dictation.css"), _asset("css/my_tasks.css")]

doctype_js = {
	"Quotation": ["public/js/quotation.js", "public/js/form_photos.js"],
	**{doctype: "public/js/form_photos.js" for doctype in ("Lead", "Opportunity", "Customer", "Project")},
}
doc_events = {
	"File": {"after_insert": "desk_dictation.documents.on_file", "on_trash": "desk_dictation.documents.on_file"},
	"Quotation": {
		"before_submit": "desk_dictation.files.before_submit_quotation",
		"after_insert": "desk_dictation.photos.carry_over",
	},
	"Opportunity": {"after_insert": "desk_dictation.photos.carry_over"},
	"Customer": {"after_insert": "desk_dictation.photos.carry_over"},
}
add_to_apps_screen = [
	{
		"name": app_name,
		"logo": "/assets/desk_dictation/images/assistant.svg",
		"title": app_title,
		"route": "/desk/my-tasks",
		"sequence_id": 2,
	}
]

after_install = "desk_dictation.agent.setup.after_install"
before_uninstall = "desk_dictation.agent.setup.before_uninstall"

# Once a day, and every five minutes for receipts that were emailed.
scheduler_events = {
	"daily": ["desk_dictation.retention.clear_finished", "desk_dictation.documents.catch_up"],
	"cron": {"*/5 * * * *": ["desk_dictation.receipts.pick_up"]},
}
