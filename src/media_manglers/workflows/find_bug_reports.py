"""Find my bug reports (Workflow 3) in Python: ``Invoke-CodexEvidencePackageBatch`` moved out of PowerShell.

Cross-platform plan, A1. The PowerShell version transcribes each recording's narration track, then asks the Python
helpers to find the ticket requests, renders the screenshots, audio snippets, clips and review videos they plan, and
has the helpers write the package. This module does the same steps in the same order and calls the same helpers
with the same requests, in this process. ``tools/validation/workflow3_reference.py`` checks that a package it
makes matches the PowerShell version's, file by file, on the same synthetic recordings.

Not moved yet (a job that asks for them is refused with a plain message): resuming a package (``resume_root``) and
Full Review's reuse of its own transcript (``existing_transcript_*``). A skip pressed after a recording's
transcription has finished is not handled the PowerShell way yet either (that version leaves the recording out and
builds the package from the rest): here the run removes that recording's files and stops before any package is
written, so nothing of it is ever delivered (round A1).

Round A1 (Windows first) gives the job what ``Video Mangler.ps1`` does around its batch when the Workbench runs it:
the Whisper check and device choice (``whisper_device``), Whisper run as a program of its own under the same time
budget and watchdog (``whisper_budget``), the console lines and progress the Workbench page reads, and the run's
low priority. Every file step waits a short, bounded time for another program that holds the file for a moment,
then goes on or stops with a plain message naming that program (``safe_write``).
"""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, Callable
import uuid
import wave

from media_manglers.core import process_tree, safe_write

JOB_SCHEMA_VERSION = 1
RESULT_SCHEMA_VERSION = 1
PACKAGE_FOLDER = "codex-evidence-package"
STAGE_MANIFEST = "WORKFLOW3_STAGE_MANIFEST.json"
RUN_LOG = "codex_evidence_run.log"
VIDEO_EXTENSIONS = (".mp4", ".mov", ".mkv", ".avi", ".m4v", ".webm")
STOP_AFTER = ("Transcription", "Consolidation", "Package")
RENDER_DENSITY = ("Compact", "Dense")
SPEECH_MODES = ("Auto", "Sparse", "Continuous")
SKIP_PREFIX = "MM_SKIP_REQUESTED"
WHISPER_DEVICES = ("", "Auto", "CPU", "GPU")
SPEECH_NOT_SET_UP = ("Speech recognition is not set up yet, so Local Whisper cannot run. In the Workbench, open "
                     "Settings > Dependencies and choose Set up on the Speech recognition row, then try again.")
GPU_NOT_CAPABLE = ("WhisperDevice GPU was requested, but the selected Local Whisper runtime is not GPU-capable on "
                   "this machine.")
LATE_SKIP_STOP = (
    "You skipped {names} after its transcript was written. The new version of Find my bug reports cannot leave a "
    "transcribed recording out of a package yet, so it removed that recording's files and stopped before writing "
    "the package: nothing of it was delivered. Run it again without that recording, or turn on “Use the previous "
    "version of Find my bug reports” in Settings > Advanced / Diagnostics, which leaves it out and builds the "
    "package from the rest.")
# The PowerShell version keeps every file in a package under 240 characters, on every system.
PATH_BUDGET = 240
_LONGEST_SUFFIX = len(os.sep + "transcript" + os.sep + "sources" + os.sep + ".transcript.quality.json")

Helper = Callable[[str, dict[str, Any]], dict[str, Any]]
Transcriber = Callable[[dict[str, Any]], None]
Progress = Callable[[dict[str, Any]], None]


class WorkflowError(RuntimeError):
    """The run stopped; the message says why in plain words."""


class HelperFailed(RuntimeError):
    """A ``media_manglers`` helper said no."""


class _Skip(Exception):
    """The operator skipped the recording being worked on."""


class _NoNarration(Exception):
    """Voice detection found no narration track."""


# --- The job ------------------------------------------------------------------------------------------------------


@dataclass
class Job:
    """What one run is asked to do. The fields are the PowerShell function's parameters, with its defaults."""

    input_path: str
    output_folder: str
    ffmpeg_exe: str = "ffmpeg"
    ffprobe_exe: str = "ffprobe"
    model_name: str = "base.en"
    language_code: str = "en"
    can_use_whisper_gpu: bool = False
    whisper_timeout_seconds: int = 0
    heartbeat_seconds: int = 10
    recurse: bool = False
    overwrite_transcripts: bool = False
    pre_context_seconds: float = 120
    post_context_seconds: float = 240
    narration_context_pre_seconds: float = 120
    narration_context_post_seconds: float = 600
    narration_pause_threshold_seconds: float = 30
    narration_stop_at_next_ticket_boundary: bool = True
    fragmented_narration_mode: bool = True
    frame_offsets: list[float] = field(default_factory=lambda: [-60, -30, 0, 30, 90, 120])
    audio_stream_index: int = 0
    audio_stream_selections: dict[str, Any] = field(default_factory=dict)
    track_roles: str = ""
    frame_cadence_seconds: float = 10
    max_frames_per_candidate: int = 60
    max_items: int = 50
    render_candidate_ids: list[str] = field(default_factory=list)
    render_outcome_ids: list[str] = field(default_factory=list)
    stop_after: str = "Package"
    render_density: str = "Compact"
    speech_mode: str = "Auto"
    resume_root: str = ""
    handoff_mode: str = "Local"
    portable_zip_max_mb: int = 100
    panel_crop_mode: str = "Auto"
    invocation_mode: str = "standalone"
    target_repo: str = ""
    repo_map_path: str = ""
    repo_hint_mode: str = "auto"
    custom_markers: list[str] = field(default_factory=list)
    custom_domain_terms: list[str] = field(default_factory=list)
    transcription_glossary_path: str = ""
    transcription_glossary_entries: list[str] = field(default_factory=list)
    audio_stream_selection_confirmed: bool = False
    preserve_supporting_audio: bool = False
    panel_role_map_path: str = ""
    run_metadata: dict[str, Any] = field(default_factory=dict)
    existing_transcript_json_path: str = ""
    voice_detection_stall_timeout_seconds: int = 600
    run_control_path: str = ""
    # Round A1: Auto, CPU or GPU makes the job check Whisper and choose the device itself, as the script does before
    # its batch; blank keeps ``can_use_whisper_gpu`` as given (tests and the comparison tool).
    whisper_device: str = ""
    # The Workbench's "run at low priority": the job and every program it starts run below normal.
    low_priority: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Job":
        version = data.get("schema_version", JOB_SCHEMA_VERSION)
        if version != JOB_SCHEMA_VERSION:
            raise WorkflowError(f"This job is version {version}; this app reads version {JOB_SCHEMA_VERSION}.")
        known = {item.name for item in fields(cls)}
        unknown = sorted(set(data) - known - {"schema_version"})
        if unknown:
            raise WorkflowError("This job has settings the app does not know: " + ", ".join(unknown) + ".")
        job = cls(**{key: value for key, value in data.items() if key in known})
        job.check()
        return job

    def to_dict(self) -> dict[str, Any]:
        return {"schema_version": JOB_SCHEMA_VERSION, **{item.name: getattr(self, item.name) for item in fields(self)}}

    def check(self) -> None:
        for name, allowed in (("stop_after", STOP_AFTER), ("render_density", RENDER_DENSITY),
                              ("speech_mode", SPEECH_MODES)):
            if getattr(self, name) not in allowed:
                raise WorkflowError(f"{name} must be one of {', '.join(allowed)}, not {getattr(self, name)!r}.")
        if self.whisper_device not in WHISPER_DEVICES:
            raise WorkflowError(f"whisper_device must be Auto, CPU or GPU, not {self.whisper_device!r}.")
        if str(self.resume_root).strip():
            raise WorkflowError("Continuing an earlier package is not in the Python version of Find my bug reports "
                                "yet; run it with the PowerShell version.")
        if str(self.existing_transcript_json_path).strip():
            raise WorkflowError("Reusing a Full Review transcript is not in the Python version of Find my bug "
                                "reports yet; run it with the PowerShell version.")


# --- Small rules the PowerShell version follows -------------------------------------------------------------------


def _invalid_name_characters() -> str:
    # [IO.Path]::GetInvalidFileNameChars(): Windows refuses more characters in a name than macOS and Linux.
    if os.name == "nt":
        return '"<>|:*?\\/' + "".join(chr(code) for code in range(32))
    return "\0/"


def safe_folder_name(value: str) -> str:
    bad = _invalid_name_characters()
    return "".join("_" if char in bad else char for char in value).strip()


def source_id(path: Path) -> str:
    """``Get-TranscriptOnlySourceId``: the file's name and a short hash of its full path."""

    stem = safe_folder_name(path.stem) or "source"
    if len(stem) > 80:
        stem = stem[:80].rstrip("_-.")
    digest = hashlib.sha1(str(path).replace("\\", "/").lower().encode("utf-8")).hexdigest()[:10]
    return f"{stem}-{digest}"


def physical_source_id(logical: str, output_root: Path) -> tuple[str, bool]:
    """``Get-BoundedTranscriptPhysicalSourceId``: the id shortened so the package's longest path fits."""

    longest = len(str(output_root)) + _LONGEST_SUFFIX
    room = PATH_BUDGET - longest
    if room < 16:
        raise WorkflowError(f"The package folder's path is too long to hold the transcripts: {output_root}")
    if len(logical) <= room:
        return logical, False
    digest = hashlib.sha256(logical.encode("utf-8")).hexdigest()[:12]
    prefix = logical[: max(1, room - 13)].rstrip("_-.") or "s"
    return f"{prefix}-{digest}", True


def seconds_text(value: float) -> str:
    """``ConvertTo-FfmpegSecondsText``: at most three decimals, none that are zero."""

    text = f"{max(0.0, float(value)):.3f}".rstrip("0").rstrip(".")
    return text or "0"


def number_text(value: float) -> str:
    """A double as .NET writes it: ``20`` and ``1234.567``, not ``20.0``."""

    text = repr(float(value))
    return text[:-2] if text.endswith(".0") else text


def parse_track_roles(text: str) -> dict[str, str]:
    """``ConvertTo-MMTrackRoles``: ``"2=narration;3=game"`` as ``{"2": "narration", "3": "never"}``."""

    roles: dict[str, str] = {}
    for part in re.split(r"[,;]", str(text or "")):
        if "=" not in part:
            continue
        number, role = part.split("=", 1)
        role = role.strip().lower()
        role = "never" if role == "game" else role
        try:
            value = int(number.strip())
        except ValueError:
            continue
        if value >= 1 and role in {"narration", "never", "full_mix"}:
            roles[str(value)] = role
    return roles


def track_roles_key(roles: dict[str, str]) -> str:
    return ",".join(f"{number}={roles[number]}" for number in sorted(roles, key=int))


def word_list(values: list[Any]) -> list[str]:
    """``ConvertTo-MMWordList``."""

    words: list[str] = []
    for value in values or []:
        for part in re.split(r"[,;\r\n]+", str(value or "")):
            if part.strip():
                words.append(part.strip())
    return words


def initial_prompt(entries: list[str], glossary_path: str) -> str:
    """``Get-EvidenceTranscriptionInitialPrompt``: the canonical words Whisper is told to prefer."""

    terms: list[str] = []
    for entry in entries:
        term = entry.split("=", 1)[0].strip()
        if term and term not in terms:
            terms.append(term)
    if glossary_path and Path(glossary_path).is_file():
        try:
            compressed = json.dumps(json.loads(Path(glossary_path).read_text(encoding="utf-8-sig")),
                                    ensure_ascii=False, separators=(",", ":"))
        except (OSError, ValueError):
            compressed = ""
        for match in re.finditer(r'"canonical":"((?:[^"\\]|\\.)*)"', compressed):
            term = json.loads(f'"{match.group(1)}"').strip()
            if term and term not in terms:
                terms.append(term)
    return "Preferred terminology: " + ", ".join(terms) if terms else ""


def dotnet_utc_text(path: Path) -> str:
    """A file's last write time as .NET's ``ToString("o")`` writes it: seven decimals and a ``Z``."""

    ticks = os.stat(path).st_mtime_ns // 100
    moment = datetime.fromtimestamp(ticks // 10_000_000, tz=timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S") + f".{ticks % 10_000_000:07d}Z"


def source_signature(path: Path) -> dict[str, Any]:
    """``Get-SourceFileSignature``."""

    size = os.stat(path).st_size
    modified = dotnet_utc_text(path)
    digest = hashlib.sha1(f"{path}|{size}|{modified}".encode("utf-8")).hexdigest()
    return {"path_hash_or_safe_id": digest[:16], "size_bytes": size, "modified_utc": modified,
            "signature_basis": "path|size|mtime_utc", "signature_sha1": digest}


def problem_reason(entry: dict[str, Any]) -> str:
    """``Get-CodexEvidenceProblemReason``: one plain line for a recording that gave no transcript."""

    status = str(entry.get("status") or "")
    message = str(entry.get("error_message") or "")
    if status == "no_narration":
        if not message.strip():
            return "no narration found - no audio track has clear speech in this recording"
        return f"no narration found - {message.strip()}"
    if status == "quality_blocked":
        return ("the transcript looks invented (for example 'Thank you for watching' on silence), so it was not "
                "used")
    if re.match(r"^Multiple audio tracks:", message, re.IGNORECASE):
        return ("the app could not tell which track is your microphone - press Fix and continue, right-click this "
                "recording, choose the track with your voice, then press Continue")
    found = re.search(r"nothing new for (\d+) seconds, ([0-9:]+) into the recording", message, re.IGNORECASE)
    if found:
        return (f"reading the recording stopped {found.group(2)} into it (nothing new for {found.group(1)} seconds) "
                "- the drive may have gone to sleep or been disconnected; make sure it is awake and connected, then "
                "press Fix and continue, then Continue")
    found = re.search(r"Voice track detection stopped reporting progress for ([^.]+)\.", message, re.IGNORECASE)
    if found:
        return ("voice detection stopped making progress while reading or listening to the recording (nothing new "
                f"for {found.group(1).strip()}) - the drive may have gone to sleep or been disconnected; make sure "
                "it is awake and connected, then press Fix and continue, then Continue")
    if re.search(r"automatic voice detection failed", message, re.IGNORECASE):
        return ("voice detection could not run - press Fix and continue, right-click this recording, choose the "
                "track with your voice, then press Continue")
    if re.search(r"no audio streams", message, re.IGNORECASE):
        return "the recording has no audio"
    if re.search(r"audio extraction failed", message, re.IGNORECASE):
        return "the microphone audio could not be read from the recording"
    if re.search(r"Whisper|transcri", message, re.IGNORECASE):
        return "transcription failed (see the run log for details)"
    if not message.strip():
        return f"status {status}"
    return re.split(r"(?<=\.)\s", message, maxsplit=1)[0]


def find_recordings(input_path: str, recurse: bool = False) -> tuple[list[Path], Path, bool]:
    """``Get-VideoFilesFromPath`` and ``Select-MMDistinctVideos``: the recordings, the folder their names are
    given from, and whether they came from a ``.mmlist`` listing."""

    text = str(input_path or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    if not text:
        raise WorkflowError("Codex evidence package mode needs a local source file or folder.")
    path = Path(os.path.abspath(text))
    if not path.exists():
        raise WorkflowError(f"Codex evidence package source path not found: {text}")
    listing = path.is_file() and path.suffix.lower() == ".mmlist"
    if listing:
        found = []
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            entry = line.strip().strip('"')
            if not entry or entry.startswith("#"):
                continue
            item = Path(os.path.abspath(entry))
            if not item.is_file():
                raise WorkflowError(f"Recording in the list was not found: {entry}")
            if item.suffix.lower() in VIDEO_EXTENSIONS:
                found.append(item)
        root = path.parent
    elif path.is_dir():
        pattern = path.rglob("*") if recurse else path.glob("*")
        found = sorted((item for item in pattern if item.is_file() and item.suffix.lower() in VIDEO_EXTENSIONS),
                       key=lambda item: str(item).lower())
        root = path
    else:
        if path.suffix.lower() not in VIDEO_EXTENSIONS:
            raise WorkflowError(f"Unsupported video file type: {path}")
        found, root = [path], path.parent
    if not found:
        raise WorkflowError("No supported video files found for Codex evidence package mode. Supported extensions "
                            "include .mkv.")
    seen: set[str] = set()
    distinct = []
    for item in found:
        if str(item).lower() not in seen:
            seen.add(str(item).lower())
            distinct.append(item)
    return distinct, root, listing


def usable_kept_wav(path: Path) -> bool:
    """``Test-MMTranscriptWavFormat``: 16 kHz mono 16-bit PCM with sound in it."""

    try:
        with wave.open(str(path), "rb") as reader:
            return (reader.getframerate() == 16000 and reader.getnchannels() == 1 and reader.getsampwidth() == 2
                    and reader.getnframes() > 0)
    except (OSError, EOFError, wave.Error):
        return False


def _json_text(value: Any) -> str:
    return json.dumps(value, indent=2, ensure_ascii=False)


# Every file step goes through ``safe_write``: when another program (an antivirus scan, an indexer, a backup) holds
# the file for a moment, the step waits a short, bounded time, then succeeds or raises ``FileInUse`` naming that
# program. A file the app holds itself is never waited for.
FILE_STEP_SECONDS = 10.0
_APPEND_PAUSES = (0.05, 0.1, 0.2, 0.4, 0.8)


def _budget() -> safe_write.StepBudget:
    return safe_write.StepBudget(per_file=FILE_STEP_SECONDS, per_step=3 * FILE_STEP_SECONDS)


def _write_text(path: Path, text: str) -> None:
    # Text mode: lines end the way this system ends them, as PowerShell's ConvertTo-Json writes them.
    safe_write.write_text(path, text)


def _append(path: Path, text: str, sleep: Callable[[float], None] = time.sleep) -> None:
    """A few lines added to the run log, waiting up to about a second and a half for a program that has it open
    for a moment; then ``FileInUse`` naming that program."""

    for pause in (*_APPEND_PAUSES, None):
        try:
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(text)
            return
        except PermissionError as exc:
            if pause is None:
                names = ", ".join(safe_write.holders([path])) or "another program"
                raise safe_write.FileInUse(f"{path.name} could not be written: {names} has it open. "
                                           f"({path})") from exc
            sleep(pause)


def _remove(path: Path) -> None:
    """``Remove-MMScratchPath``: a file or folder, gone. Waits a short, bounded time while another program holds
    it; raises ``FileInUse`` (naming that program) or ``FileStepRefused`` when it could not be removed."""

    target = Path(os.path.abspath(path))
    if not os.path.lexists(target):
        return
    safe_write.remove_disposable_tree(target, within=target.parent, budget=_budget())


def _move(source: Path, destination: Path) -> None:
    """A file the run made, put in place under its final name (an older one of the run's own is replaced)."""

    destination = Path(os.path.abspath(destination))
    if os.path.lexists(destination):
        safe_write.remove(destination, budget=_budget())
    safe_write.move(Path(os.path.abspath(source)), destination, budget=_budget())


def _non_empty(path: Path) -> bool:
    try:
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


# --- The helpers, in this process ---------------------------------------------------------------------------------


_HANDLERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {}


def call_helper(command: str, payload: dict[str, Any]) -> dict[str, Any]:
    """Run one ``python -m media_manglers`` command in this process. The request and its answer pass through
    JSON, as they do between two processes, so neither side can change the other's data."""

    if not _HANDLERS:
        from media_manglers import cli  # noqa: PLC0415 - the one table of commands

        _HANDLERS.update(cli._build_handlers())
    request = json.loads(json.dumps(payload, ensure_ascii=False))
    try:
        data = _HANDLERS[command](request)
    except Exception as exc:  # noqa: BLE001 - the helper's own words, as its result file carries them
        raise HelperFailed(str(exc)) from exc
    return json.loads(json.dumps(data, ensure_ascii=False, default=str))


def whisper_transcriber(helper: Helper) -> Transcriber:
    def transcribe(request: dict[str, Any]) -> None:
        helper("whisper-transcribe", request)

    return transcribe


def _scratch_path(prefix: str, extension: str = "") -> Path:
    from media_manglers.core import scratch  # noqa: PLC0415

    return scratch.scratch_root() / f"{prefix}_{os.getpid()}_{uuid.uuid4().hex}{extension}"


# --- One run ------------------------------------------------------------------------------------------------------


@dataclass
class _Background:
    process: subprocess.Popen
    temporary: Path
    path: Path
    audio_ordinal: int
    claimed: bool = False
    status: str = "running"


class _PauseWatch(threading.Thread):
    """``Wait-MMWhilePaused`` while a step runs (cross-platform plan, B4): Pause in the Workbench holds every
    program the run has going (FFmpeg, Whisper, the review video made alongside) so the PC is free, and Resume lets
    them go on. The run itself waits at its next step, as before."""

    LOOK_SECONDS = 0.5

    def __init__(self, run: "_Run") -> None:
        super().__init__(name="find-bug-reports-pause", daemon=True)
        self.owner = run
        self.done = threading.Event()
        self.held: list[int] = []
        self.paused = False

    def run(self) -> None:
        try:
            while not self.done.wait(self.LOOK_SECONDS):
                wanted = self.owner.pause_requested()
                if wanted and not self.paused:
                    self.hold()
                elif not wanted and self.paused:
                    self.release()
        finally:
            if self.paused:
                self.release()

    def hold(self) -> None:
        self.paused = True
        process_tree.mark_paused(True)
        self.owner.announce_pause("")
        for pid in self.owner.running_programs():
            if process_tree.suspend_tree(pid):
                self.held.append(pid)
        if not self.held:
            # Nothing could be held where the system offers no way without psutil (Windows: its package does not ship
            # it). The run still frees the PC (round A1): Whisper waits at its next 30-second window, the run's short
            # FFmpeg steps finish their few seconds, and the review video made alongside is stopped and made again
            # after the transcripts.
            self.owner.stop_background_for_pause()

    def release(self) -> None:
        for pid in reversed(self.held):
            process_tree.resume_tree(pid)
        self.held = []
        self.paused = False
        self.owner.pause_announced = False
        process_tree.mark_paused(False)

    def stop(self) -> None:
        self.done.set()
        self.join(timeout=10)


class _Run:
    def __init__(self, job: Job, helper: Helper, transcriber: Transcriber | None, progress: Progress | None,
                 own_process: bool = False, console: Callable[[str], None] | None = None) -> None:
        self.job = job
        # The plain lines the PowerShell version prints while it runs; the Workbench page reads them.
        self.console = console or (lambda line: None)
        # True when this program runs nothing but this job (the find-bug-reports command): every program under
        # it is then one of the run's, Whisper included, and Pause holds them all.
        self.own_process = own_process
        self.running: set[subprocess.Popen] = set()
        self.watch: _PauseWatch | None = None
        self.pause_announced = False
        self._announce_lock = threading.Lock()
        self.helper = helper
        # No stand-in: Whisper runs as a program of its own, under the PowerShell version's time budget.
        self.transcriber = transcriber
        self.whisper: Any = None
        self.progress = progress or (lambda record: None)
        self.output_root = Path(os.path.abspath(job.output_folder)) / PACKAGE_FOLDER
        self.transcripts = self.output_root / "transcript" / "sources"
        self.audio = self.output_root / "audio"
        self.voice_work = self.audio / "voice-work"
        self.log_path = self.output_root / RUN_LOG
        self.background: dict[str, _Background] = {}
        self.current = ""

    # The run log and progress.

    def log(self, message: str, level: str = "INFO") -> None:
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        try:
            _append(self.log_path, f"[{stamp}] [{level}] {message}\n")
        except safe_write.FileInUse as exc:
            raise WorkflowError(f"The run log could not be written, so the run stopped: {exc}") from exc

    def out(self, line: str) -> None:
        """A plain line on the console, as the PowerShell version's ``Write-Host``."""

        self.console(line)

    def discard(self, path: Path) -> None:
        """A working file of the run's own removed. If another program still holds it after the short wait, the run
        log names that program and the run goes on: it is scratch, and nothing of it goes into the package."""

        try:
            _remove(path)
        except (safe_write.FileInUse, safe_write.FileStepRefused) as exc:
            self.log(f"A temporary file was left for a later clean-up: {exc}", "WARN")

    def remove_or_stop(self, path: Path) -> None:
        """A file that must not stay (a skipped recording's, a working WAV in the package) removed, or the run stops
        with a plain message naming the program that holds it: never a package with it inside."""

        try:
            _remove(path)
        except (safe_write.FileInUse, safe_write.FileStepRefused) as exc:
            # As safe_write's own messages: name the program and stop; never advise closing it (it may be protection).
            raise WorkflowError(f"{exc} The run stopped so that it does not stay in the package. Wait a moment, then "
                                "run Find my bug reports again.") from exc

    def say(self, phase: str, phase_index: int, activity: str, **extra: Any) -> None:
        self.progress({"schema": "MM_PROGRESS_V1", "phase": phase, "phase_index": phase_index, "phase_count": 4,
                       "activity": activity, **extra})

    def tool(self, arguments: list[str], step: str, timeout: float | None = None) -> subprocess.CompletedProcess:
        try:
            process = subprocess.Popen(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                       stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
        except OSError as exc:
            self.log(f"{step} could not start: {exc}", "WARN")
            return subprocess.CompletedProcess(arguments, 127, "", str(exc))
        # Known while it runs, so Pause can hold it.
        self.running.add(process)
        try:
            stdout, stderr = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process_tree.stop_tree(process)
            process.communicate()
            self.log(f"{step} took longer than {timeout} seconds and was stopped.", "WARN")
            return subprocess.CompletedProcess(arguments, 124, "", "")
        finally:
            self.running.discard(process)
        done = subprocess.CompletedProcess(arguments, process.returncode, stdout or "", stderr or "")
        text = ""
        if done.stdout.strip():
            text += f"----- STDOUT: {step} -----\n{done.stdout.rstrip()}\n"
        if done.stderr.strip():
            text += f"----- STDERR: {step} -----\n{done.stderr.rstrip()}\n"
        if text:
            try:
                _append(self.log_path, text)
            except safe_write.FileInUse as exc:
                raise WorkflowError(f"The run log could not be written, so the run stopped: {exc}") from exc
        return done

    # Pause and skip, pressed in the Workbench (the same run-control file the PowerShell version reads).

    def _control(self) -> dict[str, Any]:
        if not self.job.run_control_path:
            return {}
        try:
            data = json.loads(Path(self.job.run_control_path).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def skip_requested(self, source: str) -> bool:
        return bool(source) and any(str(item).lower() == source.lower() for item in self._control().get("skip") or [])

    def pause_requested(self) -> bool:
        return bool(self._control().get("pause")) and not self.skip_requested(self.current)

    def announce_pause(self, where: str) -> None:
        """Say once per pause that the run is paused, whether the step or the pause watch saw it first."""

        with self._announce_lock:
            if self.pause_announced:
                return
            self.pause_announced = True
        self.log(f"Paused by you{' during ' + where if where else ''}. The run continues when you press Resume.")

    def running_programs(self) -> list[int]:
        """The programs Pause holds: every one under this program when it runs only this job, else the ones
        the run started itself (its tools, Whisper and the review videos)."""

        found = process_tree.children() if self.own_process else []
        if not found:
            found = [process.pid for process in list(self.running) if process.poll() is None]
            found += [entry.process.pid for entry in list(self.background.values()) if entry.process.poll() is None]
        return found

    def stop_background_for_pause(self) -> None:
        """Pause where no program can be held: the review videos made alongside stop and leave nothing behind; each
        is made again, whole, when the package needs it. One the package is already waiting for finishes."""

        for entry in list(self.background.values()):
            if entry.claimed or entry.process.poll() is not None:
                continue
            entry.status = "stopped_for_pause"
            self.log(f"Paused: the review video made alongside, {entry.path.name}, was stopped so your PC is free; "
                     "it is made again after the transcripts.")
            self.stop_background(entry)

    def checkpoint(self, where: str = "") -> float:
        """``Invoke-MMRunControlCheck`` between two steps: wait while paused, stop the recording if skipped.
        Returns the seconds it waited, which a time limit does not count."""

        if not self.job.run_control_path:
            return 0.0
        waited = 0.0
        if self.pause_requested():
            self.announce_pause(where)
            began = time.monotonic()
            while self.pause_requested():
                time.sleep(0.5)
            waited = time.monotonic() - began
            if self.watch is None:
                self.pause_announced = False
        if self.skip_requested(self.current):
            raise _Skip(f"{SKIP_PREFIX}: skipped by you ({Path(self.current).name}).")
        return waited

    def pause_point(self, where: str, source: str) -> float:
        """``Wait-MMWhilePaused -Where``, before each recording's audio snippets, each narration clip and each review
        video, as the PowerShell version waits there (round A1). Where no program can be held (Windows), this is
        where Pause holds the run's last steps. A skip of ``source`` ends the wait; the caller then leaves it out."""

        self.current = source
        if not self.job.run_control_path or not self.pause_requested():
            return 0.0
        self.announce_pause(where)
        began = time.monotonic()
        while self.pause_requested():
            time.sleep(0.5)
        if self.watch is None:
            self.pause_announced = False
        return time.monotonic() - began

    # The review video made while Whisper listens (``Start-MMBackgroundReviewVideo``).

    def review_video_path(self, logical_id: str) -> Path:
        return Path(os.path.abspath(self.output_root / "artifacts" / "narration" / logical_id /
                                    f"review_video_{logical_id}.mp4"))

    def start_background_video(self, source: Path, logical_id: str, ordinal: int) -> None:
        path = self.review_video_path(logical_id)
        if _non_empty(path):
            return
        temporary = path.with_suffix(".partial.mp4")
        temporary.parent.mkdir(parents=True, exist_ok=True)
        arguments = [self.job.ffmpeg_exe] + review_video_arguments(str(source), f"0:a:{ordinal}?", 1920,
                                                                   str(temporary))[0]
        try:
            process = subprocess.Popen(arguments, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL)
        except OSError:
            return
        self.background[str(path).lower()] = _Background(process, temporary, path, ordinal)

    def stop_background(self, entry: _Background | None, remove_finished: bool = False) -> None:
        if entry is None:
            return
        if entry.process.poll() is None:
            entry.process.kill()
            entry.process.wait()
        self.background = {key: value for key, value in self.background.items() if value is not entry}
        self.discard(entry.temporary)
        if remove_finished:
            self.discard(entry.path)

    def finish_background(self, entry: _Background, timeout: float | None) -> bool:
        """``Complete-MMBackgroundReviewVideo``: wait for it, then keep it or say it failed."""

        if entry.status != "running":
            return entry.status == "created"
        try:
            code = entry.process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.stop_background(entry)
            entry.status = "failed"
            return False
        if entry.status != "running":
            # Stopped by Pause while this waited: it is made again later, nothing failed.
            return False
        if code == 0 and _non_empty(entry.temporary):
            _move(entry.temporary, entry.path)
            entry.status = "created"
            return True
        self.discard(entry.temporary)
        entry.status = "failed"
        self.log(f"The review video made in the background failed for {entry.path.name}.", "WARN")
        return False

    def drop_unclaimed_background(self, keep: set[str] | None = None) -> None:
        for key, entry in list(self.background.items()):
            if keep is not None and (entry.claimed or key in keep):
                continue
            self.stop_background(entry, remove_finished=not entry.claimed)

    # The steps.

    def run(self) -> dict[str, Any]:
        self.watch = _PauseWatch(self) if self.job.run_control_path else None
        if self.watch is not None:
            self.watch.start()
        try:
            return self._run()
        finally:
            if self.watch is not None:
                self.watch.stop()
            self.drop_unclaimed_background()

    def _run(self) -> dict[str, Any]:
        job = self.job
        recordings, source_root, listing = find_recordings(job.input_path, job.recurse)
        for folder in (self.output_root, self.transcripts, self.audio):
            folder.mkdir(parents=True, exist_ok=True)
        _write_text(self.log_path, f"==== Codex evidence package run started: "
                                   f"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ====\n")
        self.log(f"PHASE: Codex Evidence Package - Processing {len(recordings)} local video item(s)")
        self.log(f"Engine: Python ({sys.version.split()[0]}); output root: {self.output_root}")
        self.out("")
        self.out("==== Codex Evidence Package ====")
        self.out(f"Processing {len(recordings)} local video item(s)")
        self.choose_whisper_device()
        roles = parse_track_roles(job.track_roles)
        self.roles, self.roles_key = roles, track_roles_key(roles)
        self.glossary = word_list(job.transcription_glossary_entries)
        self.prompt = initial_prompt(self.glossary, job.transcription_glossary_path)
        self.run_counts: dict[int, int] = {}
        entries = []
        for number, video in enumerate(recordings, 1):
            for entry in list(self.background.values()):
                self.finish_background(entry, timeout=None)
            entries.append(self.transcribe_one(video, number, len(recordings), source_root, listing))
        self.discard(self.voice_work)
        self.stop_for_late_skips(entries)
        self.remove_package_wavs()
        counts = _counts(entries)
        stage = self.stage_manifest(entries)
        self.write_stage(stage)
        if job.stop_after == "Transcription":
            if any(entry["status"] == "operator_skipped" for entry in entries):
                self.remove_unbuilt_package()
            return {"OutputRoot": str(self.output_root), "Stage": "Transcription",
                    "CompletedCount": counts["completed"], "SkippedCount": counts["skipped"],
                    "FailedCount": counts["failed"], "QualityBlockedCount": counts["quality_blocked"],
                    "StageManifestPath": str(self.output_root / STAGE_MANIFEST)}
        if counts["quality_blocked"]:
            self.log(f"{counts['quality_blocked']} transcript(s) look invented and were not used.", "WARN")
        if counts["completed"] + counts["skipped"] == 0:
            if any(entry["status"] == "operator_skipped" for entry in entries):
                self.remove_unbuilt_package()
            lines = "\n".join(f"  - {entry['source_filename']}: {problem_reason(entry)}" for entry in entries)
            raise WorkflowError("No usable narration transcript was produced, so no package was built. "
                                f"Recordings:\n{lines}")
        self.say("Outcome consolidation", 2, "Classifying mentions and consolidating operator outcomes")
        detect = self.detect(entries)
        for warning in ((detect.get("configuration") or {}).get("repo_hinting") or {}).get("warnings") or []:
            if str(warning).strip():
                self.log(f"Repo hint warning: {warning}", "WARN")
        if job.stop_after == "Consolidation":
            self.stop_for_late_skips(entries)
            self.remove_package_wavs()
            written = self.write_package(detect, [], [])
            stage["completed_stage"] = "Consolidation"
            stage["outcome_count"] = int(detect.get("outcome_count") or 0)
            self.write_stage(stage)
            return {"OutputRoot": str(self.output_root), "Stage": "Consolidation",
                    "OutcomeCount": int(detect.get("outcome_count") or 0),
                    "CandidateCount": int(detect.get("detected_candidate_count") or 0),
                    "StageManifestPath": str(self.output_root / STAGE_MANIFEST),
                    "ManifestPath": str(written.get("manifest_path") or "")}
        self.say("Rich rendering", 4, f"Extracting frames/audio for {int(detect.get('candidate_count') or 0)} "
                                      "candidate item(s)")
        frames = self.frame_tasks(detect.get("frame_tasks") or [])
        audio = self.audio_tasks(detect.get("audio_tasks") or [])
        self.stop_for_late_skips(entries)
        self.remove_package_wavs()
        written = self.write_package(detect, frames, audio)
        self.narration_evidence(entries)
        # The last look before the run ends: a skip pressed while the package was written takes the package away.
        self.stop_for_late_skips(entries)
        integrity = written.get("artifact_integrity") or {}
        totals = integrity.get("totals") or {}
        categories = integrity.get("categories") or {}
        stage["completed_stage"] = "Package"
        stage["outcome_count"] = int(detect.get("outcome_count") or 0)
        stage["artifact_integrity_status"] = str(integrity.get("status") or "")
        for key in ("planned_reference_count", "deduplicated_count", "renderer_result_count", "written_count",
                    "skipped_count", "failed_count"):
            stage[f"artifact_{key}"] = int(totals.get(key) or 0)
        for name, key in (("frames", "frame_artifact_count"), ("panels", "panel_artifact_count"),
                          ("audio", "audio_artifact_count")):
            stage[key] = int((categories.get(name) or {}).get("written_count") or 0)
        self.write_stage(stage)
        problems, no_narration = _outcome_lines(entries, detect.get("sources") or [])
        if counts["completed"] + counts["skipped"] == 0:
            raise WorkflowError("Codex evidence package mode produced zero usable transcript outputs. See "
                                "manifest.json for recorded failures.")
        activity = (f"Package built, but {len(problems)} recording(s) could not be used" if problems else
                    "Package rendering and integrity checks succeeded")
        self.say("Rich rendering", 4, activity, progress_kind="work_units",
                 completed=int(totals.get("written_count") or 0), total=int(totals.get("deduplicated_count") or 0),
                 latest_artifact_path=str(written.get("manifest_path") or ""),
                 terminal_state="failed" if problems else "succeeded")
        self.summary(entries, written, counts, problems, no_narration)
        return {
            "OutputRoot": str(self.output_root),
            "CompletedCount": counts["completed"], "SkippedCount": counts["skipped"],
            "FailedCount": counts["failed"], "QualityBlockedCount": counts["quality_blocked"],
            "ProblemCount": len(problems), "ProblemRecordings": problems,
            "NoNarrationCount": len(no_narration), "NoNarrationRecordings": no_narration,
            "CandidateCount": int(written.get("candidate_count") or 0),
            "DetectedCandidateCount": int(written.get("detected_candidate_count") or 0),
            "UnrenderedCandidateCount": int(written.get("unrendered_candidate_count") or 0),
            "ReviewNeededCount": int(written.get("review_needed_count") or 0),
            "VisualFollowupCount": int(written.get("visual_followup_required_count") or 0),
            "ReadmePath": str(written.get("readme_path") or ""),
            "CandidateMarkdown": str(written.get("candidate_tickets_markdown_path") or ""),
            "ReviewNeededPath": str(written.get("review_needed_markdown_path") or ""),
            "QualityReport": str(written.get("quality_report_path") or ""),
            "RepoRoutingHints": str(written.get("repo_routing_hints_markdown_path") or ""),
            "ManifestPath": str(written.get("manifest_path") or ""),
        }

    # Around the batch, as ``Video Mangler.ps1`` does it for the Workbench.

    def choose_whisper_device(self) -> None:
        """``Test-PythonWhisper`` and ``Resolve-WhisperDevicePreference``: Whisper must be there, and Auto uses the
        GPU when this Python's Whisper can. Only for a job that names a device (the Workbench's)."""

        wanted = self.job.whisper_device
        if not wanted:
            return
        try:
            probe = self.helper("whisper-probe", {})
        except HelperFailed as exc:
            raise WorkflowError(f"{SPEECH_NOT_SET_UP} ({exc})") from exc
        if not probe.get("whisper_import_ok"):
            if probe.get("private_python", True):
                raise WorkflowError(SPEECH_NOT_SET_UP)
            raise WorkflowError(f"Python/openai-whisper not available via '{sys.executable}'. Install with: py -m "
                                "pip install -U openai-whisper")
        capable = bool(probe.get("torch_import_ok") and probe.get("cuda_available"))
        if wanted == "GPU" and not capable:
            raise WorkflowError(GPU_NOT_CAPABLE)
        self.job.can_use_whisper_gpu = capable and wanted != "CPU"
        label = {"CPU": "CPU forced", "GPU": "GPU forced"}.get(
            wanted, "Auto (GPU preferred with CPU fallback)" if capable else "Auto (CPU fallback)")
        self.log(f"Local Whisper path: {label}")
        self.out(f"Local Whisper path:             {label}")

    def whisper_runner(self) -> Any:
        """Whisper as a program of its own, under the PowerShell version's plan, calibration and watchdog."""

        if self.whisper is None:
            from media_manglers.workflows import whisper_budget  # noqa: PLC0415 - only a real run needs it

            def relay(record: dict[str, Any]) -> None:
                self.say(record.pop("phase", "Transcription"), 1, str(record.pop("activity", "")),
                         source_name=Path(self.current).name, **record)

            def started(process: subprocess.Popen) -> None:
                self.running.add(process)

            def ended(process: subprocess.Popen) -> None:
                self.running.discard(process)

            self.whisper = whisper_budget.WhisperRunner(
                helper=self.helper, log=self.log, tool=self.tool, scratch=_scratch_path, ffmpeg_exe=self.job.ffmpeg_exe,
                heartbeat_seconds=int(self.job.heartbeat_seconds), relay=relay,
                explicit_timeout_seconds=int(self.job.whisper_timeout_seconds),
                checkpoint=lambda: self.checkpoint("transcription"), started=started, ended=ended)
        return self.whisper

    def summary(self, entries: list[dict[str, Any]], written: dict[str, Any], counts: dict[str, int],
                problems: list[str], no_narration: list[str]) -> None:
        """The summary the PowerShell version prints at the end; the page reads the recordings that need
        attention from it."""

        self.out("")
        self.out("==== Codex Evidence Summary ====")
        if problems:
            self.out(f"Package INCOMPLETE: {len(problems)} of {len(entries)} recording(s) could not be used")
            self.out("Recordings that need attention:")
            for line in problems:
                self.out(f"  - {line}")
                self.log(f"Recording needs attention: {line}", "WARN")
        else:
            self.out("Package complete")
        if no_narration:
            self.out("Recordings with no narration, so nothing to report from them:")
            for line in no_narration:
                self.out(f"  - {line}")
                self.log(f"Recording had no narration: {line}")
        confidence = written.get("confidence_counts") or {}
        quality = written.get("quality_summary") or {}
        self.out(f"Transcripts completed: {counts['completed']}")
        self.out(f"Transcripts skipped:   {counts['skipped']}")
        self.out(f"Transcripts failed:    {counts['failed']}")
        self.out(f"Suspicious transcripts: {int(quality.get('suspicious_source_count') or 0)}")
        self.out(f"Candidate tickets:     {int(written.get('candidate_count') or 0)}")
        self.out(f"All detected tickets:  {int(written.get('detected_candidate_count') or 0)}")
        self.out(f"Indexed, not rendered: {int(written.get('unrendered_candidate_count') or 0)}")
        self.out(f"Review-needed items:   {int(written.get('review_needed_count') or 0)}")
        self.out(f"Visual follow-up:      {int(written.get('visual_followup_required_count') or 0)}")
        self.out(f"Confidence counts:     explicit={int(confidence.get('explicit') or 0)}, "
                 f"likely={int(confidence.get('likely') or 0)}, weak={int(confidence.get('weak') or 0)}")
        self.out(f"Output:                {self.output_root}")
        self.out(f"README_FOR_AI:    {written.get('readme_path') or ''}")

    # Transcription, one recording at a time.

    def probe_duration(self, video: Path) -> str:
        done = self.tool([self.job.ffprobe_exe, "-v", "error", "-show_entries", "format=duration", "-of",
                          "default=noprint_wrappers=1:nokey=1", str(video)], "FFprobe duration")
        try:
            value = float((done.stdout or "").strip().splitlines()[0])
        except (IndexError, ValueError):
            self.log(f"The length of '{video}' could not be read.", "WARN")
            return ""
        return number_text(round(value, 3)) if value > 0 else ""

    def probe_streams(self, video: Path) -> list[dict[str, Any]]:
        """``Get-VideoAudioStreams``."""

        done = self.tool([self.job.ffprobe_exe, "-v", "error", "-select_streams", "a", "-show_entries",
                          "stream=index,codec_type,codec_name,channels,channel_layout,sample_rate,duration:"
                          "stream_tags=title,language,handler_name:stream_disposition=default", "-of", "json",
                          str(video)], "FFprobe audio stream details")
        if done.returncode != 0 or not (done.stdout or "").strip():
            return []
        try:
            payload = json.loads(done.stdout)
        except ValueError:
            return []
        streams = []
        for ordinal, stream in enumerate(payload.get("streams") or []):
            tags = stream.get("tags") or {}
            disposition = stream.get("disposition") or {}
            index = int(stream["index"]) if stream.get("index") is not None else ordinal
            number = ordinal + 1
            streams.append({
                "ordinal": ordinal, "audio_ordinal": f"a:{ordinal}", "vlc_track_number": number,
                "vlc_track_label": f"Track {number}", "ffmpeg_map": f"0:a:{ordinal}",
                "absolute_stream_index": index, "absolute_stream_specifier": f"0:{index}", "stream_index": index,
                "codec_name": str(stream.get("codec_name") or ""),
                "channels": int(stream["channels"]) if stream.get("channels") is not None else 0,
                "channel_layout": str(stream.get("channel_layout") or ""),
                "sample_rate": str(stream.get("sample_rate") or ""),
                "language": str(tags.get("language") or ""), "title": str(tags.get("title") or ""),
                "handler_name": str(tags.get("handler_name") or ""),
                "duration": str(stream["duration"]) if stream.get("duration") is not None else "",
                "default_disposition": int(disposition["default"]) if disposition.get("default") is not None else 0,
                "display": f"Track {number} | ffmpeg map 0:a:{ordinal} | absolute stream 0:{index}",
            })
        return streams

    def transcribe_one(self, video: Path, number: int, total: int, source_root: Path, listing: bool) -> dict:
        job = self.job
        logical = source_id(video)
        physical, shortened = physical_source_id(logical, self.output_root)
        if shortened:
            self.log(f"Transcript physical source ID shortened for Windows path compatibility; {logical} -> "
                     f"{physical}")
        root = video.parent if listing else source_root
        try:
            identifier = os.path.relpath(video, root)
            if identifier.startswith(".."):
                identifier = video.name
        except ValueError:
            identifier = video.name
        json_path = self.transcripts / f"{physical}.transcript.json"
        srt_path = self.transcripts / f"{physical}.transcript.srt"
        txt_path = self.transcripts / f"{physical}.transcript.txt"
        wav_path = self.audio / f"{physical}.audio.wav"
        flac_path = self.audio / f"{physical}.audio.flac"
        state: dict[str, Any] = {
            "audio_status": "pending", "audio_error_message": "", "audio_method": "extracted_audio",
            "transcription_input_path": "", "transcription_input_method": "extracted_audio",
            "streams": [], "selected": None, "status": "failed", "error_message": "", "duration": "",
            "index": int(job.audio_stream_index), "confirmed": bool(job.audio_stream_selection_confirmed),
        }
        state["confirmation"] = "explicit parameter" if state["confirmed"] else "unconfirmed"
        selection = _selection_for(job.audio_stream_selections, video)
        if selection is not None:
            state["index"] = int(selection.get("audioOrdinal", selection.get("audio_ordinal", state["index"])))
            state["confirmed"] = True
            state["confirmation"] = str(selection.get("confirmationSource") or "operator")
        self.discard(self.voice_work)
        self.out(f"[{number}/{total}] Codex evidence transcript: {video.name}")
        self.say("Transcription", 1, f"Preparing operator narration for {video.name}", source_id=logical,
                 source_name=video.name, completed=number - 1, total=total, source_completed=number - 1,
                 source_total=total, progress_kind="work_units")
        self.current = str(video)
        kept: list[dict[str, Any]] = []
        detection: dict[str, Any] | None = None
        try:
            self.checkpoint("transcription")
            state["duration"] = self.probe_duration(video)
            detection, kept = self.choose_track(video, physical, state)
            self.checkpoint("transcription")
            for stale in (json_path, srt_path, txt_path, wav_path, flac_path,
                          *(self.transcripts / f"{physical}.transcript.{kind}.json"
                            for kind in ("quality", "raw", "vad", "track"))):
                self.remove_or_stop(stale)
            if not state["streams"]:
                raise WorkflowError("Codex evidence package mode could not transcribe this source because no audio "
                                    "streams were detected.")
            try:
                made = self.narration_wav(video, wav_path, state["index"], kept)
                state["audio_status"] = "skipped" if made == "SKIPPED_EXISTING" else "completed"
                self.log(f"Codex evidence transcription audio prepared: {wav_path} (Track {state['index'] + 1}; "
                         f"audio ordinal: {state['index']})")
            except _Skip:
                raise
            except Exception as exc:  # noqa: BLE001 - said in the PowerShell version's words
                state["audio_status"], state["audio_error_message"] = "failed", str(exc)
                raise WorkflowError(f"Codex evidence audio extraction failed for '{video}'. Evidence mode will not "
                                    "fall back to raw-video Whisper because that produced untrustworthy transcripts "
                                    f"in real validation. {exc}") from exc
            state["transcription_input_path"] = str(wav_path)
            if job.stop_after == "Package":
                self.start_background_video(video, logical, state["index"])
            self.checkpoint("transcription")
            request = {
                "audio_path": str(wav_path), "output_dir": str(self.transcripts), "model_name": job.model_name,
                "language_code": job.language_code, "ffmpeg_dir": str(Path(job.ffmpeg_exe).parent),
                "prefer_gpu": bool(job.can_use_whisper_gpu), "task_name": "transcribe",
                "json_name": json_path.name, "srt_name": srt_path.name, "text_name": txt_path.name,
                "initial_prompt": self.prompt, "glossary_entries": [], "narration_speech_mode": job.speech_mode,
                "progress_file": str(_scratch_path("media_manglers_whisper_progress", ".json")),
                "heartbeat_interval_seconds": max(10, int(job.heartbeat_seconds)),
                # Pause: Whisper waits at its next 30-second window while the Workbench says pause.
                "run_control_path": job.run_control_path,
            }
            if self.transcriber is not None:
                self.transcriber(request)
            else:
                self.whisper_runner().transcribe(request, source_duration=float(state["duration"] or 0))
            # A skip pressed while Whisper finished is a skip of this recording, not a late one.
            self.checkpoint("transcription")
            if not (json_path.exists() and srt_path.exists() and txt_path.exists()):
                raise WorkflowError("Whisper completed but the expected transcript JSON/SRT/TXT triple was not found.")
            _write_text(self.transcripts / f"{physical}.transcript.track.json",
                        _json_text({"schema_version": 1, "audio_ordinal": state["index"],
                                    "human_track_number": state["index"] + 1}))
            self.cross_check(video, json_path, detection)
            self.to_flac(wav_path, flac_path)
            state["transcription_input_path"], state["audio_method"] = str(flac_path), "lossless_flac"
            quality = self.transcripts / f"{physical}.transcript.quality.json"
            blocked = False
            if quality.exists():
                try:
                    blocked = bool(json.loads(quality.read_text(encoding="utf-8-sig")).get("quality_blocking"))
                except (OSError, ValueError, AttributeError) as exc:
                    raise WorkflowError(f"Sparse narration quality audit could not be read: {exc}") from exc
            state["status"] = "quality_blocked" if blocked else "completed"
        except _NoNarration:
            state["status"] = "no_narration"
            self.log(f"No narration found for '{video}': {state['error_message']}")
        except Exception as exc:  # noqa: BLE001 - one recording's failure is written down; the run goes on
            if isinstance(exc, _Skip) or self.skip_requested(str(video)):
                state["status"], state["error_message"] = "operator_skipped", "Skipped by you."
                self.stop_background(self.background.get(str(self.review_video_path(logical)).lower()))
                self.remove_skipped_files(physical)
                self.out(f"SKIPPED by you: {video.name}")
                self.log(f"Skipped by you: '{video}'. Nothing from this recording goes into the package.")
            else:
                state["status"], state["error_message"] = "failed", str(exc)
                self.out(f"FAIL Codex evidence transcript {video}")
                self.out(str(exc))
                self.log(f"Codex evidence transcript failure for '{video}': {exc}", "ERROR")
        finally:
            self.discard(self.voice_work)
            self.discard(wav_path)
        index = state["index"]
        entry = {
            "source_id": logical, "physical_source_id": physical, "physical_source_id_shortened": shortened,
            "source_identifier": identifier, "source_path": str(video), "source_filename": video.name,
            "audio_path": str(flac_path), "audio_status": state["audio_status"],
            "audio_error_message": state["audio_error_message"], "audio_method": state["audio_method"],
            "audio_stream_count": len(state["streams"]), "audio_streams": state["streams"],
            "selected_audio_stream_index": index, "selected_human_track_number": index + 1,
            "selected_audio_stream": state["selected"],
            "audio_stream_selection_confirmed": bool(state["confirmed"]),
            "audio_stream_confirmation_source": state["confirmation"],
            "transcript_audio_role": "operator_narration",
            "transcription_input_path": state["transcription_input_path"],
            "transcription_input_method": state["transcription_input_method"],
            "transcript_reuse_status": "not_reused", "reused_transcript_json_path": "",
            "reused_transcript_srt_path": "", "reused_transcript_txt_path": "",
            "raw_video_transcription_used": False,
            "transcript_json_path": str(json_path), "transcript_srt_path": str(srt_path),
            "transcript_txt_path": str(txt_path),
            "transcript_raw_json_path": str(self.transcripts / f"{physical}.transcript.raw.json"),
            "transcript_vad_json_path": str(self.transcripts / f"{physical}.transcript.vad.json"),
            "transcript_quality_json_path": str(self.transcripts / f"{physical}.transcript.quality.json"),
            "narration_speech_mode": job.speech_mode, "duration_seconds": state["duration"],
            "status": state["status"], "error_message": state["error_message"],
        }
        # Each recording's own outcome, in the PowerShell version's words, so the queue shows which ones were used.
        # A usable recording is only "transcribed" here: its screenshots and clips come later.
        word = {"completed": "transcribed", "skipped": "transcribed", "no_narration": "no_narration",
                "operator_skipped": "skipped"}.get(state["status"], "failed")
        self.say("Transcription", 1, f"Transcription {state['status']}: {video.name}", source_id=logical,
                 source_name=video.name, completed=number, total=total, source_completed=number, source_total=total,
                 source_state=word, source_terminal=word != "transcribed", progress_kind="work_units",
                 latest_artifact_path=str(json_path))
        return entry

    def choose_track(self, video: Path, physical: str, state: dict[str, Any]
                     ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        """Which track is the narration: the PowerShell version's rules, in its order."""

        job = self.job
        detection: dict[str, Any] | None = None
        kept: list[dict[str, Any]] = []
        try:
            streams = self.probe_streams(video)
            state["streams"] = streams
            if not streams:
                self.log(f"No audio streams detected for Codex evidence item '{video}'.", "WARN")
                return None, []
            for stream in streams:
                self.log(f"Codex evidence audio stream: ordinal={stream['ordinal']}; stream_index="
                         f"{stream['stream_index']}; map={stream['ffmpeg_map']}; codec={stream['codec_name']}; "
                         f"channels={stream['channels']}; layout={stream['channel_layout']}; language="
                         f"{stream['language']}; title={stream['title']}")
            operator_confirmed = state["confirmed"] and state["confirmation"] in ("operator", "explicit parameter")
            title = streams[0]["title"]
            only_track_has_role = len(streams) == 1 and (
                "1" in self.roles or (bool(title.strip()) and not re.match(r"^\s*track\s*\d+\s*$", title, re.I)))
            if (len(streams) > 1 or only_track_has_role) and job.invocation_mode != "review-new-videos" \
                    and not operator_confirmed:
                detection, kept = self.detect_voice(video, physical, state)
            selected = next((stream for stream in streams if stream["ordinal"] == state["index"]), None)
            if selected is None:
                raise WorkflowError(f"Requested operator narration Track {state['index'] + 1} (audio ordinal "
                                    f"{state['index']}), but only {len(streams)} audio stream(s) were detected for "
                                    f"'{video}'. Re-inspect and confirm this source.")
            state["selected"] = selected
            if len(streams) > 1:
                self.log(f"Operator narration selected: Track {state['index'] + 1}; audio ordinal={state['index']}; "
                         f"stream_index={selected['stream_index']}; map={selected['ffmpeg_map']}; title="
                         f"{selected['title']}; confirmation={state['confirmation']}. Other streams remain "
                         "supporting evidence only.")
            return detection, kept
        except (_NoNarration, _Skip):
            raise
        except Exception as exc:  # noqa: BLE001 - said as the PowerShell version says it
            message = str(exc)
            if message.startswith(("Multiple audio tracks", "Requested operator narration")):
                raise
            raise WorkflowError(f"Audio stream probe failed for Codex evidence item '{video}': {message}") from exc

    def detect_voice(self, video: Path, physical: str, state: dict[str, Any]
                     ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        job = self.job
        preferred: list[int] = []
        usual: list[int] = []
        if state["confirmed"] or state["index"] > 0:
            preferred = [state["index"]]
        elif self.run_counts:
            usual = [max(self.run_counts, key=lambda ordinal: self.run_counts[ordinal])]
        try:
            known = self.helper("voice-track-known", {
                "source_path": str(video), "ffprobe_exe": job.ffprobe_exe, "preferred_ordinals": preferred,
                "fallback_ordinals": usual, "use_saved_layouts": not preferred, "track_roles": str(job.track_roles)})
        except HelperFailed:
            known = None
        if known is not None:
            preferred = [int(value) for value in known.get("preferred_ordinals") or [] if value is not None]
        elif not preferred:
            preferred = usual
        if usual and preferred == usual:
            self.log(f"No usual microphone track is remembered; Track {usual[0] + 1} was your microphone earlier in "
                     "this run.")
        voice_path = self.transcripts / f"{physical}.voice.json"
        kept: list[dict[str, Any]] = []
        error = ""
        saved = None
        if known is None or known.get("decided_by") != "confirmed":
            saved = self.read_voice(voice_path, video, preferred)
        if saved is not None:
            detection = saved
            self.log(f"Reusing the voice-track result from an earlier run of this package for '{video.name}' "
                     f"({detection.get('status')}).")
        elif known is not None and known.get("answer") is not None:
            detection = known["answer"]
            self.log(f"The library already knows the voice track of '{video.name}' ({detection.get('status')}, "
                     f"{known.get('decided_by')}); nothing is listened to.")
            if known.get("decided_by") != "confirmed":
                self.save_voice(voice_path, video, detection, preferred)
        else:
            progress = _scratch_path("media_manglers_voice_progress", ".json")
            work = _scratch_path("media_manglers_voice_work")
            work.mkdir(parents=True, exist_ok=True)
            self.out(f"  Listening to every audio track to find your voice: {video.name}")
            try:
                detection = self.helper("voice-track-detect", {
                    "source_path": str(video), "ffmpeg_exe": job.ffmpeg_exe, "ffprobe_exe": job.ffprobe_exe,
                    "work_dir": str(work), "model_name": "base.en", "prefer_gpu": bool(job.can_use_whisper_gpu),
                    "language_code": "en", "preferred_ordinals": preferred, "track_roles": self.roles,
                    "progress_state_file_path": str(progress), "keep_wavs_dir": str(self.voice_work),
                    "measured_by": "bug_reports"})
            except HelperFailed as exc:
                detection, error = None, str(exc)
            finally:
                self.discard(work)
                self.discard(progress)
                self.discard(Path(str(progress) + ".tmp"))
            if detection is not None:
                for track in detection.get("tracks") or []:
                    self.log(f"Voice detection Track {track.get('track_number')}: score={track.get('score')}; "
                             f"words={track.get('word_count')}; active_ratio={track.get('active_ratio')}; "
                             f"{track.get('reason', '')}")
                if "kept_track_wavs" in detection:
                    kept = [item for item in detection.pop("kept_track_wavs") or [] if item is not None]
                if detection.get("status") in ("selected", "no_narration_found", "uncertain"):
                    self.save_voice(voice_path, video, detection, preferred)
        status = str(detection.get("status")) if detection else "error"
        remembered_number = str(state["index"] + 1)
        remembered = ""
        if detection and isinstance(detection.get("track_roles"), dict):
            remembered = str(detection["track_roles"].get(remembered_number) or "")
        if not remembered.strip():
            remembered = self.roles.get(remembered_number, "")
        if status == "selected":
            ordinal = int(detection["selected_ordinal"])
            if state["confirmed"] and ordinal != state["index"]:
                self.log(f"Remembered narration Track {state['index'] + 1} replaced by detected Track {ordinal + 1} "
                         f"for '{video.name}'.", "WARN")
            state["index"], state["confirmed"] = ordinal, True
            if float(detection.get("confidence") or 0) >= 0.9:
                self.run_counts[ordinal] = self.run_counts.get(ordinal, 0) + 1
            state["confirmation"] = "operator" if known is not None and known.get("decided_by") == "confirmed" \
                else f"automatic voice detection: {detection.get('explanation', '')}"
            decided = str(detection.get("decided_by_text") or "").strip() or "auto-detected"
            self.out(f"  Voice found on Track {ordinal + 1} ({decided}).")
        elif status == "no_narration_found":
            state["status"], state["error_message"] = "no_narration", str(detection.get("explanation") or "")
            self.out(f"  No narration found in this recording: {state['error_message']}")
            raise _NoNarration()
        elif state["confirmed"] and not (
                status == "uncertain" and detection.get("uncertain_reason") == "speech_on_busy_tracks"
                and state["index"] not in [int(value) for value in detection.get("competing_ordinals") or []]
        ) and remembered not in ("never", "full_mix"):
            self.log(f"Voice detection was {status} for '{video.name}'; using the remembered narration Track "
                     f"{state['index'] + 1}.", "WARN")
            state["confirmation"] = f"{state['confirmation']}; automatic detection {status}"
        elif status == "uncertain":
            raise WorkflowError(f"Multiple audio tracks: the app could not tell which track is your microphone in "
                                f"'{video.name}'. {detection.get('explanation', '')} In Find my bug reports, press "
                                "Fix and continue, right-click this recording, choose the track with your voice, "
                                "then press Continue. The backend will not guess.")
        else:
            failure = f"{status}: {error.strip()}" if detection is None and error.strip() else status
            raise WorkflowError(f"Multiple audio tracks were detected for '{video.name}' and automatic voice "
                                f"detection failed ({failure}). Choose the microphone track for this recording in "
                                "the Workbench. The backend will not silently use Track 1.")
        return detection, kept

    def read_voice(self, path: Path, video: Path, preferred: list[int]) -> dict[str, Any] | None:
        """``Read-MMSavedVoiceDetection``: an earlier run's result for this same recording file, the same
        remembered track and the same Track roles setting. (Under PowerShell 7 that reader never matches, because
        PowerShell 7 reads the saved time as a date; Windows PowerShell 5.1, which Windows uses, matches it as text,
        as this does.)"""

        try:
            saved = json.loads(path.read_text(encoding="utf-8-sig"))
            same_file = (int(saved.get("source_size", -1)) == os.stat(video).st_size
                         and str(saved.get("source_modified_utc") or "") == dotnet_utc_text(video))
            detection = saved.get("detection")
            if not same_file or not isinstance(detection, dict) or not str(detection.get("status") or "").strip():
                return None
            if saved.get("schema") != "mm-voice-detection-v4" or str(saved.get("rule_version")) != "5":
                return None
            if [int(value) for value in saved.get("preferred_ordinals") or [] if value is not None] != preferred:
                return None
            return detection if str(saved.get("track_roles") or "") == self.roles_key else None
        except (OSError, ValueError, TypeError, AttributeError):
            return None

    def save_voice(self, path: Path, video: Path, detection: dict[str, Any], preferred: list[int]) -> None:
        """``Save-MMVoiceDetection``: the result kept beside the transcript, its tracks last and without what
        was heard on them."""

        try:
            saved = {key: value for key, value in detection.items() if key not in ("kept_track_wavs", "tracks")}
            if "tracks" in detection:
                saved["tracks"] = [{key: value for key, value in track.items() if key != "sample_text"}
                                   for track in detection.get("tracks") or [] if track is not None]
            payload = {"schema": "mm-voice-detection-v4", "rule_version": detection.get("rule_version"),
                       "preferred_ordinals": [int(value) for value in preferred], "track_roles": self.roles_key,
                       "source_size": os.stat(video).st_size, "source_modified_utc": dotnet_utc_text(video),
                       "detection": saved}
            _write_text(path, _json_text(payload))
        except (OSError, ValueError, TypeError) as exc:
            self.log(f"Could not save the voice-track result for reuse: {exc}", "WARN")

    def narration_wav(self, video: Path, wav: Path, ordinal: int, kept: list[dict[str, Any]]) -> str:
        """``Export-MMNarrationWav``: the narration track as a 16 kHz WAV, reused from voice detection when it
        kept one."""

        entry = next((item for item in kept if item.get("ordinal") is not None and int(item["ordinal"]) == ordinal),
                     None)
        if entry is not None and str(entry.get("path") or "").strip():
            kept_path = Path(str(entry["path"]))
            if usable_kept_wav(kept_path):
                try:
                    _move(kept_path, wav)
                    self.log(f"Transcript source WAV for Track {ordinal + 1}: reused the decoded audio from voice "
                             f"detection; the recording was not read again. {wav}")
                    return "REUSED_VOICE_DETECTION"
                except OSError as exc:
                    self.log(f"The audio voice detection kept for Track {ordinal + 1} could not be moved ({exc}); "
                             "reading the track from the recording instead.", "WARN")
                    self.remove_or_stop(wav)
            else:
                self.log(f"The audio voice detection kept for Track {ordinal + 1} is not usable; reading the track "
                         "from the recording instead.", "WARN")
            self.discard(kept_path)
        if wav.exists():
            return "SKIPPED_EXISTING"
        decode = wav.parent / f".{wav.name[: -len('.audio.wav')]}.audio-decode"
        progress = _scratch_path("media_manglers_audio_progress", ".json")
        try:
            self.helper("audio-extract", {
                "ffmpeg_exe": self.job.ffmpeg_exe, "source_path": str(video), "output_path": str(wav),
                "ffmpeg_map": f"0:a:{ordinal}", "mix_ordinals": [], "work_dir": str(decode), "stall_seconds": 180,
                "duration_seconds": 0, "audio_format": "wav", "progress_state_file_path": str(progress)})
            if not wav.exists():
                raise WorkflowError("The narration audio was not written.")
        except Exception:
            self.discard(decode)
            self.discard(wav)
            raise
        finally:
            self.discard(progress)
        return "CREATED"

    def cross_check(self, video: Path, json_path: Path, detection: dict[str, Any] | None) -> None:
        """``Invoke-MMNarrationCrossCheck``: lines another track carries are taken out of the transcript."""

        if detection is None or "track_roles" not in detection:
            return
        try:
            data = self.helper("narration-cross-check", {
                "source_path": str(video), "ffmpeg_exe": self.job.ffmpeg_exe,
                "transcript_json_path": str(json_path), "detection": detection, "model_name": "base.en",
                "prefer_gpu": bool(self.job.can_use_whisper_gpu), "language_code": "en"})
        except HelperFailed as exc:
            self.log(f"Checking the narration against the other tracks failed for '{video}': {exc}", "WARN")
            return
        for line in data.get("dropped") or []:
            if line and line.get("reason") == "narration_track_near_silent":
                self.log(f"Narration line at {line.get('start')}s left out: Track {line.get('track_number')}, the "
                         "narration track, was near silent then.")
            elif line:
                self.log(f"Narration line at {line.get('start')}s left out: it was heard on Track "
                         f"{line.get('track_number')} ({line.get('track_title')}).")

    def to_flac(self, wav: Path, flac: Path) -> None:
        """``Convert-TranscriptSourceWavToFlac``: the narration kept losslessly, a third of the size."""

        if flac.is_file():
            return
        if not wav.is_file():
            raise WorkflowError("Transcript source WAV was not found for lossless compaction.")
        temporary = Path(str(flac) + ".partial.flac")
        self.remove_or_stop(temporary)
        try:
            done = self.tool([self.job.ffmpeg_exe, "-y", "-i", str(wav), "-vn", "-c:a", "flac", "-compression_level",
                              "8", str(temporary)], "Transcript narration FLAC compaction")
            if done.returncode != 0 or not temporary.is_file():
                raise WorkflowError("Transcript narration FLAC compaction failed.")
            _move(temporary, flac)
            self.discard(wav)
        finally:
            self.discard(temporary)

    def remove_skipped_files(self, physical: str) -> None:
        """``Remove-MMSkippedRecordingFiles``: nothing of a skipped recording stays in the package."""

        names = [f"{physical}.transcript.{suffix}" for suffix in ("json", "srt", "txt")]
        names += [f"{physical}.transcript.{kind}.json" for kind in ("quality", "raw", "vad", "track")]
        names += [f"{physical}.voice.json"]
        # Privacy: each one is removed or the run stops, naming the program that holds it.
        for name in names:
            self.remove_or_stop(self.transcripts / name)
        for name in (f"{physical}.audio.wav", f"{physical}.audio.flac"):
            self.remove_or_stop(self.audio / name)
        raw = self.output_root / "transcript" / "raw" / "sources"
        for suffix in ("json", "srt", "txt"):
            self.remove_or_stop(raw / f"{physical}.transcript.{suffix}")

    def stop_for_late_skips(self, entries: list[dict[str, Any]]) -> None:
        """A skip pressed after a recording's transcript was written, seen before anything is built from it or the
        run ends. The PowerShell version leaves that recording out and builds the package from the rest; this version
        cannot do that yet (round A1), so it removes everything of that recording and of the unbuilt package, then
        stops with a plain message. A package is never delivered with a skipped recording in it."""

        late = [entry for entry in entries
                if entry["status"] != "operator_skipped" and self.skip_requested(entry["source_path"])]
        if not late:
            return
        for entry in late:
            self.stop_background(self.background.get(str(self.review_video_path(entry["source_id"])).lower()),
                                 remove_finished=True)
            self.remove_skipped_files(entry["physical_source_id"])
            entry["status"], entry["error_message"] = "operator_skipped", "Skipped by you."
            self.out(f"SKIPPED by you: {entry['source_filename']}")
            self.log(f"Skipped by you after transcription: '{entry['source_path']}'. Its files were removed, and "
                     "the run stops before writing the package.", "WARN")
        self.remove_unbuilt_package()
        self.write_stage(self.stage_manifest(entries))
        raise WorkflowError(LATE_SKIP_STOP.format(
            names=", ".join(f"‘{entry['source_filename']}’" for entry in late)))

    def remove_package_wavs(self) -> None:
        """``Remove-MMPackageWavFiles``: no working WAV or decode folder is left in the package."""

        removed = 0
        for item in sorted(self.audio.rglob("*"), key=lambda path: len(path.parts), reverse=True):
            if item.is_dir() and item.name.startswith(".") and item.name.endswith("-decode"):
                self.remove_or_stop(item)
                removed += 1
            elif item.is_file() and item.suffix.lower() == ".wav":
                self.remove_or_stop(item)
                removed += 1
        if removed:
            self.log(f"Removed {removed} working audio file(s) left in the package.", "WARN")

    def remove_unbuilt_package(self) -> None:
        """``Remove-MMUnbuiltPackage``: everything but the transcripts, the audio, the log and the manifest."""

        keep = {"transcript", "audio", RUN_LOG, STAGE_MANIFEST}
        for item in self.output_root.iterdir():
            if item.name not in keep:
                self.remove_or_stop(item)
        transcript = self.output_root / "transcript"
        for item in transcript.iterdir() if transcript.is_dir() else []:
            if item.name not in {"sources", "raw"}:
                self.remove_or_stop(item)
        raw = transcript / "raw"
        for item in raw.iterdir() if raw.is_dir() else []:
            if item.name != "sources":
                self.remove_or_stop(item)

    # The stage manifest.

    def stage_manifest(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "schema_version": 1, "completed_stage": "Transcription", "language": self.job.language_code,
            "narration_speech_mode": self.job.speech_mode,
            "profile_setup_name": str(self.job.run_metadata.get("profile_setup_name") or ""),
            "render_density": self.job.render_density, "source_count": len(entries),
            "sources": [{
                "source_id": entry["source_id"], "physical_source_id": entry["physical_source_id"],
                "physical_source_id_shortened": bool(entry["physical_source_id_shortened"]),
                "source_signature": source_signature(Path(entry["source_path"])),
                "selected_audio_stream_index": int(entry["selected_audio_stream_index"]),
                "selected_human_track_number": int(entry["selected_human_track_number"]),
                "transcript_json_path": entry["transcript_json_path"],
                "transcript_quality_json_path": entry["transcript_quality_json_path"],
                "status": entry["status"],
            } for entry in entries],
        }

    def write_stage(self, stage: dict[str, Any]) -> None:
        _write_text(self.output_root / STAGE_MANIFEST, _json_text(stage) + "\n")

    # Finding the tickets and writing the package.

    def detect(self, entries: list[dict[str, Any]]) -> dict[str, Any]:
        job = self.job
        try:
            return self.helper("evidence-package-detect", {
                "output_dir": str(self.output_root), "sources": entries,
                "pre_context_seconds": job.pre_context_seconds, "post_context_seconds": job.post_context_seconds,
                "narration_context_pre_seconds": job.narration_context_pre_seconds,
                "narration_context_post_seconds": job.narration_context_post_seconds,
                "narration_pause_threshold_seconds": job.narration_pause_threshold_seconds,
                "narration_stop_at_next_ticket_boundary": bool(job.narration_stop_at_next_ticket_boundary),
                "fragmented_narration_mode": bool(job.fragmented_narration_mode), "merge_gap_seconds": 90,
                "frame_offsets_seconds": [float(value) for value in job.frame_offsets],
                "frame_cadence_seconds": job.frame_cadence_seconds,
                "max_frames_per_candidate": job.max_frames_per_candidate, "max_items": job.max_items,
                "render_candidate_ids": list(job.render_candidate_ids),
                "render_outcome_ids": list(job.render_outcome_ids), "stop_after": job.stop_after,
                "render_density": job.render_density, "evidence_handoff_mode": job.handoff_mode,
                "evidence_portable_zip_max_mb": job.portable_zip_max_mb, "panel_crop_mode": job.panel_crop_mode,
                "invocation_mode": job.invocation_mode, "target_repo": job.target_repo,
                "repo_map_path": job.repo_map_path, "repo_hint_mode": job.repo_hint_mode,
                "custom_markers": list(job.custom_markers), "custom_domain_terms": list(job.custom_domain_terms),
                "transcription_glossary_path": job.transcription_glossary_path,
                "transcription_glossary_entries": self.glossary,
                "preserve_supporting_audio": bool(job.preserve_supporting_audio),
                "panel_role_map_path": job.panel_role_map_path, "run_metadata": dict(job.run_metadata)})
        except HelperFailed as exc:
            raise WorkflowError(str(exc) or "Tracked Python Codex evidence detection helper failed before returning "
                                "a result.") from exc

    def write_package(self, detect: dict[str, Any], frames: list[dict[str, Any]], audio: list[dict[str, Any]]
                      ) -> dict[str, Any]:
        try:
            return self.helper("evidence-package-write", {
                "output_dir": str(self.output_root), "sources": detect.get("sources") or [],
                "candidates": detect.get("render_candidates") or [],
                "unrendered_candidates": detect.get("unrendered_candidates") or [],
                "review_needed": detect.get("review_needed") or [], "outcomes": detect.get("outcomes") or [],
                "configuration": detect.get("configuration"),
                "truncated_candidates_count": int(detect.get("truncated_candidates_count") or 0),
                "artifact_results": {"frames": frames, "audio": audio, "integrity_enforced": True}})
        except HelperFailed as exc:
            raise WorkflowError(str(exc) or "Tracked Python Codex evidence writer failed before returning a "
                                "result.") from exc

    def frame_tasks(self, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """``Invoke-CodexEvidenceFrameTasks``: each recording's screenshots in one pass of the frame renderer."""

        tasks = [task for task in tasks if task is not None]
        results: list[dict[str, Any]] = []
        groups: dict[str, list[dict[str, Any]]] = {}
        for task in tasks:
            groups.setdefault(f"{task.get('source_id', '')}|{task.get('source_path', '')}", []).append(task)
        done, total = 0, len(tasks)
        outer = self.current
        for number, group in enumerate(groups.values(), 1):
            ordered = sorted(group, key=lambda task: float(task.get("timestamp_seconds") or 0))
            first = ordered[0]
            source = str(first.get("source_path") or "")
            name = Path(source).name
            self.current = source
            mode = str(first.get("panel_crop_mode") or "").strip().lower() or "auto"
            if self.skip_requested(source):
                results += [_skipped_frame(task) for task in ordered]
                done += len(ordered)
                continue
            moments = [{"timestamp_seconds": float(task.get("timestamp_seconds") or 0), "path": str(task["path"]),
                        "name": str(task.get("relative_path") or ""),
                        "panels": [{"role": str(panel.get("role") or ""), "path": str(panel.get("path") or ""),
                                    "crop_x": int(panel.get("crop_x") or 0), "crop_y": int(panel.get("crop_y") or 0),
                                    "crop_width": int(panel.get("crop_width") or 0),
                                    "crop_height": int(panel.get("crop_height") or 0)}
                                   for panel in task.get("panels") or [] if panel is not None]}
                       for task in ordered]
            progress = _scratch_path("media_manglers_frames_progress", ".json")
            try:
                self.checkpoint("screenshots")
                made = self.helper("frames-render", {
                    "mode": "moments", "ffmpeg_exe": self.job.ffmpeg_exe, "source_path": source, "panel_mode": mode,
                    "max_gap_seconds": 10.0, "moments": moments, "progress_file": str(progress),
                    "progress": {"phase": "Rich rendering", "phase_index": 4, "phase_count": 4,
                                 "source_id": str(first.get("source_id") or ""), "source_name": name,
                                 "source_completed": number - 1, "source_total": len(groups),
                                 "artifact_completed": done, "artifact_total": total}}).get("results") or []
                for index, task in enumerate(ordered):
                    frame = made[index] if index < len(made) else {}
                    for warning in frame.get("warnings") or []:
                        if str(warning).strip():
                            self.log(str(warning), "WARN")
                    results.append(_frame_result(task, frame, mode))
                    done += 1
            except _Skip:
                self.log(f"Screenshots skipped by you for {name}.")
                results += [_skipped_frame(task) for task in ordered]
                done += len(ordered)
            except Exception as exc:  # noqa: BLE001 - one recording's screenshots fail; the package says so
                message = f"The screenshots could not be made: {exc}" if isinstance(exc, HelperFailed) else str(exc)
                self.log(f"Screenshots could not be made for {name}: {message}", "WARN")
                results += [_failed_frame(task, message, mode) for task in ordered]
                done += len(ordered)
            finally:
                self.discard(progress)
        self.current = outer
        return results

    def audio_tasks(self, tasks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """``Invoke-CodexEvidenceAudioTasks``: each recording's audio snippets in one FFmpeg run."""

        tasks = [task for task in tasks if task is not None]
        groups: dict[str, list[dict[str, Any]]] = {}
        for task in tasks:
            groups.setdefault(f"{_audio_input(task)}|{int(task.get('audio_stream_index') or 0)}", []).append(task)
        results: list[dict[str, Any]] = []
        outer = self.current
        for batch in groups.values():
            first = batch[0]
            source, ordinal = _audio_input(first), int(first.get("audio_stream_index") or 0)
            self.pause_point("audio snippets", str(first.get("source_path") or ""))
            if self.skip_requested(str(first.get("source_path") or "")):
                results += [_skipped_artifact(task) for task in batch]
                continue
            if all(_non_empty(Path(str(task["path"]))) for task in batch):
                results += [_made_snippet(task, len(batch)) for task in batch]
                continue
            work = _scratch_path("media_manglers_evidence_audio")
            try:
                work.mkdir(parents=True, exist_ok=True)
                labels = "".join(f"[src{index}]" for index in range(len(batch)))
                lines = [f"[0:a:{ordinal}]asplit={len(batch)}{labels};"]
                for index, task in enumerate(batch):
                    start = float(task.get("start_seconds") or 0)
                    end = start + float(task.get("duration_seconds") or 0)
                    lines.append(f"[src{index}]atrim=start={seconds_text(start)}:end={seconds_text(end)},"
                                 f"asetpts=PTS-STARTPTS[a{index}];")
                    Path(str(task["path"])).parent.mkdir(parents=True, exist_ok=True)
                _write_text(work / "audio.filter", "\n".join(lines))
                arguments = [self.job.ffmpeg_exe, "-y", "-i", source, "-filter_complex_script",
                             str(work / "audio.filter")]
                for index in range(len(batch)):
                    arguments += ["-map", f"[a{index}]", "-c:a", "libmp3lame", "-b:a", "192k",
                                  str(work / f"snippet-{index + 1:04d}.mp3")]
                if self.tool(arguments, f"Codex evidence source audio batch ({len(batch)} snippets)").returncode:
                    raise WorkflowError("Batched source audio extraction failed.")
                for index, task in enumerate(batch):
                    made = work / f"snippet-{index + 1:04d}.mp3"
                    if not made.is_file():
                        raise WorkflowError("Batched source audio output was not created.")
                    _move(made, Path(str(task["path"])))
                results += [_made_snippet(task, len(batch)) for task in batch]
            except Exception as exc:  # noqa: BLE001 - the slower way, one snippet at a time
                self.log(f"Batched evidence audio extraction failed; using the compatible per-snippet path. {exc}",
                         "WARN")
                results += [self.one_snippet(task) for task in batch]
            finally:
                self.discard(work)
        self.current = outer
        return results

    def one_snippet(self, task: dict[str, Any]) -> dict[str, Any]:
        path = Path(str(task["path"]))
        message, status = "", "failed"
        try:
            duration = float(task.get("duration_seconds") or 0)
            if duration <= 0:
                raise WorkflowError("Audio snippet duration is zero.")
            path.parent.mkdir(parents=True, exist_ok=True)
            start = seconds_text(float(task.get("start_seconds") or 0))
            done = self.tool([self.job.ffmpeg_exe, "-y", "-ss", start, "-t", seconds_text(duration), "-i",
                              _audio_input(task), "-map", f"0:a:{int(task.get('audio_stream_index') or 0)}", "-vn",
                              "-c:a", "libmp3lame", "-b:a", "192k", str(path)], "Codex evidence audio snippet")
            if done.returncode != 0 or not path.exists():
                raise WorkflowError(f"Audio snippet extraction failed from {start} for {seconds_text(duration)} "
                                    "seconds.")
            status = "created"
        except Exception as exc:  # noqa: BLE001 - written down; the package lists it as missing
            message = str(exc)
            self.log(f"Codex evidence audio snippet extraction failed for {task.get('relative_path')}: {message}",
                     "WARN")
        return {"evidence_id": str(task.get("evidence_id") or ""), "relative_path": str(task.get("relative_path")
                or ""), "path": str(path), "status": status, "error_message": message}

    # Narration visuals: screenshots, clips and the small review video of each recording.

    def narration_evidence(self, entries: list[dict[str, Any]]) -> dict[str, Any] | None:
        plan_path = self.output_root / "artifacts" / "narration" / "plan.json"
        sources = [{"source_id": entry["source_id"], "source_path": entry["source_path"],
                    "source_filename": entry["source_filename"], "status": entry["status"],
                    "duration_seconds": str(entry["duration_seconds"]),
                    "transcript_json_path": entry["transcript_json_path"],
                    "selected_audio_stream_index": int(entry["selected_audio_stream_index"])} for entry in entries]
        try:
            plan = self.helper("narration-evidence-plan", {
                "output_dir": str(self.output_root), "sources": sources, "panel_crop_mode": self.job.panel_crop_mode,
                "plan_path": str(plan_path), "prune_stale": self.job.handoff_mode.lower() == "local"})
        except HelperFailed as exc:
            self.log(f"Narration visuals could not be planned: {exc}", "WARN")
            return None
        if int(plan.get("pruned_count") or 0) > 0:
            self.log(f"Removed {int(plan['pruned_count'])} narration file(s) an earlier run of this package left "
                     "that this run does not make.")
        videos = [task for task in plan.get("review_video_tasks") or [] if task is not None]
        self.drop_unclaimed_background(keep={str(Path(os.path.abspath(task["path"]))).lower() for task in videos})
        if plan.get("frame_tasks"):
            try:
                self.frame_tasks(plan["frame_tasks"])
            except Exception as exc:  # noqa: BLE001 - as the PowerShell version: written down, not fatal
                self.log(f"Narration screenshots failed: {exc}", "WARN")
        outer = self.current
        for number, clip in enumerate(plan.get("clip_tasks") or [], 1):
            self.clip(clip, number, len(plan["clip_tasks"]))
        for number, task in enumerate(videos, 1):
            self.review_video(task, number, len(videos))
        self.current = outer
        try:
            return self.helper("narration-evidence-write", {"output_dir": str(self.output_root),
                                                            "plan_path": str(plan_path)})
        except HelperFailed:
            self.log("Narration visuals index could not be written.", "WARN")
            return None

    def clip(self, clip: dict[str, Any], number: int, total: int) -> dict[str, Any]:
        """``Invoke-NarrationClipTasks``: a short clip around one narration moment."""

        path = Path(str(clip["path"]))
        source = str(clip.get("source_path") or "")
        self.pause_point("narration clips", source)
        if self.skip_requested(source):
            return {"path": str(path), "status": "failed", "error_message": "Skipped by you."}
        if _non_empty(path):
            return {"path": str(path), "status": "created", "error_message": ""}
        temporary = path.with_suffix(".partial.mp4")
        path.parent.mkdir(parents=True, exist_ok=True)
        start = seconds_text(float(clip.get("start_seconds") or 0))
        duration = seconds_text(float(clip.get("duration_seconds") or 0))
        audio_map = _audio_map(clip)
        self.say("Narration visuals", 4, f"Cutting narration clip {number} of {total}",
                 source_id=str(clip.get("source_id") or ""), source_name=Path(source).name)
        tail = ["-map", "0:v:0", "-map", audio_map, "-vf", "scale=2880:-2"]
        encode = ["-b:v", "1400k", "-maxrate", "1800k", "-bufsize", "2800k", "-pix_fmt", "yuv420p", "-c:a", "aac",
                  "-b:a", "64k", "-ac", "1", "-movflags", "+faststart", str(temporary)]
        attempts = [["-y", "-hwaccel", "cuda", "-ss", start, "-t", duration, "-i", source, *tail, "-c:v",
                     "h264_nvenc", "-preset", "p4", *encode],
                    ["-y", "-ss", start, "-t", duration, "-i", source, *tail, "-c:v", "libx264", "-preset",
                     "veryfast", *encode]]
        status, message = "failed", ""
        for arguments in attempts:
            done = self.tool([self.job.ffmpeg_exe, *arguments], f"Narration clip {number} of {total}")
            if done.returncode == 0 and _non_empty(temporary):
                _move(temporary, path)
                status = "created"
                break
            message = f"ffmpeg exit code {done.returncode}"
        self.discard(temporary)
        if status != "created":
            self.log(f"Narration clip failed for {clip.get('source_id')} at {start}: {message}", "WARN")
        return {"path": str(path), "status": status, "error_message": message}

    def review_video(self, task: dict[str, Any], number: int, total: int) -> dict[str, Any]:
        """``Invoke-NarrationReviewVideoTasks``: the small copy of a whole recording, about 110 MB an hour."""

        path = Path(str(task["path"]))
        source = str(task.get("source_path") or "")
        self.pause_point("review videos", source)
        if self.skip_requested(source):
            return {"path": str(path), "status": "failed", "error_message": "Skipped by you."}
        if _non_empty(path):
            return {"path": str(path), "status": "created", "error_message": ""}
        temporary = path.with_suffix(".partial.mp4")
        path.parent.mkdir(parents=True, exist_ok=True)
        width =int(task.get("width") or 0) or 1920
        timeout = max(1800, math.ceil(float(task.get("duration_seconds") or 0)) + 1800)
        attempts = review_video_arguments(source, _audio_map(task), width, str(temporary))
        self.say("Narration visuals", 4, f"Making the small review video of {Path(source).name}",
                 source_id=str(task.get("source_id") or ""), source_name=Path(source).name)
        first = 0
        background = self.background.get(str(Path(os.path.abspath(path))).lower())
        if background is not None:
            background.claimed = True
            if str(background.audio_ordinal) != str(task.get("audio_ordinal")):
                self.stop_background(background, remove_finished=True)
            elif self.finish_background(background, timeout):
                return {"path": str(path), "status": "created", "error_message": ""}
            else:
                first = 1
        status, message = "failed", ""
        for arguments in attempts[first:]:
            done = self.tool([self.job.ffmpeg_exe, *arguments], f"Review video {number} of {total}", timeout)
            if done.returncode == 0 and _non_empty(temporary):
                _move(temporary, path)
                status = "created"
                break
            message = f"ffmpeg exit code {done.returncode}"
        self.discard(temporary)
        if status != "created":
            self.log(f"Review video failed for {task.get('source_id')}: {message}", "WARN")
            self.discard(path)
        return {"path": str(path), "status": status, "error_message": message}


def review_video_arguments(source: str, audio_map: str, width: int, output: str) -> list[list[str]]:
    """``Get-MMReviewVideoArgumentSets``: on the graphics card first, then the processor."""

    scale = f"fps=10,scale={width}:-2"
    audio = ["-c:a", "aac", "-b:a", "48k", "-ac", "1", "-movflags", "+faststart", output]
    rate = ["-b:v", "320k", "-maxrate", "480k", "-bufsize", "640k"]
    return [
        ["-y", "-nostdin", "-hwaccel", "cuda", "-hwaccel_output_format", "cuda", "-skip_frame:v", "noref", "-i",
         source, "-map", "0:v:0", "-map", audio_map, "-vf", f"fps=10,scale_cuda={width}:-2", "-c:v", "h264_nvenc",
         "-preset", "p4", *rate, *audio],
        ["-y", "-hwaccel", "cuda", "-i", source, "-map", "0:v:0", "-map", audio_map, "-vf", scale, "-c:v",
         "h264_nvenc", "-preset", "p4", *rate, "-pix_fmt", "yuv420p", *audio],
        ["-y", "-i", source, "-map", "0:v:0", "-map", audio_map, "-vf", scale, "-c:v", "libx264", "-preset",
         "veryfast", *rate, "-pix_fmt", "yuv420p", *audio],
    ]


def _audio_map(task: dict[str, Any]) -> str:
    ordinal = str(task.get("audio_ordinal") if task.get("audio_ordinal") is not None else "").strip()
    return f"0:a:{int(float(ordinal))}?" if ordinal else "0:a:0?"


def _audio_input(task: dict[str, Any]) -> str:
    return str(task.get("audio_input_path") or "").strip() or str(task.get("source_path") or "")


def _made_snippet(task: dict[str, Any], size: int) -> dict[str, Any]:
    return {"evidence_id": str(task.get("evidence_id") or ""), "relative_path": str(task.get("relative_path") or ""),
            "path": str(task["path"]), "status": "created", "error_message": "", "extraction_batch_size": size}


def _skipped_artifact(task: dict[str, Any]) -> dict[str, Any]:
    return {"evidence_id": str(task.get("evidence_id") or ""), "relative_path": str(task.get("relative_path") or ""),
            "path": str(task.get("path") or ""), "status": "failed", "error_message": "Skipped by you."}


def _panel_base(panel: dict[str, Any]) -> dict[str, Any]:
    return {"role": str(panel.get("role") or ""), "label": str(panel.get("label") or ""),
            "relative_path": str(panel.get("relative_path") or ""), "path": str(panel.get("path") or ""),
            "crop_x": int(panel.get("crop_x") or 0), "crop_y": int(panel.get("crop_y") or 0),
            "crop_width": int(panel.get("crop_width") or 0), "crop_height": int(panel.get("crop_height") or 0)}


def _frame_base(task: dict[str, Any]) -> dict[str, Any]:
    return {"evidence_id": str(task.get("evidence_id") or ""), "relative_path": str(task.get("relative_path") or ""),
            "path": str(task.get("path") or ""), "full_frame_path": str(task.get("path") or "")}


def _frame_result(task: dict[str, Any], frame: dict[str, Any], mode: str) -> dict[str, Any]:
    made_panels = frame.get("panels") or []
    panels = []
    for index, panel in enumerate(item for item in task.get("panels") or [] if item is not None):
        made = made_panels[index] if index < len(made_panels) else None
        width = int(made.get("width") or 0) if made else 0
        height = int(made.get("height") or 0) if made else 0
        panels.append({**_panel_base(panel), "panel_image_width": width if width > 0 else "",
                       "panel_image_height": height if height > 0 else "",
                       "status": str(made.get("status") or "") if made else "failed",
                       "error_message": str(made.get("error") or "") if made else "Not rendered."})
    created = str(frame.get("status") or "") == "created"
    result = {**_frame_base(task),
              "full_frame_width": int(frame.get("width") or 0) if created else "",
              "full_frame_height": int(frame.get("height") or 0) if created else "",
              "panel_crop_mode": mode, "panel_detection": str(frame.get("panel_detection") or ""),
              "panels": panels, "status": str(frame.get("status") or ""), "error_message": str(frame.get("error") or "")}
    if str(frame.get("method") or "") == "batch":
        result["extraction_batch_size"] = int(frame.get("batch_size") or 0)
        result["extraction_batch_seek_seconds"] = float(frame.get("batch_seek_seconds") or 0)
    return result


def _failed_frame(task: dict[str, Any], message: str, mode: str) -> dict[str, Any]:
    panels = [{**_panel_base(panel), "panel_image_width": "", "panel_image_height": "", "status": "failed",
               "error_message": f"Full frame extraction failed: {message}"}
              for panel in task.get("panels") or [] if panel is not None]
    return {**_frame_base(task), "full_frame_width": "", "full_frame_height": "", "panel_crop_mode": mode,
            "panel_detection": "not_attempted", "panels": panels, "status": "failed", "error_message": message}


def _skipped_frame(task: dict[str, Any]) -> dict[str, Any]:
    result = _failed_frame(task, "Skipped by you.", "auto")
    for panel in result["panels"]:
        panel["error_message"] = "Skipped by you."
    return result


def _selection_for(selections: dict[str, Any], video: Path) -> dict[str, Any] | None:
    for key, value in (selections or {}).items():
        if str(key).lower() == str(video).lower() and isinstance(value, dict):
            return value
    return None


def _counts(entries: list[dict[str, Any]]) -> dict[str, int]:
    names = ("completed", "skipped", "failed", "quality_blocked", "no_narration")
    return {name: sum(1 for entry in entries if entry["status"] == name) for name in names}


def _outcome_lines(entries: list[dict[str, Any]], detected: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """``Get-MMRecordingOutcomeLines``."""

    problems, no_narration = [], []
    for entry in entries:
        if entry["status"] == "no_narration":
            no_narration.append(f"{entry['source_filename']}: {problem_reason(entry)}")
        elif entry["status"] in ("failed", "quality_blocked"):
            problems.append(f"{entry['source_filename']}: {problem_reason(entry)}")
    for source in detected or []:
        quality = (source or {}).get("transcript_quality")
        if not isinstance(quality, dict) or source.get("status") not in ("completed", "skipped"):
            continue
        if quality.get("quality_status") == "no_narration_found":
            no_narration.append(f"{source.get('source_filename')}: no narration found - the microphone track is "
                                "silent or it is the wrong track")
    return problems, no_narration


def _print_progress(record: dict[str, Any]) -> None:
    print("MM_PROGRESS_V1 " + json.dumps(record, ensure_ascii=False), flush=True)


def _print_line(line: str) -> None:
    print(line, flush=True)


def partial_run_line(result: dict[str, Any]) -> str:
    """The line the script prints after a package built without some recordings (it then ends with exit code 2):
    the Workbench shows the run as partial and names those recordings."""

    problems = [str(item) for item in result.get("ProblemRecordings") or []]
    return (f"ERROR: {int(result.get('ProblemCount') or 0)} recording(s) could not be used; the package covers the "
            f"rest. {'; '.join(problems)}")


# --- Entry points -------------------------------------------------------------------------------------------------


def run(job: Job | dict[str, Any], *, helper: Helper | None = None, transcriber: Transcriber | None = None,
        progress: Progress | None = None, own_process: bool = False,
        console: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Run Find my bug reports. ``helper``, ``transcriber``, ``progress`` and ``console`` stand in for the real
    helpers, Whisper and the Workbench's lines in tests; without ``transcriber`` Whisper runs as a program of its
    own under its time budget. ``own_process``: this program runs only this job, so Pause may hold every program
    under it."""

    job = job if isinstance(job, Job) else Job.from_dict(job)
    job.check()
    helper = helper or call_helper
    if job.low_priority:
        from media_manglers.core import raw_bin_library  # noqa: PLC0415 - the app's one way to lower a program

        # As the script's -LowPriority: below normal for the processor; the recordings are read at the usual speed.
        raw_bin_library.below_normal_priority(disk=False)
    result = _Run(job, helper, transcriber, progress, own_process, console).run()
    return {"schema_version": RESULT_SCHEMA_VERSION, **result}


def run_from_request(payload: dict[str, Any]) -> dict[str, Any]:
    """The ``find-bug-reports`` command: the job is the request's payload; progress and the PowerShell version's
    plain lines go to standard output, where the Workbench reads them. A run that stops says why on an ``ERROR:``
    line, as the script does; the result file carries the same words."""

    try:
        result = run(Job.from_dict(payload), progress=_print_progress, own_process=True, console=_print_line)
    except Exception as exc:  # noqa: BLE001 - said once, then the command ends as before
        _print_line(f"ERROR: {exc}")
        raise
    if int(result.get("ProblemCount") or 0) > 0:
        _print_line(partial_run_line(result))
    return result
