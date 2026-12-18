"""Find my bug reports in Python (cross-platform plan, A1).

The first test runs the whole workflow on three synthetic recordings and compares the package, file by file, with
the one the PowerShell version made from the same recordings (``tests/fixtures/workflow3``). The rest check the
small rules the PowerShell version follows, and that what is not moved yet is refused in plain words.
"""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from media_manglers.workflows import find_bug_reports as fbr

REPO = Path(__file__).resolve().parents[1]
REFERENCE = REPO / "tests" / "fixtures" / "workflow3" / "reference-summary.json"
_spec = importlib.util.spec_from_file_location("workflow3_reference",
                                               REPO / "tools" / "validation" / "workflow3_reference.py")
ref = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ref)

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")


@unittest.skipUnless(FFMPEG and FFPROBE, "FFmpeg makes the synthetic recordings")
class SameAsThePowerShellVersionTests(unittest.TestCase):
    def setUp(self) -> None:
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.work = Path(self._folder.name).resolve()

    def test_the_package_matches_the_powershell_versions_file_by_file(self) -> None:
        package = ref.run_python(self.work, FFMPEG, FFPROBE)
        expected = json.loads(REFERENCE.read_text(encoding="utf-8"))
        actual = ref.summarise(package, self.work / "recordings", self.work)
        self.assertEqual(sorted(actual["files"]), sorted(expected["files"]), "the same files, in the same places")
        self.assertEqual(ref.differences(expected, actual), [])
        result = json.loads((self.work / "result.json").read_text(encoding="utf-8"))
        self.assertEqual((result["CompletedCount"], result["ProblemCount"], result["CandidateCount"],
                          result["DetectedCandidateCount"], result["UnrenderedCandidateCount"]), (3, 0, 1, 3, 2))
        self.assertFalse(list(package.rglob("*.wav")), "no working audio is left in the package")
        self.assertFalse(list(package.rglob("*.partial.*")), "no half-made file is left in the package")

    def test_a_recording_you_skipped_leaves_nothing_in_the_package(self) -> None:
        package = ref.run_python(self.work, FFMPEG, FFPROBE, skip=("b-session.mkv",))
        stage = json.loads((package / fbr.STAGE_MANIFEST).read_text(encoding="utf-8"))
        statuses = {source["source_id"].split("-")[0]: source["status"] for source in stage["sources"]}
        self.assertEqual(statuses, {"a": "completed", "b": "operator_skipped", "c": "completed"})
        skipped = next(source["source_id"] for source in stage["sources"] if source["status"] == "operator_skipped")
        left = [path.relative_to(package).as_posix() for path in package.rglob("*") if skipped in path.name]
        self.assertEqual(left, [], "no transcript, audio, screenshot or video of the skipped recording")
        result = json.loads((self.work / "result.json").read_text(encoding="utf-8"))
        self.assertEqual((result["CompletedCount"], result["ProblemCount"]), (2, 0))


class SmallRulesTests(unittest.TestCase):
    def test_a_source_id_is_the_name_and_a_hash_of_the_lowercased_path(self) -> None:
        # The value the PowerShell version gave this path in the reference run.
        path = Path("/home/user/media-manglers/AREA51/TEMP/w3ref/ps-run/a-session.mkv")
        self.assertEqual(fbr.source_id(path), "a-session-96f00a982a")
        self.assertEqual(fbr.source_id(Path("/x/" + "n" * 90 + "_.mkv"))[:81], "n" * 80 + "-")

    def test_a_long_id_is_shortened_so_every_package_path_fits(self) -> None:
        root = Path("/" + "r" * 150)
        logical = "long-recording-name-" + "x" * 40 + "-0123456789"
        physical, shortened = fbr.physical_source_id(logical, root)
        self.assertTrue(shortened)
        self.assertLessEqual(len(str(root)) + fbr._LONGEST_SUFFIX + len(physical), fbr.PATH_BUDGET)
        self.assertEqual(fbr.physical_source_id("short-0123456789", root), ("short-0123456789", False))
        with self.assertRaises(fbr.WorkflowError):
            fbr.physical_source_id(logical, Path("/" + "r" * 200))

    def test_numbers_are_written_as_the_powershell_version_writes_them(self) -> None:
        self.assertEqual([fbr.seconds_text(value) for value in (0, -3, 2.5, 19.75, 1 / 3)],
                         ["0", "0", "2.5", "19.75", "0.333"])
        self.assertEqual([fbr.number_text(value) for value in (20.0, 1234.567)], ["20", "1234.567"])

    def test_track_roles_are_read_as_the_powershell_version_reads_them(self) -> None:
        roles = fbr.parse_track_roles("2 = Narration; 3=game, 0=narration, x=never, 4=music")
        self.assertEqual(roles, {"2": "narration", "3": "never"})
        self.assertEqual(fbr.track_roles_key({"10": "never", "2": "narration"}), "2=narration,10=never")

    def test_a_problem_is_said_in_one_plain_line(self) -> None:
        self.assertIn("could not tell which track", fbr.problem_reason(
            {"status": "failed", "error_message": "Multiple audio tracks: the app could not tell."}))
        self.assertEqual(fbr.problem_reason({"status": "failed", "error_message": "First part. Second part."}),
                         "First part.")
        self.assertEqual(fbr.problem_reason({"status": "no_narration", "error_message": ""}),
                         "no narration found - no audio track has clear speech in this recording")

    def test_a_listing_keeps_its_order_and_drops_repeats(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("b.mkv", "a.MP4", "notes.txt"):
                (root / name).write_bytes(b"x")
            listing = root / "run.mmlist"
            listing.write_text("# a comment\n\n" + "\n".join(f'"{root / name}"' for name in
                                                            ("b.mkv", "a.MP4", "notes.txt", "b.mkv")),
                               encoding="utf-8-sig")
            found, base, from_listing = fbr.find_recordings(str(listing))
            self.assertEqual([path.name for path in found], ["b.mkv", "a.MP4"])
            self.assertTrue(from_listing)
            found, base, from_listing = fbr.find_recordings(folder)
            self.assertEqual(([path.name for path in found], base, from_listing), (["a.MP4", "b.mkv"], root, False))
            listing.write_text(str(root / "missing.mkv"), encoding="utf-8")
            with self.assertRaisesRegex(fbr.WorkflowError, "Recording in the list was not found"):
                fbr.find_recordings(str(listing))
            with self.assertRaisesRegex(fbr.WorkflowError, "Unsupported video file type"):
                fbr.find_recordings(str(root / "notes.txt"))


class JobTests(unittest.TestCase):
    def test_what_is_not_moved_yet_is_refused_in_plain_words(self) -> None:
        for key, words in (("resume_root", "Continuing an earlier package"),
                           ("existing_transcript_json_path", "Reusing a Full Review transcript")):
            with self.subTest(key=key), self.assertRaisesRegex(fbr.WorkflowError, words):
                fbr.Job.from_dict({"input_path": "x", "output_folder": "y", key: "z"})

    def test_a_job_from_another_version_or_with_unknown_settings_is_refused(self) -> None:
        with self.assertRaisesRegex(fbr.WorkflowError, "version 2"):
            fbr.Job.from_dict({"schema_version": 2, "input_path": "x", "output_folder": "y"})
        with self.assertRaisesRegex(fbr.WorkflowError, "does not know: colour"):
            fbr.Job.from_dict({"input_path": "x", "output_folder": "y", "colour": "red"})
        with self.assertRaisesRegex(fbr.WorkflowError, "stop_after must be one of"):
            fbr.Job.from_dict({"input_path": "x", "output_folder": "y", "stop_after": "Later"})

    def test_a_job_round_trips_through_its_dictionary(self) -> None:
        job = fbr.Job(input_path="x", output_folder="y", audio_stream_index=2, track_roles="2=narration")
        self.assertEqual(fbr.Job.from_dict(job.to_dict()), job)

    def test_the_command_line_says_why_a_job_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            request, result = Path(folder) / "request.json", Path(folder) / "result.json"
            request.write_text(json.dumps({"payload": {"input_path": "x", "output_folder": "y",
                                                       "resume_root": "z"}}), encoding="utf-8")
            env = dict(os.environ, PYTHONPATH=str(REPO / "src"))
            done = subprocess.run([sys.executable, "-m", "media_manglers", "find-bug-reports", "--request-file",
                                   str(request), "--result-file", str(result)], env=env, capture_output=True,
                                  text=True, timeout=120)
            self.assertEqual(done.returncode, 1, done.stderr)
            answer = json.loads(result.read_text(encoding="utf-8"))
            self.assertFalse(answer["ok"])
            self.assertIn("Continuing an earlier package", answer["error"])


if __name__ == "__main__":
    unittest.main()
