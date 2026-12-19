"""Stop, pause and resume a program together with every program it started (cross-platform plan, B3 and B4).

A run is rarely one program: a launcher starts Python, the backend starts FFmpeg and Whisper. Stopping only the first
leaves the rest running, still reading the recording. Windows ends the whole tree with ``taskkill /T`` (unchanged
here). On macOS and Linux the tree is found with ``psutil`` (BSD-3-Clause), which the app needs there; without it
the program's own process group is used, which covers what the app starts with ``start_new_session=True``.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from typing import Any

try:  # macOS and Linux need it; Windows keeps using its own tools.
    import psutil
except ImportError:  # pragma: no cover - the fallback is tested by hiding the module
    psutil = None  # type: ignore[assignment]


def _pid(process: subprocess.Popen[Any] | int) -> int:
    return process if isinstance(process, int) else int(process.pid)


def _tree(pid: int) -> list[Any]:
    """The program and everything under it, children first; [] when it has already ended or psutil is missing."""

    if psutil is None:
        return []
    try:
        parent = psutil.Process(pid)
        return [*parent.children(recursive=True), parent]
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return []


def _group_signal(pid: int, sig: int) -> bool:
    """Send ``sig`` to the program's process group when it leads one, else to the program alone."""

    try:
        if os.getpgid(pid) == pid:
            os.killpg(pid, sig)
        else:
            os.kill(pid, sig)
        return True
    except (ProcessLookupError, PermissionError, OSError):
        return False


def stop_tree(process: subprocess.Popen[Any] | int, *, grace: float = 0.0) -> None:
    """End the program and every program it started. With ``grace``, they are asked to stop first and ended
    after that many seconds; without it they are ended at once."""

    pid = _pid(process)
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30, check=False,
                           creationflags=int(getattr(subprocess, "CREATE_NO_WINDOW", 0)))
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        # The whole tree is listed before anything is stopped: a child whose parent has ended is no longer
        # under it and could not be found any more.
        tree = _tree(pid)
        if tree:
            for member in tree:
                try:
                    member.terminate() if grace > 0 else member.kill()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass
            if grace > 0:
                _gone, alive = psutil.wait_procs(tree, timeout=grace)
                for member in alive:
                    try:
                        member.kill()
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
        else:
            _group_signal(pid, signal.SIGTERM if grace > 0 else signal.SIGKILL)
    if isinstance(process, subprocess.Popen):
        if grace > 0 and os.name != "nt":
            try:
                process.wait(timeout=grace)
            except subprocess.TimeoutExpired:
                pass
        if process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass
        process.wait()


def suspend_tree(process: subprocess.Popen[Any] | int) -> bool:
    """Pause the program and every program it started. False when it could not be paused."""

    return _pause(_pid(process), suspend=True)


def resume_tree(process: subprocess.Popen[Any] | int) -> bool:
    """Let a paused program and every program it started go on. False when it could not be resumed."""

    return _pause(_pid(process), suspend=False)


def _pause(pid: int, *, suspend: bool) -> bool:
    tree = _tree(pid)
    if tree:
        # Parents are paused first, so none starts a new program while its children are being paused; resumed
        # last, so none finds a child still paused.
        ordered = list(reversed(tree)) if suspend else tree
        done = False
        for member in ordered:
            try:
                member.suspend() if suspend else member.resume()
                done = True
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        return done
    if os.name == "nt":
        return False
    return _group_signal(pid, signal.SIGSTOP if suspend else signal.SIGCONT)


def children(pid: int | None = None) -> list[int]:
    """The programs this one (by default this very program) started and that still run; [] without psutil."""

    if psutil is None:
        return []
    try:
        return [child.pid for child in psutil.Process(os.getpid() if pid is None else pid).children()]
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return []


# How long this program has held its tools paused, for a read that would otherwise call a paused tool stalled
# (``streaming_progress``). Windows suspends the reader with the tool, so it never needs this.
_pause_lock = threading.Lock()
_paused_since: float | None = None
_paused_total = 0.0


def mark_paused(paused: bool) -> None:
    """Note that this program's tools were paused (True) or resumed (False)."""

    global _paused_since, _paused_total
    with _pause_lock:
        if paused and _paused_since is None:
            _paused_since = time.monotonic()
        elif not paused and _paused_since is not None:
            _paused_total += time.monotonic() - _paused_since
            _paused_since = None


def paused_seconds() -> float:
    """Every second this program's tools have been paused, the pause going on now included."""

    with _pause_lock:
        ongoing = time.monotonic() - _paused_since if _paused_since is not None else 0.0
        return _paused_total + ongoing


def memory_mb() -> tuple[int, int] | None:
    """All memory and the part available now, in MB; None when not known."""

    if psutil is None:
        return None
    try:
        status = psutil.virtual_memory()
    except (OSError, RuntimeError):
        return None
    return int(status.total // 1048576), int(status.available // 1048576)
