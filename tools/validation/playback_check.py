"""Three-system playback check (cross-platform plan, 18 Dec 2026, step 1).

Opens one recording in the Workbench's own built-in player (``ReviewPlayerWindow``, the same window the app
opens: Qt's ``QMediaPlayer`` behind a ``QVideoWidget`` and the window's own sound output), starts it on audio
Track 2 the way a page asks for a track, lets it play a few seconds and reports what happened. It runs the same
way on Windows, macOS and Ubuntu.

By default it plays the tiny synthetic sample in ``tests/fixtures/media`` (a test picture and two tones, made by
FFmpeg; nobody's recording). ``--file`` plays one of your own recordings instead, read only: it is never copied,
changed or written next to. The report then names that file, so it is kept in this checkout's ``AREA51/TEMP``
folder, which git ignores, and must not be committed or posted.

Run from the repository folder (see ``docs/plan/2026-12-18-windows-only-inventory.md``, "Playback test"):

    python tools/validation/playback_check.py            # the synthetic sample, sound off, no window
    python tools/validation/playback_check.py --show --sound
    python tools/validation/playback_check.py --file <your recording>

Exit code 0: PASSED. 1: FAILED (the report says which check). 2: could not start (the message says what to install).
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
from types import SimpleNamespace
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE = REPO_ROOT / "tests" / "fixtures" / "media" / "synthetic-two-track-5s.mkv"
SAMPLE_SHA256 = "701974d700a0b485300bafff4c77885d22d4b9c452fd88095c2d100365e9bfed"
REPORT_FOLDER = REPO_ROOT / "AREA51" / "TEMP" / "playback-check"

PLAY_SECONDS = 3.0          # how far the playhead must move while playing
LOAD_TIMEOUT = 30.0         # seconds to wait for the recording to open
PLAY_TIMEOUT = 30.0         # seconds to wait for the playhead to move PLAY_SECONDS
HEAR_TRACK = 2              # the 1-based audio track the player is asked to start on


@dataclass
class Report:
    passed: bool = False
    verdict: str = ""
    failures: list[str] = field(default_factory=list)
    recording: str = ""
    synthetic_sample: bool = True
    sample_sha256_ok: bool | None = None
    system: dict[str, str] = field(default_factory=dict)
    qt_platform: str = ""
    multimedia_plugins: list[str] = field(default_factory=list)
    open_seconds: float | None = None
    duration_seconds: float | None = None
    audio_tracks: list[str] = field(default_factory=list)
    heard_track: int | None = None
    video_codec: str = ""
    audio_codec: str = ""
    resolution: str = ""
    first_frame_size: str = ""
    frames_shown: int = 0
    playhead_seconds: float = 0.0
    play_wall_seconds: float | None = None
    player_errors: list[str] = field(default_factory=list)
    window_status: str = ""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _git_commit() -> str:
    try:
        result = subprocess.run(["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                                text=True, timeout=5, check=False)
        return result.stdout.strip() if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _system() -> dict[str, str]:
    info = {"os": platform.system(), "os_release": platform.release(), "machine": platform.machine(),
            "python": platform.python_version(), "commit": _git_commit()}
    if sys.platform == "darwin":
        info["os_version"] = platform.mac_ver()[0]
    elif sys.platform == "win32":
        info["os_version"] = platform.version()
    else:
        try:
            for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
                if line.startswith("PRETTY_NAME="):
                    info["os_version"] = line.split("=", 1)[1].strip('"')
        except OSError:
            pass
    return info


def _enum_name(value: Any) -> str:
    return str(getattr(value, "name", value))


def run_check(recording: Path | None = None, *, show: bool = False, sound: bool = False,
              play_seconds: float = PLAY_SECONDS) -> Report:
    """Open ``recording`` (default: the synthetic sample) in the built-in player, play ``play_seconds`` and report."""

    report = Report(system=_system())
    synthetic = recording is None
    path = Path(recording) if recording is not None else SAMPLE
    report.recording = path.name if not synthetic else str(path.relative_to(REPO_ROOT)).replace("\\", "/")
    report.synthetic_sample = synthetic
    if not path.is_file():
        report.failures.append(f"The recording is not there: {path}")
        return _finish(report)
    if synthetic:
        report.sample_sha256_ok = _sha256(path) == SAMPLE_SHA256
        if not report.sample_sha256_ok:
            report.failures.append("The synthetic sample is not the committed file (its SHA-256 differs).")

    if not show:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    src = REPO_ROOT / "src"
    if str(src) not in sys.path:
        sys.path.insert(0, str(src))

    from PySide6 import __version__ as pyside_version  # noqa: PLC0415
    from PySide6.QtCore import QEventLoop, QLibraryInfo, QTimer, qVersion  # noqa: PLC0415
    from PySide6.QtMultimedia import QMediaMetaData, QMediaPlayer  # noqa: PLC0415
    from PySide6.QtWidgets import QApplication  # noqa: PLC0415

    from media_manglers_workbench.app import qt_arguments  # noqa: PLC0415
    from media_manglers_workbench.play_targets import PlayTarget  # noqa: PLC0415
    from media_manglers_workbench.review_player import ReviewPlayerWindow  # noqa: PLC0415

    report.system["pyside6"] = pyside_version
    report.system["qt"] = qVersion()
    plugins = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath)) / "multimedia"
    report.multimedia_plugins = sorted(item.name for item in plugins.glob("*")) if plugins.is_dir() else []

    app = QApplication.instance() or QApplication(qt_arguments(sys.argv[:1]))
    report.qt_platform = QApplication.platformName()

    # The duck-typed host the player reads at call time: settings in memory only, so nothing on this computer
    # (the Workbench's own settings, never-use list or library) is read or changed.
    host = SimpleNamespace(app_settings={"video_autoplay": True}, save_app_settings=lambda: None)
    window = ReviewPlayerWindow(host, None)
    window.audio_output.setMuted(not sound)
    if show:
        window.show()

    frames: list[tuple[int, int]] = []
    sink = window.video_surface.videoSink() if hasattr(window.video_surface, "videoSink") else None
    if sink is not None:
        sink.videoFrameChanged.connect(lambda frame: frames.append((frame.width(), frame.height())))

    def wait_until(condition: Any, timeout: float) -> bool:
        loop = QEventLoop()
        deadline = time.monotonic() + timeout
        timer = QTimer()
        timer.setInterval(25)
        timer.timeout.connect(lambda: loop.quit() if condition() or time.monotonic() > deadline else None)
        timer.start()
        if not condition():
            loop.exec()
        timer.stop()
        return bool(condition())

    started = time.monotonic()
    window.open_target(PlayTarget(path=path, hear_track=HEAR_TRACK), autoplay=True)
    player = window._player  # noqa: SLF001 - the window's own QMediaPlayer, read only

    def collect_error(*_args: Any) -> None:
        if player is not None and player.error() != QMediaPlayer.Error.NoError:
            report.player_errors.append(f"{_enum_name(player.error())}: {player.errorString()}")

    if player is not None:
        player.errorOccurred.connect(collect_error)
    ready = (QMediaPlayer.MediaStatus.LoadedMedia, QMediaPlayer.MediaStatus.BufferedMedia,
             QMediaPlayer.MediaStatus.BufferingMedia, QMediaPlayer.MediaStatus.EndOfMedia)
    failed = (QMediaPlayer.MediaStatus.InvalidMedia,)
    opened = wait_until(lambda: player is not None and (player.mediaStatus() in ready + failed
                                                          or bool(report.player_errors)), LOAD_TIMEOUT)
    if player is None or not opened or player.mediaStatus() in failed:
        status = _enum_name(player.mediaStatus()) if player is not None else "no player"
        report.failures.append(f"The recording did not open within {LOAD_TIMEOUT:.0f} seconds (player status: {status}).")
    else:
        report.open_seconds = round(time.monotonic() - started, 2)
        report.duration_seconds = round(player.duration() / 1000.0, 2)
        meta = player.metaData()
        report.video_codec = str(meta.stringValue(QMediaMetaData.Key.VideoCodec) or "")
        report.audio_codec = str(meta.stringValue(QMediaMetaData.Key.AudioCodec) or "")
        size = meta.value(QMediaMetaData.Key.Resolution)
        if size is not None and hasattr(size, "width"):
            report.resolution = f"{size.width()}x{size.height()}"
        report.audio_tracks = [str(track.stringValue(QMediaMetaData.Key.Title) or f"Track {index + 1}")
                               for index, track in enumerate(player.audioTracks())]
        play_from = player.position()
        play_started = time.monotonic()
        moved = wait_until(lambda: player.position() - play_from >= play_seconds * 1000
                           or player.mediaStatus() == QMediaPlayer.MediaStatus.EndOfMedia
                           or bool(report.player_errors), PLAY_TIMEOUT)
        report.play_wall_seconds = round(time.monotonic() - play_started, 2)
        report.playhead_seconds = round(player.position() / 1000.0, 2)
        active = player.activeAudioTrack()
        report.heard_track = active + 1 if active >= 0 else None
        if not moved or player.position() - play_from < play_seconds * 1000:
            report.failures.append(f"The playhead moved {report.playhead_seconds:.2f} s, not {play_seconds:.0f} s, "
                                   f"within {PLAY_TIMEOUT:.0f} seconds (state: {_enum_name(player.playbackState())}).")
        if synthetic:
            if report.duration_seconds is None or not 4.5 <= report.duration_seconds <= 5.5:
                report.failures.append(f"The sample's length was read as {report.duration_seconds} s, not about 5 s.")
            if len(report.audio_tracks) != 2:
                report.failures.append(f"The sample has 2 audio tracks; the player found {len(report.audio_tracks)}.")
        if len(report.audio_tracks) >= HEAR_TRACK and report.heard_track != HEAR_TRACK:
            report.failures.append(f"The player was asked to start on Track {HEAR_TRACK} and is on Track "
                                   f"{report.heard_track}.")
    report.frames_shown = len(frames)
    if frames:
        report.first_frame_size = f"{frames[0][0]}x{frames[0][1]}"
    minimum_frames = 20
    if report.open_seconds is not None and report.frames_shown < minimum_frames:
        report.failures.append(f"Only {report.frames_shown} video frames reached the picture (at least "
                               f"{minimum_frames} expected in {play_seconds:.0f} s).")
    if synthetic and report.first_frame_size and report.first_frame_size != "320x180":
        report.failures.append(f"The first frame was {report.first_frame_size}, not 320x180.")
    if report.player_errors:
        report.failures.append("The player reported an error: " + "; ".join(report.player_errors))
    report.window_status = window.status_label.text() if hasattr(window, "status_label") else ""

    window.close()
    window.deleteLater()
    app.processEvents()
    return _finish(report)


def _finish(report: Report) -> Report:
    report.passed = not report.failures
    report.verdict = "PASSED" if report.passed else "FAILED"
    return report


def _summary(report: Report) -> str:
    system = report.system
    lines = [
        f"Playback check: {report.verdict}",
        f"  System:     {system.get('os', '')} {system.get('os_version', system.get('os_release', ''))} "
        f"({system.get('machine', '')}), Python {system.get('python', '')}, PySide6 {system.get('pyside6', '?')} "
        f"(Qt {system.get('qt', '?')}), commit {system.get('commit') or 'unknown'}",
        f"  Recording:  {report.recording}" + (" (synthetic sample)" if report.synthetic_sample else " (your own file)"),
        f"  Qt display: {report.qt_platform or '?'}; media plug-ins: {', '.join(report.multimedia_plugins) or 'none found'}",
    ]
    if report.open_seconds is not None:
        lines += [
            f"  Opened in:  {report.open_seconds:.2f} s; length {report.duration_seconds} s; "
            f"video {report.video_codec or '?'} {report.resolution}; audio {report.audio_codec or '?'}",
            f"  Tracks:     {len(report.audio_tracks)} ({', '.join(report.audio_tracks)}); heard Track {report.heard_track}",
            f"  Played:     playhead at {report.playhead_seconds:.2f} s after {report.play_wall_seconds} s; "
            f"{report.frames_shown} frames shown (first {report.first_frame_size or 'none'})",
        ]
    for failure in report.failures:
        lines.append(f"  PROBLEM:    {failure}")
    return "\n".join(lines)


# Libraries Qt's X11 window plug-in (libqxcb) loads that a minimal Ubuntu 24.04 may lack, and their packages.
# libxcb-cursor0 is the one Qt 6.5 and later added; a full Ubuntu desktop has the others.
LINUX_WINDOW_PACKAGES = {"xcb-cursor": "libxcb-cursor0", "xkbcommon-x11": "libxkbcommon-x11-0",
                         "xcb-icccm": "libxcb-icccm4", "xcb-keysyms": "libxcb-keysyms1", "xcb-xkb": "libxcb-xkb1"}


def _missing_linux_window_library(show: bool) -> str:
    """The packages Qt's X11 window plug-in needs that this Linux lacks, or "" when none (or not asked)."""

    if not show or not sys.platform.startswith("linux") or os.environ.get("QT_QPA_PLATFORM", "").strip():
        return ""
    if os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY"):
        return ""
    import ctypes.util  # noqa: PLC0415

    return ", ".join(package for library, package in LINUX_WINDOW_PACKAGES.items()
                     if not ctypes.util.find_library(library))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Play a few seconds of a recording in the Workbench's built-in player.")
    parser.add_argument("--file", type=Path, help="one of your own recordings, read only (default: the synthetic sample)")
    parser.add_argument("--show", action="store_true", help="show the player window while it plays")
    parser.add_argument("--sound", action="store_true", help="play the sound (off by default)")
    parser.add_argument("--seconds", type=float, default=PLAY_SECONDS, help="how many seconds to play (default 3)")
    parser.add_argument("--report", type=Path, help="where to write the JSON report (default: AREA51/TEMP/playback-check)")
    arguments = parser.parse_args(argv)
    try:
        import PySide6  # noqa: F401, PLC0415
    except ImportError as exc:
        print("Could not start: this Python has no PySide6 (Qt). Install it into this Python with:\n"
              "    python -m pip install PySide6==6.11.1\n"
              f"({type(exc).__name__}: {exc})")
        return 2
    missing = _missing_linux_window_library(arguments.show)
    if missing:
        # Qt aborts the whole process when its window plug-in cannot load, so this is checked first.
        print(f"Could not start: Qt needs {missing} to open a window on Linux. Install what is missing with:\n"
              f"    sudo apt install {' '.join(LINUX_WINDOW_PACKAGES.values())}\n"
              "or run without --show.")
        return 2
    try:
        report = run_check(arguments.file, show=arguments.show, sound=arguments.sound, play_seconds=arguments.seconds)
    except ImportError as exc:
        print(f"Could not start: a library Qt needs is missing on this computer ({exc}).")
        if sys.platform.startswith("linux"):
            print("On Ubuntu 24.04 install them with:\n"
                  "    sudo apt install libegl1 libgl1 libxkbcommon0 libfontconfig1 libdbus-1-3 libpulse0")
        return 2
    print(_summary(report))
    target = arguments.report or REPORT_FOLDER / f"playback-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(asdict(report), indent=2), encoding="utf-8")
    print(f"  Report:     {target}")
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
