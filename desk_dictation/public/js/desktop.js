(() => {
	function add_shortcut(desktop) {
		const grid = desktop?.wrapper?.[0]?.querySelector(".icons");
		if (!grid || grid.querySelector(".dd-room-checklists")) return;

		const tile = document.createElement("button");
		tile.type = "button";
		tile.className = "desktop-icon dd-room-checklists";
		tile.innerHTML = `<span class="icon-container" aria-hidden="true">${frappe.utils.icon("clipboard-list", "lg")}</span>
			<span class="icon-caption"><span class="icon-title"></span></span>`;
		tile.querySelector(".icon-title").textContent = __("Room Checklists");
		tile.addEventListener("click", () => window.desk_dictation.estimate());
		grid.append(tile);
	}

	$(document).on("desktop_screen.desk_dictation", (_event, { desktop }) => add_shortcut(desktop));
	add_shortcut(frappe.pages?.desktop?.desktop_page);
})();
