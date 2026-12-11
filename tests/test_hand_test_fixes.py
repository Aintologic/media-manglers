"""The Workbench's side of the Wave I-C hand-test fixes.

In the hand test a review with every option left as it is (New > Full Review, a web video, Start) stopped at the
transcript: New Review always used the model medium, which the first launch had not downloaded and which did not fit in
the Sandbox's memory; the Progress page said "Failed" with "<local path>" for a reason; the model download showed no
progress across the top of the window; and the missing-tools bar showed while the first-launch setup was fixing just
that. These tests hold each fix:

* A: the review model is chosen at first launch from this PC's memory, offered in the one question, and New Review uses
  it; a model saved in Settings keeps its place.
* B: at Start, a model that does not fit is said before anything runs, with one that fits offered, and a model that is
  not on this PC is offered for download right there, after which the review starts by itself.
* C: a package finished without its transcript ends the run as Partial, with the reason.
* D: a failed run's reason is shown whole on screen, paths included.
* E: every download shows on the banner across the top with its percent and time left, and ends in one short line.
* F: the bar waits while the first-launch question is open and its setup runs.
* G: the bar's wording for one tool.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest import mock

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from media_manglers.core import speech_setup, web_tools, whisper_fit  # noqa: E402
from media_manglers_workbench import dependencies  # noqa: E402
from media_manglers_workbench.app import WorkbenchWindow, _operator_error_text, review_model_for_this_pc  # noqa: E402
from media_manglers_workbench.metadata import WORKFLOW_FULL_REVIEW  # noqa: E402
from media_manglers_workbench.missing_tools_notice import MissingToolsNotice  # noqa: E402
from media_manglers_workbench.resources import DependencyStatus  # noqa: E402
from media_manglers_workbench.runner import RunnerResult  # noqa: E402
from media_manglers_workbench.settings import SETTINGS_SCHEMA_VERSION  # noqa: E402
from media_manglers_workbench.ui_parts import DownloadPace, JobBanner, JobInfo, time_left_text  # noqa: E402
from tests.test_first_launch_setup import MISSING, VALID, QuestionTests, SetupCase  # noqa: E402
from tests.test_workbench_bug_reports import ScriptedBackend, _resources  # noqa: E402

GB = 1024


def _memory(total_mb: int, available_mb: int):
    return mock.patch.object(whisper_fit, "memory_status", return_value=whisper_fit.MemoryStatus(total_mb, available_mb))


def _model_row(name: str, state: str, key: str = "whisper_model") -> DependencyStatus:
    return DependencyStatus(f"Whisper model: {name}", "ready" if state == VALID else "needs_setup", key=key,
                            model=name, model_state=state)


class ChoiceTests(unittest.TestCase):
    """A: the model chosen at first launch follows this PC's memory."""

    def test_the_model_follows_this_pc_s_memory(self) -> None:
        for total, gpu, expected in ((4 * GB, False, "base.en"), (8 * GB, False, "small"), (32 * GB, False, "small"),
                                     (16 * GB, True, "medium")):
            with _memory(total, total // 2):
                self.assertEqual(review_model_for_this_pc(gpu=gpu), expected, (total, gpu))
        with mock.patch.object(whisper_fit, "memory_status", return_value=None):
            self.assertEqual(review_model_for_this_pc(), "small")


class WindowTests(unittest.TestCase):
    """A, C and D in a real window."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.window: WorkbenchWindow | None = None

    def tearDown(self) -> None:
        if self.window is not None:
            self.window._closing_after_smoke = True
            self.window.close()
        self.app.processEvents()
        self.temp.cleanup()

    def _window(self, saved: dict | None = None, *, chosen: str = "base.en") -> WorkbenchWindow:
        settings = {"log_folder": str(self.root / "logs"), "temp_folder": str(self.root / "temp"),
                    "output_folder": str(self.root / "out"), **(saved or {})}
        path = self.root / "settings.json"
        path.write_text(json.dumps({"schemaVersion": SETTINGS_SCHEMA_VERSION, "settings": settings}), encoding="utf-8")
        with mock.patch("media_manglers_workbench.app.review_model_for_this_pc", return_value=chosen):
            self.window = WorkbenchWindow(settings_path=path, profiles_dir=self.root / "profiles",
                                          runner_factory=ScriptedBackend, resources=_resources())
        return self.window

    def test_a_first_launch_chooses_the_model_that_fits_and_new_review_uses_it(self) -> None:
        window = self._window()
        self.assertEqual(window.model_chosen_for_pc, "base.en")
        self.assertEqual(window.app_settings["whisper_model"], "base.en")
        window.run_settings["whisper_model"] = "medium"
        window.use_recommended_settings(WORKFLOW_FULL_REVIEW)
        # New > Full Review used to put the built-in default (medium) back here.
        self.assertEqual(window.run_settings["whisper_model"], "base.en")

    def test_a_model_saved_in_settings_keeps_its_place(self) -> None:
        window = self._window({"whisper_model": "medium"}, chosen="base.en")
        self.assertEqual(window.model_chosen_for_pc, "")
        self.assertEqual(window.app_settings["whisper_model"], "medium")
        window.use_recommended_settings(WORKFLOW_FULL_REVIEW)
        self.assertEqual(window.run_settings["whisper_model"], "medium")

    @pytest.mark.start_questions
    def test_the_memory_question_offers_the_model_that_fits_and_is_logged(self) -> None:
        window = self._window()
        seen: dict = {}

        def answer() -> None:
            box = QApplication.activeModalWidget()
            if not isinstance(box, QMessageBox):
                QTimer.singleShot(20, answer)
                return
            seen.update(icon=box.icon(), title=box.windowTitle(), text=box.text(),
                        buttons=[button.text() for button in box.buttons()])
            next(button for button in box.buttons() if button.text() == "Use small").click()

        QTimer.singleShot(0, answer)
        self.assertEqual(window._ask_memory_choice("medium", 3965, "small"), "smaller")
        self.assertEqual(seen["icon"], QMessageBox.Icon.Question)
        self.assertEqual(seen["title"], "Not enough memory for this Whisper model")
        self.assertIn("Use small for this review?", seen["text"])
        self.assertEqual(sorted(seen["buttons"]), ["Cancel", "Use small"])
        log = window.run_log_path.read_text(encoding="utf-8")
        self.assertIn("Question shown: Not enough memory for this Whisper model: This PC has about 3.9 GB", log)

    def test_a_graphics_card_found_at_the_first_check_moves_the_chosen_model_up_once(self) -> None:
        window = self._window(chosen="small")
        window.run_settings["whisper_model"] = "small"
        cuda = DependencyStatus("CUDA", "ready", key="cuda")
        with mock.patch.object(window, "_dependency_by_key", return_value=cuda), \
                mock.patch("media_manglers_workbench.app.review_model_for_this_pc", return_value="medium") as pick:
            self.assertTrue(window.repick_model_for_graphics_card())
            pick.assert_called_once_with(gpu=True)
            self.assertEqual((window.model_chosen_for_pc, window.app_settings["whisper_model"],
                              window.run_settings["whisper_model"]), ("medium", "medium", "medium"))
            # Once per launch: a later readiness check changes nothing.
            self.assertFalse(window.repick_model_for_graphics_card())

    def test_a_graphics_card_leaves_a_saved_model_and_a_pc_without_one_alone(self) -> None:
        cuda = DependencyStatus("CUDA", "ready", key="cuda")
        window = self._window({"whisper_model": "base.en"}, chosen="small")
        with mock.patch.object(window, "_dependency_by_key", return_value=cuda), \
                mock.patch("media_manglers_workbench.app.review_model_for_this_pc", return_value="medium"):
            self.assertFalse(window.repick_model_for_graphics_card())
        self.assertEqual(window.app_settings["whisper_model"], "base.en")
        window._closing_after_smoke = True
        window.close()
        window = self._window(chosen="small")
        no_card = DependencyStatus("CUDA", "missing", key="cuda")
        with mock.patch.object(window, "_dependency_by_key", return_value=no_card), \
                mock.patch("media_manglers_workbench.app.review_model_for_this_pc", return_value="medium"):
            self.assertFalse(window.repick_model_for_graphics_card())
        self.assertEqual(window.app_settings["whisper_model"], "small")

    def _finish(self, window: WorkbenchWindow, lines: list[str], result: RunnerResult) -> None:
        window._initialize_progress_queue([str(self.root / "a.mkv")])
        window.progress_warning_count = 0
        for line in lines:
            window.on_log_line("stdout", line)
        with mock.patch.object(window, "_discover_completed_evidence_package", return_value=None):
            window.on_job_finished(result)

    def test_a_package_without_its_transcript_ends_the_run_as_partial_with_the_reason(self) -> None:
        window = self._window()
        reason = ("The transcript could not be made: the Whisper model medium needs about 8.7 GB of free memory; this "
                  "PC had about 3.9 GB free, and it ran out of memory while loading.")
        marker = "MM_TRANSCRIPT_MISSING_V1 " + json.dumps({"schema": "MM_TRANSCRIPT_MISSING_V1", "source_name": "a.mkv",
                                                           "model": "medium", "reason": reason})
        self._finish(window, [marker], RunnerResult(status="succeeded", exit_code=0))
        self.assertEqual(window.progress_heartbeat.text(), "Partial")
        banner = window.progress_state_banner.text()
        self.assertTrue(banner.startswith("Partial — Partial: the review package is ready without a transcript."), banner)
        self.assertIn(reason, banner)
        self.assertEqual(window.progress_bar.format(), "Partial")
        self.assertNotIn("Failed", banner)

    def test_a_run_without_the_line_is_complete_as_before(self) -> None:
        window = self._window()
        self._finish(window, [], RunnerResult(status="succeeded", exit_code=0))
        self.assertEqual(window.progress_heartbeat.text(), "Complete")
        self.assertEqual(window.progress_transcript_missing, [])

    def test_a_failed_run_shows_its_real_reason_paths_and_all(self) -> None:
        window = self._window()
        error = "The output folder D:\\Reviews\\Today cannot be written: the disk is full."
        self._finish(window, [], RunnerResult(status="failed", exit_code=1, error=error))
        banner = window.progress_state_banner.text()
        self.assertIn("D:\\Reviews\\Today cannot be written: the disk is full.", banner)
        self.assertNotIn("<local path>", banner)


class ErrorTextTests(unittest.TestCase):
    """D: on screen the reason is whole; what leaves this PC still hides paths."""

    def test_paths_are_kept_on_screen_and_hidden_elsewhere(self) -> None:
        error = "All-track transcription failed. Wrote manifests to C:\\Users\\someone\\Videos\\out\\a.json"
        self.assertIn("C:\\Users\\someone", _operator_error_text(error, redact_paths=False))
        self.assertEqual(_operator_error_text(error), "All-track transcription failed. Wrote manifests to <local path>")
        self.assertEqual(_operator_error_text("  "), "Processing stopped without a specific error message.")


class StartTests(unittest.TestCase):
    """B: Start checks the model's fit and presence itself, before anything runs."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        cache = mock.patch.dict(os.environ, {"XDG_CACHE_HOME": self.temp.name})
        cache.start()
        self.addCleanup(cache.stop)

    def _window(self, model: str, rows: list[DependencyStatus], **attributes):
        fake = types.SimpleNamespace(
            resources=types.SimpleNamespace(preflight_complete=True, dependencies=rows),
            run_settings={"processing_mode": "Local", "whisper_model": model},
            model_download_thread=None, queued_model_downloads=[], speech_setup_thread=None,
            dependency_check_thread=None, runner_thread=None,
            _start_after_downloads=False, _start_wait_text="",
            _ask_memory_choice=mock.Mock(return_value="smaller"),
            _ask_download_and_start=mock.Mock(return_value=True),
            start_model_download=mock.Mock(return_value=True),
            _write_workbench_log=mock.Mock(), refresh_review_summary=mock.Mock(),
            dependency_summary=mock.Mock(), start_job=mock.Mock())
        fake._workflow_needs_local_whisper = lambda: True
        for name, value in attributes.items():
            setattr(fake, name, value)
        for name in ("model_state_for_start", "prepare_models_for_start", "_start_waits_for_setup",
                     "_start_after_wait", "model_blockers"):
            setattr(fake, name, types.MethodType(getattr(WorkbenchWindow, name), fake))
        return fake

    def test_a_model_that_does_not_fit_is_said_first_and_one_that_fits_is_used(self) -> None:
        window = self._window("medium", [_model_row("medium", VALID), _model_row("base.en", VALID, "whisper_model_voice")])
        with _memory(4 * GB, 3000):
            self.assertTrue(window.prepare_models_for_start())
        # small needs about 3.2 GB, so with 3.0 GB free base.en is the largest that fits.
        window._ask_memory_choice.assert_called_once_with("medium", 3000, "base.en")
        self.assertEqual(window.run_settings["whisper_model"], "base.en")
        window._ask_download_and_start.assert_not_called()
        self.assertIn("the operator chose base.en instead", window._write_workbench_log.call_args.args[0])

    def test_cancel_at_the_memory_question_starts_nothing(self) -> None:
        window = self._window("medium", [_model_row("medium", VALID)], _ask_memory_choice=mock.Mock(return_value="cancel"))
        with _memory(4 * GB, 3000):
            self.assertFalse(window.prepare_models_for_start())
        self.assertEqual(window.run_settings["whisper_model"], "medium")
        self.assertFalse(window._start_after_downloads)

    def test_a_model_that_fits_but_is_not_here_is_downloaded_and_the_review_starts_after(self) -> None:
        window = self._window("small", [_model_row("small", MISSING), _model_row("base.en", VALID, "whisper_model_voice")])
        with _memory(16 * GB, 12000):
            self.assertFalse(window.prepare_models_for_start())
        window._ask_memory_choice.assert_not_called()
        window._ask_download_and_start.assert_called_once_with(["small"], "small")
        window.start_model_download.assert_called_once_with(["small"])
        self.assertTrue(window._start_after_downloads)
        self.assertTrue(window._start_wait_text.startswith("Downloading the Whisper model small"), window._start_wait_text)
        # Nothing sends the operator to Settings for it.
        self.assertEqual(window.model_blockers(["small", "base.en"], offered_at_start=True), [])

    def test_a_declined_download_starts_nothing(self) -> None:
        window = self._window("small", [_model_row("small", MISSING)],
                              _ask_download_and_start=mock.Mock(return_value=False))
        with _memory(16 * GB, 12000):
            self.assertFalse(window.prepare_models_for_start())
        window.start_model_download.assert_not_called()
        self.assertFalse(window._start_after_downloads)

    def test_a_model_already_downloading_is_waited_for_without_a_question(self) -> None:
        window = self._window("small", [_model_row("small", MISSING), _model_row("base.en", VALID, "whisper_model_voice")],
                              model_download_thread=types.SimpleNamespace(models=["small"]))
        with _memory(16 * GB, 12000):
            self.assertFalse(window.prepare_models_for_start())
        window._ask_download_and_start.assert_not_called()
        self.assertTrue(window._start_after_downloads)

    def test_ai_processing_needs_no_local_model(self) -> None:
        window = self._window("medium", [_model_row("medium", MISSING)])
        window.run_settings["processing_mode"] = "AI"
        with _memory(4 * GB, 1000):
            self.assertTrue(window.prepare_models_for_start())
        window._ask_memory_choice.assert_not_called()

    def test_a_model_readiness_did_not_check_is_looked_for_in_the_whisper_cache(self) -> None:
        window = self._window("base.en", [])
        self.assertEqual(window.model_state_for_start("base.en"), "missing")
        folder = Path(self.temp.name) / "whisper"
        folder.mkdir()
        with open(folder / "base.en.pt", "wb") as handle:
            handle.truncate(whisper_fit.MODEL_BYTES["base.en"])
        self.assertEqual(window.model_state_for_start("base.en"), "unknown")
        with open(folder / "base.en.pt", "wb") as handle:
            handle.write(b"cut short")
        self.assertEqual(window.model_state_for_start("base.en"), "damaged")

    def test_start_waits_for_the_first_launch_setup_and_then_starts_by_itself(self) -> None:
        window = self._window("small", [], speech_setup_thread=object())
        self.assertTrue(window._start_waits_for_setup())
        self.assertTrue(window._start_after_downloads)
        self.assertIn("the download of the speech-recognition files", window._start_wait_text)
        window._start_after_wait()
        window.start_job.assert_not_called()  # the setup still runs
        window.speech_setup_thread = None
        window._start_after_wait()
        window.start_job.assert_called_once_with()
        self.assertFalse(window._start_after_downloads)

    def test_a_failed_model_download_does_not_start_the_review(self) -> None:
        window = self._window("small", [], _start_after_downloads=True,
                              model_download_thread=types.SimpleNamespace(models=["small"]),
                              setup_banner=JobBanner(compact_finish=True))
        work = Path(self.temp.name) / "work" / "download"
        work.mkdir(parents=True)
        WorkbenchWindow._model_download_finished(window, False, "The download stopped: the network went away.", work)
        self.assertFalse(window._start_after_downloads)
        self.assertEqual(window.setup_banner.info.state, "failed")
        self.assertEqual(window.setup_banner.title_label.text(), "Failed: Whisper model small")


class QuestionAndBarTests(SetupCase):
    """A: the one first-launch question offers the review model; F: the bar waits for that question and its setup."""

    _window = QuestionTests._window
    _rows = QuestionTests._rows

    def test_the_question_includes_the_review_model_chosen_for_this_pc(self) -> None:
        rows = self._rows() + [_model_row("small", MISSING, "whisper_model_main")]
        window = self._window(rows, model_chosen_for_pc="small")
        with _memory(8 * GB, 6000):
            needs = window.speech_setup_needs()
            self.assertEqual(needs["models"], ["base.en", "small"])
            self.assertEqual(needs["review_model"], "small")
            self.assertEqual(needs["memory_text"], "8 GB")
            lock = speech_setup.read_lock(self.app)
            self.assertEqual(needs["bytes"], lock.total_bytes + whisper_fit.MODEL_BYTES["base.en"]
                             + whisper_fit.MODEL_BYTES["small"])
            self.assertTrue(window.offer(first_launch=True))
        self.assertIn("This includes the Whisper model small (484 MB) that makes your reviews' transcripts, chosen to "
                      "fit this PC's 8 GB of memory.", window.asked[0])
        window.start_speech_setup.assert_called_once_with(libraries=True, models=["base.en", "small"], repair=False,
                                                          yours=False, web=[])

    def test_with_the_libraries_here_both_models_are_named_with_what_each_does(self) -> None:
        rows = self._rows(libraries=False) + [_model_row("small", MISSING, "whisper_model_main")]
        window = self._window(rows, model_chosen_for_pc="small")
        with _memory(8 * GB, 6000):
            text = WorkbenchWindow.speech_setup_question(window.speech_setup_needs())
        self.assertTrue(text.startswith("Media Manglers needs the Whisper models base.en and small (about 629 MB): "
                                        "base.en finds which track is your voice, and small makes your reviews' "
                                        "transcripts, chosen to fit this PC's 8 GB of memory."), text)

    def test_a_saved_model_or_one_already_here_is_not_added(self) -> None:
        saved = self._window(self._rows() + [_model_row("medium", MISSING, "whisper_model_main")], model_chosen_for_pc="")
        self.assertEqual(saved.speech_setup_needs()["models"], ["base.en"])
        self.assertNotIn("review_model", saved.speech_setup_needs())
        here = self._window(self._rows() + [_model_row("small", VALID, "whisper_model_main")], model_chosen_for_pc="small")
        self.assertEqual(here.speech_setup_needs()["models"], ["base.en"])

    def _ready_window(self, due, rows: list[DependencyStatus]):
        fake = types.SimpleNamespace(
            resources=types.SimpleNamespace(), app_settings={}, _bar_held_for_setup=False,
            refresh_dependency_status=mock.Mock(), refresh_review_summary=mock.Mock(),
            repick_model_for_graphics_card=mock.Mock(return_value=False),
            first_launch_question_due=mock.Mock(return_value=due), missing_tools_notice=mock.Mock(),
            ask_about_saved_tool_paths=mock.Mock(return_value=False), offer_speech_setup=mock.Mock())
        result = types.SimpleNamespace(dependencies=rows, python_exe="", ffmpeg_exe="", ffprobe_exe="", ytdlp_exe="",
                                       deno_exe="", python_candidates=[], checked_at="")
        WorkbenchWindow._dependency_check_ready(fake, result)
        return fake

    def test_no_bar_while_the_question_will_set_the_web_tools_up(self) -> None:
        window = self._ready_window({"web": ["ytdlp", "deno"]}, self._rows(web=("ytdlp", "deno")))
        window.missing_tools_notice.show_once.assert_not_called()
        self.assertTrue(window._bar_held_for_setup)
        window.offer_speech_setup.assert_called_once_with(first_launch=True)

    def test_a_required_tool_the_setup_cannot_fetch_is_still_said_at_once(self) -> None:
        rows = self._rows(web=("ytdlp",)) + [DependencyStatus("FFmpeg", "missing", key="ffmpeg", required=True)]
        window = self._ready_window({"web": ["ytdlp"]}, rows)
        window.missing_tools_notice.show_once.assert_called_once_with(rows, include_optional=False)

    def test_without_the_question_the_bar_is_decided_as_before(self) -> None:
        rows = self._rows(web=("deno",))
        window = self._ready_window(None, rows)
        window.missing_tools_notice.show_once.assert_called_once_with(rows, include_optional=True)
        self.assertFalse(window._bar_held_for_setup)

    def test_after_not_now_the_bar_shows_what_is_still_missing(self) -> None:
        rows = self._rows(web=("ytdlp", "deno"))
        window = self._window(rows, answer=False, _bar_held_for_setup=True, missing_tools_notice=mock.Mock())
        self.assertFalse(window.offer(first_launch=True))
        self.assertFalse(window._bar_held_for_setup)
        window.missing_tools_notice.show_once.assert_called_once_with(rows, include_optional=True)


class NoticeTests(unittest.TestCase):
    """F and G on the bar itself."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _notice(self, web: tuple[str, ...]) -> MissingToolsNotice:
        notice = MissingToolsNotice(lambda key: None, lambda: None, fix=lambda key, action: None)
        self.addCleanup(notice.deleteLater)
        rows = [DependencyStatus(web_tools.TOOLS[key].name, "needs_setup", key=key, required=False,
                                 action_label="Download", action_kind="download_tool") for key in web]
        notice.show_once(rows)
        return notice

    def test_one_tool_is_it_both_times_and_two_are_them(self) -> None:
        self.assertEqual(self._notice(("deno",)).message.text(),
                         "Not set up yet: Deno. Web-video reviews need it; everything else works without it.")
        self.assertEqual(self._notice(("ytdlp", "deno")).message.text(),
                         "Not set up yet: yt-dlp and Deno. Web-video reviews need them; everything else works without "
                         "them.")

    def test_a_download_that_starts_takes_its_buttons_off_the_bar(self) -> None:
        notice = self._notice(("ytdlp", "deno"))
        self.assertFalse(notice.isHidden())
        notice.drop(["ytdlp"])
        self.assertEqual(list(notice.download_buttons), ["deno"])
        self.assertFalse(notice.isHidden())
        notice.drop(["deno"])
        self.assertTrue(notice.isHidden(), "with no tool left to offer, the bar goes")


class BannerTests(unittest.TestCase):
    """E: one banner for every download, with the percent and the time left, ending in one short line."""

    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_the_time_left_comes_from_the_pace_of_this_step(self) -> None:
        now = [0.0]
        pace = DownloadPace(clock=lambda: now[0])
        self.assertEqual(pace.update("model:small", 0, 100), "")
        now[0] = 1.0
        self.assertEqual(pace.update("model:small", 10, 100), "", "not before the pace has settled")
        now[0] = 4.0
        self.assertEqual(pace.update("model:small", 40, 100), time_left_text(6.0))
        self.assertEqual(pace.update("model:base.en", 5, 100), "", "a new step counts its own pace")
        now[0] = 10.0
        self.assertEqual(pace.update("model:base.en", 5, 0), "", "nothing to count without a total")

    def test_the_banner_shows_the_numbers_then_one_short_line(self) -> None:
        banner = JobBanner(compact_finish=True)
        self.addCleanup(banner.deleteLater)
        banner.show_job(JobInfo(token="model-download", title="Downloading the Whisper model small: 200 MB of 484 MB",
                                percent=41, time_left="about 2 min left"))
        self.assertFalse(banner.bar.isHidden())
        self.assertEqual(banner.numbers_label.text(), "41% · about 2 min left")
        banner.show_job(JobInfo(token="model-download", title="Whisper model small", state="completed",
                                detail="Downloaded and checked."))
        self.assertEqual(banner.title_label.text(), "Done: Whisper model small")
        self.assertTrue(banner.bar.isHidden(), "no bar is left behind")
        self.assertTrue(banner.numbers_label.isHidden())
        banner.show_job(JobInfo(token="model-download", title="Whisper model small", state="failed",
                                detail="The download stopped: the network went away."))
        self.assertEqual(banner.title_label.text(), "Failed: Whisper model small")
        self.assertEqual(banner.numbers_label.text(), "The download stopped: the network went away.")
        self.assertFalse(banner.dismiss_button.isHidden())

    def test_a_model_download_shows_on_the_banner_across_the_top(self) -> None:
        fake = types.SimpleNamespace(setup_banner=JobBanner(compact_finish=True), download_pace=DownloadPace())
        self.addCleanup(fake.setup_banner.deleteLater)
        worker = types.SimpleNamespace(percent=50, step="small", done=242_000_000, total=484_000_000)
        WorkbenchWindow._show_model_download(fake, "small: 242 MB of 484 MB", worker)
        self.assertEqual(fake.setup_banner.title_label.text(), "Downloading the Whisper model small: 242 MB of 484 MB")
        self.assertEqual(fake.setup_banner.info.percent, 50)
        self.assertTrue(fake.setup_banner.numbers_label.text().startswith("50%"))

    def test_the_model_download_job_gives_the_banner_its_numbers(self) -> None:
        from media_manglers_workbench.app import ModelDownloadThread

        thread = ModelDownloadThread([], {}, Path("result.json"), Path("progress.json"), ["small"])
        self.addCleanup(thread.deleteLater)
        text = thread.progress_text({"model": "small", "done": 121_000_000, "total": 484_000_000})
        self.assertEqual(text, "small: 121 MB of 484 MB")
        self.assertEqual((thread.percent, thread.step, thread.done, thread.total), (25, "small", 121_000_000, 484_000_000))


class DefaultsTests(unittest.TestCase):
    def test_the_built_in_default_is_small_everywhere_the_workbench_falls_back(self) -> None:
        text = (REPO_ROOT / "src" / "media_manglers_workbench" / "app.py").read_text(encoding="utf-8")
        self.assertIn('main = str(self.app_settings.get("whisper_model") or "small")', text)
        self.assertNotIn('self.app_settings.get("whisper_model") or "medium"', text)
        bug_reports = (REPO_ROOT / "src" / "media_manglers_workbench" / "bug_reports.py").read_text(encoding="utf-8")
        self.assertNotIn('or "medium"', bug_reports)
        self.assertEqual(dependencies.VOICE_MODEL, "base.en")


if __name__ == "__main__":
    unittest.main()
