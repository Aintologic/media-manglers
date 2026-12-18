"""The two Media Manglers locks on macOS and Linux (cross-platform plan, item B1).

On Windows they are named mutexes. Elsewhere each name is a file in the user's own lock folder held with
``fcntl.flock`` for the life of the process. These tests prove the same promises the mutexes keep: one
Workbench at a time for the same data, any number of running programs, nothing left behind however a program
ends, and nothing written into the data folders a refused Workbench was pointed at.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from media_manglers.core import app_locks  # noqa: E402

HOLD = textwrap.dedent("""
    import sys
    sys.path.insert(0, {src!r})
    from media_manglers.core import app_locks
    if {running!r}:
        print("HELD" if app_locks.hold_running_lock() else "NOT HELD", flush=True)
    else:
        print("TAKEN" if app_locks.take_workbench_lock({name!r}) else "REFUSED", flush=True)
    sys.stdin.readline()
""")


def _unique(prefix: str) -> str:
    return f"{prefix}.test-{os.getpid()}-{time.monotonic_ns()}"


@unittest.skipIf(os.name == "nt", "the lock files are the macOS and Linux form; Windows uses named mutexes")
class PosixLockTests(unittest.TestCase):
    def _start(self, *, name: str = "", running: bool = False) -> tuple[subprocess.Popen[str], str]:
        code = HOLD.format(src=str(REPO_ROOT / "src"), name=name, running=running)
        process = subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   text=True)
        self.addCleanup(self._end, process)
        return process, process.stdout.readline().strip()

    @staticmethod
    def _end(process: subprocess.Popen[str]) -> None:
        if process.poll() is None:
            try:
                process.stdin.write("\n")
                process.stdin.flush()
            except OSError:
                pass
            try:
                process.wait(10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(10)

    def tearDown(self) -> None:
        app_locks.release_workbench_lock()

    def test_the_lock_folder_is_private_to_this_user(self) -> None:
        folder = app_locks.lock_folder()
        self.assertIsNotNone(folder)
        info = os.lstat(folder)
        self.assertEqual(info.st_uid, os.getuid())
        self.assertEqual(info.st_mode & 0o077, 0, "nobody else can read or write the lock folder")

    def test_the_lock_folder_never_depends_on_the_data_folders(self) -> None:
        plain = app_locks.lock_folder({})
        with tempfile.TemporaryDirectory() as temp:
            pointed = app_locks.lock_folder({"MEDIA_MANGLERS_WORKBENCH_APPDATA": str(Path(temp) / "Roaming"),
                                             "MEDIA_MANGLERS_WORKBENCH_LOCALAPPDATA": str(Path(temp) / "Local"),
                                             "MEDIA_MANGLERS_LIBRARY_ROOT": str(Path(temp) / "library")})
            self.assertEqual(plain, pointed)
            self.assertNotIn(str(Path(temp)), str(pointed))

    def test_one_workbench_at_a_time_and_free_once_it_ends(self) -> None:
        name = _unique("MediaManglers.Workbench")
        first, answer = self._start(name=name)
        self.assertEqual(answer, "TAKEN")
        self.assertTrue(app_locks.is_held(name))
        second, answer = self._start(name=name)
        self.assertEqual(answer, "REFUSED", "a second Workbench for the same data is refused")
        self._end(second)
        self._end(first)
        self.assertFalse(app_locks.is_held(name))
        self.assertTrue(app_locks.take_workbench_lock(name), "free again once the first one ends")

    def test_a_killed_workbench_leaves_no_lock_behind(self) -> None:
        name = _unique("MediaManglers.Workbench")
        first, answer = self._start(name=name)
        self.assertEqual(answer, "TAKEN")
        os.kill(first.pid, signal.SIGKILL)
        first.wait(10)
        self.assertFalse(app_locks.is_held(name), "the system let go when the process was killed")
        self.assertTrue(app_locks.take_workbench_lock(name))

    def test_this_process_counts_as_holding_its_own_lock(self) -> None:
        name = _unique("MediaManglers.Workbench")
        self.assertFalse(app_locks.is_held(name))
        self.assertTrue(app_locks.take_workbench_lock(name))
        self.assertTrue(app_locks.is_held(name), "as OpenMutexW sees a mutex this process holds")
        self.assertTrue(app_locks.take_workbench_lock(name), "taking it again in the same process changes nothing")
        app_locks.release_workbench_lock()
        self.assertFalse(app_locks.is_held(name))

    def test_different_data_folders_get_different_locks(self) -> None:
        first_name = app_locks.workbench_lock_name({"MEDIA_MANGLERS_WORKBENCH_LOCALAPPDATA": "/tmp/a"})
        second_name = app_locks.workbench_lock_name({"MEDIA_MANGLERS_WORKBENCH_LOCALAPPDATA": "/tmp/b"})
        first, answer = self._start(name=first_name)
        self.assertEqual(answer, "TAKEN")
        second, answer = self._start(name=second_name)
        self.assertEqual(answer, "TAKEN", "a Workbench pointed at other data folders is not blocked")

    def test_any_number_of_programs_hold_the_running_lock(self) -> None:
        # Every helper the other tests run holds this lock too, so this test gets a lock folder of its own: the
        # programs it starts inherit the same private folders.
        private = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, private, True)
        (private / "runtime").mkdir(mode=0o700)
        own_folders = mock.patch.dict(os.environ, {"XDG_RUNTIME_DIR": str(private / "runtime"), "TMPDIR": str(private)})
        own_folders.start()
        self.addCleanup(own_folders.stop)
        running = app_locks.RUNNING_LOCK
        before = app_locks.is_held(running)
        first, answer = self._start(running=True)
        self.assertEqual(answer, "HELD")
        second, answer = self._start(running=True)
        self.assertEqual(answer, "HELD", "the running lock never stops a program from starting")
        self.assertTrue(app_locks.is_held(running))
        self._end(first)
        self.assertTrue(app_locks.is_held(running), "still held while one is running")
        self._end(second)
        if not before and not app_locks.holding_running_lock():
            self.assertFalse(app_locks.is_held(running), "free once every program has ended")

    def test_a_lock_name_cannot_reach_outside_the_lock_folder(self) -> None:
        path = app_locks.lock_file("../../etc/MediaManglers Workbench")
        self.assertEqual(path.parent, app_locks.lock_folder())
        self.assertEqual(path.name, ".._.._etc_MediaManglers_Workbench.lock")

    def test_a_lock_folder_that_is_a_link_is_not_used(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            elsewhere = Path(temp) / "elsewhere"
            elsewhere.mkdir()
            link = Path(temp) / f"media-manglers-locks-{os.getuid()}"
            link.symlink_to(elsewhere)
            with mock.patch.dict(os.environ, {"TMPDIR": temp}), mock.patch.object(sys, "platform", "darwin"):
                self.assertIsNone(app_locks.lock_folder({"TMPDIR": temp}))
                self.assertEqual(app_locks._create("MediaManglers.Workbench.link-test"), (None, False))
            self.assertEqual(list(elsewhere.iterdir()), [], "nothing was written through the link")

    def test_on_linux_the_runtime_folder_is_used_when_it_is_the_users_own(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            runtime = Path(temp) / "runtime"
            runtime.mkdir(mode=0o700)
            with mock.patch.object(sys, "platform", "linux"):
                folder = app_locks.lock_folder({"XDG_RUNTIME_DIR": str(runtime)})
            self.assertEqual(folder, runtime / "media-manglers")
            self.assertTrue(folder.is_dir())

    def test_on_macos_the_users_own_temporary_folder_is_used(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            with mock.patch.object(sys, "platform", "darwin"):
                folder = app_locks.lock_folder({"XDG_RUNTIME_DIR": "/nonexistent", "TMPDIR": temp})
            self.assertEqual(folder, Path(temp) / f"media-manglers-locks-{os.getuid()}")

    def test_a_process_that_redirects_its_own_temp_folder_still_finds_the_same_locks(self) -> None:
        # The helpers send their own temporary files elsewhere (MEDIA_MANGLERS_SCRATCH_ROOT); their locks must
        # stay where the Workbench looks for them.
        with tempfile.TemporaryDirectory() as temp, mock.patch.object(sys, "platform", "darwin"):
            before = app_locks.lock_folder({"TMPDIR": temp})
            with mock.patch.object(tempfile, "tempdir", str(Path(temp) / "elsewhere")):
                self.assertEqual(app_locks.lock_folder({"TMPDIR": temp}), before)


if __name__ == "__main__":
    unittest.main()
