"""Finding this computer's own folder paths in text, on every system (cross-platform plan, item D4).

Everything that leaves the computer (the portable hand-off ZIP, the run history a bug report carries) must not
carry private folder and file names. The Windows forms (``C:\\...``, ``\\\\server\\share``) were already found by
their own callers; this module finds the macOS and Linux forms, so the same rules hold whichever computer wrote
the text and whichever computer reads it:

- the folders that name a person or a drive: ``/Users/<name>``, ``/home/<name>``, ``/Volumes/<drive>``,
  ``/media/<user>/<drive>``, ``/run/media/<user>/<drive>``, ``/mnt/<drive>`` (including WSL's ``/mnt/c/...``);
- the temporary folders: ``/tmp``, ``/private/tmp``, ``/var/folders`` and ``/private/var/folders`` (macOS);
- this computer's own home folder, temporary folder and any further folder the caller names (such as the
  package's own output folder), wherever they are;
- each of those as a ``file://`` address too.

A path is only found where it starts a word: the path part of a web address (``https://host/home/page``) is not a
local path and is left alone. Names are matched without regard to letter case, as macOS does.
"""

from __future__ import annotations

from functools import lru_cache
import os
from pathlib import Path, PurePosixPath
import re
import tempfile
from typing import Iterable

# The folders whose next name is a person, a drive or a temporary file. Longer forms first.
POSIX_PRIVATE_ROOTS: tuple[str, ...] = (
    "/private/var/folders",
    "/private/tmp",
    "/var/folders",
    "/run/media",
    "/Users",
    "/home",
    "/Volumes",
    "/media",
    "/mnt",
    "/tmp",
)

# A local path never starts in the middle of a word, an address or a relative path.
_START = r"(?<![\w.:/~\\-])"
# Where a path ends inside running text, as the Windows rule ends one (and at a backtick or angle bracket).
_TOKEN_TAIL = r"[^\s,;\)\]\}\"'`<>|]*"
# Inside backticks a path may hold spaces: it runs to the closing backtick.
_BACKTICK_TAIL = r"[^`\r\n]*"
_ENVIRONMENT_FOLDERS = ("TMPDIR", "TEMP", "TMP", "HOME")
# How many names under a private root still say only who or which drive: /media/<user>/<drive>.
_PRIVATE_DEPTH = {"/media": 2, "/run/media": 2}


def _absolute_posix(value: str) -> str:
    text = str(value or "").strip()
    if not text.startswith("/") or text.startswith("//"):
        return ""
    text = text.rstrip("/")
    return text if text and text != "/" else ""


def _home() -> str:
    try:
        return str(Path.home())
    except (KeyError, RuntimeError):
        return ""


@lru_cache(maxsize=64)
def _folders(extra: tuple[str, ...], environment: tuple[str, ...], home: str, temp: str) -> tuple[str, ...]:
    folders: list[str] = []
    for candidate in (*extra, *environment, home, temp):
        folder = _absolute_posix(candidate)
        if folder and folder.casefold() not in {item.casefold() for item in folders}:
            folders.append(folder)
    return tuple(sorted(folders, key=len, reverse=True))


def _key(extra: Iterable[str | os.PathLike[str]], environ: dict[str, str] | None) -> tuple:
    environ = os.environ if environ is None else environ
    return (tuple(str(item) for item in extra), tuple(str(environ.get(name) or "") for name in _ENVIRONMENT_FOLDERS),
            _home(), tempfile.gettempdir())


def own_folders(extra: Iterable[str | os.PathLike[str]] = (), environ: dict[str, str] | None = None) -> list[str]:
    """This computer's own POSIX folders that are private wherever they are: home, temporary folder, ``extra``."""

    return list(_folders(*_key(extra, environ)))


@lru_cache(maxsize=64)
def _alternatives(key: tuple) -> str:
    fixed = [re.escape(root) + r"/(?=[^/\s])" for root in POSIX_PRIVATE_ROOTS]
    # An own folder counts on its own too ("written to /srv/racing-notes"), as long as the name ends there.
    own = [re.escape(folder) + r"(?=/|$|[\s,;\)\]\}\"'`<>|.:])" for folder in _folders(*key)]
    return "|".join(own + fixed)


def _prefix_alternatives(extra: Iterable[str | os.PathLike[str]] = (), environ: dict[str, str] | None = None) -> str:
    return _alternatives(_key(extra, environ))


def posix_path_pattern(extra: Iterable[str | os.PathLike[str]] = (), environ: dict[str, str] | None = None,
                       *, backticks: bool = False, to_line_end: bool = False) -> re.Pattern[str]:
    """The pattern that finds a private macOS or Linux path in running text (or a whole backticked one).

    ``to_line_end`` takes the rest of the line with it, as the one-line error text does for a Windows path, so a
    file name with spaces in it never leaves a tail behind."""

    prefixes = _prefix_alternatives(extra, environ)
    if backticks:
        return re.compile(rf"(?i)`(?:file://)?(?:{prefixes}){_BACKTICK_TAIL}`")
    tail = r"[^\r\n]*" if to_line_end else _TOKEN_TAIL
    return re.compile(rf"(?i){_START}(?:file://)?(?:{prefixes}){tail}")


def is_private_posix_path(value: str, extra: Iterable[str | os.PathLike[str]] = (),
                          environ: dict[str, str] | None = None) -> bool:
    """Whether the whole of ``value`` is one private macOS or Linux path (spaces in names allowed)."""

    text = str(value or "").strip()
    if not text or "\n" in text or "\r" in text:
        return False
    prefixes = _prefix_alternatives(extra, environ)
    return re.fullmatch(rf"(?i)(?:file://)?(?:{prefixes})[^\r\n]*", text) is not None


def is_absolute_posix_path(value: str) -> bool:
    """Whether the whole of ``value`` is an absolute macOS or Linux path with no spaces (``/usr/bin/ffmpeg``)."""

    return re.fullmatch(r"(?:file://)?/[A-Za-z0-9._-]+(?:/[^/\s]+)+/?", str(value or "")) is not None


def portable_posix_name(value: str, root: str | os.PathLike[str] | None = None) -> str:
    """What a whole macOS or Linux path becomes in a portable package: the path inside ``root`` when it is
    there, else the file's own name; never a bare person or drive name (``/Users/<name>`` gives nothing)."""

    text = str(value or "").strip()
    if text[:7].casefold() == "file://":
        text = text[7:]
    text = text.rstrip("/")
    root_text = _absolute_posix(str(root)) if root is not None else ""
    if root_text and text.casefold().startswith(root_text.casefold() + "/"):
        return text[len(root_text) + 1:]
    names = [part.casefold() for part in PurePosixPath(text).parts[1:]]
    for root in POSIX_PRIVATE_ROOTS:
        root_names = [part.casefold() for part in PurePosixPath(root).parts[1:]]
        if names[:len(root_names)] == root_names and len(names) <= len(root_names) + _PRIVATE_DEPTH.get(root, 1):
            return ""  # only the private folder and the person or drive under it: nothing worth keeping
    return PurePosixPath(text).name


def strip_posix_paths(text: str, replacement: str, extra: Iterable[str | os.PathLike[str]] = (),
                      environ: dict[str, str] | None = None, *, to_line_end: bool = False) -> tuple[str, int]:
    """``text`` with every private macOS or Linux path replaced, and how many were replaced."""

    value, quoted = posix_path_pattern(extra, environ, backticks=True).subn(replacement, str(text))
    value, bare = posix_path_pattern(extra, environ, to_line_end=to_line_end).subn(replacement, value)
    return value, quoted + bare


def count_posix_paths(text: str, extra: Iterable[str | os.PathLike[str]] = (),
                      environ: dict[str, str] | None = None) -> int:
    """How many private macOS or Linux paths ``text`` still holds."""

    return len(posix_path_pattern(extra, environ).findall(str(text)))


# In the printable runs of a binary file: a private root and at least one real name under it.
_BINARY_PATTERN = re.compile(
    r"(?i)(?<![a-z0-9._/~-])(?:" + "|".join(re.escape(root) for root in POSIX_PRIVATE_ROOTS)
    + r")/[a-z0-9._ $()\-]{2,}"
)


def count_posix_paths_in_binary_text(text: str) -> int:
    """How many private macOS or Linux paths the printable runs of a binary file hold."""

    return len(_BINARY_PATTERN.findall(str(text)))
