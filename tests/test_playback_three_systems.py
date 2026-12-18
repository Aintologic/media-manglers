"""Three-system playback check (cross-platform plan, 18 Dec 2026, step 1).

Runs ``tools/validation/playback_check.py`` exactly as a person runs it by hand: it opens the synthetic sample in
the Workbench's built-in player, starts it on Track 2 and plays three seconds. The same test runs on Windows,
macOS and Ubuntu 24.04; it is its own process so its Qt application never mixes with another test's.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


REPO_ROOT = Path(__file__).resolve().parents[1]
CHECK = REPO_ROOT / "tools" / "validation" / "playback_check.py"
SAMPLE = REPO_ROOT / "tests" / "fixtures" / "media" / "synthetic-two-track-5s.mkv"
SAMPLE_SHA256 = "701974d700a0b485300bafff4c77885d22d4b9c452fd88095c2d100365e9bfed"


class SyntheticSampleTest(unittest.TestCase):
    def test_the_sample_is_the_committed_synthetic_file(self) -> None:
        self.assertEqual(hashlib.sha256(SAMPLE.read_bytes()).hexdigest(), SAMPLE_SHA256)
        # Small enough to live in the repository; a real recording never does.
        self.assertLess(SAMPLE.stat().st_size, 256 * 1024)


@unittest.skipUnless(importlib.util.find_spec("PySide6"), "PySide6 is not installed in this Python")
class BuiltInPlayerPlaybackTest(unittest.TestCase):
    def test_the_built_in_player_plays_the_sample_on_this_system(self) -> None:
        environment = dict(os.environ, QT_QPA_PLATFORM="offscreen")
        # The report goes to a folder of the test's own, never to the operator's settings or library.
        with tempfile.TemporaryDirectory(dir=REPO_ROOT / "AREA51" / "TEMP" if (REPO_ROOT / "AREA51" / "TEMP").is_dir()
                                         else None) as folder:
            report_path = Path(folder) / "playback.json"
            result = subprocess.run([sys.executable, str(CHECK), "--report", str(report_path)], cwd=REPO_ROOT,
                                    env=environment, capture_output=True, text=True, timeout=180, check=False)
            self.assertEqual(result.returncode, 0, result.stdout + "\n" + result.stderr[-4000:])
            report = json.loads(report_path.read_text(encoding="utf-8"))
        self.assertTrue(report["passed"])
        self.assertEqual(report["audio_tracks"], ["Mic", "Game"])
        self.assertEqual(report["heard_track"], 2)
        self.assertGreaterEqual(report["playhead_seconds"], 3.0)
        self.assertGreaterEqual(report["frames_shown"], 20)
        self.assertEqual(report["first_frame_size"], "320x180")


if __name__ == "__main__":
    unittest.main()
