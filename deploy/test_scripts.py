"""The safety checks in the shell scripts, on a copy of them. Needs no site, no Docker and no drive."""

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DOCKER = """#!/bin/sh
echo "$*" >> "$CALLS"
case "$*" in
*"tar -C /tmp/backup -c ."*) tar -C "$PARTS" -c . ;;
*mariadb*) for i in 1 2 3 4 5 6 7 8 9 10; do echo "Type	1"; done ;;
esac
"""
FINDMNT = """#!/bin/sh
for last; do :; done
case "$last" in "$DRIVE"*) echo "${DRIVE_SOURCE:-/dev/usb1}" ;; *) echo /dev/main1 ;; esac
"""


class TestScripts(unittest.TestCase):
	def setUp(self):
		folder = tempfile.TemporaryDirectory()
		self.addCleanup(folder.cleanup)
		self.top = Path(folder.name)
		for name in ("dev", "deploy"):
			shutil.copytree(REPO / name, self.top / name, ignore=shutil.ignore_patterns(".env*", "backup.env", "__pycache__"))
		(self.top / "runner").mkdir()
		(self.top / "runner/runner.py").write_text("print('started')")
		self.bin, self.drive, self.backups = self.top / "bin", self.top / "drive", self.top / "backups"
		for path in (self.bin, self.drive):
			path.mkdir()
		for name, text in (("docker", DOCKER), ("findmnt", FINDMNT)):
			(self.bin / name).write_text(text)
			(self.bin / name).chmod(0o755)
		parts = self.top / "parts"
		parts.mkdir()
		subprocess.run(
			"""echo x | gzip > a-database.sql.gz; echo '{"db_name": "x"}' > a-site_config_backup.json
			tar -czf a-files.tgz a-site_config_backup.json; cp a-files.tgz a-private-files.tgz""",
			shell=True, cwd=parts, check=True,
		)
		self.calls = self.top / "calls"
		self.env = {
			"PATH": f"{self.bin}:{os.environ['PATH']}", "HOME": str(self.top), "BACKUP_DIR": str(self.backups),
			"CALLS": str(self.calls), "PARTS": str(parts), "DRIVE": str(self.drive),
		}

	def run_script(self, path, *args, settings="", **env):
		(self.top / "dev/.env").write_text("RUNNER_TOKEN=x\nDB_ROOT_PASSWORD=x\nADMIN_PASSWORD=x\n" + settings)
		return subprocess.run(
			[str(self.top / path), *args], env=self.env | env, capture_output=True, text=True, timeout=60,
		)

	def test_runner_stays_in_its_container_once_deployed(self):
		self.assertIn("started", self.run_script("dev/runner.sh", "--serve").stdout)
		for args in (["--serve"], []):
			out = self.run_script("dev/runner.sh", *args, settings='DEPLOYED="1"\n')
			self.assertEqual(out.returncode, 1)
			self.assertNotIn("started", out.stdout)
			self.assertIn("in a container", out.stderr)

	def backup(self, repository, **env):
		(self.top / "dev/backup.env").write_text(f"RESTIC_REPOSITORY={repository}\nRESTIC_PASSWORD=x\n")
		return self.run_script("deploy/backup.sh", **env)

	def assert_not_copied(self, out, repository):
		self.assertNotEqual(out.returncode, 0)
		self.assertIn("Not copied", out.stderr)
		self.assertNotIn("Copied to", out.stdout)
		self.assertNotIn("restic", self.calls.read_text())
		self.assertFalse(Path(repository).exists())
		self.assertTrue(list(self.backups.glob("*/counts.txt")))  # the one on this machine is made

	def test_mounted_drive_gets_a_copy(self):
		out = self.backup(self.drive / "erpnext")
		self.assertEqual(out.returncode, 0, out.stderr)
		self.assertIn("Copied to", out.stdout)

	def test_unmounted_drive_fails(self):
		repository = self.top / "unmounted/erpnext"
		self.assert_not_copied(self.backup(repository), repository)

	def test_memory_is_not_a_drive(self):
		repository = self.drive / "erpnext"
		self.assert_not_copied(self.backup(repository, DRIVE_SOURCE="tmpfs"), repository)

	def test_cloud_copy_needs_no_drive(self):
		out = self.backup("s3:https://example.com/bucket")
		self.assertEqual(out.returncode, 0, out.stderr)
		self.assertIn("Copied to s3:", out.stdout)

	def test_no_copy_is_set_up(self):
		out = self.run_script("deploy/backup.sh")
		self.assertEqual(out.returncode, 0, out.stderr)
		self.assertIn("this machine only", out.stderr)


if __name__ == "__main__":
	unittest.main()
