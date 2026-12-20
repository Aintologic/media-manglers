"""Round A1: what the new (Python) version of Find my bug reports does around its batch when the Workbench runs it.

The plain lines the page reads, the partial run, Whisper's device check, a skip pressed after a transcript was
written, Pause and Stop from the Workbench, and the file steps that wait a short, bounded time for another program
that holds a file (an antivirus scan, the search indexer), then succeed or stop with a message naming it.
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
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from media_manglers import cli  # noqa: E402
from media_manglers.core import safe_write  # noqa: E402
from media_manglers.providers import whisper_local  # noqa: E402
from media_manglers.workflows import find_bug_reports as fbr  # noqa: E402
from media_manglers.workflows import whisper_budget  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("workflow3_reference",
                                               REPO / "tools" / "validation" / "workflow3_reference.py")
ref = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ref)

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")
WINDOWS = unittest.skipUnless(os.name == "nt", "a held file and taskkill are Windows' own behaviour")


class Pauses:
    """A step's pause that never sleeps, and runs ``on`` at the pause numbered ``at``."""

    def __init__(self, at: int = 0, on=None) -> None:
        self.taken: list[float] = []
        self.at, self.on = at, on

    def __call__(self, seconds: float) -> None:
        self.taken.append(seconds)
        if len(self.taken) == self.at and self.on is not None:
            self.on()


class _Folder(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name).resolve()

    def make_run(self, **job: object) -> fbr._Run:
        lines: list[str] = []
        data = {"input_path": str(self.root / "list.mmlist"), "output_folder": str(self.root / "out"), **job}
        run = fbr._Run(fbr.Job.from_dict(data), helper=lambda command, payload: {}, transcriber=None, progress=None,
                       console=lines.append)
        run.output_root.mkdir(parents=True, exist_ok=True)
        run.lines = lines  # type: ignore[attr-defined]
        return run

    def log_text(self, run: fbr._Run) -> str:
        return run.log_path.read_text(encoding="utf-8") if run.log_path.exists() else ""


class ConsoleLineTests(unittest.TestCase):
    def test_a_partial_run_ends_with_the_scripts_error_line_naming_the_failed_recordings(self) -> None:
        result = {"ProblemCount": 2, "ProblemRecordings": ["a.mkv: no voice", "b.mkv: unreadable"]}
        self.assertEqual(fbr.partial_run_line(result),
                         "ERROR: 2 recording(s) could not be used; the package covers the rest. "
                         "a.mkv: no voice; b.mkv: unreadable")

    def test_the_command_prints_that_line_and_ends_with_exit_code_2(self) -> None:
        result = {"ProblemCount": 1, "ProblemRecordings": ["a.mkv: no voice"], "OutputRoot": "out"}
        printed: list[str] = []
        with mock.patch.object(fbr, "run", return_value=result), \
                mock.patch.object(fbr, "_print_line", side_effect=printed.append):
            self.assertEqual(fbr.run_from_request({"input_path": "x", "output_folder": "o"}), result)
        self.assertEqual(printed, [fbr.partial_run_line(result)])
        with tempfile.TemporaryDirectory() as temp:
            request, answer = Path(temp) / "request.json", Path(temp) / "result.json"
            request.write_text(json.dumps({"payload": {"input_path": "x", "output_folder": "o"}}), encoding="utf-8")
            with mock.patch.object(fbr, "run", return_value=result), mock.patch.object(fbr, "_print_line"):
                code = cli.main(["find-bug-reports", "--request-file", str(request), "--result-file", str(answer)])
            self.assertEqual(code, 2, "partial: the package is there, some recordings are not in it")
            self.assertTrue(json.loads(answer.read_text(encoding="utf-8"))["ok"])

    def test_a_run_that_stops_says_why_on_one_error_line(self) -> None:
        printed: list[str] = []
        with mock.patch.object(fbr, "run", side_effect=fbr.WorkflowError("The recordings list is empty.")), \
                mock.patch.object(fbr, "_print_line", side_effect=printed.append), \
                self.assertRaises(fbr.WorkflowError):
            fbr.run_from_request({"input_path": "x", "output_folder": "o"})
        self.assertEqual(printed, ["ERROR: The recordings list is empty."])


class WhisperDeviceTests(_Folder):
    def _run_with(self, device: str, probe: dict) -> fbr._Run:
        run = self.make_run(whisper_device=device)
        calls: list[str] = []

        def helper(command: str, payload: dict) -> dict:
            calls.append(command)
            return dict(probe)

        run.helper = helper
        run.calls = calls  # type: ignore[attr-defined]
        return run

    def test_auto_uses_the_gpu_when_this_whisper_can_and_says_which_path_it_took(self) -> None:
        run = self._run_with("Auto", {"whisper_import_ok": True, "torch_import_ok": True, "cuda_available": True})
        run.choose_whisper_device()
        self.assertTrue(run.job.can_use_whisper_gpu)
        self.assertEqual(run.lines, ["Local Whisper path:             Auto (GPU preferred with CPU fallback)"])
        self.assertIn("Local Whisper path: Auto (GPU preferred with CPU fallback)", self.log_text(run))
        run = self._run_with("Auto", {"whisper_import_ok": True, "torch_import_ok": True, "cuda_available": False})
        run.choose_whisper_device()
        self.assertFalse(run.job.can_use_whisper_gpu)
        self.assertEqual(run.lines, ["Local Whisper path:             Auto (CPU fallback)"])

    def test_cpu_forced_never_uses_the_gpu_and_gpu_forced_needs_one(self) -> None:
        run = self._run_with("CPU", {"whisper_import_ok": True, "torch_import_ok": True, "cuda_available": True})
        run.choose_whisper_device()
        self.assertFalse(run.job.can_use_whisper_gpu)
        self.assertEqual(run.lines, ["Local Whisper path:             CPU forced"])
        run = self._run_with("GPU", {"whisper_import_ok": True, "torch_import_ok": True, "cuda_available": False})
        with self.assertRaises(fbr.WorkflowError) as caught:
            run.choose_whisper_device()
        self.assertEqual(str(caught.exception), fbr.GPU_NOT_CAPABLE)

    def test_missing_speech_recognition_is_said_in_the_scripts_words(self) -> None:
        run = self._run_with("Auto", {"whisper_import_ok": False, "private_python": True})
        with self.assertRaises(fbr.WorkflowError) as caught:
            run.choose_whisper_device()
        self.assertEqual(str(caught.exception), fbr.SPEECH_NOT_SET_UP)
        self.assertIn("Settings > Dependencies", fbr.SPEECH_NOT_SET_UP)
        run = self._run_with("Auto", {"whisper_import_ok": False, "private_python": False})
        with self.assertRaises(fbr.WorkflowError) as caught:
            run.choose_whisper_device()
        self.assertIn("Python/openai-whisper not available", str(caught.exception))

    def test_a_job_that_names_no_device_keeps_what_it_was_given(self) -> None:
        run = self._run_with("", {})
        run.choose_whisper_device()
        self.assertEqual(run.calls, [])
        self.assertEqual(run.lines, [])

    def test_a_device_the_script_does_not_know_is_refused(self) -> None:
        with self.assertRaises(fbr.WorkflowError):
            fbr.Job.from_dict({"input_path": "x", "output_folder": "o", "whisper_device": "TPU"})


@unittest.skipUnless(FFMPEG and FFPROBE, "FFmpeg makes the synthetic recordings")
class LateSkipTests(_Folder):
    """A skip pressed after a recording's transcript was written: the new version cannot leave it out of a package
    yet, so it removes that recording's files and stops before the package is written."""

    def test_the_run_stops_safely_and_says_how_to_go_on(self) -> None:
        from media_manglers.core import voice_track

        recordings = ref.make_recordings(self.root / "recordings", FFMPEG)
        listing = ref.write_listing(self.root, recordings)
        control = self.root / "run-control.json"
        control.write_text(json.dumps({"pause": False, "skip": []}), encoding="utf-8")
        first = next(path for path in recordings if path.name.startswith("a-"))

        def probe_words(path):
            text = ref.PROBE_WORDS if Path(path).stem.split("-")[-1] == "1" else ""
            return [{"text": text, "no_speech_prob": 0.05, "avg_logprob": -0.3}] if text else []

        def whisper(request: dict) -> None:
            letter = request["json_name"][0]
            if letter == "b":
                # Pressed while the second recording is being transcribed: the first one's transcript is written.
                control.write_text(json.dumps({"pause": False, "skip": [str(first)]}), encoding="utf-8")
            folder = Path(request["output_dir"])
            (folder / request["json_name"]).write_text(
                json.dumps({"language": "en", "segments": ref.standin_segments(letter)}), encoding="utf-8")
            (folder / request["srt_name"]).write_text(ref.standin_srt(letter), encoding="utf-8")
            (folder / request["text_name"]).write_text(ref.standin_text(letter), encoding="utf-8")

        lines: list[str] = []
        job = {"input_path": str(listing), "output_folder": str(self.root / "out"), "ffmpeg_exe": FFMPEG,
               "ffprobe_exe": FFPROBE, "model_name": "base.en", "language_code": "en", "audio_stream_index": 2,
               "panel_crop_mode": "Off", "run_control_path": str(control)}
        with mock.patch.object(voice_track, "whisper_transcriber", return_value=probe_words), \
                self.assertRaises(fbr.WorkflowError) as caught:
            fbr.run(job, transcriber=whisper, console=lines.append)
        message = str(caught.exception)
        self.assertIn(f"You skipped ‘{first.name}’ after its transcript was written.", message)
        self.assertIn("Use the previous version of Find my bug reports", message)
        package = self.root / "out" / fbr.PACKAGE_FOLDER
        stage = json.loads((package / fbr.STAGE_MANIFEST).read_text(encoding="utf-8"))
        statuses = {source["source_id"].split("-")[0]: source["status"] for source in stage["sources"]}
        self.assertEqual(statuses["a"], "operator_skipped")
        skipped = next(source["source_id"] for source in stage["sources"] if source["source_id"].startswith("a-"))
        left = [path.relative_to(package).as_posix() for path in package.rglob("*") if skipped in path.name]
        self.assertEqual(left, [], "nothing of the skipped recording is left")
        for delivered in ("README_FOR_AI.md", "CANDIDATE_TICKETS.json", "manifest.json"):
            self.assertFalse((package / delivered).exists(), f"no package was written ({delivered})")
        self.assertIn(f"SKIPPED by you: {first.name}", lines)


class PauseTests(_Folder):
    def test_the_job_reads_the_pause_the_workbench_writes(self) -> None:
        from media_manglers_workbench.run_control import RunControl

        control = RunControl(self.root / "run-control.json")
        control.write()
        run = self.make_run(run_control_path=str(control.path))
        self.assertFalse(run.pause_requested())
        control.set_paused(True)
        self.assertTrue(run.pause_requested())
        control.skip([str(self.root / "a.mkv")])
        self.assertTrue(run.skip_requested(str(self.root / "a.mkv")))
        control.set_paused(False)
        self.assertFalse(run.pause_requested())

    def test_a_checkpoint_waits_while_paused_and_says_how_long_so_a_time_limit_can_leave_it_out(self) -> None:
        control = self.root / "run-control.json"
        control.write_text(json.dumps({"pause": True, "skip": []}), encoding="utf-8")
        run = self.make_run(run_control_path=str(control))
        threading.Timer(0.7, lambda: control.write_text(json.dumps({"pause": False, "skip": []}),
                                                        encoding="utf-8")).start()
        began = time.monotonic()
        waited = run.checkpoint("transcription")
        self.assertGreaterEqual(waited, 0.5)
        self.assertLessEqual(waited, time.monotonic() - began + 0.01)
        self.assertIn("Paused by you during transcription.", self.log_text(run))
        self.assertEqual(run.checkpoint("transcription"), 0.0, "not paused: no wait")

    def test_the_last_steps_wait_while_paused_as_the_powershell_version_does(self) -> None:
        # Found in the visible run: on Windows nothing can be held, so without these waits a Pause pressed while the
        # clips were cut said "Paused" and the run went on to the end.
        control = self.root / "run-control.json"
        control.write_text(json.dumps({"pause": True, "skip": []}), encoding="utf-8")
        run = self.make_run(run_control_path=str(control))
        run.current = "outer.mkv"
        threading.Timer(0.7, lambda: control.write_text(json.dumps({"pause": False, "skip": []}),
                                                        encoding="utf-8")).start()
        waited = run.pause_point("review videos", str(self.root / "a.mkv"))
        self.assertGreaterEqual(waited, 0.5)
        self.assertIn("Paused by you during review videos.", self.log_text(run))
        self.assertEqual(run.pause_point("review videos", str(self.root / "a.mkv")), 0.0, "not paused: no wait")

    def test_a_skip_of_that_recording_ends_the_wait_at_a_last_step(self) -> None:
        control = self.root / "run-control.json"
        source = str(self.root / "a.mkv")
        control.write_text(json.dumps({"pause": True, "skip": [source]}), encoding="utf-8")
        run = self.make_run(run_control_path=str(control))
        began = time.monotonic()
        self.assertEqual(run.pause_point("narration clips", source), 0.0)
        self.assertLess(time.monotonic() - began, 0.5)

    def test_each_audio_batch_clip_and_review_video_stops_at_a_pause_point_first(self) -> None:
        run = self.make_run(run_control_path=str(self.root / "run-control.json"))
        run.current = "outer.mkv"
        source = str(self.root / "a.mkv")
        seen: list[tuple[str, str]] = []
        with mock.patch.object(run, "pause_point", side_effect=lambda where, src: seen.append((where, src)) or 0.0), \
                mock.patch.object(run, "skip_requested", return_value=True):
            snippets = run.audio_tasks([{"path": str(self.root / "s.mp3"), "source_path": source}])
            clip = run.clip({"path": str(self.root / "c.mp4"), "source_path": source}, 1, 1)
            video = run.review_video({"path": str(self.root / "v.mp4"), "source_path": source}, 1, 1)
        self.assertEqual(seen, [("audio snippets", source), ("narration clips", source), ("review videos", source)])
        self.assertEqual([snippets[0]["status"], clip["status"], video["status"]], ["failed"] * 3)
        self.assertEqual(run.current, "outer.mkv", "the audio step gives back the recording it was handed")

    def test_where_no_program_can_be_held_the_background_video_is_stopped_so_the_pc_is_free(self) -> None:
        run = self.make_run(run_control_path=str(self.root / "run-control.json"))
        stopped: list[object] = []
        running, claimed, finished = (mock.Mock(**{"poll.return_value": code}) for code in (None, None, 0))
        for name, process, is_claimed in (("one", running, False), ("two", claimed, True), ("three", finished, False)):
            run.background[name] = fbr._Background(process, self.root / f"{name}.part.mp4",
                                                   self.root / f"{name}.mp4", 1, claimed=is_claimed)
        entries = dict(run.background)
        with mock.patch.object(run, "stop_background", side_effect=stopped.append):
            watch = fbr._PauseWatch(run)
            with mock.patch.object(fbr.process_tree, "suspend_tree", return_value=False), \
                    mock.patch.object(run, "running_programs", return_value=[1234]):
                watch.hold()
        self.assertEqual(stopped, [entries["one"]], "only the one still running that nothing waits for yet")
        self.assertEqual(entries["one"].status, "stopped_for_pause")
        self.assertEqual(entries["two"].status, "running")
        self.assertIn("was stopped so your PC is free", self.log_text(run))
        watch.release()

    def test_a_background_video_stopped_by_pause_is_not_a_failure(self) -> None:
        run = self.make_run()
        process = mock.Mock(**{"wait.return_value": 0})
        entry = fbr._Background(process, self.root / "v.part.mp4", self.root / "v.mp4", 1, status="stopped_for_pause")
        self.assertFalse(run.finish_background(entry, timeout=1))
        self.assertEqual(entry.status, "stopped_for_pause")
        self.assertNotIn("failed", self.log_text(run))

    def test_whisper_waits_before_its_next_window_while_paused(self) -> None:
        control = self.root / "run-control.json"
        control.write_text(json.dumps({"pause": True, "skip": []}), encoding="utf-8")
        decoded: list[str] = []
        model = mock.Mock()
        model.decode = lambda segment, options: decoded.append(segment) or "text"
        told: list[str] = []
        held = whisper_local.hold_between_windows(model, str(control), on_pause=lambda: told.append("paused"))
        looks: list[float] = []

        def resume_on_third_look(seconds: float) -> None:
            looks.append(seconds)
            if len(looks) == 3:
                control.write_text(json.dumps({"pause": False, "skip": []}), encoding="utf-8")

        with mock.patch.object(whisper_local.time, "sleep", side_effect=resume_on_third_look):
            self.assertEqual(held.decode("window-1", None), "text")
        self.assertEqual(decoded, ["window-1"], "decoded once the pause ended")
        self.assertEqual(looks, [whisper_local.PAUSE_LOOK_SECONDS] * 3)
        self.assertEqual(told, ["paused"], "said once per pause")
        self.assertEqual(held.decode("window-2", None), "text")
        self.assertEqual(decoded, ["window-1", "window-2"])

    def test_without_a_control_file_whisper_is_left_as_it_was(self) -> None:
        model = object()
        self.assertIs(whisper_local.hold_between_windows(model, ""), model)
        self.assertEqual(whisper_local.wait_while_paused(""), 0.0)
        self.assertEqual(whisper_local.wait_while_paused(str(self.root / "missing.json")), 0.0)


def _alive(pid: int) -> bool:
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return False
    try:
        code = wintypes.DWORD()
        kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
        return code.value == 259  # STILL_ACTIVE
    finally:
        kernel32.CloseHandle(handle)


_JOB_WITH_WHISPER = """
import subprocess, sys, time
from pathlib import Path
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
Path(sys.argv[1]).write_text(str(child.pid), encoding="utf-8")
print("MM_PROGRESS_V1 {\\"phase\\":\\"Transcription\\",\\"activity\\":\\"Running Whisper\\"}", flush=True)
time.sleep(120)
"""


@WINDOWS
class StopTests(_Folder):
    """Stop in the Workbench ends the job and every program under it (Whisper, FFmpeg), with taskkill /T."""

    def test_stop_ends_the_job_and_the_whisper_it_started(self) -> None:
        from media_manglers_workbench.command_builder import CommandSpec
        from media_manglers_workbench.runner import SubprocessRunner

        script = self.root / "job.py"
        script.write_text(_JOB_WITH_WHISPER, encoding="utf-8")
        child_file = self.root / "child.pid"
        runner = SubprocessRunner()
        seen: list[str] = []
        results: list[object] = []
        thread = threading.Thread(target=lambda: results.append(runner.run(
            CommandSpec([sys.executable, str(script), str(child_file)], "job"),
            lambda stream, line: seen.append(line))))
        thread.start()
        deadline = time.monotonic() + 60
        while not (seen and child_file.exists() and child_file.read_text(encoding="utf-8")):
            self.assertLess(time.monotonic(), deadline, "the job did not start")
            time.sleep(0.05)
        child = int(child_file.read_text(encoding="utf-8"))
        job = runner._process.pid
        self.assertTrue(_alive(child))
        runner.cancel()
        thread.join(30)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results[0].status, "cancelled")
        deadline = time.monotonic() + 10
        while (_alive(job) or _alive(child)) and time.monotonic() < deadline:
            time.sleep(0.1)
        self.assertFalse(_alive(job), "the job ended")
        self.assertFalse(_alive(child), "the Whisper it started ended with it")


@WINDOWS
class FileHoldTests(_Folder):
    """Another program holding a file for a moment is waited for; one that keeps holding it is named."""

    def setUp(self) -> None:
        super().setUp()
        from outside_holder import OutsideHolder

        self.OutsideHolder = OutsideHolder

    def short_budget(self):
        return mock.patch.object(fbr, "_budget", lambda: safe_write.StepBudget(per_file=1.0, per_step=2.0))

    def test_the_run_log_waits_for_a_brief_hold_then_is_written(self) -> None:
        log = self.root / "run.log"
        log.write_text("first\n", encoding="utf-8")
        holder = self.OutsideHolder(log, exclusive=True)
        try:
            pauses = Pauses(at=2, on=holder.release)
            fbr._append(log, "second\n", sleep=pauses)
        finally:
            holder.close()
        self.assertEqual(log.read_text(encoding="utf-8"), "first\nsecond\n")
        self.assertEqual(len(pauses.taken), 2)

    def test_a_run_log_another_program_keeps_open_stops_the_run_naming_it(self) -> None:
        run = self.make_run()
        run.log("started")
        with self.OutsideHolder(run.log_path, exclusive=True) as holder:
            with mock.patch.object(fbr.time, "sleep"), self.assertRaises(fbr.WorkflowError) as caught:
                run.log("more")
        message = str(caught.exception)
        self.assertIn("The run log could not be written, so the run stopped", message)
        self.assertIn(f"process {holder.pid}", message)

    def test_a_working_file_held_for_a_moment_is_removed_after_the_wait(self) -> None:
        run = self.make_run()
        scratch = self.root / "work" / "voice.wav"
        scratch.parent.mkdir()
        scratch.write_bytes(b"wav")
        with self.OutsideHolder(scratch, seconds=1.0):
            run.discard(scratch)
        self.assertFalse(scratch.exists())
        self.assertNotIn("left for a later clean-up", self.log_text(run))

    def test_a_working_file_kept_open_is_left_named_in_the_log_and_the_run_goes_on(self) -> None:
        run = self.make_run()
        scratch = self.root / "work" / "voice.wav"
        scratch.parent.mkdir()
        scratch.write_bytes(b"wav")
        with self.OutsideHolder(scratch) as holder, self.short_budget():
            run.discard(scratch)
            self.assertTrue(scratch.exists())
        text = self.log_text(run)
        self.assertIn("[WARN] A temporary file was left for a later clean-up", text)
        self.assertIn(f"process {holder.pid}", text)

    def test_a_file_that_must_not_stay_stops_the_run_naming_the_program(self) -> None:
        run = self.make_run()
        skipped = self.root / "out" / fbr.PACKAGE_FOLDER / "transcript" / "sources" / "a.transcript.json"
        skipped.parent.mkdir(parents=True)
        skipped.write_text("{}", encoding="utf-8")
        with self.OutsideHolder(skipped) as holder, self.short_budget(), \
                self.assertRaises(fbr.WorkflowError) as caught:
            run.remove_or_stop(skipped)
        message = str(caught.exception)
        self.assertIn(f"process {holder.pid}", message)
        self.assertIn("The run stopped so that it does not stay in the package", message)

    def test_a_finished_file_waits_for_a_brief_hold_on_the_one_it_replaces(self) -> None:
        made, final = self.root / "video.part.mp4", self.root / "video.mp4"
        made.write_bytes(b"new")
        final.write_bytes(b"old")
        with self.OutsideHolder(final, seconds=1.0):
            fbr._move(made, final)
        self.assertEqual(final.read_bytes(), b"new")
        self.assertFalse(made.exists())

    def test_whispers_scratch_kept_open_is_named_and_the_run_goes_on(self) -> None:
        folder = self.root / "media_manglers_whisper_helper_1"
        folder.mkdir()
        held = folder / "stdout.txt"
        held.write_text("x", encoding="utf-8")
        logged: list[tuple[str, str]] = []
        with self.OutsideHolder(held) as holder:
            whisper_budget.remove_scratch(folder, lambda message, level: logged.append((message, level)),
                                          budget=safe_write.StepBudget(per_file=1.0, per_step=2.0))
        self.assertTrue(held.exists() or not folder.exists())
        self.assertEqual(len(logged), 1)
        self.assertEqual(logged[0][1], "WARN")
        self.assertIn(f"process {holder.pid}", logged[0][0])


if __name__ == "__main__":
    unittest.main()
