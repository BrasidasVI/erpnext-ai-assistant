// Review a dictated lead or quote before anything is created. Edits save as you go.
frappe.pages["quote-review"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({ parent: wrapper, title: __("Review Quote"), single_column: true });
	wrapper.quote_review = new QuoteReview(page);
};

frappe.pages["quote-review"].on_page_show = function (wrapper) {
	wrapper.quote_review.open(frappe.get_route()[1]);
};

frappe.pages["quote-review"].on_page_hide = function (wrapper) {
	wrapper.quote_review.leave();
};

const DRAFT_API = "desk_dictation.quotes.draft.";
const EXISTING = "Estimate for existing client";

class QuoteReview {
	constructor(page) {
		this.page = page;
		this.body = $('<div class="quote-review"></div>').appendTo(page.body);
		this.saving = Promise.resolve();
	}

	// --- load and save ------------------------------------------------------
	async open(name) {
		this.leave();
		if (!name) return frappe.set_route("my-tasks");
		this.name = name;
		this.body.empty();
		try {
			this.show(await this.call("get", {}, "GET"));
		} catch {
			this.body.html(frappe.ui.alert.html({ title: __("This draft is not available"), theme: "yellow" }));
			this.page.clear_actions();
		}
	}

	leave() {
		clearTimeout(this.poll);
		clearTimeout(this.price_poll);
		clearTimeout(this.price_timer);
		if (this.timer) this.flush();
		this.name = null;
	}

	call(method, args, type = "POST") {
		return frappe
			.call({ method: DRAFT_API + method, type, args: { name: this.name, ...args } })
			.then((r) => r.message);
	}

	changed() {
		if (this.loading || !this.draft || this.draft.status !== "Open") return;
		this.page.set_indicator(__("Saving"), "orange");
		clearTimeout(this.timer);
		this.timer = setTimeout(() => this.flush(), 700);
		// Prices are looked up without being asked for, once typing has stopped.
		clearTimeout(this.price_timer);
		this.price_timer = setTimeout(() => this.find_new(), 12000);
	}

	async find_new() {
		const name = this.name;
		if (!name || !this.draft || this.draft.status !== "Open" || this.draft.searching) return;
		await this.settle();
		const { message } = await frappe.call({ method: "desk_dictation.quotes.research.find_new", type: "POST", args: { name } }).catch(() => ({}));
		if (this.name !== name || !message?.started) return;
		this.draft.searching = true;
		this.make_notices();
		this.wait_for_prices();
	}

	// Saves run one after another, so each one sends the latest revision.
	flush() {
		clearTimeout(this.timer);
		this.timer = null;
		const name = this.name;
		const values = this.values();
		const edits = (this.edits = (this.edits || 0) + 1);
		this.saving = this.saving
			.then(() => frappe.call({
				method: DRAFT_API + "save",
				type: "POST",
				args: { name, revision: this.draft.revision, values: JSON.stringify(values) },
			}))
			.then(({ message }) => {
				if (this.name !== name) return;
				this.draft = message;
				// Do not redraw under someone who is still typing.
				if (edits === this.edits && !this.timer) this.refresh_prices();
			})
			.catch(() => this.name === name && this.open(name));
		return this.saving;
	}

	values() {
		const lines = this.lines.map(({ id, group, rate_typed }) => {
			const get = (field) => group.get_value(field);
			const typed = rate_typed();
			return {
				id,
				description: get("description"),
				item: get("item"),
				qty: get("qty") || null,
				uom: get("uom"),
				rate: typed ? get("rate") : null,
				manual_rate: typed ? 1 : 0,
			};
		});
		const party = this.contact.get_value("party") || null;
		const values = { outcome: this.contact.get_value("outcome"), lines };
		if (party !== this.draft.party) Object.assign(values, { party, party_type: this.contact.get_value("party_type") });
		for (const field of ["contact_name", "phone", "email", "address", "city", "state", "pincode", "notes"]) {
			values[field] = this.contact.get_value(field);
		}
		return values;
	}

	// --- drawing ------------------------------------------------------------
	show(draft) {
		this.draft = draft;
		this.loading = true;
		this.lines = [];
		this.body.html(`
			<div class="quote-review__side">
				<div class="frappe-card quote-review__said">
					<div class="quote-review__heading">${__("What you said")}</div>
					<div class="quote-review__text"></div>
				</div>
				<div class="quote-review__notices"></div>
				<div class="frappe-card">
					<div class="quote-review__heading">${__("Photos")}</div>
					<div class="dd-photo-group"></div>
				</div>
			</div>
			<div class="quote-review__main">
				<div class="frappe-card quote-review__contact"></div>
				<div class="quote-review__lines"></div>
				<div class="quote-review__total"></div>
			</div>`);
		this.body.find(".quote-review__text").text(draft.text || "").parent().toggle(Boolean(draft.text));
		this.make_photos();
		this.make_contact();
		draft.lines.forEach((line) => this.make_line(line));
		this.make_notices();
		this.make_actions();
		this.toggle();
		this.refresh_prices();
		// Control values settle over the next ticks; those are not user edits.
		setTimeout(() => (this.loading = false), 300);
		if (draft.busy) this.wait_for_edit();
		if (draft.searching) this.wait_for_prices();
	}

	photo_warning() {
		const { photos, room_photos } = this.draft;
		const count = photos.length + room_photos.reduce((sum, room) => sum + room.photos.length, 0);
		return count ? " " + __("{0} photo(s) will be deleted and cannot be recovered.", [count]) : "";
	}

	make_photos() {
		const { draft } = this;
		const box = this.body.find(".dd-photo-group");
		for (const room of draft.room_photos) {
			$('<div class="quote-review__heading"></div>').text(room.title).insertBefore(box);
			const node = $("<div class='dd-photo-group'></div>").insertBefore(box)[0];
			window.__dd_photos.strip({ box: node, photos: room.photos, locked: true });
		}
		if (draft.room_photos.length) $('<div class="quote-review__heading"></div>').text(__("Other photos")).insertBefore(box);
		window.__dd_photos.strip({
			box: box[0], doctype: "Quote Draft", name: draft.name, photos: draft.photos, locked: draft.status !== "Open",
			on_change: (photos) => (this.draft.photos = photos),
		});
	}

	make_contact() {
		const { draft } = this;
		const change = () => {
			this.toggle();
			this.changed();
		};
		this.contact = new frappe.ui.FieldGroup({
			parent: this.body.find(".quote-review__contact"),
			fields: [
				{ fieldname: "outcome", label: __("Create"), fieldtype: "Select", change,
					options: [
						{ value: "Lead only", label: __("Lead only") },
						{ value: "Lead and estimate", label: __("Lead and estimate") },
						{ value: EXISTING, label: __("Estimate for existing client") },
					] },
				{ fieldname: "party_type", label: __("Client Type"), fieldtype: "Select", options: ["Customer", "Lead"], change },
				{ fieldname: "party", label: __("Client"), fieldtype: "Dynamic Link", change,
					get_options: () => this.contact?.get_value("party_type") || "Customer" },
				{ fieldtype: "Column Break" },
				{ fieldname: "contact_name", label: __("Name"), fieldtype: "Data", change },
				{ fieldname: "phone", label: __("Phone"), fieldtype: "Data", change },
				{ fieldname: "email", label: __("Email"), fieldtype: "Data", change },
				{ fieldtype: "Section Break" },
				{ fieldname: "address", label: __("Street Address"), fieldtype: "Small Text", max_height: "60px", change },
				{ fieldname: "notes", label: __("Notes"), fieldtype: "Small Text", max_height: "96px", change },
				{ fieldtype: "Column Break" },
				{ fieldname: "city", label: __("City"), fieldtype: "Data", change },
				{ fieldname: "state", label: __("Province"), fieldtype: "Data", change },
				{ fieldname: "pincode", label: __("Postal Code"), fieldtype: "Data", change },
			],
		});
		this.contact.make();
		this.contact.set_values({
			outcome: draft.outcome,
			party_type: draft.party_type || "Customer",
			party: draft.party,
			contact_name: draft.contact_name,
			phone: draft.phone,
			email: draft.email,
			address: draft.address,
			city: draft.city,
			state: draft.state,
			pincode: draft.pincode,
			notes: draft.notes,
		});
		for (const field of draft.changed) this.contact.get_field(field)?.$wrapper.addClass("quote-review__changed");
	}

	make_line(line) {
		const card = $(`<div class="frappe-card quote-review__line">
			<div class="quote-review__line-head"><span class="quote-review__heading"></span></div>
			<div class="quote-review__fields"></div><div class="quote-review__flags"></div></div>`)
			.appendTo(this.body.find(".quote-review__lines"));
		const entry = { id: line.id, card, shown_rate: line.rate, manual: Boolean(line.manual_rate) };
		const change = () => {
			this.refresh_total();
			this.changed();
		};
		const group = new frappe.ui.FieldGroup({
			parent: card.find(".quote-review__fields"),
			fields: [
				{ fieldname: "description", label: __("Description"), fieldtype: "Small Text", max_height: "72px", change },
				{ fieldtype: "Section Break" },
				{ fieldname: "item", label: __("Item"), fieldtype: "Link", options: "Item", change },
				{ fieldtype: "Column Break" },
				{ fieldname: "qty", label: __("Quantity"), fieldtype: "Float", change },
				{ fieldname: "uom", label: __("Unit"), fieldtype: "Link", options: "UOM", change },
				{ fieldtype: "Column Break" },
				{ fieldname: "rate", label: __("Price"), fieldtype: "Currency", options: this.draft.currency, change: () => {
					if (!this.loading && !entry.filling) {
						// Clearing the price goes back to the price list.
						entry.manual = Boolean(group.get_value("rate"));
					}
					change();
				} },
			],
		});
		group.make();
		entry.filling = true;
		group.set_values({ description: line.description, item: line.item, qty: line.qty, uom: line.uom, rate: line.rate });
		setTimeout(() => (entry.filling = false), 300);
		entry.group = group;
		entry.rate_typed = () => entry.manual;
		frappe.ui
			.button({ icon: "trash-2", variant: "ghost", tooltip: __("Remove line"), onclick: () => {
				card.remove();
				this.lines = this.lines.filter((other) => other !== entry);
				this.number_lines();
				change();
			} })
			.appendTo(card.find(".quote-review__line-head"));
		for (const path of this.draft.changed) {
			const [id, field] = path.split(".");
			if (id !== line.id) continue;
			(field ? group.get_field(field).$wrapper : card).addClass("quote-review__changed");
		}
		this.lines.push(entry);
		this.number_lines();
		return entry;
	}

	number_lines() {
		this.lines.forEach((line, i) => line.card.find(".quote-review__heading").text(__("Line {0}", [i + 1])));
	}

	make_notices() {
		const { draft } = this;
		const box = this.body.find(".quote-review__notices").empty();
		const add = (opts) => frappe.ui.alert(opts).appendTo(box);
		if (draft.status !== "Open") {
			add({ title: draft.status === "Confirmed" ? __("Confirmed") : __("Discarded"), theme: "green" });
			return;
		}
		const scope = draft.edit?.kind === "Scope";
		if (draft.busy) add({ title: scope ? __("Adding lines for the room…") : __("Working on your change…"), theme: "blue" });
		else if (draft.edit?.status === "Failed") {
			add({
				title: scope ? __("The room's lines were not added") : __("Your change was not made"),
				description: draft.edit.error,
				theme: "red",
				primary_action: scope ? { label: __("Try again"), onclick: () => this.retry_lines() } : undefined,
			});
		}
		else if (draft.edit?.status === "Needs Input") {
			add({
				title: draft.edit.question,
				theme: "yellow",
				primary_action: { label: __("Answer"), onclick: () => window.desk_dictation?.answer(draft.edit) },
			});
		}
		if (draft.changed.length) {
			add({
				title: __("{0} change(s) made from what you said", [draft.changed.length]),
				theme: "blue",
				primary_action: { label: __("Undo"), onclick: () => this.undo() },
			});
		}
		if (draft.outcome === EXISTING && draft.party && !draft.party_confirmed) {
			add({
				title: __("Is this the right client?"),
				description: draft.party_title,
				theme: "yellow",
				primary_action: { label: __("Yes"), onclick: () => this.set_party(draft.party_type, draft.party) },
				secondary_action: { label: __("No"), onclick: () => this.set_party(null, null) },
			});
		}
		const offers = Object.keys(draft.offers).filter((id) => draft.offers[id].open);
		if (draft.searching) add({ title: __("Looking up prices…"), description: __("You can keep working."), theme: "blue" });
		else if (draft.log_task) add({ title: __("Price search finished"), description: draft.log_summary, theme: "gray", primary_action: { label: __("Details"), onclick: () => new window.__dd_my_tasks.MyTasks(document.createElement("div")).show_log({ name: draft.log_task, summary: draft.log_summary }) } });
		if (draft.searches_left != null && draft.searches_left < 25) add({ title: __("{0} product searches left this month", [draft.searches_left]), description: draft.searches_left ? "" : __("Prices come from saved ones and the web until next month."), theme: "yellow" });
		if (draft.failed) add({ title: __("Prices were not found"), description: draft.failed, theme: "red", primary_action: { label: __("Try again"), onclick: () => this.find_prices() } });
		if (offers.length) {
			add({
				title: __("{0} material cost(s) found", [offers.length]),
				description: __("What the store charges. You decide what the client pays."),
				theme: "blue",
				primary_action: { label: __("Use all at cost"), onclick: () => this.use_found(offers, 0) },
				secondary_action: { label: __("Add markup"), onclick: () => this.ask_markup(offers) },
			});
		}
		const unpriced = draft.outcome === "Lead only" ? 0 : draft.lines.filter((l) => l.rate == null).length;
		if (unpriced || draft.open_items.length) {
			const why = [
				unpriced && __("{0} line(s) without a price", [unpriced]),
				draft.open_items.length && __("To verify: {0}", [draft.open_items.join("; ")]),
			];
			add({
				title: __("Not a firm price yet"), description: why.filter(Boolean).join(". "), theme: "yellow",
				primary_action: unpriced && !draft.searching ? { label: __("Find prices"), onclick: () => this.find_prices() } : undefined,
			});
		}
		if (draft.address && !draft.city) {
			add({ title: __("Add the city to save this address"), description: __("Without it, the address is kept as a comment."), theme: "yellow" });
		}
		if (draft.missing.length) {
			add({ title: __("Not in what you said"), description: draft.missing.join(", "), theme: "yellow" });
		}
	}

	make_actions() {
		const { page, draft } = this;
		page.clear_actions();
		page.clear_menu();
		page.set_title([draft.updates, draft.party_title || draft.contact_name || __("Review Quote")].filter(Boolean).join(": "));
		if (draft.status !== "Open") {
			page.set_indicator(__(draft.status), draft.status === "Confirmed" ? "green" : "gray");
			const target = draft.quotation ? ["Form", "Quotation", draft.quotation] : draft.lead && ["Form", "Lead", draft.lead];
			if (target) page.set_primary_action(__("Open"), () => frappe.set_route(...target));
			return;
		}
		page.set_indicator(__("Draft"), "gray");
		const more = draft.siblings.length > 1;
		page.set_primary_action(more ? __("Confirm & Next") : __("Confirm"), () => this.confirm());
		if (more) page.set_secondary_action(__("Finish all"), () => this.finish());
		for (const room of draft.rooms) page.add_menu_item(room.title, () => frappe.set_route("room-review", room.name));
		page.add_menu_item(__("Add a room"), () => window.desk_dictation?.estimate());
		page.add_menu_item(__("Discard"), () =>
			frappe.confirm(__("Discard this draft? Nothing has been created from it.") + this.photo_warning(), async () => {
				await this.settle();
				this.go((await this.call("discard")).next);
			})
		);
	}

	toggle() {
		const existing = this.contact.get_value("outcome") === EXISTING;
		const quote = this.contact.get_value("outcome") !== "Lead only";
		if (this.draft.updates) {
			for (const field of ["outcome", "party_type", "party", "address", "city", "state", "pincode", "notes"]) this.contact.set_df_property(field, "hidden", 1);
			this.body.find(".quote-review__contact").hide();
		} else for (const field of ["party_type", "party"]) this.contact.set_df_property(field, "hidden", !existing);
		for (const field of ["contact_name", "phone", "email"]) this.contact.set_df_property(field, "hidden", existing);
		this.body.find(".quote-review__lines, .quote-review__total").toggle(quote);
		const locked = this.draft.busy || this.draft.status !== "Open";
		this.body.find(".quote-review__main").prop("inert", locked).toggleClass("quote-review__locked", locked);
	}

	// Prices from the server go in without counting as typing.
	refresh_prices() {
		this.page.set_indicator(__("Draft"), "gray");
		if (this.draft.status !== "Open") this.page.set_indicator(__(this.draft.status), "gray");
		for (const line of this.draft.lines) {
			const entry = this.lines.find((e) => e.id === line.id);
			if (!entry) continue;
			entry.shown_rate = line.rate;
			if (!line.manual_rate && flt(entry.group.get_value("rate")) !== flt(line.rate)) {
				entry.filling = true;
				entry.group.set_value("rate", line.rate);
				setTimeout(() => (entry.filling = false), 300);
			}
			const flags = entry.card.find(".quote-review__flags").empty();
			this.make_offer(entry, line);
			const flag = (label) => flags.append(frappe.ui.badge.html({ label, theme: "amber" }));
			if (!line.qty) flag(__("No quantity"));
			if (!line.item && !line.uom) flag(__("No unit"));
			if (line.rate == null) flag(__("No price"));
		}
		this.make_notices();
		this.refresh_total();
	}

	// What the line's material costs. What the client pays is the user's choice.
	make_offer(entry, line) {
		entry.card.find(".quote-review__offer").remove();
		const offer = this.draft.offers[line.id];
		if (!offer || this.draft.status !== "Open") return;
		const money = (value) => format_currency(value, offer.currency);
		const box = $(`<div class="quote-review__offer"><div class="quote-review__offer-text">
			<div></div><div class="quote-review__offer-detail"></div></div></div>`).appendTo(entry.card);
		const texts = box.find(".quote-review__offer-text > div");
		const unit = offer.unit ? ` (${offer.unit})` : "";
		texts.eq(0).text(`${__("Material cost")} ${money(offer.price)}${unit}: ${offer.product}`);
		const when = frappe.datetime.str_to_user(offer.found_on);
		const bits = [offer.store, __("found {0}", [when]), { "Store page": __("from the store's page"), "Google Shopping": __("from Google Shopping"), "Home Depot": __("from Home Depot's search"), Receipt: __("paid, on a receipt") }[offer.source] || __("from a search result")];
		texts.eq(1).text(bits.join(" · "));
		if (offer.url) $("<a target='_blank' rel='noopener'></a>").attr("href", offer.url).text(__("Open")).appendTo(texts.eq(1).append(" · "));
		if (offer.note) $('<div class="quote-review__offer-detail"></div>').text(offer.note).appendTo(box.find(".quote-review__offer-text"));
		const badge = (label) => box.find(".quote-review__offer-text").append(frappe.ui.badge.html({ label, theme: "amber" }));
		if (!offer.checked) badge(__("Check: not seen in the text that was read"));
		if (!offer.fresh) badge(__("Old price"));
		if (!offer.same_unit) badge(__("Check the unit"));
		if (!offer.open) return;
		frappe.ui.button({ label: __("Use at cost"), size: "sm", onclick: () => this.use_found([line.id], 0) }).appendTo(box);
		frappe.ui.button({ label: __("Add markup"), size: "sm", variant: "ghost", onclick: () => this.ask_markup([line.id]) }).appendTo(box);
	}

	ask_markup(ids) {
		const usual = this.draft.offers[ids[0]].markup || null;
		frappe.prompt({ fieldname: "markup", label: __("Markup (%)"), fieldtype: "Percent", default: usual, reqd: 1 },
			({ markup }) => this.use_found(ids, markup), __("Add markup"), __("Use"));
	}

	async use_found(ids, markup) {
		await this.settle();
		const { message } = await frappe.call({
			method: "desk_dictation.quotes.research.use_found", type: "POST",
			args: { name: this.name, revision: this.draft.revision, lines: JSON.stringify(ids), markup },
		});
		this.show(message);
	}

	async find_prices() {
		await this.settle();
		const { message } = await frappe.call({ method: "desk_dictation.quotes.research.find", type: "POST", args: { name: this.name } });
		this.show(message);
		if (!message.started && !message.searching) frappe.show_alert(__("Nothing left to search for"));
	}

	// Fills in offers without redrawing what is being edited.
	wait_for_prices() {
		clearTimeout(this.price_poll);
		const name = this.name;
		this.price_poll = setTimeout(async () => {
			const { message } = await frappe
				.call({ method: "desk_dictation.quotes.research.progress", type: "GET", args: { name } })
				.catch(() => ({}));
			if (this.name !== name) return;
			if (!message || message.searching) return this.wait_for_prices();
			Object.assign(this.draft, message);
			for (const line of this.draft.lines) {
				const entry = this.lines.find((e) => e.id === line.id);
				if (entry) this.make_offer(entry, line);
			}
			this.make_notices();
		}, 3000);
	}

	refresh_total() {
		const total = this.lines.reduce((sum, { group }) => sum + flt(group.get_value("qty")) * flt(group.get_value("rate")), 0);
		const bar = this.body.find(".quote-review__total").empty();
		if (this.draft.status === "Open") {
			frappe.ui.button({ label: __("Add line"), icon: "plus", onclick: () => {
				this.make_line({ id: frappe.utils.get_random(8), description: "", manual_rate: 0 });
				this.changed();
			} }).appendTo(bar);
		}
		$("<span>").text(`${__("Total before tax")}: ${format_currency(total, this.draft.currency)}`).appendTo(bar);
	}

	// --- actions ------------------------------------------------------------
	async settle() {
		if (this.timer) this.flush();
		await this.saving;
	}

	async set_party(party_type, party) {
		await this.settle();
		const values = { party_type, party };
		if (party) values.outcome = EXISTING;
		this.show(await this.call("save", { revision: this.draft.revision, values: JSON.stringify(values) }));
	}

	async retry_lines() {
		await frappe.call({ method: "desk_dictation.api.retry", type: "POST", args: { task: this.draft.edit.name } });
		this.open(this.name);
	}

	async undo() {
		await this.settle();
		const draft = await this.call("undo", { revision: this.draft.revision });
		this.show(draft);
		if (draft.kept) frappe.show_alert({ message: __("Kept {0} value(s) you changed since", [draft.kept]), indicator: "orange" });
	}

	async confirm(choices = {}) {
		this.choices = choices;
		if (this.confirming) return;
		this.confirming = true;
		try {
			await this.settle();
			const reviewed = Object.fromEntries(this.lines.map((l) => [l.id, l.shown_rate]));
			const { message } = await frappe.call({
				method: "desk_dictation.quotes.confirm.confirm",
				type: "POST",
				freeze: true,
				args: { name: this.name, revision: this.draft.revision, ...choices, reviewed: JSON.stringify(reviewed) },
			});
			this.after_confirm(message);
		} catch {
			// Frappe has shown the reason. Nothing was created.
		} finally {
			this.confirming = false;
		}
	}

	after_confirm(result) {
		const list = (rows) => `<ul>${rows.map((r) => `<li>${frappe.utils.escape_html(r)}</li>`).join("")}</ul>`;
		if (result.status === "incomplete") {
			frappe.msgprint({ title: __("Before you confirm"), message: list(result.problems), indicator: "orange" });
		} else if (result.status === "price_changed") {
			this.show(result.draft);
			const rows = result.changes.map((c) => __("Line {0}: was {1}, now {2}", [
				c.line, format_currency(c.was, this.draft.currency), format_currency(c.now, this.draft.currency),
			]));
			frappe.msgprint({ title: __("Prices changed"), message: list(rows) + __("Check them, then confirm again."), indicator: "orange" });
		} else if (result.status === "unpriced") {
			window.__dd_files.ask_unpriced(result.lines, __("Create anyway")).then((go) => go && this.confirm({ ...this.choices, unpriced_ok: true }));
		} else if (result.status === "possible_client") {
			this.ask_client(result.matches);
		} else {
			const made = [result.lead && __("Lead {0}", [result.lead]), result.quotation && __("draft Quotation {0}", [result.quotation])];
			frappe.show_alert({ message: result.updated ? __("Updated {0}", [result.quotation]) : __("Created {0}", [made.filter(Boolean).join(", ")]), indicator: "green" });
			if (result.next) return this.go(result.next);
			frappe.set_route("Form", ...(result.quotation ? ["Quotation", result.quotation] : ["Lead", result.lead]));
		}
	}

	ask_client(matches) {
		const dialog = new frappe.ui.Dialog({
			title: __("Is this someone you already have?"),
			primary_action_label: __("No, create a new lead"),
			primary_action: () => {
				dialog.hide();
				this.confirm({ ...this.choices, create_anyway: true });
			},
		});
		for (const match of matches) {
			frappe.ui
				.button({
					label: `${match.title} (${__(match.doctype)}, ${match.why})`,
					size: "lg",
					css_class: "quote-review__match",
					onclick: () => {
						dialog.hide();
						this.set_party(match.doctype, match.name);
					},
				})
				.appendTo(dialog.body);
		}
		dialog.show();
	}

	// Leaves unconfirmed drafts where they are.
	async finish() {
		await this.settle();
		frappe.set_route("my-tasks");
	}

	go(next) {
		if (next) frappe.set_route("quote-review", next);
		else frappe.set_route("my-tasks");
	}

	// A change was dictated while this page is open.
	async before_dictation() {
		await this.settle();
	}

	dictated() {
		this.draft.busy = true;
		this.toggle();
		this.make_notices();
		this.wait_for_edit();
	}

	wait_for_edit() {
		clearTimeout(this.poll);
		const name = this.name;
		this.poll = setTimeout(async () => {
			const draft = await this.call("get", {}, "GET").catch(() => null);
			if (this.name !== name) return;
			if (draft && !draft.busy) this.show(draft);
			else this.wait_for_edit();
		}, 1500);
	}
}
