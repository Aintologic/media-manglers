"""Round A1: Whisper's time limit in the new (Python) version of Find my bug reports.

The PowerShell version plans a time budget for each recording, measures this PC's speed on a short sample when the
plan asks, and stops a transcription that overruns its budget or stops reporting progress, with every program under
it. The Python version does the same, with the same words. Time spent paused never counts; a skip stops Whisper at
once; a switch from the graphics card to the processor part way through gives the processor the time it needs.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest

from media_manglers.workflows import whisper_budget as wb


class FakeClock:
    """Seconds that pass only when the watchdog sleeps (or a test says so)."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


class FakeProcess:
    """Ends after ``ends_after`` seconds on the clock; never, when None."""

    def __init__(self, clock: FakeClock, ends_after: float | None) -> None:
        self.clock, self.began = clock, clock.now
        self.ends_after = ends_after
        self.returncode: int | None = None

    def poll(self) -> int | None:
        if self.ends_after is not None and self.clock.now - self.began >= self.ends_after:
            self.returncode = 0
        return self.returncode

    def wait(self) -> int:
        return self.poll() or 0


class _Watch(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.clock = FakeClock()
        self.logged: list[tuple[str, str]] = []
        self.stopped: list[object] = []
        self.relayed: list[dict] = []

    def watch(self, process, **options) -> None:
        defaults = dict(step_name=wb.TRANSCRIBE_STEP, timeout_seconds=0, stall_seconds=0, estimated_seconds=0,
                        progress_file=None, heartbeat_seconds=0, log=lambda m, l: self.logged.append((m, l)),
                        relay=self.relayed.append, stop_tree=self.stopped.append, clock=self.clock,
                        wall=self.clock, sleep=self.clock.sleep)
        defaults.update(options)
        wb.watch(process, **defaults)

    def progress(self, **state) -> Path:
        path = self.root / "progress.json"
        stamp = datetime.fromtimestamp(self.clock.now, tz=timezone.utc).isoformat()
        path.write_text(json.dumps({"updated_at_utc": stamp, **state}), encoding="utf-8")
        return path


class WatchdogTests(_Watch):
    def test_a_transcription_within_its_budget_ends_normally(self) -> None:
        process = FakeProcess(self.clock, ends_after=8)
        self.watch(process, timeout_seconds=10)
        self.assertEqual(self.stopped, [])

    def test_overrunning_the_budget_stops_whisper_and_its_programs_with_the_scripts_words(self) -> None:
        process = FakeProcess(self.clock, ends_after=None)
        with self.assertRaises(wb.WhisperStopped) as caught:
            self.watch(process, timeout_seconds=10)
        self.assertEqual(str(caught.exception),
                         "Python Whisper transcription hard runtime budget exceeded after 10s. Budget: 10s.")
        self.assertEqual(self.stopped, [process], "the whole tree is stopped before the message")

    def test_no_progress_for_the_stall_watchdog_stops_it_too(self) -> None:
        progress = self.progress(stage="transcribing", message="Running Whisper transcribe on cpu", device="cpu")
        process = FakeProcess(self.clock, ends_after=None)
        with self.assertRaises(wb.WhisperStopped) as caught:
            self.watch(process, timeout_seconds=600, stall_seconds=5, progress_file=progress)
        self.assertEqual(str(caught.exception),
                         "Python Whisper transcription stopped reporting progress for 5s. The stall watchdog is 5s. "
                         "Last helper state: [CPU]; stage transcribing; Running Whisper transcribe on cpu; device cpu")
        self.assertEqual(self.stopped, [process])

    def test_time_spent_paused_never_counts(self) -> None:
        process = FakeProcess(self.clock, ends_after=None)
        progress = self.progress(stage="transcribing", tick=0)
        looks = {"count": 0}

        def checkpoint() -> float:
            looks["count"] += 1
            if looks["count"] == 4:
                # Paused for five minutes at the fourth look; the paused helper reports nothing meanwhile.
                self.clock.now += 300
                return 300.0
            if looks["count"] == 20:
                process.ends_after = 0  # done once it has really worked about ten seconds
            self.progress(stage="transcribing", tick=looks["count"])
            return 0.0

        self.watch(process, timeout_seconds=12, stall_seconds=8, progress_file=progress, checkpoint=checkpoint)
        self.assertEqual(self.stopped, [], "five minutes paused is not an overrun, nor a stall")

    def test_a_skip_stops_whisper_at_once_and_comes_through_unchanged(self) -> None:
        class Skip(Exception):
            pass

        process = FakeProcess(self.clock, ends_after=None)

        def checkpoint() -> float:
            raise Skip("skipped by you")

        with self.assertRaises(Skip):
            self.watch(process, timeout_seconds=600, checkpoint=checkpoint)
        self.assertEqual(self.stopped, [process])

    def test_a_switch_from_the_graphics_card_to_the_processor_rebases_the_budget(self) -> None:
        process = FakeProcess(self.clock, ends_after=None)
        progress = self.progress(requested_device="cuda", device="cuda", stage="transcribing")
        looks = {"count": 0}

        def checkpoint() -> float:
            looks["count"] += 1
            if looks["count"] == 6:  # three seconds in, the GPU fails and the helper starts again on the CPU
                self.progress(requested_device="cuda", device="cpu", device_event="gpu_to_cpu_fallback",
                              gpu_error="CUDA out of memory", stage="transcribing")
            elif looks["count"] > 6:
                self.progress(requested_device="cuda", device="cpu", stage="transcribing", tick=looks["count"])
            if looks["count"] == 40:
                process.ends_after = 0
            return 0.0

        self.watch(process, timeout_seconds=10, estimated_seconds=8, progress_file=progress, checkpoint=checkpoint,
                   cpu_fallback_plan={"estimated_runtime_seconds": 30, "resolved_timeout_seconds": 60})
        self.assertEqual(self.stopped, [], "the processor got its own time")
        warnings = [message for message, level in self.logged if level == "WARN"]
        self.assertEqual(len(warnings), 1)
        self.assertTrue(warnings[0].startswith("[GPU->CPU] Local Whisper switched from GPU to CPU after 3s. GPU "
                                               "failure reason: CUDA out of memory."))
        self.assertIn("budget was rebased from 10s to 1m 03s", warnings[0])

    def test_a_heartbeat_says_how_it_is_going_and_reaches_the_page(self) -> None:
        process = FakeProcess(self.clock, ends_after=35)
        progress = self.progress(device="cuda", stage="transcribing", message="Running Whisper transcribe on cuda")
        self.watch(process, timeout_seconds=600, estimated_seconds=20, heartbeat_seconds=10, progress_file=progress)
        beats = [message for message, level in self.logged if "still working" in message]
        self.assertEqual(len(beats), 3)
        self.assertTrue(beats[0].startswith("[GPU] Python Whisper transcription still working... elapsed 10s; "
                                            "estimated total 20s; estimated remaining 10s; runtime budget 10m 00s"))
        self.assertIn("Python Whisper transcription exceeded estimate; continuing because helper is active.",
                      [message for message, level in self.logged if level == "WARN"][0])
        self.assertTrue(any(record.get("heartbeat") for record in self.relayed))
        self.assertEqual(self.relayed[0]["phase"], "Transcription")


class SmallRulesTests(unittest.TestCase):
    def test_durations_read_as_the_script_writes_them(self) -> None:
        for seconds, text in ((0, "0s"), (3.4, "3s"), (59.5, "1m 00s"), (63, "1m 03s"), (3723, "1h 02m 03s")):
            with self.subTest(seconds=seconds):
                self.assertEqual(wb.format_duration(seconds), text)

    def test_model_families_and_the_calibration_key(self) -> None:
        self.assertEqual([wb.model_family(name) for name in ("base.en", "small", "large-v3", "turbo", "x")],
                         ["base", "small", "large", "turbo", "default"])
        self.assertEqual(wb.calibration_cache_key("", "small.en", True), "|small|gpu")

    def test_the_plan_is_written_to_the_run_log_as_the_script_writes_it(self) -> None:
        plan = {"source_duration_seconds": 600, "effective_duration_seconds": 600, "audio_track_count": 2,
                "transcript_audio_mode": "narration", "runtime_path_label": "GPU", "estimated_runtime_seconds": 120,
                "resolved_timeout_seconds": 900, "stall_timeout_seconds": 300, "estimate_source": "heuristic",
                "calibration_status": "skipped", "warnings": ["Long recording."]}
        lines = wb.plan_log("transcribe", "small.en", plan)
        self.assertEqual(lines[0], (
            "Local Whisper transcribe plan: source duration 10m 00s; audio tracks 2; transcript mode narration; "
            "effective transcription workload 10m 00s; model small.en; local path GPU; estimated duration 2m 00s; "
            "hard runtime budget 15m 00s; stall watchdog 5m 00s; estimate source heuristic.", "INFO"))
        self.assertEqual(lines[1:], [("Calibration status: skipped", "INFO"), ("Long recording.", "WARN")])


class RunnerTests(unittest.TestCase):
    """One transcription: plan, calibrate when asked (once per recording), run the helper as its own program."""

    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.addCleanup(self._temp.cleanup)
        self.root = Path(self._temp.name)
        self.clock = FakeClock()
        self.logged: list[tuple[str, str]] = []
        self.plans: list[dict] = []
        self.started: list[list[str]] = []
        self.answer = {"ok": True, "data": {"transcript_json": "a.json"}}
        self.made = 0

    def helper(self, command: str, payload: dict) -> dict:
        self.assertEqual(command, "whisper-plan")
        self.plans.append(payload)
        calibrated = "calibration" in payload and "elapsed_seconds" in payload["calibration"]
        return {"source_duration_seconds": payload["source_duration_seconds"],
                "calibration_recommended": not calibrated and len(self.plans) == 1, "calibration_sample_seconds": 30,
                "estimated_runtime_seconds": 60, "resolved_timeout_seconds": 300, "stall_timeout_seconds": 120,
                "timeout_source": "adaptive_runtime_budget", "calibration_used": calibrated,
                "calibration_clip_seconds": 30, "calibration_elapsed_seconds": 10, "observed_rtf": 0.33}

    def scratch(self, prefix: str, extension: str) -> Path:
        self.made += 1
        return self.root / f"{prefix}_{self.made}{extension}"

    def popen(self, command, **options):
        self.started.append(list(command))
        result = Path(command[command.index("--result-file") + 1])
        result.write_text(json.dumps(self.answer), encoding="utf-8")
        return FakeProcess(self.clock, ends_after=1)

    def tool(self, arguments, step, timeout):
        Path(arguments[-1]).write_bytes(b"mp3")
        return type("Done", (), {"returncode": 0})()

    def runner(self) -> wb.WhisperRunner:
        return wb.WhisperRunner(helper=self.helper, log=lambda m, l: self.logged.append((m, l)), tool=self.tool,
                                scratch=self.scratch, ffmpeg_exe="ffmpeg", python="python", src_root="src",
                                popen=self.popen, stop_tree=lambda process: None, clock=self.clock, wall=self.clock,
                                sleep=self.clock.sleep)

    def test_the_helper_runs_as_its_own_program_under_the_planned_budget(self) -> None:
        runner = self.runner()
        request = {"audio_path": str(self.root / "a.mp3"), "model_name": "small.en", "prefer_gpu": True}
        self.assertEqual(runner.transcribe(request, source_duration=600), {"transcript_json": "a.json"})
        transcribe = self.started[-1]
        self.assertEqual(transcribe[:2], ["python", "-c"])
        self.assertEqual(transcribe[3], "whisper-transcribe")
        self.assertEqual(len(self.started), 2, "the calibration sample, then the recording")
        messages = [message for message, level in self.logged]
        self.assertTrue(any(message.startswith("Running a short Local Whisper calibration sample (30s)")
                            for message in messages))
        self.assertTrue(any(message.startswith("Local Whisper transcribe plan: source duration 10m 00s")
                            for message in messages))
        # The CPU plan for a GPU-to-CPU switch is asked for, with the script's words for why.
        self.assertEqual(self.plans[-1]["calibration"], {"reason": wb.CPU_FALLBACK_STATUS})
        self.assertFalse(self.plans[-1]["gpu_capable"])
        self.assertFalse([path for path in self.root.iterdir()], "no scratch is left behind")

    def test_a_recording_is_calibrated_once_per_run(self) -> None:
        runner = self.runner()
        request = {"audio_path": str(self.root / "a.mp3"), "model_name": "small.en", "prefer_gpu": False}
        runner.transcribe(request, source_duration=600)
        self.plans.clear()
        runner.transcribe(request, source_duration=600)
        self.assertEqual(len(self.started), 3, "the second time, no new sample")

    def test_an_explicit_time_limit_skips_the_calibration(self) -> None:
        runner = self.runner()
        runner.explicit_timeout_seconds = 1200
        runner.transcribe({"audio_path": "a.mp3", "model_name": "base"}, source_duration=60)
        self.assertEqual(len(self.started), 1)
        self.assertEqual(self.plans[-1]["calibration"], {"reason": wb.EXPLICIT_OVERRIDE_STATUS})

    def test_a_helper_that_returns_no_transcript_fails_in_plain_words(self) -> None:
        runner = self.runner()
        runner.explicit_timeout_seconds = 60
        self.answer = {"ok": False, "error": "The audio could not be decoded."}
        with self.assertRaises(wb.WhisperHelperFailed) as caught:
            runner.transcribe({"audio_path": "a.mp3", "model_name": "base"}, source_duration=60)
        self.assertEqual(str(caught.exception), "The Whisper helper failed: The audio could not be decoded.")


if __name__ == "__main__":
    unittest.main()
