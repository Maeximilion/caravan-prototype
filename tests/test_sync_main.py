from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SYNC = Path(__file__).resolve().parents[1] / "automation" / "sync_main.py"


class SyncMainTest(unittest.TestCase):
    def test_fast_forward_and_preserve_local_work(self):
        def git(cwd, *args):
            return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()

        def sync(cwd):
            return subprocess.run([sys.executable, str(SYNC)], cwd=cwd, capture_output=True, text=True)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            remote, first, second = root / "origin.git", root / "first", root / "second"
            git(root, "init", "--bare", "--initial-branch=main", str(remote))
            for checkout in (first, second):
                git(root, "clone", str(remote), str(checkout))
                git(checkout, "config", "user.name", "Fixture")
                git(checkout, "config", "user.email", "fixture@example.invalid")
                git(checkout, "config", "commit.gpgsign", "false")
                git(checkout, "config", "core.hooksPath", str(root / "unused-hooks"))
            for revision in ("first version", "second version"):
                (second / "document").write_text(revision)
                git(second, "add", "document")
                git(second, "commit", "-m", "Update fixture")
                git(second, "push", "origin", "main")
                result = sync(first)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual((first / "document").read_text(), revision)
            topic = root / "topic"
            git(first, "worktree", "add", "-b", "topic", str(topic))
            self.assertEqual(sync(topic).returncode, 0)
            self.assertEqual(git(topic, "branch", "--show-current"), "topic")
            (first / "local").write_text("keep")
            result = sync(topic)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Local changes", result.stderr)
            self.assertEqual((first / "local").read_text(), "keep")
            git(first, "add", "local")
            git(first, "commit", "-m", "Unpublished fixture")
            result = sync(first)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unpublished commit", result.stderr)
