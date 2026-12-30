"""The documented reproduction entry points must work from the repository root."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
EXPERIMENT = ROOT / "experiments/2026-12-25-local-model"


class ExperimentEntryPointTests(unittest.TestCase):
    def run_help(self, *args):
        return subprocess.run([sys.executable, "-B", "-E", "-S", "-X", "utf8", *map(str, args)],
                              cwd=ROOT, capture_output=True, encoding="utf-8", timeout=30)

    def test_path_execution_help_works(self):
        for script in ("run_matrix.py", "summarize.py", "make_summary.py", "context_probe.py"):
            with self.subTest(script=script):
                result = self.run_help(EXPERIMENT / script, "--help")
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_module_execution_help_works(self):
        for module in ("run_matrix", "summarize", "make_summary", "context_probe"):
            with self.subTest(module=module):
                result = self.run_help("-m", f"experiments.2026-12-25-local-model.{module}", "--help")
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_context_probe_refuses_existing_target_before_calling_a_model(self):
        # The documented UTF-8 run must not depend on the system locale or an
        # inherited child stream encoding. Verify the exact path, not just ASCII.
        with tempfile.TemporaryDirectory(prefix="复核-") as tmp, patch.dict(
                os.environ, {"PYTHONIOENCODING": "ascii"}):
            target = Path(tmp) / "context-llama3.1-8b-batch.json"
            target.write_text("keep", encoding="utf-8")
            result = self.run_help(EXPERIMENT / "context_probe.py", "llama3.1:8b", "batch",
                                   "--outdir", tmp, "--no-warm")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("refusing to overwrite", result.stderr)
            self.assertIn(str(target), result.stderr)
            self.assertEqual(target.read_text(encoding="utf-8"), "keep")


if __name__ == "__main__":
    unittest.main()
