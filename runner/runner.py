#!/usr/bin/env python3
"""Takes tasks from ERPNext and works them out with a headless AI CLI. Standard library only.

    RUNNER_TOKEN=... python3 runner.py [--once]

It connects out to ERPNext, so it needs no open port. The CLI uses the login of the user running
this. RUNNER_PROVIDER is "claude" (testing) or "codex".
"""

import asyncio
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

URL = os.environ.get("ERP_URL", "http://localhost:8080")
SITE = os.environ.get("ERP_SITE", "")
TOKEN = os.environ.get("RUNNER_TOKEN", "")
PROVIDER = os.environ.get("RUNNER_PROVIDER", "claude")
EFFORT_LABELS = {
	"none": "None", "minimal": "Minimal", "low": "Low", "medium": "Medium",
	"high": "High", "xhigh": "Extra high", "max": "Max", "ultra": "Ultra",
}
PRICE_TIMEOUT = 660  # under its 13-minute lease
TIMEOUT = 240  # under the server's 6-minute lease
MCP_URL = f"{URL}/api/method/desk_dictation.agent.gateway.mcp"


class CliError(Exception):
	pass


def headers() -> dict:
	return {"X-Frappe-Site-Name": SITE} if SITE else {}


def post(method: str, data: dict) -> dict:
	request = urllib.request.Request(
		f"{URL}/api/method/desk_dictation.agent.queue.{method}",
		json.dumps(data).encode(),
		{"Content-Type": "application/json", "X-Runner-Token": TOKEN, **headers()},
	)
	with urllib.request.urlopen(request, timeout=30) as response:
		return json.load(response).get("message") or {}


def effort_label(effort: str) -> str:
	return EFFORT_LABELS.get(effort, effort.replace("_", " ").capitalize())


def model_options(entries: list[dict]) -> dict:
	models = {}
	default = ""
	for entry in entries:
		if entry.get("hidden"):
			continue
		model = entry["model"]
		efforts = [
			{"id": level["reasoningEffort"], "label": effort_label(level["reasoningEffort"])}
			for level in entry["supportedReasoningEfforts"]
		]
		effort = entry.get("defaultReasoningEffort") or ""
		if effort not in {level["id"] for level in efforts}:
			effort = efforts[0]["id"] if efforts else ""
		models[model] = {"id": model, "label": entry["displayName"], "efforts": efforts, "effort": effort}
		if entry.get("isDefault"):
			default = model
	return {"models": list(models.values()), "model": default}


async def codex_models(folder: str) -> list[dict]:
	"""Query the catalog without starting a model turn."""
	process = await asyncio.create_subprocess_exec(
		"codex", "app-server", "--stdio", "-c", 'model_provider="openai"',
		cwd=folder, env=clean_env(), stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
		limit=1024 * 1024,
	)

	async def send(message):
		process.stdin.write((json.dumps(message) + "\n").encode())
		await process.stdin.drain()

	async def request(number, method, params):
		await send({"id": number, "method": method, "params": params})
		while line := await process.stdout.readline():
			reply = json.loads(line)
			if reply.get("id") == number:
				if "result" in reply:
					return reply["result"]
				raise CliError(f"Codex could not complete {method}. Check the runner's Codex login and configuration.")
		raise CliError("Codex App Server stopped before returning its model catalog.")

	try:
		await request(1, "initialize", {"clientInfo": {"name": "desk-dictation", "version": "1"}})
		await send({"method": "initialized"})
		entries, cursor, cursors = [], None, set()
		for number in range(2, 102):
			page = await request(number, "model/list", {"includeHidden": False, "limit": 50, "cursor": cursor})
			entries.extend(page["data"])
			cursor = page.get("nextCursor")
			if not cursor:
				return entries
			if cursor in cursors:
				break
			cursors.add(cursor)
		raise CliError("Codex returned an incomplete model catalog.")
	finally:
		if process.returncode is None:
			process.kill()
		await process.wait()


def configured_offer() -> dict:
	labels = {}
	for part in os.environ.get("RUNNER_MODELS", "").split(","):
		model, _, label = part.partition("=")
		if model.strip():
			labels[model.strip()] = label.strip()
	if PROVIDER == "codex":
		with tempfile.TemporaryDirectory() as folder:
			run(["codex", "login", "status"], "", folder, clean_env(), 15)
			offer = model_options(asyncio.run(asyncio.wait_for(codex_models(folder), 30)))
		if labels:
			available = {model["id"] for model in offer["models"]}
			if labels.keys() - available:
				raise CliError("RUNNER_MODELS includes models outside the Codex catalog.")
			offer["models"] = [
				{**model, "label": labels[model["id"]] or model["label"]}
				for model in offer["models"] if model["id"] in labels
			]
	else:
		names = {"opus": "Opus", "sonnet": "Sonnet", "haiku": "Haiku", "fable": "Fable"}
		models = [
			{"id": model, "label": label or model, "note": "May need usage credits" if model == "fable" else ""}
			for model, label in (labels or names).items()
		]
		efforts = [{"id": e, "label": effort_label(e)} for e in ("low", "medium", "high", "xhigh", "max")]
		offer = {"models": models, "model": "sonnet", "efforts": efforts, "effort": "medium"}

	if not offer["models"]:
		raise CliError("The runner has no available AI models.")
	by_id = {model["id"]: model for model in offer["models"]}
	model = os.environ.get("RUNNER_MODEL") or offer["model"]
	if model not in by_id:
		if os.environ.get("RUNNER_MODEL"):
			raise CliError("RUNNER_MODEL is unavailable in the runner's model list.")
		model = offer["models"][0]["id"]
	choice = by_id[model]
	effort = os.environ.get("RUNNER_EFFORT") or choice.get("effort", offer.get("effort", ""))
	if effort and effort not in {e["id"] for e in choice.get("efforts", offer.get("efforts", []))}:
		raise CliError("RUNNER_EFFORT is unavailable for the runner's default model.")
	if PROVIDER == "codex":
		# Older web workers expect a flat effort list until they are reloaded.
		common = set.intersection(*({e["id"] for e in model["efforts"]} for model in offer["models"]))
		offer["efforts"] = [e for e in choice["efforts"] if e["id"] in common]
	return {**offer, "provider": PROVIDER, "model": model, "effort": effort}


def picked(job: dict, offer: dict) -> tuple[str, str]:
	"""Validate the model and effort together against this runner's offer."""
	models = {model["id"]: model for model in offer["models"]}
	model = models.get(job.get("model"), models[offer["model"]])
	efforts = model.get("efforts", offer.get("efforts", []))
	default = offer["effort"] if model["id"] == offer["model"] else model.get("effort", offer["effort"])
	effort = job.get("effort") if any(level["id"] == job.get("effort") for level in efforts) else default
	return model["id"], effort


def used_model(reply: dict, model: str) -> str:
	"""The exact model. Searches also use a small one, which is not the one that was picked."""
	used = reply.get("modelUsage") or {}
	return next((m for m in used if model and model in m), None) or max(used, key=lambda m: used[m].get("outputTokens", 0), default=model)


def clean_env(**extra) -> dict:
	"""Only what the CLI needs, so nothing else in this environment reaches it."""
	keep = ("HOME", "PATH", "USER", "LANG", "CODEX_HOME", "CODEX_ACCESS_TOKEN")
	return {k: os.environ[k] for k in keep if k in os.environ} | extra


def run(command: list, prompt: str, cwd: str, env: dict, timeout=TIMEOUT) -> str:
	try:
		done = subprocess.run(
			command, input=prompt, capture_output=True, text=True, timeout=timeout, cwd=cwd, env=env
		)
	except subprocess.TimeoutExpired:
		raise CliError("The AI took too long.") from None
	except FileNotFoundError:
		raise CliError(f"{command[0]} is not installed.") from None
	if done.returncode:
		print((done.stderr or done.stdout)[-1500:], file=sys.stderr)
		raise CliError("The AI could not run. See the runner log.")
	return done.stdout


def mcp_config(job: dict, folder: str) -> Path:
	server = {"type": "http", "url": MCP_URL, "headers": {"X-Dictation-Grant": job["grant"], **headers()}}
	config = Path(folder, "mcp.json")  # a file, so the grant is not in the process list
	config.write_text(json.dumps({"mcpServers": {"erp": server}}))
	config.chmod(0o600)
	return config


def claude(job: dict, prompt: str, folder: str, model: str, effort: str) -> dict:
	if job.get("web"):
		return claude_web(job, prompt, folder, model, effort)
	config = mcp_config(job, folder)
	out = run(
		[
			"claude", "-p", "--model", model, "--effort", effort, "--output-format", "json",
			"--restricted", "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence",
			"--tools", "", "--strict-mcp-config", "--mcp-config", str(config),
			"--allowedTools", "mcp__erp", "--permission-mode", "dontAsk",
			"--max-budget-usd", "1",
			"--system-prompt", job["prompt"], "--json-schema", json.dumps(job["schema"]),
		],
		prompt, folder, clean_env(),
	)
	reply = json.loads(out)
	if reply.get("is_error") or not reply.get("structured_output"):
		raise CliError("The AI returned no result.")
	job["used"] = used_model(reply, model) + f", {EFFORT_LABELS[effort]}"
	return reply["structured_output"]


def claude_web(job: dict, prompt: str, folder: str, model: str, effort: str) -> dict:
	"""Web search, and one ERPNext tool that searches for products. No tool reads records, so nothing on a page can."""
	config = mcp_config(job, folder)
	out = run(
		[
			"claude", "-p", "--model", model, "--effort", effort, "--output-format", "stream-json", "--verbose",
			"--restricted", "--setting-sources", "", "--disable-slash-commands", "--no-session-persistence",
			"--tools", "WebSearch,WebFetch", "--strict-mcp-config", "--mcp-config", str(config),
			"--allowedTools", "WebSearch,WebFetch,mcp__erp",
			"--permission-mode", "dontAsk", "--max-budget-usd", "2",
			"--system-prompt", job["prompt"], "--json-schema", json.dumps(job["schema"]),
		],
		prompt, folder, clean_env(), PRICE_TIMEOUT,
	)
	read, reply = [], {}
	for line in out.splitlines():
		event = json.loads(line)
		if event.get("type") == "result":
			reply = event
		content = (event.get("message") or {}).get("content") if event.get("type") == "user" else None
		for block in content if isinstance(content, list) else []:
			if block.get("type") == "tool_result":
				read.append(json.dumps(block.get("content"), ensure_ascii=False))
	if reply.get("is_error") or not reply.get("structured_output"):
		raise CliError("The AI returned no result.")
	job["used"] = used_model(reply, model) + f", {EFFORT_LABELS[effort]}"
	job["checked"] = seen("\n".join(read), reply["structured_output"])
	return reply["structured_output"]


def seen(text: str, data: dict) -> list[str]:
	"""The lines whose price really is in what was read."""
	numbers = {n.replace(",", "") for n in re.findall(r"\d[\d,]*\.\d\d", text)}
	return [e["line"] for e in data.get("prices", []) if e.get("price") and f"{e['price']:.2f}" in numbers]


def codex(job: dict, prompt: str, folder: str, model: str, effort: str) -> dict:
	schema, last = Path(folder, "schema.json"), Path(folder, "last.json")
	schema.write_text(json.dumps(job["schema"]))
	config = [
		'mcp_servers.erp.url="%s"' % MCP_URL, 'mcp_servers.erp.default_tools_approval_mode="approve"',
		'model_provider="openai"', 'approval_policy="never"', 'features.shell_tool=false',
		'web_search="%s"' % ("live" if job.get("web") else "disabled"),
	]
	grants = {"X-Dictation-Grant": "DICTATION_GRANT"} | ({"X-Frappe-Site-Name": "ERP_SITE"} if SITE else {})
	config.append(
		"mcp_servers.erp.env_http_headers={%s}" % ",".join(f'"{k}"="{v}"' for k, v in grants.items())
	)
	if effort:
		config.append(f"model_reasoning_effort={json.dumps(effort)}")
	run(
		[
			"codex", "exec", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral",
			"--ignore-user-config", "--output-schema", str(schema), "-o", str(last),
			*[part for c in config for part in ("-c", c)],
			f"--model={model}", "-",
		],
		job["prompt"] + "\n\n" + prompt, folder, clean_env(DICTATION_GRANT=job["grant"], ERP_SITE=SITE),
		PRICE_TIMEOUT if job.get("web") else TIMEOUT,
	)
	result = json.loads(last.read_text())
	job["used"] = f"{model}, {effort_label(effort)}" if effort else model
	return result


def work(job: dict, offer: dict):
	prompt = ""
	if "draft" in job:
		prompt = "The draft:\n<draft>\n" + json.dumps(job["draft"]) + "\n</draft>\n"
	prompt += "Lines to price:\n" + job["text"] if job.get("web") else "The receipt's text, if it has any:\n<receipt>\n" + job["text"] + "\n</receipt>" if job.get("kind") == "Receipt" else "Dictated text:\n<dictation>\n" + job["text"] + "\n</dictation>"
	if job.get("context"):
		prompt = "Today, and the company: " + json.dumps(job["context"]) + "\n" + prompt
	if job.get("history"):
		prompt = "Earlier turns of this chat:\n<history>\n" + json.dumps(job["history"]) + "\n</history>\n" + prompt
	if job.get("photos"):
		prompt += f"\nPhotos sent with it: {job['photos']}. See them with get_photo, numbered from 1."
	if job.get("files"):
		prompt += "\nFiles sent with it, to read with read_file, numbered from 1: " + json.dumps(job["files"])
	for turn in job.get("conversation") or []:
		prompt += f"\nYou asked:\n<question>\n{turn['question']}\n</question>\nThey answered:\n<answer>\n{turn['answer']}\n</answer>"
	started, reply = time.time(), {"task": job["task"], "grant": job["grant"]}
	with tempfile.TemporaryDirectory() as folder:  # empty, so there is nothing to read in it
		try:
			adapter = {"claude": claude, "codex": codex}[offer["provider"]]
			reply["result"] = json.dumps(adapter(job, prompt, folder, *picked(job, offer)))
		except CliError as error:
			reply["error"] = str(error)
		except (ValueError, OSError, KeyError):
			reply["error"] = "The AI returned something unreadable."
	if job.get("checked"):
		reply["checked"] = json.dumps(job["checked"])
	if job.get("used"):
		reply["model"] = job["used"]
	print(job["task"], post("complete", reply).get("status"), job.get("used") or "", f"{time.time() - started:.0f}s", flush=True)


def main():
	if len(TOKEN) < 32:
		sys.exit("Set RUNNER_TOKEN")
	if PROVIDER not in ("claude", "codex"):
		sys.exit("RUNNER_PROVIDER must be claude or codex")
	try:
		offer = configured_offer()
	except (CliError, OSError, TimeoutError, ValueError, KeyError, TypeError) as error:
		sys.exit(f"Could not configure the {PROVIDER} runner: {error}")
	# Searching for prices is slow, so it runs beside everything else.
	if "--once" in sys.argv:
		loop(offer, prices=False)
		return loop(offer, prices=True)
	threading.Thread(target=loop, args=(offer, True), daemon=True).start()
	loop(offer, prices=False)


def loop(offer: dict, prices: bool):
	advertisement = json.dumps(offer)
	while True:
		try:
			job = post("claim", {"offer": advertisement, "prices": int(prices)})
			if job:
				work(job, offer)
				continue
		except (urllib.error.URLError, OSError, ValueError) as error:
			print("ERPNext:", error, file=sys.stderr, flush=True)
			if "--once" in sys.argv:
				sys.exit(1)
			time.sleep(10)
		if "--once" in sys.argv:
			return
		time.sleep(2)


if __name__ == "__main__":
	main()
