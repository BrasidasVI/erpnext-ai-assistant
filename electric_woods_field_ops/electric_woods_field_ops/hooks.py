app_name = "electric_woods_field_ops"
app_title = "Electric Woods Field Operations"
app_description = "Private renovation walkthroughs and checklist packages"
app_publisher = "Electric Woods"
app_email = "field-ops@example.invalid"
app_license = "gpl-3.0"
required_apps = ["erpnext"]
after_install = "electric_woods_field_ops.setup.install"
doc_events = {"File": {"before_insert": "electric_woods_field_ops.files.guard", "validate": "electric_woods_field_ops.files.guard", "on_trash": "electric_woods_field_ops.files.guard"}}
add_to_apps_screen = [{
	"name": app_name,
	"title": app_title,
	"logo": "/assets/electric_woods_field_ops/field-operations-logo.png",
	"route": "/desk/ew-field-dashboard",
	"has_permission": "electric_woods_field_ops.setup.can_open",
}]

after_migrate = "electric_woods_field_ops.setup.backfill_measurement_ids"
