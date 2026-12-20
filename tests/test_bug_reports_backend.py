"""Round A1: the Workbench runs the new (Python) version of Find my bug reports, with the previous (PowerShell)
version kept for what only it can do and for whoever asks for it in Settings.

The version is chosen once, before the job starts, and the page says which one runs. A failed job is never run
again on the other version, and the two versions never write into the same package. The job the Python version is
given carries what ``Video Mangler.ps1`` works out around its batch, and its command really starts the app's CLI.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_workbench_bug_reports as base  # noqa: E402
from media_manglers.workflows import find_bug_reports as fbr  # noqa: E402
from media_manglers_workbench import bug_reports_backend as backend  # noqa: E402
from media_manglers_workbench.bug_reports import RecordingRow, build_bug_report_settings  # noqa: E402
from media_manglers_workbench.runner import RunnerResult  # noqa: E402

REPO = Path(__file__).resolve().parents[1]


def _run_folder_with_log(root: Path, first_line: str) -> Path:
    folder = root / "run"
    package = folder / backend.PACKAGE_FOLDER
    package.mkdir(parents=True)
    (package / backend.RUN_LOG).write_text(first_line + "\n[2026-12-20 10:00:01] [INFO] more\n", encoding="utf-8")
    return folder


class ChooseBackendTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)

    def test_the_new_version_runs_unless_something_asks_for_the_previous_one(self) -> None:
        choice = backend.choose_backend({})
        self.assertEqual(choice, backend.BackendChoice(backend.PYTHON))
        self.assertEqual(choice.notice, "This run uses the new version of Find my bug reports.")

    def test_the_setting_in_advanced_runs_the_previous_version_and_says_so(self) -> None:
        for value in (True, "true", "On", 1):
            with self.subTest(value=value):
                choice = backend.choose_backend({backend.SETTING_KEY: value})
                self.assertEqual(choice.engine, backend.POWERSHELL)
                self.assertEqual(choice.notice, "This run uses the previous version of Find my bug reports, because "
                                                "you turned on “Use the previous version of Find my bug reports” in "
                                                "Settings > Advanced / Diagnostics.")
        for value in (False, "", "false", "off", 0, None):
            with self.subTest(value=value):
                self.assertEqual(backend.choose_backend({backend.SETTING_KEY: value}).engine, backend.PYTHON)

    def test_each_thing_only_the_previous_version_can_do_routes_to_it(self) -> None:
        stopped = _run_folder_with_log(self.root, "[2026-12-20 10:00:00] [INFO] Codex evidence package started")
        cases = {
            "continue a stopped package": (({}, {"continue_folder": stopped}), backend.CONTINUE_REASON),
            "a resume folder in the settings": (({"evidence_resume_root": str(stopped)}, {}), backend.CONTINUE_REASON),
            "a Full Review transcript": (({"existing_transcript_json_path": "t.json"}, {}), backend.TRANSCRIPT_REASON),
            "a skip after transcription": (({}, {"late_skip": True}), backend.LATE_SKIP_REASON),
        }
        for name, ((settings, keywords), reason) in cases.items():
            with self.subTest(name):
                choice = backend.choose_backend(settings, **keywords)
                self.assertEqual((choice.engine, choice.reason, choice.refusal), (backend.POWERSHELL, reason, ""))
                self.assertIn(reason, choice.notice)
                self.assertTrue(choice.notice.startswith("This run uses the previous version"))

    def test_a_package_the_new_version_made_is_never_continued_by_the_previous_one(self) -> None:
        made = _run_folder_with_log(self.root, "[2026-12-20 10:00:00] [INFO] Engine: Python (find-bug-reports)")
        for settings in ({}, {backend.SETTING_KEY: True}):
            with self.subTest(settings=settings):
                choice = backend.choose_backend(settings, continue_folder=made)
                self.assertEqual(choice.engine, "")
                self.assertEqual(choice.refusal, backend.PYTHON_PACKAGE_REFUSAL)
                self.assertEqual(choice.notice, backend.PYTHON_PACKAGE_REFUSAL)

    def test_which_version_made_a_package_is_read_from_its_run_log(self) -> None:
        self.assertEqual(backend.package_engine(None), "")
        self.assertEqual(backend.package_engine(self.root / "nothing-here"), "")
        made = _run_folder_with_log(self.root, "[2026-12-20 10:00:00] [INFO] Engine: Python (find-bug-reports)")
        self.assertEqual(backend.package_engine(made), backend.PYTHON)
        (made / backend.PACKAGE_FOLDER / backend.RUN_LOG).write_text("[x] [INFO] Codex evidence\n", encoding="utf-8")
        self.assertEqual(backend.package_engine(made), backend.POWERSHELL)

    def test_the_python_version_writes_the_mark_the_choice_reads(self) -> None:
        source = (REPO / "src" / "media_manglers" / "workflows" / "find_bug_reports.py").read_text(encoding="utf-8")
        self.assertIn("Engine: Python (", source, "the run log line package_engine looks for")


class PythonJobTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.recording = self.root / "a.mkv"
        self.recording.write_bytes(b"not really video")

    def _settings(self, **app_settings) -> dict:
        settings = build_bug_report_settings(app_settings, [RecordingRow(path=self.recording, track_override=3)],
                                             self.root / "run", repo_root=str(REPO))
        settings["run_control_path"] = str(self.root / "run" / "run-control.json")
        return settings

    def _job(self, settings: dict, config: dict | None = None) -> dict:
        return backend.python_job(settings, ffmpeg_exe="C:/tools/ffmpeg.exe", ffprobe_exe="C:/tools/ffprobe.exe",
                                  config=config or {})

    def test_the_job_carries_what_the_script_works_out_around_its_batch(self) -> None:
        settings = self._settings(
            whisper_model="small.en", whisper_device="GPU", evidence_track_roles="2=narration,3=never",
            evidence_transcription_glossary_entries="Brooklands=brook lands\nSimHub",
            evidence_target_project="Pit Wall", evidence_target_repo="example-org/example-project",
            evidence_application_version="1.2.3", evidence_dashboard_revision="r7",
            evidence_test_conditions="night race", evidence_configuration_notes="triple screens",
            run_low_priority=True)
        job = self._job(settings)
        loaded = fbr.Job.from_dict(job)  # the Python version accepts every key
        self.assertEqual(loaded.input_path, settings["input_path"])
        self.assertTrue(job["input_path"].endswith(".mmlist"))
        self.assertEqual(Path(job["output_folder"]), self.root / "run")
        self.assertEqual((job["ffmpeg_exe"], job["ffprobe_exe"]), ("C:/tools/ffmpeg.exe", "C:/tools/ffprobe.exe"))
        self.assertEqual((job["model_name"], job["whisper_device"]), ("small.en", "GPU"))
        self.assertEqual(job["track_roles"], "2=narration,3=never")
        self.assertEqual(job["audio_stream_selections"], json.loads(settings["evidence_audio_stream_selections_json"]))
        self.assertEqual(job["transcription_glossary_entries"], ["Brooklands=brook lands;SimHub"])
        self.assertEqual(job["target_repo"], "example-org/example-project")
        self.assertEqual(job["run_metadata"], {
            "target_project": "Pit Wall", "target_repository": "example-org/example-project",
            "application_version": "1.2.3", "profile_setup_name": settings.get("evidence_profile_setup_name", ""),
            "dashboard_revision": "r7", "test_conditions": "night race", "configuration_notes": "triple screens"})
        self.assertEqual(Path(job["run_control_path"]), self.root / "run" / "run-control.json")
        self.assertTrue(job["low_priority"])
        self.assertEqual(job["handoff_mode"], "Local")
        self.assertFalse(job["audio_stream_selection_confirmed"])

    def test_blank_settings_take_the_scripts_own_defaults(self) -> None:
        job = self._job({"input_path": "x.mmlist", "output_folder": "out"})
        self.assertEqual((job["model_name"], job["whisper_device"], job["stop_after"], job["render_density"]),
                         ("base.en", "Auto", "Package", "Compact"))
        self.assertEqual(job["frame_offsets"], list(backend.DEFAULT_FRAME_OFFSETS))
        self.assertEqual((job["frame_cadence_seconds"], job["max_frames_per_candidate"]), (15, 24))
        self.assertEqual(job["transcription_glossary_entries"], [])
        dense = self._job({"input_path": "x", "output_folder": "o", "evidence_render_density": "Dense"})
        self.assertEqual((dense["frame_cadence_seconds"], dense["max_frames_per_candidate"]), (1, 220))

    def test_the_racing_profile_means_english_and_sparse_speech_as_the_script_says(self) -> None:
        self.assertEqual(backend.narration_defaults("", "Auto", "iRacing evidence"), ("en", "Sparse"))
        self.assertEqual(backend.narration_defaults("de", "Dense", "iRacing evidence"), ("de", "Dense"))
        self.assertEqual(backend.narration_defaults("", "", "Other"), ("", "Auto"))

    def test_a_target_repository_in_the_wrong_shape_is_refused_in_the_scripts_words(self) -> None:
        with self.assertRaises(ValueError) as caught:
            self._job({"input_path": "x", "output_folder": "o", "evidence_target_repo": "not a repo"})
        self.assertEqual(str(caught.exception), backend.TARGET_REPO_MESSAGE)

    def test_the_local_config_fills_what_the_settings_leave_blank_and_is_only_read(self) -> None:
        appdata = self.root / "appdata"
        config_file = appdata / "MediaManglers" / "config.json"
        config_file.parent.mkdir(parents=True)
        config_file.write_text(json.dumps({"evidence": {
            "targetRepo": "example-org/from-config", "customMarkers": ["BUG"], "customDomainTerms": "Pit Wall",
            "repoMapPath": "C:/maps/repos.json"}}), encoding="utf-8-sig")
        before = config_file.read_bytes()
        config = backend.user_config(str(appdata))
        job = self._job({"input_path": "x", "output_folder": "o"}, config)
        self.assertEqual((job["target_repo"], job["custom_markers"], job["custom_domain_terms"], job["repo_map_path"]),
                         ("example-org/from-config", ["BUG"], ["Pit Wall"], "C:/maps/repos.json"))
        given = self._job({"input_path": "x", "output_folder": "o", "evidence_target_repo": "example-org/given",
                           "evidence_custom_markers": "FIX;TODO"}, config)
        self.assertEqual((given["target_repo"], given["custom_markers"]), ("example-org/given", ["FIX", "TODO"]))
        self.assertEqual(config_file.read_bytes(), before)
        self.assertEqual(backend.user_config(str(self.root / "no-config-here")), {})


class PythonCommandTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)

    def test_the_command_runs_the_cli_with_the_workbenchs_own_source_and_the_whisper_python(self) -> None:
        resources = base._resources()
        job = {"input_path": "x.mmlist", "output_folder": str(self.root)}
        command = backend.python_command(resources, self.root, job)
        python, flag, bootstrap, *rest = command.argv
        self.assertEqual((python, flag), ("py", "-c"))
        self.assertIn(repr(str(REPO / "src")), bootstrap)
        self.assertIn("from media_manglers.cli import main", bootstrap)
        self.assertEqual(rest, ["find-bug-reports", "--request-file", str(self.root / backend.REQUEST_FILE),
                                "--result-file", str(self.root / backend.RESULT_FILE)])
        written = json.loads((self.root / backend.REQUEST_FILE).read_text(encoding="utf-8"))
        self.assertEqual(written, {"payload": job})
        self.assertNotIn(str(self.root), command.preview.replace(str(self.root / backend.REQUEST_FILE), ""))

    def test_a_missing_python_or_source_folder_is_said_before_anything_starts(self) -> None:
        from dataclasses import replace

        for resources, words in ((replace(base._resources(), python_exe=""), "Speech recognition"),
                                 (replace(base._resources(), backend_source_root=None), "helpers")):
            with self.subTest(words=words), self.assertRaises(ValueError) as caught:
                backend.python_command(resources, self.root, {})
            self.assertIn(words, str(caught.exception))
            self.assertFalse((self.root / backend.REQUEST_FILE).exists())

    def test_the_command_really_starts_the_cli_and_a_refused_job_says_why_on_an_error_line(self) -> None:
        from dataclasses import replace

        resources = replace(base._resources(), python_exe=sys.executable)
        job = {"input_path": "x.mmlist", "output_folder": str(self.root), "stop_after": "Bogus"}
        command = backend.python_command(resources, self.root, job)
        done = subprocess.run(command.argv, capture_output=True, text=True, timeout=120,
                              env={**os.environ, "PYTHONPATH": ""})
        self.assertEqual(done.returncode, 1, done.stderr)
        result = json.loads((self.root / backend.RESULT_FILE).read_text(encoding="utf-8"))
        self.assertFalse(result["ok"])
        self.assertIn("stop_after must be one of", result["error"])


class FailingBackend(base.ScriptedBackend):
    """The new version stops with an error."""

    def run(self, command, on_log=None, *, cwd=None) -> RunnerResult:
        self.argv = list(command.argv)
        self.job = base.job_of(self.argv)
        line = "ERROR: Speech recognition is not set up yet, so Local Whisper cannot run."
        if on_log:
            on_log("stdout", line)
        return RunnerResult(status="failed", exit_code=1, stdout_lines=[line], error=line[len("ERROR: "):])


class StoppedBackend(base.ScriptedBackend):
    def run(self, command, on_log=None, *, cwd=None) -> RunnerResult:
        self.argv = list(command.argv)
        self.job = base.job_of(self.argv)
        return RunnerResult(status="cancelled", exit_code=1, stdout_lines=[], error="")


class PageTests(unittest.TestCase):
    setUpClass = classmethod(base.BugReportsPageTests.setUpClass.__func__)
    setUp = base.BugReportsPageTests.setUp
    tearDown = base.BugReportsPageTests.tearDown
    _window = base.BugReportsPageTests._window
    _wait_for_results = base.BugReportsPageTests._wait_for_results

    def _run(self, window, *rows: str) -> object:
        page = window.bug_reports_page
        page.add_recordings([self.recordings / name for name in rows or ("a.mkv", "b.mkv")])
        page.start()
        self._wait_for_results(page)
        return page

    def test_the_new_version_runs_by_default_and_the_page_says_so(self) -> None:
        window = self._window()
        page = self._run(window)
        backend_run = base.ScriptedBackend.instances[-1]
        self.assertIn("find-bug-reports", backend_run.argv)
        self.assertNotIn("-CodexEvidencePackage", backend_run.argv)
        self.assertEqual(Path(backend_run.job["output_folder"]), page.run_folder)
        self.assertEqual(page.engine_notice.text(), "This run uses the new version of Find my bug reports.")
        self.assertFalse(page.engine_notice.isHidden())
        self.assertEqual(page.run_settings["bug_reports_engine"], backend.PYTHON)
        # The request sits beside the package, where the run's other files are; never in a temp folder.
        self.assertTrue((page.run_folder / backend.REQUEST_FILE).is_file())

    def test_the_setting_runs_the_previous_version_and_the_page_says_why(self) -> None:
        window = self._window()
        window.app_settings[backend.SETTING_KEY] = True
        page = self._run(window)
        argv = base.ScriptedBackend.instances[-1].argv
        self.assertIn("-CodexEvidencePackage", argv)
        self.assertEqual(Path(argv[argv.index("-OutputFolder") + 1]), page.run_folder)
        self.assertIn("previous version", page.engine_notice.text())
        self.assertIn("Settings > Advanced / Diagnostics", page.engine_notice.text())
        self.assertEqual(page.run_settings["bug_reports_engine"], backend.POWERSHELL)

    def test_the_setting_is_on_the_advanced_tab_and_is_saved(self) -> None:
        from PySide6.QtWidgets import QPushButton

        window = self._window()
        box = window.settings_bug_reports_previous
        self.assertEqual(box.text(), backend.SETTING_LABEL)
        self.assertFalse(box.isChecked(), "off unless the user turns it on")
        box.setChecked(True)
        save = next(button for button in window.findChildren(QPushButton) if button.text() == "Save settings")
        with patch("media_manglers_workbench.app.QMessageBox.information"):
            save.click()
        self.assertTrue(window.app_settings[backend.SETTING_KEY])
        saved = json.loads((self.root / "settings.json").read_text(encoding="utf-8"))["settings"]
        self.assertTrue(saved[backend.SETTING_KEY])
        window.app_settings[backend.SETTING_KEY] = False
        window._load_settings_controls()
        self.assertFalse(box.isChecked())

    def test_a_failed_run_is_never_run_again_on_the_previous_version(self) -> None:
        window = self._window()
        window.runner_factory = FailingBackend
        page = self._run(window)
        self.assertEqual(len(base.ScriptedBackend.instances), 1, "one job, on one version")
        self.assertIn("find-bug-reports", base.ScriptedBackend.instances[0].argv)
        self.assertIsNone(window.runner_thread)
        self.assertEqual(page.summary.status, "failed")
        self.assertIn("Speech recognition is not set up", page.results_detail.text())
        self.assertEqual(page.engine_notice.text(), backend.PYTHON_NOTICE)

    def test_a_partial_run_of_the_new_version_keeps_the_package_and_names_the_failed_recordings(self) -> None:
        window = self._window()
        base.ScriptedBackend.exit_code = 2
        base.ScriptedBackend.lines = [
            "[1/2] Codex evidence transcript: a.mkv",
            "FAIL Codex evidence transcript C:/recordings/a.mkv",
            "  The audio could not be read.",
            "[2/2] Codex evidence transcript: b.mkv",
            base.PROGRESS % ("b.mkv", "Transcription completed: b.mkv"),
            "",
            "==== Codex Evidence Summary ====",
            "Package INCOMPLETE: 1 of 2 recording(s) could not be used",
            "Recordings that need attention:",
            "  - a.mkv: The audio could not be read.",
            "ERROR: 1 recording(s) could not be used; the package covers the rest. a.mkv: The audio could not be read.",
        ]
        page = self._run(window)
        self.assertEqual(page.summary.status, "complete_with_problems")
        self.assertIsNotNone(page.summary.package_root, "the good results are kept")
        self.assertTrue((page.summary.package_root / "manifest.json").is_file())
        self.assertEqual(page.summary.problems, ["a.mkv: The audio could not be read."])
        self.assertIn("could not be used", page.results_headline.text())
        self.assertIn("a.mkv: The audio could not be read.", page.results_detail.text())
        self.assertEqual(window.progress_heartbeat.text(), "Completed with problems")
        self.assertTrue(page.fix_button.isVisibleTo(page))

    def test_fix_and_continue_after_the_new_version_makes_a_new_package(self) -> None:
        window = self._window()
        base.ScriptedBackend.exit_code = 2
        base.ScriptedBackend.lines = ["FAIL Codex evidence transcript a.mkv", "  - a.mkv: no voice track was found"]
        page = self._run(window, "a.mkv")
        first = page.run_folder
        page.fix_and_continue()
        self.assertIsNone(page.continue_folder)
        self.assertEqual(page.start_button.text(), "Find bug reports")
        self.assertIn("makes a new package", page.status_sentence.text())
        base.ScriptedBackend.exit_code = 0
        page.start()
        self._wait_for_results(page)
        self.assertNotEqual(page.run_folder, first, "never into the package the new version made")
        self.assertIn("find-bug-reports", base.ScriptedBackend.instances[-1].argv)

    def test_a_stopped_run_of_the_new_version_is_not_offered_for_continue(self) -> None:
        window = self._window()
        window.runner_factory = StoppedBackend
        page = window.bug_reports_page
        page.add_recordings([self.recordings / "a.mkv", self.recordings / "b.mkv"])
        page.start()
        page.run_folder.mkdir(parents=True, exist_ok=True)
        self._wait_for_results(page)
        self.assertIsNone(page.continue_folder)
        self.assertEqual(page.start_button.text(), "Find bug reports")
        self.assertIn("cannot continue a stopped package yet", page.status_sentence.text())
        self.assertIsNone(window.records.stopped_bug_run())
        self.assertEqual([row.path.name for row in page.rows], ["a.mkv", "b.mkv"], "the recordings stay chosen")

    def test_a_kept_stopped_run_the_new_version_made_is_forgotten_at_start(self) -> None:
        window = self._window()
        made = _run_folder_with_log(self.root, "[2026-12-20 10:00:00] [INFO] Engine: Python (find-bug-reports)")
        window.records.set_stopped_bug_run({"folder": str(made), "recordings": [str(self.recordings / "a.mkv")],
                                            "tracks": {}}, run_id="")
        window._closing_after_smoke = True
        window.close()
        self.app.processEvents()
        window = self._window()
        self.assertIsNone(window.bug_reports_page.continue_folder)
        self.assertIsNone(window.records.stopped_bug_run())
        self.assertTrue(made.is_dir(), "the stopped package stays where it is")


if __name__ == "__main__":
    unittest.main()
