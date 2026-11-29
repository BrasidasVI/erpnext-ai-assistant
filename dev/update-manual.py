#!/usr/bin/env python3
"""Download ERPNext's manual as text into desk_dictation/manual/erpnext. Run on version bumps, then review the diff.

The text is Frappe's, under CC BY-SA. Pictures are not covered by that license, so they are left out.
"""

import concurrent.futures
import datetime
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

BASE = "https://docs.frappe.io/erpnext/"
TARGET = Path(__file__).resolve().parent.parent / "desk_dictation" / "manual" / "erpnext"
NOTICE = """# Copy of the ERPNext manual

- Text: ERPNext documentation, © Frappe Technologies Pvt. Ltd. and contributors.
- Source: {base} ({count} pages, downloaded {date}). Each page names its own address.
- License: Creative Commons Attribution-ShareAlike (CC BY-SA), as stated in Frappe's
  [License and Trademark policy](https://docs.frappe.io/legal/others/license-and-trademark).
  [License text](https://creativecommons.org/licenses/by-sa/4.0/).
- Changes: pictures and videos are removed. Nothing else is changed.
- This folder is not covered by the license of the rest of this repository.

Frappe did not write or endorse this project. Made by `dev/update-manual.py`; do not edit by hand.
"""


def get(url: str) -> str:
	for attempt in range(4):
		try:
			request = urllib.request.Request(url, headers={"User-Agent": "manual-copy"})
			with urllib.request.urlopen(request, timeout=60) as response:
				return response.read().decode()
		except urllib.error.HTTPError as error:
			if error.code == 404:
				raise
		except OSError:
			pass
		time.sleep(2**attempt)
	raise OSError(f"could not download {url}")


def clean(text: str) -> str:
	text = re.sub(r"<(iframe|video|picture)\b.*?</\1>", "", text, flags=re.S | re.I)
	text = re.sub(r"<(img|source)\b[^>]*>", "", text, flags=re.I)
	text = re.sub(r"\[!\[[^\]]*\]\([^)]*\)\]\([^)]*\)", "", text)
	text = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text)
	text = "\n".join(line.rstrip() for line in text.splitlines())
	return re.sub(r"\n{3,}", "\n\n", text).strip() + "\n"


def page(path: str):
	try:
		text = get(f"{BASE}{path}.md")
	except (urllib.error.HTTPError, OSError) as error:
		return path, None, str(error)
	return path, clean(text), "" if text.startswith("---") else "not a manual page"


def main():
	index = get(f"{BASE}llms.txt")
	paths = sorted(set(re.findall(re.escape(BASE) + r"([A-Za-z0-9_./-]+)\.md", index)))
	if len(paths) < 300:
		sys.exit(f"Only {len(paths)} pages in the index. Nothing changed.")
	with concurrent.futures.ThreadPoolExecutor(4) as pool:
		results = list(pool.map(page, paths))
	good = {path: text for path, text, problem in results if not problem}
	for path, _text, problem in results:
		if problem:
			print("skipped", path, problem)
	if len(good) < len(paths) * 0.95:
		sys.exit("Too many pages failed. Nothing changed.")
	for old in TARGET.rglob("*.md"):
		if old.relative_to(TARGET).with_suffix("").as_posix() not in good:
			old.unlink()
	for path, text in good.items():
		if ".." in path.split("/"):
			continue
		file = TARGET / f"{path}.md"
		file.parent.mkdir(parents=True, exist_ok=True)
		file.write_text(text)
	(TARGET / "LICENSE.md").write_text(NOTICE.format(base=BASE, count=len(good), date=datetime.date.today()))
	print(len(good), "pages")


if __name__ == "__main__":
	main()
