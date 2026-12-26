"""Integration checks using local Git repositories, never the live branch."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("local_sync", HERE / "sync.py")
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)


def run(*args):
    return subprocess.check_output(["git", *map(str, args)], stderr=subprocess.PIPE).strip()


class Cycle(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.source = Path(temp.name) / "source"
        self.local = Path(temp.name) / "reader"
        run("init", "-b", "coordination", self.source)
        self.files = self.source / "playbook"
        self.files.mkdir()
        self.prefs = self.files / "preferences.json"
        self.data = sync.validate((HERE / "preferences.json").read_bytes())
        self.base = self.save()
        run("clone", "--no-local", self.source, self.local)
        config = patch.multiple(sync, ROOT=self.local, REMOTE=str(self.source))
        config.start()
        self.addCleanup(config.stop)

    def commit(self):
        run("-C", self.source, "add", ".")
        run("-C", self.source, "-c", "user.name=Fixture", "-c", "user.email=test@example.invalid",
            "commit", "-m", "fixture", "--allow-empty")
        return run("-C", self.source, "rev-parse", "HEAD").decode()

    def save(self):
        self.prefs.write_text(json.dumps(self.data), encoding="utf-8")
        return self.commit()

    def test_parallel_versions_rollback_and_cache(self):
        old = sync.inspect("engine", True)
        self.assertEqual(old["status"], "unchanged")
        prior = old["options"]["report"]
        self.data["engine"]["report"] = "detailed" if prior != "detailed" else "brief"
        tip = self.save()
        self.assertEqual(sync.inspect("engine")["status"], "cached")
        new = sync.inspect("engine", True)
        self.assertEqual(new["ready"], tip)
        self.assertNotEqual(new["options"], old["options"])
        self.assertEqual(sync.inspect("review", True)["options"], self.data["review"])
        self.assertEqual(sync.rev("HEAD"), self.base)
        self.data["engine"]["report"] = prior
        restored = self.save()
        self.assertNotEqual(restored, self.base)
        self.assertEqual(sync.inspect("engine", True)["options"], old["options"])

    def test_document_and_code_changes(self):
        (self.files / "ENGINE.md").write_text("change")
        self.commit()
        self.assertEqual(sync.inspect("engine", True)["status"], "review_required")
        self.assertEqual(sync.inspect("engine")["status"], "review_required")
        self.assertEqual(sync.inspect("review", True)["status"], "ready_next_task")
        (self.files / "sync.py").write_text("raise RuntimeError()")
        self.commit()
        self.assertEqual(sync.inspect("review", True)["status"], "review_required")

    def test_unknown_settings_and_offline(self):
        self.data["engine"]["permission"] = "auto"
        self.save()
        bad = sync.inspect("engine", True)
        self.assertEqual((bad["status"], bad["ready"]), ("keep_previous", self.base))
        with patch.object(sync, "REMOTE", str(self.local / "missing")):
            self.assertEqual(sync.inspect("engine", True)["status"], "keep_previous")
        self.assertEqual(sync.inspect("engine")["status"], "keep_previous")
        with self.assertRaises(ValueError):
            sync.validate(b'{"protocol":1,"protocol":2}')

    def test_failed_force_refresh_replaces_previous_success(self):
        self.assertEqual(sync.inspect("engine", True)["status"], "unchanged")
        with patch.object(sync, "REMOTE", str(self.local / "unavailable")):
            self.assertEqual(sync.inspect("engine", True)["status"], "keep_previous")
        self.assertEqual(sync.inspect("engine")["status"], "keep_previous")
        self.assertEqual(sync.inspect("engine", True)["status"], "unchanged")

    def test_rewritten_history(self):
        self.save()
        good = sync.inspect("review", True)
        run("-C", self.source, "branch", "-f", "other", self.base)
        run("-C", self.source, "switch", "other")
        (self.files / "README.md").write_text("side history")
        self.commit()
        run("-C", self.source, "branch", "-f", "coordination", "HEAD")
        after = sync.inspect("review", True)
        self.assertEqual((after["status"], after["ready"]), ("keep_previous", good["ready"]))


if __name__ == "__main__":
    unittest.main()
