"""Pause in the Python Find my bug reports holds the programs a step has running (cross-platform plan, B4).

The PowerShell version's ``Wait-MMWhilePaused`` suspends the running tool and the review video made alongside, so
the PC is free while the run is paused. The Python version did that only between two steps; a long FFmpeg or
Whisper step went on using the CPU until it finished.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from media_manglers.core import process_tree, streaming_progress
from media_manglers.workflows import find_bug_reports as fbr

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

POSIX_WITH_PSUTIL = unittest.skipIf(os.name == "nt" or psutil is None, "macOS and Linux, with psutil")


def _stopped(pid: int, want: bool, seconds: float = 5) -> bool:
    deadline = time.monotonic() + seconds
    while True:
        try:
            found = psutil.Process(pid).status() == psutil.STATUS_STOPPED
        except psutil.NoSuchProcess:
            return False
        if found == want or time.monotonic() > deadline:
            return found
        time.sleep(0.02)


def _until(test, seconds: float = 10) -> None:
    deadline = time.monotonic() + seconds
    while not test():
        if time.monotonic() > deadline:
            raise AssertionError("waited too long")
        time.sleep(0.02)


@POSIX_WITH_PSUTIL
class PauseHoldsTheRunningStepTests(unittest.TestCase):
    def setUp(self) -> None:
        self.work = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.work, True)
        self.control = self.work / "run-control.json"
        self.set_pause(False)
        job = fbr.Job(input_path=str(self.work), output_folder=str(self.work / "out"),
                      run_control_path=str(self.control))
        self.run_ = fbr._Run(job, helper=lambda *a: {}, transcriber=lambda request: None, progress=None)
        self.run_.output_root.mkdir(parents=True)
        self.run_.watch = fbr._PauseWatch(self.run_)
        self.run_.watch.start()
        self.addCleanup(self.run_.watch.stop)

    def set_pause(self, paused: bool) -> None:
        self.control.write_text(json.dumps({"pause": paused, "skip": []}), encoding="utf-8")

    def start_tool(self) -> tuple[threading.Thread, list[int]]:
        """A step whose tool is a launcher with a program of its own, as FFmpeg behind a shim is."""

        thread = threading.Thread(target=self.run_.tool, args=(["sh", "-c", "sleep 60 & wait"], "a long step"),
                                  daemon=True)
        thread.start()
        _until(lambda: self.run_.running)
        tool = next(iter(self.run_.running))
        _until(lambda: psutil.Process(tool.pid).children())
        tree = [tool.pid, *[child.pid for child in psutil.Process(tool.pid).children(recursive=True)]]
        self.addCleanup(self.end, tree, thread)
        return thread, tree

    @staticmethod
    def end(tree: list[int], thread: threading.Thread) -> None:
        for pid in tree:
            try:
                os.kill(pid, 9)
            except ProcessLookupError:
                pass
        thread.join(timeout=10)

    def test_pause_holds_the_running_tool_and_resume_lets_it_go_on(self) -> None:
        _thread, tree = self.start_tool()

        self.set_pause(True)
        for pid in tree:
            self.assertTrue(_stopped(pid, True), "Pause left a program of the step running")
        self.assertGreater(process_tree.paused_seconds(), 0)

        self.set_pause(False)
        for pid in tree:
            self.assertFalse(_stopped(pid, False), "Resume left a program of the step paused")

    def test_pause_holds_the_review_video_made_alongside(self) -> None:
        video = subprocess.Popen(["sleep", "60"])
        self.addCleanup(video.wait)
        self.addCleanup(video.kill)
        self.run_.background["review"] = fbr._Background(video, self.work / "partial.mp4", self.work / "video.mp4", 0)

        self.set_pause(True)
        self.assertTrue(_stopped(video.pid, True))
        self.set_pause(False)
        self.assertFalse(_stopped(video.pid, False))

    def test_a_skip_while_paused_lets_the_step_go_on_so_it_can_stop(self) -> None:
        _thread, tree = self.start_tool()
        self.run_.current = str(self.work / "recording.mp4")
        self.set_pause(True)
        self.assertTrue(_stopped(tree[0], True))

        self.control.write_text(json.dumps({"pause": True, "skip": [self.run_.current]}), encoding="utf-8")

        self.assertFalse(_stopped(tree[0], False))

    def test_the_pause_is_written_to_the_run_log_once(self) -> None:
        self.set_pause(True)
        _until(lambda: self.run_.watch.paused)
        waiting = threading.Thread(target=self.run_.checkpoint, args=("transcription",), daemon=True)
        waiting.start()
        time.sleep(0.3)
        self.set_pause(False)
        waiting.join(timeout=10)
        self.assertFalse(waiting.is_alive())

        lines = [line for line in self.run_.log_path.read_text(encoding="utf-8").splitlines() if "Paused by you" in line]
        self.assertEqual(1, len(lines), lines)


@POSIX_WITH_PSUTIL
class WholeProgramTests(unittest.TestCase):
    def test_the_command_holds_every_program_under_it_whisper_included(self) -> None:
        # Whisper runs inside the helper, which the run does not start itself; the command runs only this job,
        # so every program under it is one of the run's.
        job = fbr.Job(input_path="x", output_folder="y")
        run_ = fbr._Run(job, helper=lambda *a: {}, transcriber=lambda request: None, progress=None, own_process=True)
        whisper = subprocess.Popen(["sleep", "60"])
        self.addCleanup(whisper.wait)
        self.addCleanup(whisper.kill)

        self.assertIn(whisper.pid, run_.running_programs())

    def test_the_command_says_so(self) -> None:
        with mock.patch.object(fbr, "run", return_value={}) as run:
            fbr.run_from_request({"input_path": "x", "output_folder": "y"})

        self.assertTrue(run.call_args.kwargs["own_process"])


@unittest.skipIf(os.name == "nt", "Windows suspends the reader with the tool")
class PausedTimeIsNotAStallTests(unittest.TestCase):
    QUIET = ["sh", "-c", "sleep 1.2"]

    def follow(self) -> None:
        streaming_progress.run(self.QUIET, read_line=lambda line: None, stall_message=lambda at: "stalled",
                               stall_seconds=0.6)

    def test_a_quiet_tool_is_still_called_stalled(self) -> None:
        with self.assertRaises(streaming_progress.Stalled):
            self.follow()

    def test_time_the_run_was_paused_is_not_a_stall(self) -> None:
        process_tree.mark_paused(True)
        try:
            self.follow()
        finally:
            process_tree.mark_paused(False)


if __name__ == "__main__":
    unittest.main()
