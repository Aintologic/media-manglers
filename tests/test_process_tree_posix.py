"""Stop, pause and memory on macOS and Linux (cross-platform plan B3, B4, B7).

Windows ends a run's whole process tree with taskkill and pauses it through ntdll; elsewhere the app used to end
only the first program, so an FFmpeg started by a launcher kept reading the recording after Stop. These tests start
real programs with children of their own and check that every one of them is stopped, paused and resumed.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import pytest

from media_manglers.core import process_tree

try:
    import psutil
except ImportError:  # pragma: no cover - the helper is required on macOS and Linux
    psutil = None

POSIX_ONLY = unittest.skipIf(os.name == "nt", "Windows keeps taskkill and ntdll")
NEEDS_PSUTIL = unittest.skipIf(psutil is None, "psutil is not installed")

# A launcher in front of the real tool: a shell that starts two long programs and waits for them.
LAUNCHER = ["sh", "-c", "sleep 60 & sleep 60 & wait"]


def _alive(pid: int) -> bool:
    """Running, and not a finished program waiting to be collected."""

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    stat = Path(f"/proc/{pid}/stat")
    if stat.exists():
        try:
            return stat.read_text().rsplit(")", 1)[1].split()[0] != "Z"
        except (OSError, IndexError):
            return False
    if psutil is not None:
        try:
            return psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
        except psutil.NoSuchProcess:
            return False
    return True


def _state(pid: int, want: str) -> str:
    """'stopped' or 'running' as the system reports the program, waiting up to five seconds for ``want``: a signal
    reaches a program a moment after it is sent."""

    deadline = time.monotonic() + 5
    while True:
        if psutil is not None:
            found = "stopped" if psutil.Process(pid).status() == psutil.STATUS_STOPPED else "running"
        else:
            letter = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
            found = "stopped" if letter in {"T", "t"} else "running"
        if found == want or time.monotonic() > deadline:
            return found
        time.sleep(0.02)


def _grandchildren(pid: int, count: int = 2) -> list[int]:
    """The process numbers of the programs the launcher started, once both are running."""

    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        found: list[int] = []
        if psutil is not None:
            found = [child.pid for child in psutil.Process(pid).children(recursive=True)]
        else:
            for entry in Path("/proc").iterdir():
                if entry.name.isdigit():
                    try:
                        fields = (entry / "stat").read_text().rsplit(")", 1)[1].split()
                    except (OSError, IndexError):
                        continue
                    if int(fields[1]) == pid:
                        found.append(int(entry.name))
        if len(found) >= count:
            return found
        time.sleep(0.05)
    raise AssertionError("the launcher did not start its programs")


def _wait_gone(pids: list[int], seconds: float = 10) -> list[int]:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        left = [pid for pid in pids if _alive(pid)]
        if not left:
            return []
        time.sleep(0.05)
    return [pid for pid in pids if _alive(pid)]


@POSIX_ONLY
class StopTreeTests(unittest.TestCase):
    def _start(self, *, new_session: bool = False) -> tuple[subprocess.Popen, list[int]]:
        process = subprocess.Popen(LAUNCHER, start_new_session=new_session)
        children = _grandchildren(process.pid)
        self.addCleanup(self._kill, [process.pid, *children])
        return process, children

    @staticmethod
    def _kill(pids: list[int]) -> None:
        for pid in pids:
            try:
                os.kill(pid, 9)
            except (ProcessLookupError, PermissionError):
                pass

    @NEEDS_PSUTIL
    def test_stop_ends_the_programs_a_launcher_started(self) -> None:
        process, children = self._start()

        process_tree.stop_tree(process)

        self.assertIsNotNone(process.returncode)
        self.assertEqual([], _wait_gone(children), "a program the launcher started is still running")

    @NEEDS_PSUTIL
    def test_stop_with_grace_lets_a_program_finish_cleanly(self) -> None:
        tidy = ("import signal, sys, time\n"
                "signal.signal(signal.SIGTERM, lambda *a: sys.exit(0))\n"
                "print('ready', flush=True)\n"
                "time.sleep(60)\n")
        process = subprocess.Popen([sys.executable, "-c", tidy], stdout=subprocess.PIPE, text=True)
        self.addCleanup(self._kill, [process.pid])
        self.assertEqual("ready", process.stdout.readline().strip())

        process_tree.stop_tree(process, grace=5)

        self.assertEqual(0, process.returncode, "the program was not given the chance to finish cleanly")
        process.stdout.close()

    @NEEDS_PSUTIL
    def test_a_program_that_ignores_the_request_is_ended_after_the_grace(self) -> None:
        stubborn = ("import signal, time\n"
                    "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
                    "print('ready', flush=True)\n"
                    "time.sleep(60)\n")
        process = subprocess.Popen([sys.executable, "-c", stubborn], stdout=subprocess.PIPE, text=True)
        self.addCleanup(self._kill, [process.pid])
        self.assertEqual("ready", process.stdout.readline().strip())
        started = time.monotonic()

        process_tree.stop_tree(process, grace=0.5)

        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(-9, process.returncode)
        process.stdout.close()

    def test_without_psutil_the_programs_own_group_is_ended(self) -> None:
        process, children = self._start(new_session=True)

        with mock.patch.object(process_tree, "psutil", None):
            process_tree.stop_tree(process)

        self.assertEqual([], _wait_gone(children))

    @NEEDS_PSUTIL
    def test_stopping_a_program_that_already_ended_is_harmless(self) -> None:
        process = subprocess.Popen(["true"])
        process.wait()

        process_tree.stop_tree(process)
        process_tree.stop_tree(process.pid)

        self.assertEqual(0, process.returncode)


@POSIX_ONLY
class StopButtonTests(unittest.TestCase):
    """The three places that stop a program now end everything it started (B3)."""

    def _run(self, stop) -> None:
        process = subprocess.Popen(LAUNCHER, text=True)
        children = _grandchildren(process.pid)
        try:
            stop(process)
            self.assertEqual([], _wait_gone(children), "a program the launcher started is still running")
        finally:
            StopTreeTests._kill([process.pid, *children])

    @NEEDS_PSUTIL
    def test_stop_in_the_workbench_ends_the_whole_run(self) -> None:
        from media_manglers_workbench.runner import SubprocessRunner

        def stop(process):
            runner = SubprocessRunner()
            runner._process = process
            runner.cancel()

        self._run(stop)

    @NEEDS_PSUTIL
    def test_a_stalled_read_ends_the_whole_tool(self) -> None:
        from media_manglers.core import streaming_progress

        self._run(streaming_progress.stop_tree)

    @NEEDS_PSUTIL
    def test_a_stopped_readiness_check_ends_the_whole_probe(self) -> None:
        from media_manglers_workbench import dependencies

        self._run(dependencies._end_process_tree)


@POSIX_ONLY
class PauseTreeTests(unittest.TestCase):
    def _check(self, *, new_session: bool) -> None:
        process = subprocess.Popen(LAUNCHER, start_new_session=new_session)
        children = _grandchildren(process.pid)
        try:
            self.assertTrue(process_tree.suspend_tree(process))
            for pid in [process.pid, *children]:
                self.assertEqual("stopped", _state(pid, "stopped"), "Pause left a program running")
            self.assertTrue(process_tree.resume_tree(process))
            for pid in [process.pid, *children]:
                self.assertEqual("running", _state(pid, "running"), "Resume left a program paused")
        finally:
            StopTreeTests._kill([process.pid, *children])
            process.wait()

    @NEEDS_PSUTIL
    def test_pause_and_resume_reach_every_program_of_the_run(self) -> None:
        self._check(new_session=False)

    @unittest.skipUnless(Path("/proc/self/stat").exists(), "reads the state from /proc")
    def test_without_psutil_pause_uses_the_programs_own_group(self) -> None:
        with mock.patch.object(process_tree, "psutil", None):
            self._check(new_session=True)

    def test_pausing_a_program_that_ended_says_so(self) -> None:
        process = subprocess.Popen(["true"])
        process.wait()

        self.assertFalse(process_tree.suspend_tree(process))


@POSIX_ONLY
class MemoryTests(unittest.TestCase):
    @NEEDS_PSUTIL
    def test_memory_is_read_from_the_system(self) -> None:
        total, available = process_tree.memory_mb()

        self.assertGreater(total, 0)
        self.assertGreater(available, 0)
        self.assertLessEqual(available, total)

    def test_memory_is_unknown_without_psutil(self) -> None:
        with mock.patch.object(process_tree, "psutil", None):
            self.assertIsNone(process_tree.memory_mb())

    @pytest.mark.real_memory
    def test_whisper_fit_asks_the_system_where_there_is_no_proc_meminfo(self) -> None:
        # macOS has no /proc/meminfo; the model that fits used to be unknown there (B7).
        from media_manglers.core import whisper_fit

        with mock.patch.object(whisper_fit, "open", side_effect=FileNotFoundError, create=True), \
                mock.patch.object(process_tree, "memory_mb", return_value=(16384, 9000)):
            status = whisper_fit.memory_status()

        self.assertEqual((16384, 9000), (status.total_mb, status.available_mb))

    @pytest.mark.real_memory
    def test_whisper_fit_still_says_unknown_when_nothing_answers(self) -> None:
        from media_manglers.core import whisper_fit

        with mock.patch.object(whisper_fit, "open", side_effect=FileNotFoundError, create=True), \
                mock.patch.object(process_tree, "memory_mb", return_value=None):
            self.assertIsNone(whisper_fit.memory_status())


if __name__ == "__main__":
    unittest.main()
