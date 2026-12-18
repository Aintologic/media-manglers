"""The portable hand-off removes macOS and Linux paths as it removes Windows ones (cross-platform plan, D4).

Every sample below is made up: invented people, drives and file names, in the forms a Mac
(``/Users``, ``/Volumes``, ``/private/var/folders``) and Ubuntu (``/home``, ``/media``, ``/mnt``) really use.
They are written into a package's text, JSON and JSON Lines files and into a binary file, and the tests prove
that none of them reaches the ZIP, that each was counted, and that a binary file still holding one stops the ZIP.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from media_manglers.core import local_paths  # noqa: E402
from media_manglers.core.session_review import (  # noqa: E402
    _PORTABLE_REDACTED,
    build_portable_agent_zip,
    build_session_review,
    write_session_review_artifacts,
)
from tests.test_session_review import _candidate  # noqa: E402

# Invented people, drives and folders that must never appear in a portable package. A whole path given as a
# value keeps its own file name, as a Windows one always has (the agent needs to know which recording); a path in
# running text goes whole, file name and all.
PRIVATE_NAMES = ("example-driver", "synthetic-racer", "RacingVault", "PitLaneArchive", "garage-drive", "zq3kd8")
FILE_NAMES_IN_TEXT = ("sunday-sprint", "monza-practice", "whisper-chunk", "clip-0417", "race-day")

MAC_PATHS = (
    "/Users/example-driver/Movies/sunday-sprint.mkv",
    "/Volumes/RacingVault/obs/2026-12-01 monza-practice.mkv",
    "/private/var/folders/zq3kd8/T/whisper-chunk.wav",
    "/var/folders/zq3kd8/T/clip-0417.mp4",
)
LINUX_PATHS = (
    "/home/synthetic-racer/Videos/sunday-sprint.mkv",
    "/media/synthetic-racer/PitLaneArchive/race-day.mkv",
    "/mnt/garage-drive/obs/monza-practice.mkv",
    "/run/media/synthetic-racer/PitLaneArchive/race-day.mkv",
    "/tmp/example-driver-scratch/frame.png",
    "/mnt/c/Users/example-driver/Videos/monza-practice.mkv",
)
ALL_PATHS = MAC_PATHS + LINUX_PATHS


class PosixPathDetectorTests(unittest.TestCase):
    def test_every_mac_and_linux_form_is_found_in_running_text(self) -> None:
        for path in ALL_PATHS:
            with self.subTest(path=path):
                text = f"Recorded to {path} before the race."
                cleaned, count = local_paths.strip_posix_paths(text, "<gone>")
                self.assertEqual(count, 1)
                self.assertTrue(cleaned.startswith("Recorded to <gone>"), cleaned)
                self.assertEqual(local_paths.count_posix_paths(cleaned), 0)

    def test_a_backticked_path_with_spaces_goes_whole(self) -> None:
        text = "Source: `/Volumes/RacingVault/obs/2026-12-01 monza-private session.mkv` (OBS)"
        cleaned, count = local_paths.strip_posix_paths(text, "<gone>")
        self.assertEqual(cleaned, "Source: <gone> (OBS)")
        self.assertEqual(count, 1)

    def test_file_addresses_are_local_paths_too(self) -> None:
        cleaned, count = local_paths.strip_posix_paths("open file:///Users/example-driver/Movies/a.mkv now", "<gone>")
        self.assertEqual((cleaned, count), ("open <gone> now", 1))

    def test_the_letter_case_of_the_private_folders_does_not_matter(self) -> None:
        for path in ("/users/example-driver/a.mkv", "/VOLUMES/RacingVault/a.mkv", "/Home/synthetic-racer/a.mkv"):
            with self.subTest(path=path):
                self.assertEqual(local_paths.count_posix_paths(f"see {path}"), 1)

    def test_web_addresses_relative_paths_and_ordinary_words_are_left_alone(self) -> None:
        harmless = (
            "https://github.com/owner/sim-tools/home/issues",
            "https://example.com/Users/profile and https://example.com/media/clip",
            "relative/home/notes.md and ./mnt/drive and ../media/clip.mkv",
            "and/or 12/18/2026 km/h 1/2 lap",
            "the /home page, the /tmp folder, the /media button",
            "/usr/bin/ffmpeg and /opt/homebrew/bin/ffmpeg",
        )
        with mock.patch.dict(os.environ, {"HOME": "/nonexistent-home-for-test", "TMPDIR": "/nonexistent-tmp",
                                          "TEMP": "", "TMP": ""}), \
                mock.patch.object(local_paths, "_home", return_value="/nonexistent-home-for-test"), \
                mock.patch.object(local_paths.tempfile, "gettempdir", return_value="/nonexistent-tmp"):
            for text in harmless:
                with self.subTest(text=text):
                    self.assertEqual(local_paths.strip_posix_paths(text, "<gone>"), (text, 0))

    def test_this_computers_own_folders_count_wherever_they_are(self) -> None:
        environ = {"HOME": "/srv/people/example-driver", "TMPDIR": "/scratch/example-driver-tmp"}
        text = "notes in /srv/people/example-driver/notes.md, temp /scratch/example-driver-tmp/a.wav, out /data/pkg-example-driver"
        cleaned, count = local_paths.strip_posix_paths(text, "<gone>", ("/data/pkg-example-driver",), environ)
        self.assertEqual(count, 3)
        self.assertNotIn("example-driver", cleaned)

    def test_a_whole_path_keeps_only_what_is_safe(self) -> None:
        self.assertEqual(local_paths.portable_posix_name("/Users/example-driver/Movies/race.mkv"), "race.mkv")
        self.assertEqual(local_paths.portable_posix_name("/out/pkg/frames/a.png", "/out/pkg"), "frames/a.png")
        for bare in ("/Users/example-driver", "/home/synthetic-racer/", "/Volumes/RacingVault", "/media/synthetic-racer/PitLaneArchive",
                     "/run/media/synthetic-racer/PitLaneArchive", "/mnt/garage-drive"):
            with self.subTest(bare=bare):
                self.assertEqual(local_paths.portable_posix_name(bare), "", "a person or drive name alone is kept out")

    def test_binary_text_is_checked_for_mac_and_linux_paths(self) -> None:
        self.assertEqual(local_paths.count_posix_paths_in_binary_text("xx /Users/example-driver/a.mkv yy"), 1)
        self.assertEqual(local_paths.count_posix_paths_in_binary_text("xx /Volumes/RacingVault yy"), 1)
        self.assertEqual(local_paths.count_posix_paths_in_binary_text("https://h.example/home/page"), 0)


class PortableZipPosixTests(unittest.TestCase):
    def setUp(self) -> None:
        self.session = build_session_review(
            candidates=[_candidate("ticket-001", 5, "The relative delta overlay loses sector colors.")],
            review_needed=[], marker_audit={})

    def _package(self, root: Path) -> None:
        write_session_review_artifacts(root, self.session)
        (root / "local-fields.json").write_text(json.dumps({
            "mac_sources": list(MAC_PATHS),
            "linux_sources": list(LINUX_PATHS),
            "source_path": "/Users/example-driver/Movies/sunday-sprint.mkv",
            "drive": "/Volumes/RacingVault",
            "home": "/home/synthetic-racer",
            "inside_package": str(root.resolve() / "evidence_items" / "ticket-001" / "ticket.md"),
            "note": "Saved from /media/synthetic-racer/PitLaneArchive/race-day.mkv to /tmp/example-driver-scratch/x.png",
        }), encoding="utf-8")
        (root / "notes.md").write_text("\n".join(
            [f"- Source: `{path}`" for path in MAC_PATHS] + [f"- Copied from {path} ok" for path in LINUX_PATHS]
            + [f"- Package folder: {root.resolve()}"]), encoding="utf-8")
        (root / "events.jsonl").write_text("\n".join(
            json.dumps({"event": "read", "path": path}) for path in ALL_PATHS) + "\nnot json /home/synthetic-racer/x.mkv\n",
            encoding="utf-8")

    def test_no_mac_or_linux_path_reaches_the_zip(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._package(root)
            result = build_portable_agent_zip(root, max_size_mb=2)
            privacy = json.loads((root / "PORTABLE_PRIVACY_REPORT.json").read_text(encoding="utf-8"))
            with zipfile.ZipFile(result["zip_path"]) as archive:
                texts = {name: archive.read(name).decode("utf-8", errors="replace") for name in archive.namelist()}
            root_text = str(root.resolve())

        combined = "\n".join(texts.values())
        for name in PRIVATE_NAMES:
            self.assertNotIn(name.casefold(), combined.casefold(), f"{name} reached the portable ZIP")
        self.assertNotIn(root_text, combined, "the package's own folder is not named")
        self.assertEqual(local_paths.count_posix_paths(combined), 0)
        self.assertEqual(result["privacy_status"], "passed")
        self.assertEqual(privacy["residual_match_count_by_category"]["local_path"], 0)
        self.assertGreaterEqual(privacy["sanitized_value_count_by_category"]["local_path"], 2 * len(ALL_PATHS))

        for name in FILE_NAMES_IN_TEXT:
            self.assertNotIn(name, texts["notes.md"], f"{name} was left in running text")
            self.assertNotIn(name, texts["events.jsonl"].split("not json")[-1])
        fields = json.loads(texts["local-fields.json"])
        self.assertEqual(fields["source_path"], "sunday-sprint.mkv", "a whole path keeps only its file name")
        self.assertEqual(fields["mac_sources"][1], "2026-12-01 monza-practice.mkv")
        self.assertEqual(fields["drive"], _PORTABLE_REDACTED, "a bare drive name is kept out")
        self.assertEqual(fields["home"], _PORTABLE_REDACTED, "a bare home folder is kept out")
        self.assertEqual(fields["inside_package"], "evidence_items/ticket-001/ticket.md",
                         "a path inside the package becomes its place in the package")
        self.assertIn(_PORTABLE_REDACTED, fields["note"])

    def test_a_whole_mac_path_keeps_its_file_name_as_a_windows_one_does(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            write_session_review_artifacts(root, self.session)
            (root / "fields.json").write_text(json.dumps({
                "mac": "/Users/someone/Movies/lap-17.mkv",
                "windows": "C:\\Users\\someone\\Videos\\lap-17.mkv",
            }), encoding="utf-8")
            result = build_portable_agent_zip(root, max_size_mb=2)
            with zipfile.ZipFile(result["zip_path"]) as archive:
                fields = json.loads(archive.read("fields.json"))
        self.assertEqual(fields, {"mac": "lap-17.mkv", "windows": "lap-17.mkv"})

    def test_a_binary_file_holding_a_mac_or_linux_path_stops_the_zip(self) -> None:
        for path in ("/Users/example-driver/Movies/race.mkv", "/home/synthetic-racer/Videos/race.mkv",
                     "/Volumes/RacingVault/race.mkv", "/media/synthetic-racer/PitLaneArchive/race.mkv",
                     "/mnt/garage-drive/race.mkv"):
            with self.subTest(path=path), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                write_session_review_artifacts(root, self.session)
                (root / "opaque.bin").write_bytes(b"\x00\x01binary-prefix " + path.encode() + b" suffix\xff")
                with self.assertRaisesRegex(RuntimeError, "privacy preflight failed"):
                    build_portable_agent_zip(root, max_size_mb=2)
                privacy = json.loads((root / "PORTABLE_PRIVACY_REPORT.json").read_text(encoding="utf-8"))
                status = json.loads((root / "PACKAGE_STATUS.json").read_text(encoding="utf-8"))
                self.assertEqual(privacy["status"], "failed")
                self.assertGreater(privacy["residual_match_count_by_category"]["local_path"], 0)
                self.assertFalse(privacy["matched_values_recorded"])
                self.assertEqual(status["status"], "failed_privacy")
                self.assertFalse((root / "ticket-agent-handoff.zip").exists())

    def test_the_privacy_report_never_records_what_it_matched(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            self._package(root)
            build_portable_agent_zip(root, max_size_mb=2)
            report = (root / "PORTABLE_PRIVACY_REPORT.json").read_text(encoding="utf-8")
        for name in PRIVATE_NAMES:
            self.assertNotIn(name, report)


class ErrorTextPosixTests(unittest.TestCase):
    def test_a_run_error_hides_mac_and_linux_paths_as_it_hides_windows_ones(self) -> None:
        from media_manglers_workbench.app import _operator_error_text  # noqa: PLC0415

        for path in ALL_PATHS:
            with self.subTest(path=path):
                error = f"All-track transcription failed. Wrote manifests to {path} and stopped"
                self.assertEqual(_operator_error_text(error),
                                 "All-track transcription failed. Wrote manifests to <local path>")
                self.assertIn(path, _operator_error_text(error, redact_paths=False), "on screen it is kept whole")
        self.assertEqual(_operator_error_text("/Users/example-driver/Movies/race day.mkv"), "Processing failed.")


if __name__ == "__main__":
    unittest.main()
