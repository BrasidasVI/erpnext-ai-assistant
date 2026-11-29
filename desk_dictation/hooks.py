from pathlib import Path

app_name = "desk_dictation"
app_title = "Desk Dictation"
app_publisher = "Desk Dictation contributors"
app_description = "Dictation box for ERPNext"
app_license = "gpl-3.0"
required_apps = ["erpnext"]

_public = Path(__file__).parent / "public"


def _asset(path: str) -> str:
	# The file time changes the URL, so browsers and Cloudflare fetch an edited file.
	# Frappe caches hooks: run dev/reload.sh after an edit.
	return f"/assets/desk_dictation/{path}?v={int((_public / path).stat().st_mtime)}"


app_include_js = [_asset(f"js/{name}.js") for name in ("files", "recorder", "estimate", "desk_dictation")]
app_include_css = [_asset("css/desk_dictation.css")]

doctype_js = {"Quotation": "public/js/quotation.js"}
doc_events = {"Quotation": {"before_submit": "desk_dictation.files.before_submit_quotation"}}

# Frappe runs this once a day.
scheduler_events = {"daily": ["desk_dictation.retention.clear_finished"]}
