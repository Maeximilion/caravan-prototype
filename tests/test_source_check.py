import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from automation.source_check import prohibited


ROOT = Path(__file__).resolve().parents[1]
SCANNER = ROOT / "automation" / "source_check.py"


class SourceCheckTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.repo = Path(temp.name)
        self.git("init", "--quiet")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        self.git("config", "commit.gpgsign", "false")
        self.git("config", "core.hooksPath", str(self.repo / "unused-hooks"))

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.repo, capture_output=True, check=True)

    def scan(self, *args):
        return subprocess.run([sys.executable, str(SCANNER), *args], cwd=self.repo,
                              env={**os.environ, "GIT_TRACE": "1"}, capture_output=True)

    def write(self, name, data=b"synthetic fixture\n"):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def test_path_rules_and_template_exception(self):
        for path in ("private/checks/run.txt", "private/.env.example", "Logs/a.txt",
                     "game/LOGS/a.json", "Saved/.env.example", "Client/Saved/Crash/a.txt",
                     "output/session.LOG", "output/frame.dmp", ".secrets/.env.example"):
            with self.subTest(path=path):
                self.assertTrue(prohibited(path, b""))
        for path in (".env.example", "docs/.env.example", "docs/private/design.md",
                     "docs/unsaved/example.md", "logs-guide.md"):
            with self.subTest(path=path):
                self.assertFalse(prohibited(path, b"safe example"))

    def test_forced_rename_into_private_rejected_before_blob_reads(self):
        self.write(".gitignore", (ROOT / ".gitignore").read_bytes())
        self.write("a-public.txt")
        self.write("notes [ä].md")
        self.git("add", "--all")
        self.git("commit", "-qm", "Synthetic baseline")
        self.write("a-public.txt", b"new safe text")
        self.git("add", "--", "a-public.txt")
        (self.repo / "private").mkdir()
        target = "private/notes [ä].md"
        self.git("mv", "--", "notes [ä].md", target)
        self.git("check-ignore", "--no-index", "--", target)
        self.assertEqual(self.scan("HEAD").returncode, 0)
        self.assert_blocked_before_read(self.scan())
        self.git("commit", "-qm", "Synthetic forced path")
        self.assert_blocked_before_read(self.scan("HEAD"))
        self.git("rm", "--", target)
        self.assertEqual(self.scan().returncode, 0)

    def assert_blocked_before_read(self, result):
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn(b"excluded path", result.stderr)
        self.assertNotIn(b"git cat-file", result.stderr)
        self.assertNotIn(b"git show", result.stderr)

    def test_force_added_runtime_files(self):
        self.write(".gitignore", (ROOT / ".gitignore").read_bytes())
        self.git("add", "--", ".gitignore")
        for name in ("sessions/playtest.log", "Logs/traces.txt", "Client/Saved/.env.example",
                     "crashes/engine.dmp"):
            with self.subTest(path=name):
                self.write(name)
                self.git("check-ignore", "--", name)
                self.git("add", "-f", "--", name)
                self.assert_blocked_before_read(self.scan())
                tree = self.git("write-tree").stdout.decode("ascii").strip()
                self.assert_blocked_before_read(self.scan(tree))
                self.git("rm", "-f", "--", name)

    def test_special_name_reads_staged_content_and_exact_revision(self):
        name = "- Angabe [ä].txt" if os.name == "nt" else "- Angabe [ä]\nzweite Zeile.txt"
        self.write(name)
        self.git("add", "--", name)
        self.git("commit", "-qm", "Synthetic name")
        self.write(name, b"ghp_" + b"x" * 36)
        self.git("add", "--", name)
        self.write(name)
        self.assertEqual(self.scan().returncode, 1)
        self.assertEqual(self.scan("HEAD").returncode, 0)
        self.git("commit", "-qm", "Synthetic content")
        result = self.scan("HEAD")
        self.assertEqual(result.returncode, 1)
        self.assertIn(b"credential-shaped content", result.stderr)
        self.assertNotIn(b"x" * 36, result.stderr)
