"""Check capture version against both the source and the actual import target."""
from importlib import metadata
from pathlib import Path
import re
import unittest

from eventlab import replay


class RecordingVersion(unittest.TestCase):
    def test_recorded_version_matches_the_executed_package(self):
        root = Path(__file__).resolve().parents[1]
        checkout = (root / "pyproject.toml").is_file()
        config = (root if checkout else root / "source") / "pyproject.toml"
        lines = config.read_text(encoding="utf-8")
        versions = re.findall(r'^version\s*=\s*"([^"]+)"\s*$', lines, flags=re.MULTILINE)
        self.assertEqual(versions, [replay.VERSION], "recordings would carry a different package version")
        if checkout:
            expected = root / "eventlab/replay.py"
        else:
            dist = metadata.distribution("agent-event-lab")
            expected = dist.locate_file("eventlab/replay.py")
            self.assertEqual(dist.version, replay.VERSION)
            self.assertEqual(expected.read_bytes(), (root / "source/eventlab/replay.py").read_bytes())
        self.assertEqual(Path(replay.__file__).resolve(), expected.resolve())
