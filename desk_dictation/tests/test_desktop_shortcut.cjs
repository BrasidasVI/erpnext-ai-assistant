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
	let opened = 0;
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
		frappe: { pages: { desktop: { desktop_page: desktop } }, utils: { icon: () => "<svg></svg>" } },
		window: { desk_dictation: { estimate: () => { opened += 1; } } },
	});
	return { render: (desktop) => listener(null, { desktop }), opened: () => opened };
}

test("one keyboard-accessible shortcut opens the room picker after every desktop render", () => {
	const desktop = make_desktop();
	const shortcut = load(desktop);
	shortcut.render(desktop);
	assert.equal(desktop.tiles.length, 1);
	const [tile] = desktop.tiles;
	assert.equal(tile.tag, "button");
	assert.equal(tile.label.textContent, "Room Checklists");
	tile.click();
	assert.equal(shortcut.opened(), 1);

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
