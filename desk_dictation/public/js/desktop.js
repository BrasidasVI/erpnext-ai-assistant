(() => {
	async function choose_room(tile) {
		tile.disabled = true;
		try {
			const { message } = await frappe.call({ method: "desk_dictation.rooms.questions.get_all", type: "GET" });
			if (!message.templates.length) return frappe.show_alert(__("There are no room templates available"));

			const dialog = new frappe.ui.Dialog({
				title: __("Room Checklists"),
				fields: [{
					label: __("Room type"), fieldname: "template", fieldtype: "Select", reqd: 1,
					options: ["", ...message.templates.map(({ name, title }) => ({ value: name, label: title }))],
				}],
				primary_action_label: __("Open checklist"),
				async primary_action({ template }) {
					dialog.disable_primary_action();
					try {
						await window.desk_dictation.open_room_form(template);
						dialog.hide();
					} catch (error) {
						frappe.show_alert(error.message);
					} finally {
						dialog.enable_primary_action();
					}
				},
			});
			dialog.disable_primary_action();
			dialog.$wrapper.one("shown.bs.modal", () => dialog.enable_primary_action());
			dialog.show();
		} catch {
			frappe.show_alert(__("The room templates could not be loaded"));
		} finally {
			tile.disabled = false;
		}
	}

	function add_shortcut(desktop) {
		const grid = desktop?.wrapper?.[0]?.querySelector(".icons");
		if (!grid || grid.querySelector(".dd-room-checklists")) return;

		const tile = document.createElement("button");
		tile.type = "button";
		tile.className = "desktop-icon dd-room-checklists";
		tile.innerHTML = `<span class="icon-container" aria-hidden="true">${frappe.utils.icon("clipboard-list", "lg")}</span>
			<span class="icon-caption"><span class="icon-title"></span></span>`;
		tile.querySelector(".icon-title").textContent = __("Room Checklists");
		tile.addEventListener("click", () => choose_room(tile));
		grid.append(tile);
	}

	$(document).on("desktop_screen.desk_dictation", (_event, { desktop }) => add_shortcut(desktop));
	add_shortcut(frappe.pages?.desktop?.desktop_page);
})();
