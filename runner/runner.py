#!/usr/bin/env python3
"""Takes tasks from ERPNext and works them out with a headless AI CLI. Standard library only.

    RUNNER_TOKEN=... python3 runner.py [--once]

It connects out to ERPNext, so it needs no open port. The CLI uses the login of the user running
this. RUNNER_PROVIDER is "claude" (testing) or "codex".
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

URL = os.environ.get("ERP_URL", "http://localhost:8080")
SITE = os.environ.get("ERP_SITE", "")
TOKEN = os.environ.get("RUNNER_TOKEN", "")
PROVIDER = os.environ.get("RUNNER_PROVIDER", "claude")
MODEL = os.environ.get("RUNNER_MODEL", "sonnet" if PROVIDER == "claude" else "")
EFFORT = os.environ.get("RUNNER_EFFORT", "medium")
# What people can pick from. RUNNER_MODELS="id=Label,id=Label" replaces the list.
MODELS = {
	"claude": [("opus", "Opus", ""), ("sonnet", "Sonnet", ""), ("haiku", "Haiku", ""), ("fable", "Fable", "May need usage credits")],
	"codex": [("", "Default", "")],
}.get(PROVIDER, [])
if os.environ.get("RUNNER_MODELS"):
	MODELS = [(*m.split("=", 1), "") if "=" in m else (m, m, "") for m in os.environ["RUNNER_MODELS"].split(",")]
EFFORTS = ["low", "medium", "high", "xhigh"] + (["max"] if PROVIDER == "claude" else [])
EFFORT_LABELS = {"low": "Low", "medium": "Medium", "high": "High", "xhigh": "Extra high", "max": "Max"}
OFFER = json.dumps({
	"provider": PROVIDER, "model": MODEL, "effort": EFFORT,
	"models": [{"id": i, "label": label, "note": note} for i, label, note in MODELS],
	"efforts": [{"id": e, "label": EFFORT_LABELS[e]} for e in EFFORTS],
})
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


def picked(job: dict) -> tuple[str, str]:
	"""Only what this runner offers reaches the command line."""
	model = job.get("model") if job.get("model") in [m[0] for m in MODELS] else MODEL
	return model, job.get("effort") if job.get("effort") in EFFORTS else EFFORT


def clean_env(**extra) -> dict:
	"""Only what the CLI needs, so nothing else in this environment reaches it."""
	keep = ("HOME", "PATH", "USER", "LANG", "CODEX_HOME", "CODEX_ACCESS_TOKEN")
	return {k: os.environ[k] for k in keep if k in os.environ} | extra


def run(command: list, prompt: str, cwd: str, env: dict) -> str:
	try:
		done = subprocess.run(
			command, input=prompt, capture_output=True, text=True, timeout=TIMEOUT, cwd=cwd, env=env
		)
	except subprocess.TimeoutExpired:
		raise CliError("The AI took too long.") from None
	except FileNotFoundError:
		raise CliError(f"{command[0]} is not installed.") from None
	if done.returncode:
		print((done.stderr or done.stdout)[-1500:], file=sys.stderr)
		raise CliError("The AI could not run. See the runner log.")
	return done.stdout


def claude(job: dict, prompt: str, folder: str) -> dict:
	server = {"type": "http", "url": MCP_URL, "headers": {"X-Dictation-Grant": job["grant"], **headers()}}
	config = Path(folder, "mcp.json")  # a file, so the grant is not in the process list
	config.write_text(json.dumps({"mcpServers": {"erp": server}}))
	config.chmod(0o600)
	model, effort = picked(job)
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
	used = reply.get("modelUsage") or {}
	job["used"] = max(used, key=lambda m: used[m].get("outputTokens", 0), default=model) + f", {EFFORT_LABELS[effort]}"
	return reply["structured_output"]


def codex(job: dict, prompt: str, folder: str) -> dict:
	"""Untested until someone signs in to Codex. Codex keeps a read-only shell, so run it in a container."""
	schema, last = Path(folder, "schema.json"), Path(folder, "last.json")
	schema.write_text(json.dumps(job["schema"]))
	config = ['mcp_servers.erp.url="%s"' % MCP_URL, 'mcp_servers.erp.default_tools_approval_mode="approve"']
	grants = {"X-Dictation-Grant": "DICTATION_GRANT"} | ({"X-Frappe-Site-Name": "ERP_SITE"} if SITE else {})
	config.append(
		"mcp_servers.erp.env_http_headers={%s}" % ",".join(f'"{k}"="{v}"' for k, v in grants.items())
	)
	model, effort = picked(job)
	config.append(f'model_reasoning_effort="{effort}"')
	job["used"] = f"{model or 'default'}, {EFFORT_LABELS[effort]}"
	run(
		[
			"codex", "exec", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral",
			"--ignore-user-config", "--output-schema", str(schema), "-o", str(last),
			*[part for c in config for part in ("-c", c)],
			*(["-m", model] if model else []), "-",
		],
		job["prompt"] + "\n\n" + prompt, folder, clean_env(DICTATION_GRANT=job["grant"], ERP_SITE=SITE),
	)
	return json.loads(last.read_text())


def work(job: dict):
	prompt = ""
	if "draft" in job:
		prompt = "The draft:\n<draft>\n" + json.dumps(job["draft"]) + "\n</draft>\n"
	prompt += "Dictated text:\n<dictation>\n" + job["text"] + "\n</dictation>"
	if job.get("photos"):
		prompt += f"\nPhotos sent with it: {job['photos']}. See them with get_photo, numbered from 1."
	for turn in job.get("conversation") or []:
		prompt += f"\nYou asked:\n<question>\n{turn['question']}\n</question>\nThey answered:\n<answer>\n{turn['answer']}\n</answer>"
	started, reply = time.time(), {"task": job["task"], "grant": job["grant"]}
	with tempfile.TemporaryDirectory() as folder:  # empty, so there is nothing to read in it
		try:
			reply["result"] = json.dumps({"claude": claude, "codex": codex}[PROVIDER](job, prompt, folder))
		except CliError as error:
			reply["error"] = str(error)
		except (ValueError, OSError, KeyError):
			reply["error"] = "The AI returned something unreadable."
	if job.get("used"):
		reply["model"] = job["used"]
	print(job["task"], post("complete", reply).get("status"), job.get("used") or "", f"{time.time() - started:.0f}s", flush=True)


def main():
	if len(TOKEN) < 32:
		sys.exit("Set RUNNER_TOKEN")
	if PROVIDER not in ("claude", "codex"):
		sys.exit("RUNNER_PROVIDER must be claude or codex")
	while True:
		try:
			job = post("claim", {"offer": OFFER})
			if job:
				work(job)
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
