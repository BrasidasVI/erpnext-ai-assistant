// Fill in or review one room before it joins an estimate. Edits save as you go.
frappe.pages["room-review"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Review Room"), single_column: true });
	wrapper.room_review = new RoomReview(page);
};

frappe.pages["room-review"].on_page_show = function (wrapper) {
	wrapper.room_review.open(frappe.get_route()[1]);
};

frappe.pages["room-review"].on_page_hide = function (wrapper) {
	wrapper.room_review.leave();
};

class RoomReview {
	constructor(page) {
		this.page = page;
		this.body = $('<div class="room-review"></div>').appendTo(page.body);
		this.saving = Promise.resolve();
		this.filter = "all";
	}

	// --- load and save ------------------------------------------------------
	async open(name) {
		this.leave();
		if (!name) return frappe.set_route("my-tasks");
		this.name = name;
		this.filter = "all";
		this.body.empty();
		try {
			this.show(await this.call("get", {}, "GET"));
		} catch {
			this.room = null;
			this.body.html(frappe.ui.alert.html({ title: __("This room is not available"), theme: "yellow" }));
			this.page.clear_actions();
		}
	}

	leave() {
		clearTimeout(this.poll);
		if (this.timer) this.flush();
		this.name = null;
	}

	call(method, args, type = "POST") {
		return frappe
			.call({ method: `desk_dictation.rooms.room.${method}`, type, args: { name: this.name, ...args } })
			.then((r) => r.message);
	}

	changed() {
		if (!this.room || this.room.status !== "Open" || this.room.busy) return;
		this.page.set_indicator(__("Saving"), "orange");
		clearTimeout(this.timer);
		this.timer = setTimeout(() => this.flush(), 700);
	}

	// Saves run one after another, so each one sends the latest revision.
	flush() {
		clearTimeout(this.timer);
		this.timer = null;
		const name = this.name;
		const values = JSON.stringify(this.values());
		const edits = (this.edits = (this.edits || 0) + 1);
		this.saving = this.saving
			.then(() => frappe.call({
				method: "desk_dictation.rooms.room.save",
				type: "POST",
				args: { name, revision: this.room.revision, values },
			}))
			.then(({ message }) => {
				if (this.name !== name) return;
				this.room = message;
				// Do not change a field under someone who is still typing.
				if (edits === this.edits && !this.timer) this.refresh();
			})
			.catch(() => this.name === name && this.open(name));
		return this.saving;
	}

	values() {
		const answers = {};
		for (const [id, row] of Object.entries(this.rows)) answers[id] = { answer: row.input.val(), state: row.state };
		return { title: this.body.find(".room-review__title").val(), notes: this.body.find(".room-review__notes").val(), answers };
	}

	async settle() {
		if (this.timer) this.flush();
		await this.saving;
	}

	// --- drawing ------------------------------------------------------------
	show(room) {
		this.room = room;
		this.rows = {};
		this.body.html(`
			<div class="room-review__side">
				<div class="room-review__notices"></div>
				<div class="frappe-card">
					<div class="room-review__heading">${__("What you said")}</div>
					<div class="room-review__text"></div>
				</div>
				<div class="frappe-card">
					<div class="room-review__heading">${__("Photos")}</div>
					<div class="dd-photo-group"></div>
				</div>
			</div>
			<div class="room-review__main">
				<div class="room-review__filter" role="group" aria-label="${__("Show")}"></div>
				<div class="frappe-card room-review__card">
					<label class="room-review__row"><span class="room-review__label">${__("Room name")}</span>
						<input class="form-control room-review__title" maxlength="140"></label>
					<label class="room-review__row"><span class="room-review__label">${__("Notes")}</span>
						<textarea class="form-control room-review__notes" rows="1"></textarea></label>
				</div>
				<div class="room-review__sections room-review__main"></div>
			</div>`);
		this.body.find(".room-review__text").text(room.said || "").parent().toggle(Boolean(room.said));
		this.body.find(".room-review__title").val(room.title).on("input", () => this.changed());
		this.body.find(".room-review__notes").val(room.notes || "").on("input", () => this.changed());
		let section = null;
		let card = null;
		for (const answer of room.answers) {
			if (answer.section !== section) {
				section = answer.section;
				card = $('<section class="frappe-card room-review__card"><h2 class="room-review__heading"></h2></section>')
					.appendTo(this.body.find(".room-review__sections"));
				card.find(".room-review__heading").text(section);
			}
			this.make_row(answer, card);
		}
		const locked = room.busy || room.status !== "Open";
		window.__dd_photos.strip({
			box: this.body.find(".dd-photo-group")[0], doctype: "Room Walkthrough", name: room.name, photos: room.photos,
			locked: room.status !== "Open", on_change: (photos) => (this.room.photos = photos),
		});
		this.body.find(".room-review__sections, .frappe-card.room-review__card").prop("inert", locked);
		this.body.find(".room-review__sections").toggleClass("room-review__locked", Boolean(room.busy));
		this.make_actions();
		this.refresh();
		if (room.busy) this.wait();
	}

	make_row(answer, card) {
		const id = `room-${answer.id}`;
		const node = $(`<div class="room-review__row"><label class="room-review__label" for="${id}"><span></span></label>
			<div class="room-review__answer"><textarea class="form-control" rows="1" id="${id}"></textarea></div>
			<div class="room-review__states"></div></div>`).appendTo(card);
		node.find("label span").text(answer.label);
		const row = { node, input: node.find("textarea"), state: answer.state, answer };
		row.input.on("input", () => {
			this.mark(row);
			this.changed();
		});
		if (answer.choices.length) {
			row.choices = $('<select class="form-control room-review__choices"></select>')
				.attr("aria-label", __("Choose an option for {0}", [answer.label]))
				.appendTo(node.find(".room-review__answer"));
			$("<option>").val("").text(__("Choose an option")).prop("disabled", true).appendTo(row.choices);
			for (const choice of answer.choices) $("<option>").val(choice).text(choice).appendTo(row.choices);
			row.choices.on("change", () => row.input.val(row.choices.val()).trigger("input"));
		}
		row.buttons = {};
		for (const [state, label] of [["verify", __("To verify")], ["na", __("N/A")]]) {
			row.buttons[state] = frappe.ui.button({ label, size: "sm", variant: "ghost", onclick: () => {
				row.state = row.state === state ? "" : state;
				this.mark(row);
				this.changed();
			} }).appendTo(node.find(".room-review__states"));
		}
		this.rows[answer.id] = row;
	}

	// Badges and buttons of one row.
	mark(row) {
		const { node, answer } = row;
		row.choices?.val(answer.choices.includes(row.input.val()) ? row.input.val() : "");
		for (const [state, button] of Object.entries(row.buttons)) {
			const on = row.state === state;
			$(button).attr({ "aria-pressed": String(on), "data-variant": on ? "subtle" : "ghost", "data-theme": on && state === "verify" ? "amber" : null });
		}
		node.toggleClass("room-review__na", row.state === "na");
		const label = node.find(".room-review__label");
		label.find(".es-badge").remove();
		const unchanged = row.input.val() === answer.answer;
		if (answer.source === "rule" && unchanged) label.append(frappe.ui.badge.html({ label: __("Your rule"), theme: "blue" }));
		if (answer.check && unchanged) label.append(frappe.ui.badge.html({ label: __("Check number"), theme: "amber" }));
		if (this.room.conflicts.some((c) => c.id === answer.id)) label.append(frappe.ui.badge.html({ label: __("Check rule"), theme: "amber" }));
		node.toggleClass("room-review__changed", this.room.changed.includes(answer.id));
		this.counts();
	}

	counts() {
		const rows = Object.values(this.rows);
		const count = {
			all: rows.length,
			blank: rows.filter((r) => !r.input.val().trim() && !r.state).length,
			verify: rows.filter((r) => r.state === "verify").length,
		};
		const key = JSON.stringify([count, this.filter]);
		if (key === this.last_counts && this.body.find(".room-review__filter").children().length) return;
		this.last_counts = key;
		const box = this.body.find(".room-review__filter").empty();
		for (const [name, label] of [["all", __("All topics")], ["blank", __("Not mentioned")], ["verify", __("To verify")]]) {
			frappe.ui.button({ label: `${label} (${count[name]})`, size: "sm", variant: this.filter === name ? "solid" : "subtle", onclick: () => {
				this.filter = name;
				this.apply_filter();
				this.counts();
			} }).attr("aria-pressed", String(this.filter === name)).appendTo(box);
		}
	}

	// Chosen rows stay put while they are being filled in.
	apply_filter() {
		for (const row of Object.values(this.rows)) {
			const blank = !row.input.val().trim() && !row.state;
			const show = this.filter === "all" || (this.filter === "blank" ? blank : row.state === "verify");
			row.node.prop("hidden", !show);
		}
		this.body.find(".room-review__sections > .room-review__card").each((_i, card) => {
			$(card).prop("hidden", !$(card).find(".room-review__row:not([hidden])").length);
		});
	}

	// What the server sent, without redrawing.
	refresh() {
		const { room } = this;
		this.page.set_title(room.title);
		if (room.status === "Open") this.page.set_indicator(__("Draft"), "gray");
		else this.page.set_indicator(__(room.status), room.status === "Confirmed" ? "green" : "gray");
		for (const answer of room.answers) {
			const row = this.rows[answer.id];
			row.answer = answer;
			row.state = answer.state;
			if (row.input.val().trim() !== answer.answer) row.input.val(answer.answer);
		}
		for (const row of Object.values(this.rows)) this.mark(row);
		this.make_notices();
	}

	make_notices() {
		const { room } = this;
		const box = this.body.find(".room-review__notices").empty();
		const add = (opts) => frappe.ui.alert(opts).appendTo(box);
		if (room.status !== "Open") return;
		if (room.busy) return add({ title: __("Filling in the room…"), theme: "blue" });
		if (room.task?.status === "Failed") {
			add({
				title: __("Not filled in"), description: room.task.error, theme: "red",
				primary_action: { label: __("Try again"), onclick: () => this.retry() },
			});
		}
		if (room.can_undo) {
			add({
				title: __("{0} topic(s) changed from what you said", [room.changed.length]), theme: "blue",
				primary_action: { label: __("Undo"), onclick: async () => {
					await this.settle();
					this.show(await this.call("undo", { revision: this.room.revision }));
				} },
			});
		}
		for (const conflict of room.conflicts) {
			add({
				title: conflict.answer
					? __("{0} is {1}, with {2}", [conflict.label, conflict.answer, conflict.because])
					: __("{0} is blank, with {1}", [conflict.label, conflict.because]),
				description: conflict.rule,
				theme: "yellow",
			});
		}
	}

	make_actions() {
		const { page, room } = this;
		page.clear_actions();
		page.clear_menu();
		if (room.status === "Confirmed" && room.quote_draft) {
			page.set_primary_action(__("Open estimate"), () => frappe.set_route("quote-review", room.quote_draft));
		}
		if (room.status !== "Open") return;
		page.set_primary_action(__("Confirm room"), () => this.confirm());
		if (!room.busy) page.set_secondary_action(__("Dictate answers"), () => window.desk_dictation.dictate_room(room));
		page.add_menu_item(__("Discard"), () =>
			frappe.confirm(__("Discard this room?") + (this.room.photos.length ? " " + __("{0} photo(s) will be deleted and cannot be recovered.", [this.room.photos.length]) : ""), async () => {
				await this.settle();
				await this.call("discard");
				frappe.set_route("my-tasks");
			})
		);
	}

	// --- actions ------------------------------------------------------------
	async retry() {
		await frappe.call({ method: "desk_dictation.api.retry", type: "POST", args: { task: this.room.task.name } });
		this.open(this.name);
	}

	async confirm() {
		if (this.confirming || this.room.busy) return;
		this.confirming = true;
		try {
			await this.settle();
			const { message: open } = await frappe.call({ method: "desk_dictation.rooms.room.open_estimates", type: "GET" });
			if (open.length) this.choose(open);
			else await this.add_to(null);
		} catch {
			// Frappe has shown the reason.
		} finally {
			this.confirming = false;
		}
	}

	choose(open) {
		const dialog = new frappe.ui.Dialog({ title: __("Add this room to") });
		const pick = (label, name, variant) => frappe.ui
			.button({ label, size: "lg", variant, css_class: "room-review__pick", onclick: () => {
				dialog.hide();
				this.add_to(name).catch(() => {});
			} })
			.appendTo(dialog.body);
		for (const estimate of open) pick([estimate.label, estimate.rooms.join(", ")].filter(Boolean).join(": "), estimate.name);
		pick(__("New estimate"), null, "solid");
		dialog.show();
	}

	async add_to(quote_draft) {
		const { quote_draft: name } = await this.call("confirm", { revision: this.room.revision, quote_draft: quote_draft || "" });
		const dialog = new frappe.ui.Dialog({
			title: __("{0} added to the estimate", [this.room.title]),
			primary_action_label: __("Next room"),
			primary_action: () => {
				dialog.hide();
				window.desk_dictation?.estimate();
			},
			secondary_action_label: __("Review estimate"),
			secondary_action: () => {
				dialog.hide();
				frappe.set_route("quote-review", name);
			},
		});
		dialog.show();
		this.show(await this.call("get", {}, "GET"));
	}

	// Something was dictated while this page is open.
	async before_dictation() {
		await this.settle();
	}

	dictated() {
		this.room.busy = true;
		this.show(this.room);
	}

	wait() {
		clearTimeout(this.poll);
		const name = this.name;
		this.poll = setTimeout(async () => {
			const room = await this.call("get", {}, "GET").catch(() => null);
			if (this.name !== name) return;
			if (room && !room.busy) this.show(room);
			else this.wait();
		}, 1500);
	}
}
