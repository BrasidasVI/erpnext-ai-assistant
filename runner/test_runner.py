import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from runner import runner


def entry(model, default, efforts, **extra):
	return {
		"model": model, "displayName": model.title(), "defaultReasoningEffort": default,
		"supportedReasoningEfforts": [{"reasoningEffort": effort} for effort in efforts], **extra,
	}


class TestRunner(unittest.TestCase):
	catalog = [
		entry("fast", "medium", ["low", "medium"], isDefault=True),
		entry("deep", "high", ["high", "ultra"]),
		entry("plain", "", []),
		entry("hidden", "high", ["high"], hidden=True),
	]

	def test_codex_offer_and_model_specific_efforts(self):
		with (
			patch.dict(os.environ, {}, clear=True),
			patch.object(runner, "PROVIDER", "codex"),
			patch.object(runner, "run") as login,
			patch.object(runner, "codex_models", AsyncMock(return_value=self.catalog)),
		):
			offer = runner.configured_offer()
		self.assertEqual(login.call_args.args[0], ["codex", "login", "status"])
		self.assertEqual([model["id"] for model in offer["models"]], ["fast", "deep", "plain"])
		self.assertEqual(offer["efforts"], [])
		self.assertEqual(runner.picked({}, offer), ("fast", "medium"))
		self.assertEqual(runner.picked({"model": "unknown", "effort": "ultra"}, offer), ("fast", "medium"))
		self.assertEqual(runner.picked({"model": "deep", "effort": "low"}, offer), ("deep", "high"))
		self.assertEqual(runner.picked({"model": "deep", "effort": "ultra"}, offer), ("deep", "ultra"))
		self.assertEqual(runner.picked({"model": "plain", "effort": "low"}, offer), ("plain", ""))

	def test_codex_operator_defaults_must_be_available(self):
		settings = {"RUNNER_MODELS": "deep=Deep model", "RUNNER_MODEL": "deep", "RUNNER_EFFORT": "ultra"}
		with (
			patch.dict(os.environ, settings, clear=True),
			patch.object(runner, "PROVIDER", "codex"),
			patch.object(runner, "run"),
			patch.object(runner, "codex_models", AsyncMock(return_value=self.catalog)),
		):
			offer = runner.configured_offer()
			self.assertEqual(runner.picked({}, offer), ("deep", "ultra"))
			self.assertEqual([model["label"] for model in offer["models"]], ["Deep model"])
			self.assertEqual([effort["id"] for effort in offer["efforts"]], ["high", "ultra"])
			os.environ["RUNNER_EFFORT"] = "low"
			with self.assertRaisesRegex(runner.CliError, "RUNNER_EFFORT"):
				runner.configured_offer()
			os.environ["RUNNER_MODELS"] = "unknown"
			with self.assertRaisesRegex(runner.CliError, "RUNNER_MODELS"):
				runner.configured_offer()

	def test_claude_still_works_with_the_same_defaults(self):
		with patch.dict(os.environ, {}, clear=True), patch.object(runner, "PROVIDER", "claude"):
			offer = runner.configured_offer()
		self.assertEqual(runner.picked({}, offer), ("sonnet", "medium"))
		self.assertEqual(runner.picked({"model": "opus", "effort": "max"}, offer), ("opus", "max"))

	def test_codex_passes_the_selected_model_and_effort(self):
		for effort in ("ultra", ""):
			with self.subTest(effort=effort), tempfile.TemporaryDirectory() as folder:
				def run(command, prompt, cwd, env, timeout):
					self.assertIn("--model=deep", command)
					self.assertIn("read-only", command)
					self.assertIn('web_search="disabled"', command)
					self.assertIn("features.shell_tool=false", command)
					overrides = [value for value in command if value.startswith("model_reasoning_effort=")]
					self.assertEqual(overrides, [f'model_reasoning_effort="{effort}"'] if effort else [])
					Path(cwd, "last.json").write_text('{"answer":"ok"}')
				job = {"grant": "made-up", "prompt": "Say ok.", "schema": {}}
				with patch.object(runner, "run", side_effect=run):
					self.assertEqual(runner.codex(job, "", folder, "deep", effort), {"answer": "ok"})
				self.assertEqual(job["used"], "deep, Ultra" if effort else "deep")
