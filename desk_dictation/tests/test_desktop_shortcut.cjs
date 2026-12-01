const assert = require("node:assert/strict");
const fs = require("node:fs");
const { test } = require("node:test");
const vm = require("node:vm");

const script = fs.readFileSync(require.resolve("../public/js/desktop.js"), "utf8");

function make_desktop() {
	const tiles = [];
	const grid = {
		querySelector: () => tiles[0],
		append: (tile) => tiles.push(tile),
	};
	return { wrapper: [{ querySelector: () => grid }], tiles };
}

function load(desktop) {
	let listener;
	let dialog;
	const opened = [];
	const document = {
		createElement(tag) {
			const label = {};
			return {
				tag, label,
				querySelector: () => label,
				addEventListener(_event, click) { this.click = click; },
			};
		},
	};
	vm.runInNewContext(script, {
		document,
		$: () => ({ on: (_name, handler) => { listener = handler; } }),
		__: (text) => text,
		frappe: {
			pages: { desktop: { desktop_page: desktop } },
			utils: { icon: () => "<svg></svg>" },
			call: async () => ({ message: { templates: [{ name: "sample-kitchen", title: "Sample Kitchen" }] } }),
			ui: { Dialog: class {
				constructor(options) {
					this.options = options;
					this.$wrapper = { one: (_event, handler) => { this.shown = handler; } };
				}
				show() { dialog = this; this.shown(); }
				hide() { this.closed = true; }
				disable_primary_action() {}
				enable_primary_action() {}
			} },
		},
		window: { desk_dictation: { open_room_form: async (template) => opened.push(template) } },
	});
	return { render: (desktop) => listener(null, { desktop }), dialog: () => dialog, opened };
}

test("the desktop shortcut opens a picker that goes directly to the selected room form", async () => {
	const desktop = make_desktop();
	const shortcut = load(desktop);
	shortcut.render(desktop);
	assert.equal(desktop.tiles.length, 1);
	const [tile] = desktop.tiles;
	assert.equal(tile.tag, "button");
	assert.equal(tile.label.textContent, "Room Checklists");
	await tile.click();
	assert.deepEqual(shortcut.opened, []);
	const picker = shortcut.dialog();
	const template = picker.options.fields[0].options[1];
	assert.equal(template.label, "Sample Kitchen");
	await picker.options.primary_action({ template: template.value });
	assert.deepEqual(shortcut.opened, ["sample-kitchen"]);
	assert.equal(picker.closed, true);

	const rebuilt = make_desktop();
	shortcut.render(rebuilt);
	assert.equal(rebuilt.tiles.length, 1);
});

test("the shortcut tolerates a desktop page that loads later", () => {
	const shortcut = load();
	const desktop = make_desktop();
	shortcut.render(desktop);
	assert.equal(desktop.tiles.length, 1);
});
