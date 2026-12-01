frappe.pages["ew-field-dashboard"].on_page_show = async wrapper => {
	const page = wrapper.ew_page ||= frappe.ui.make_app_page({parent:wrapper,title:__("Field Operations"),single_column:true});
	const body = $(page.body).empty().addClass("p-3");
	page.set_primary_action(__("Start site visit"),()=>frappe.new_doc("EW Site Visit"));
	page.add_inner_button(__("Add room"),()=>frappe.new_doc("EW Field Checklist"));
	if (frappe.model.can_read("Project")) {
		page.add_inner_button(__("Project walkthroughs"), () => frappe.prompt([
			{fieldname:"project",label:__("Project"),fieldtype:"Link",options:"Project",reqd:1}
		], v => frappe.set_route("List","EW Field Checklist", {project:v.project}), __("View project walkthroughs")));
	}
	function list(title,type,filters,fields) {
		const block = $("<section>").addClass("mb-4").appendTo(body);
		$("<h3>").text(__(title)).appendTo(block);
		$("<button>").addClass("btn btn-default").text(__("View all")).on("click",()=>frappe.set_route("List",type,filters)).appendTo(block);
		return frappe.db.get_list(type,{fields,filters,limit:8,order_by:"modified desc"}).then(rows=>{
			for (const row of rows) $("<a>").addClass("d-block py-3").text(row[fields[1]] || row.name).attr("href",frappe.utils.get_form_link(type,row.name)).appendTo(block);
			if (!rows.length) $("<p>").text(__("No records")).appendTo(block);
		});
	}
	const c="EW Field Checklist", fields=["name","room_name"];
	await Promise.all([
		list("Recent site visits","EW Site Visit",{},["name","title"]),
		list("Incomplete forms",c,{status:["in",["Not Started","In Progress","Requires Follow-up"]]},fields),
		list("Completed checklists",c,{status:["in",["Completed","Reviewed"]]},fields),
		list("Outstanding items",c,{open_items:["is","set"]},["name","open_items"]),
		list("Requires follow-up",c,{status:"Requires Follow-up"},fields),
		list("Awaiting review",c,{status:"Completed"},fields),
		list("Available templates","EW Checklist Template",{state:"Active"},["name","title"]),
		...(frappe.model.can_read("Project") ? [list("Active projects","Project",{status:"Open"},["name","project_name"])] : [])
	]);
};
