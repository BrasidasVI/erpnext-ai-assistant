"""Search and read the copy of ERPNext's manual, and this app's own help page."""

import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).parent.parent / "manual"
MAX_PAGE = 30_000
STOP = set("the and for how with from that this what when where can you your are does into use using not have erpnext".split())


def _words(text: str) -> list[str]:
	words = re.findall(r"[a-z0-9]+", text.lower())
	return [w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w for w in words if len(w) > 1 and w not in STOP]


@lru_cache(maxsize=1)
def _pages() -> dict:
	out = {}
	for file in sorted(ROOT.rglob("*.md")):
		if file.name == "LICENSE.md":
			continue
		text = file.read_text()
		head = dict(re.findall(r'^(title|description|url|updated): "(.*)"$', text.split("\n---", 1)[0], flags=re.M))
		title = head.get("title", file.stem).removesuffix(" | ERPNext Documentation")
		out[file.relative_to(ROOT).with_suffix("").as_posix()] = {
			"title": title,
			"url": head.get("url"),
			"updated": head.get("updated"),
			"text": text,
			"titles": set(_words(title)),
			"about": set(_words(head.get("description", ""))),
			"words": Counter(_words(text)),
		}
	return out


def search(query: str, limit=8) -> list[dict]:
	pages, words = _pages(), set(_words(query))
	weight = {w: math.log((len(pages) + 1) / (1 + sum(w in p["words"] for p in pages.values()))) + 0.1 for w in words}
	scored = []
	for name, page in pages.items():
		score = sum(
			weight[w] * (6 * (w in page["titles"]) + 2 * (w in page["about"]) + min(page["words"][w], 6) ** 0.5) for w in words
		)
		# A short title made up of the words asked about is usually the page.
		if page["titles"]:
			score *= 1 + len(page["titles"] & words) / len(page["titles"])
		if score:
			scored.append((score, name))
	return [{"page": n, "title": pages[n]["title"], "updated": pages[n]["updated"], "about": _about(pages[n], words)}
		for _score, n in sorted(scored, reverse=True)[:limit]]


def _about(page, words) -> str:
	body = page["text"].split("\n---", 1)[-1]
	lines = [line.strip() for line in body.splitlines() if len(line.strip()) > 30]
	return max(lines, key=lambda line: len(words & set(_words(line))), default="")[:200]


def read(page: str) -> str | None:
	found = _pages().get(page)
	return found and found["text"][:MAX_PAGE]


def source(page: str) -> dict | None:
	"""What to show under an answer."""
	found = _pages().get(page)
	return found and {"title": found["title"], "url": found["url"]}
