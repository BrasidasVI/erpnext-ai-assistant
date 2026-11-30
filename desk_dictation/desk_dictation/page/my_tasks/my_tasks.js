// The same list as the sheet, as a page with its own address.
frappe.pages["my-tasks"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("My Tasks"), single_column: true });
	page.add_menu_item(__("All tasks"), () => frappe.set_route("List", "Dictation Task"));
	page.set_secondary_action(__("Add receipt"), () => wrapper.my_tasks.add_receipt(), "receipt-text");
	wrapper.my_tasks = new window.__dd_my_tasks.MyTasks(page.body);
};

frappe.pages["my-tasks"].on_page_show = (wrapper) => wrapper.my_tasks.start();

frappe.pages["my-tasks"].on_page_hide = (wrapper) => wrapper.my_tasks.stop();
