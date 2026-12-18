"""The two locks every Media Manglers program takes (installer plan, Stage 2).

- ``MediaManglers.Running``: every entry point holds it while it runs (the Workbench, every helper run through
  ``media_manglers.cli.main``, and ``Video Mangler.ps1``), so the installer can see that Media Manglers is
  running and ask for it to be closed before it updates or removes anything. It never stops a program from
  starting; any number may hold it.
- ``MediaManglers.Workbench``: one Workbench window at a time, because the portable and the installed editions
  share one library and one settings folder. A second Workbench is told that one is already open and closes.
  A Workbench pointed at test data folders (the ``MEDIA_MANGLERS_WORKBENCH_*`` overrides, as the tests and the
  build's start-up check use) takes a lock of its own for those folders, so it never collides with the operator's.

On Windows both are named mutexes, held through an open handle for the life of the process; Windows lets go of
them when the process ends, however it ends, so a lock is never left behind.

On macOS and Linux (cross-platform plan, item B1) each name is a small file in this user's own lock folder, held
with ``fcntl.flock`` through an open file for the life of the process; the system lets go of it when the process
ends, however it ends, exactly like the mutex. The running lock is held shared (any number may hold it) and the
one-Workbench lock exclusive. The lock folder is chosen by name alone, never from the data folders, so a refused
second Workbench writes nothing into the data it was pointed at:

- Linux: the user's runtime folder (``$XDG_RUNTIME_DIR``, else ``/run/user/<uid>``) when it exists and is the
  user's own; it lives in memory and is emptied at log-out.
- macOS, and Linux without a runtime folder: ``media-manglers-locks-<uid>`` in the temporary folder (on macOS
  that is the user's own ``/var/folders/...`` folder, the same for every program the user starts).

The lock files are never deleted: deleting a held lock file would let a second program lock a new file of the
same name. A lock folder that is not the user's own, or a symbolic link, is not used; the lock is then not
taken, as on Windows when a mutex cannot be made.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path
import re
import stat
import sys
import threading

RUNNING_LOCK = "MediaManglers.Running"
WORKBENCH_LOCK = "MediaManglers.Workbench"
DATA_OVERRIDES = ("MEDIA_MANGLERS_WORKBENCH_APPDATA", "MEDIA_MANGLERS_WORKBENCH_LOCALAPPDATA",
                  "MEDIA_MANGLERS_LIBRARY_ROOT")
_ERROR_ALREADY_EXISTS = 183
_SYNCHRONIZE = 0x00100000

_guard = threading.Lock()
_running_handle: int | None = None
_workbench_handle: int | None = None
_LOCK_FOLDER_NAME = "media-manglers"
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]")


def _kernel32():
    import ctypes  # noqa: PLC0415
    from ctypes import wintypes  # noqa: PLC0415

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.OpenMutexW.restype = wintypes.HANDLE
    kernel32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    return ctypes, kernel32


def _own_folder(folder: Path, *, create: bool) -> bool:
    """Whether ``folder`` is a real folder (not a link) owned by this user, made private first if ``create``."""

    try:
        if create:
            try:
                os.mkdir(folder, 0o700)
            except FileExistsError:
                pass
        info = os.lstat(folder)
    except OSError:
        return False
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()


def lock_folder(environ: dict[str, str] | None = None, *, create: bool = True) -> Path | None:
    """This user's folder of lock files on macOS and Linux (None on Windows, or when no safe folder exists)."""

    if os.name == "nt":
        return None
    environ = dict(os.environ) if environ is None else environ
    uid = os.getuid()
    if sys.platform.startswith("linux"):
        for runtime in (str(environ.get("XDG_RUNTIME_DIR") or "").strip(), f"/run/user/{uid}"):
            if runtime and os.path.isabs(runtime) and _own_folder(Path(runtime), create=False):
                folder = Path(runtime) / _LOCK_FOLDER_NAME
                if _own_folder(folder, create=create):
                    return folder
    folder = _user_temp_folder(environ) / f"{_LOCK_FOLDER_NAME}-locks-{uid}"
    return folder if _own_folder(folder, create=create) else None


def _user_temp_folder(environ: dict[str, str]) -> Path:
    """The temporary folder as every program of this user sees it: ``TMPDIR`` (a folder of the user's own on
    macOS) or ``/tmp``. Read from the environment, not ``tempfile.gettempdir()``: a process can redirect that for
    itself (the helpers' scratch override does), and the Workbench and its helpers would then look for each
    other's locks in different folders."""

    value = str(environ.get("TMPDIR") or "").strip()
    return Path(value) if value and os.path.isabs(value) and os.path.isdir(value) else Path("/tmp")


def lock_file(name: str, environ: dict[str, str] | None = None, *, create: bool = True) -> Path | None:
    """The file that stands for the lock ``name`` on macOS and Linux."""

    folder = lock_folder(environ, create=create)
    if folder is None:
        return None
    return folder / f"{_SAFE_NAME.sub('_', name)}.lock"


def _flock_open(name: str, *, shared: bool) -> tuple[int | None, bool]:
    """An open file holding the lock ``name`` (shared or exclusive), and whether another process holds it."""

    import fcntl  # noqa: PLC0415

    path = lock_file(name)
    if path is None:
        return None, False
    try:
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0),
                             0o600)
    except OSError:
        return None, False
    try:
        fcntl.flock(descriptor, (fcntl.LOCK_SH if shared else fcntl.LOCK_EX) | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(descriptor)
        return None, True
    except OSError:
        os.close(descriptor)
        return None, False
    return descriptor, False


def _create(name: str, *, shared: bool = False) -> tuple[int | None, bool]:
    """A handle on the named mutex, and whether it already existed (another process holds it).

    On macOS and Linux the handle is an open file holding the lock; ``shared`` lets any number hold it."""

    if os.name != "nt":
        return _flock_open(name, shared=shared)
    ctypes, kernel32 = _kernel32()
    ctypes.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, name)
    existed = ctypes.get_last_error() == _ERROR_ALREADY_EXISTS
    return (int(handle) if handle else None), existed


def _close(handle: int | None) -> None:
    if handle is None:
        return
    if os.name == "nt":
        if handle:
            _ctypes, kernel32 = _kernel32()
            kernel32.CloseHandle(handle)
        return
    try:
        os.close(handle)  # closing the file lets go of its lock
    except OSError:
        pass


def is_held(name: str) -> bool:
    """Whether any process holds the lock ``name`` now."""

    if os.name != "nt":
        return _flock_held(name)
    _ctypes, kernel32 = _kernel32()
    handle = kernel32.OpenMutexW(_SYNCHRONIZE, False, name)
    if not handle:
        return False
    kernel32.CloseHandle(handle)
    return True


def _flock_held(name: str) -> bool:
    """Whether any process, this one included, holds the lock file for ``name`` (as ``OpenMutexW`` says)."""

    import fcntl  # noqa: PLC0415

    path = lock_file(name, create=False)
    if path is None:
        return False
    try:
        descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
    except OSError:
        return False  # never made: nobody has held it since the folder was emptied
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return True
    else:
        fcntl.flock(descriptor, fcntl.LOCK_UN)
        return False
    finally:
        os.close(descriptor)


def hold_running_lock() -> bool:
    """Hold ``MediaManglers.Running`` for the rest of this process's life (once; later calls change nothing)."""

    global _running_handle
    with _guard:
        if _running_handle is None:
            _running_handle, _existed = _create(RUNNING_LOCK, shared=True)
        return _running_handle is not None


def holding_running_lock() -> bool:
    """Whether this process holds ``MediaManglers.Running``."""

    return _running_handle is not None


def workbench_lock_name(environ: dict[str, str] | None = None) -> str:
    """``MediaManglers.Workbench``, or one of its own for a Workbench pointed at test data folders."""

    environ = dict(os.environ) if environ is None else environ
    overrides = [f"{key}={os.path.normcase(str(environ.get(key) or '').strip())}" for key in DATA_OVERRIDES
                 if str(environ.get(key) or "").strip()]
    if not overrides:
        return WORKBENCH_LOCK
    digest = hashlib.sha256("\n".join(overrides).encode("utf-8")).hexdigest()[:16]
    return f"{WORKBENCH_LOCK}.{digest}"


def take_workbench_lock(name: str | None = None) -> bool:
    """Take the one-Workbench lock for this process. False when another Workbench for the same data holds it."""

    global _workbench_handle
    with _guard:
        if _workbench_handle is not None:
            return True
        handle, existed = _create(name or workbench_lock_name())
        if existed:
            _close(handle)
            return False
        _workbench_handle = handle
        return True


def release_workbench_lock() -> None:
    """Let go of the one-Workbench lock (for tests; a closing Workbench lets go when its process ends)."""

    global _workbench_handle
    with _guard:
        _close(_workbench_handle)
        _workbench_handle = None
