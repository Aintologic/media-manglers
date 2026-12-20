"""Whisper's time limit in Find my bug reports: the PowerShell version's plan, calibration and watchdog, in Python.

Round A1 on Windows. ``Invoke-PythonWhisperTranscript`` in ``Video Mangler.ps1`` plans a time budget for each
recording before Whisper starts (the ``whisper-plan`` helper), measures this PC's speed on a short sample when the
plan asks for it, then runs Whisper as a program of its own and watches it (``Invoke-ExternalStreaming``): a
transcription that overruns its budget, or stops reporting progress, is stopped together with every program under it,
and the recording fails with the same plain message. This module does the same steps with the same messages, so a run
log of the Python version reads as the PowerShell version's. Time spent paused never counts, and a skip stops Whisper
at once.

Nothing here is particular to one operating system: the process tree is stopped through ``process_tree.stop_tree``,
which already knows each system's way.
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
from typing import Any, Callable

from ..contracts import read_json_file
from ..core import process_tree, safe_write

TRANSCRIBE_STEP = "Python Whisper transcription"
CALIBRATION_STEP = "Python Whisper calibration"
LOOK_SECONDS = 0.5
CALIBRATION_FFMPEG_SECONDS = 300
EXPLICIT_OVERRIDE_STATUS = "skipped because explicit -WhisperTimeoutSeconds override was supplied"
CACHED_CALIBRATION_STATUS = "reused cached short-sample calibration from this run"
CPU_FALLBACK_STATUS = "GPU plan was used initially; CPU fallback now uses the conservative CPU heuristic."
NO_RESULT = "Tracked Python CLI helper failed before returning a result."

Log = Callable[[str, str], None]
Relay = Callable[[dict[str, Any]], None]


class WhisperStopped(RuntimeError):
    """Whisper overran its budget or stopped reporting progress, and was stopped. The message is the PowerShell
    version's, word for word."""


class WhisperHelperFailed(RuntimeError):
    """The Whisper helper ended without a transcript."""


# --- The PowerShell version's small rules -------------------------------------------------------------------------


def format_duration(seconds: float) -> str:
    """``Format-DurationHuman``: ``1h 02m 03s``, ``2m 03s`` or ``3s``. Rounded half to even, as .NET rounds."""

    whole = int(round(max(0.0, float(seconds or 0))))
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if hours >= 1:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if whole >= 60:
        return f"{whole // 60}m {secs:02d}s"
    return f"{whole}s"


def model_family(model_name: str) -> str:
    """``Get-LocalWhisperModelFamily``."""

    name = str(model_name or "").strip().lower()
    if name.endswith(".en"):
        name = name[:-3]
    for family in ("tiny", "base", "small", "medium", "large", "turbo"):
        if name == family or any(name.startswith(family + mark) for mark in "-._"):
            return family
    return "default"


def calibration_cache_key(audio_path: str, model_name: str, prefer_gpu: bool) -> str:
    """``Get-LocalWhisperCalibrationCacheKey``: one calibration per recording, model family and device in a run."""

    text = str(audio_path or "").strip()
    path = os.path.abspath(text).lower() if text else ""
    return f"{path}|{model_family(model_name)}|{'gpu' if prefer_gpu else 'cpu'}"


def device_value(state: dict[str, Any] | None) -> str:
    """``Get-ProgressDeviceValue``: the device the helper says it runs on, once it knows."""

    if not state:
        return ""
    for key in ("selected_device", "device"):
        value = str(state.get(key) or "")
        if value.strip() and value != "pending":
            return value
    return ""


def device_tag(device: str) -> str:
    """``Get-ProgressDeviceTag``."""

    return {"cuda": "[GPU]", "gpu": "[GPU]", "cpu": "[CPU]"}.get(str(device or "").strip().lower(), "")


def progress_summary(state: dict[str, Any] | None) -> str:
    """``Get-ProgressStateSummary``: ``[GPU]; stage transcribing; Running Whisper transcribe on cuda; device cuda``."""

    if not state:
        return ""
    device = device_value(state)
    parts = [device_tag(device)]
    if str(state.get("stage") or "").strip():
        parts.append(f"stage {state['stage']}")
    if str(state.get("message") or "").strip():
        parts.append(str(state["message"]))
    if device.strip():
        parts.append(f"device {device}")
    return "; ".join(part for part in parts if part)


def read_progress(path: str | os.PathLike[str] | None) -> dict[str, Any] | None:
    """The helper's progress file, or None while there is none (or it is being replaced)."""

    if not path:
        return None
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _updated_at(state: dict[str, Any] | None, path: str | os.PathLike[str] | None) -> float | None:
    """When the helper last reported, in seconds since the epoch: its own stamp, else the file's time."""

    text = str((state or {}).get("updated_at_utc") or "").strip()
    if text:
        try:
            stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                stamp = stamp.replace(tzinfo=timezone.utc)
            return stamp.timestamp()
        except ValueError:
            pass
    if path:
        try:
            return os.path.getmtime(path)
        except OSError:
            return None
    return None


def _signature(state: dict[str, Any] | None) -> str:
    if not state:
        return ""
    return json.dumps({key: state.get(key) for key in sorted(state) if key != "elapsed_seconds"}, sort_keys=True,
                      default=str)


def plan_log(task: str, model_name: str, plan: dict[str, Any]) -> list[tuple[str, str]]:
    """``Write-LocalWhisperRuntimePlanLog``: the plan in the run log, as (message, level) lines."""

    source = float(plan.get("source_duration_seconds") or 0)
    effective = float(plan.get("effective_duration_seconds", source) or 0)
    tracks = int(plan.get("audio_track_count") or 0)
    mode = str(plan.get("transcript_audio_mode") or "").strip()
    workload = "effective Whisper workload" if task == "translate" else "effective transcription workload"
    lines = [(
        f"Local Whisper {task} plan: source duration {format_duration(source) if source > 0 else 'unknown'}; "
        f"audio tracks {tracks if tracks > 0 else 'not reported'}; transcript mode {mode or 'not reported'}; "
        f"{workload} {format_duration(effective) if effective > 0 else 'unknown'}; model {model_name}; "
        f"local path {plan.get('runtime_path_label') or ''}; "
        f"estimated duration {format_duration(plan.get('estimated_runtime_seconds') or 0)}; "
        f"hard runtime budget {format_duration(plan.get('resolved_timeout_seconds') or 0)}; "
        f"stall watchdog {format_duration(plan.get('stall_timeout_seconds') or 0)}; "
        f"estimate source {plan.get('estimate_source') or ''}.", "INFO")]
    if plan.get("calibration_used"):
        lines.append((f"Calibration sample: {format_duration(plan.get('calibration_clip_seconds') or 0)} clip completed "
                      f"in {format_duration(plan.get('calibration_elapsed_seconds') or 0)}; runtime estimate stayed "
                      f"conservative at about {float(plan.get('observed_rtf') or 0):.2f}x real time.", "INFO"))
    elif str(plan.get("calibration_status") or "").strip():
        lines.append((f"Calibration status: {plan['calibration_status']}", "INFO"))
    if plan.get("timeout_source") == "explicit_override":
        seconds = int(plan.get("resolved_timeout_seconds") or 0)
        lines.append((f"Using explicit -WhisperTimeoutSeconds override: {seconds} seconds "
                      f"({format_duration(seconds)}).", "WARN"))
    lines.extend((str(warning), "WARN") for warning in plan.get("warnings") or [])
    return lines


# --- The watchdog -------------------------------------------------------------------------------------------------


def watch(process: subprocess.Popen[Any] | Any, *, step_name: str, timeout_seconds: float, stall_seconds: float,
          estimated_seconds: float, progress_file: str | os.PathLike[str] | None, heartbeat_seconds: float,
          log: Log, relay: Relay | None = None, cpu_fallback_plan: dict[str, Any] | None = None,
          checkpoint: Callable[[], float] | None = None,
          stop_tree: Callable[[Any], Any] = process_tree.stop_tree,
          clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time,
          sleep: Callable[[float], None] = time.sleep) -> None:
    """``Invoke-ExternalStreaming``'s loop: wait for ``process`` to end, looking every half second.

    ``checkpoint`` is the run's own check between two steps: it waits while the run is paused and returns how many
    seconds it waited, which never count against the budget or the stall watchdog; it raises when the recording was
    skipped, and the whole tree is stopped first. Overrunning ``timeout_seconds``, or no progress for
    ``stall_seconds``, stops the tree and raises ``WhisperStopped`` with the PowerShell version's words. A switch from
    the GPU to the CPU part way through gives the CPU the time it needs (``cpu_fallback_plan``)."""

    start = clock()
    next_heartbeat = start + heartbeat_seconds if heartbeat_seconds > 0 else None
    estimate = float(estimated_seconds or 0)
    budget = float(timeout_seconds or 0)
    last_signature = ""
    last_relay: dict[str, Any] | None = None
    last_device = ""
    fallback_handled = False
    estimate_exceeded_logged = False
    resumed_at: float | None = None
    while process.poll() is None:
        sleep(LOOK_SECONDS)
        if checkpoint is not None:
            try:
                paused = float(checkpoint() or 0)
            except BaseException:
                stop_tree(process)
                raise
            if paused > 0:
                start += paused
                if next_heartbeat is not None:
                    next_heartbeat += paused
                resumed_at = clock()
        now = clock()
        elapsed = now - start
        state = read_progress(progress_file)
        signature = _signature(state)
        device = device_value(state)
        requested = str((state or {}).get("requested_device") or "")
        event = str((state or {}).get("device_event") or "")
        gpu_fell_back = requested == "cuda" and device == "cpu" and (last_device == "cuda"
                                                                     or event == "gpu_to_cpu_fallback")
        if device.strip():
            last_device = device
        if state and signature != last_signature:
            if not fallback_handled and gpu_fell_back:
                reason = str(state.get("gpu_error") or "").strip() or "reason not reported by the helper"
                if cpu_fallback_plan:
                    before = format_duration(budget) if budget > 0 else "none"
                    estimate = max(estimate, float(math.ceil(
                        elapsed + float(cpu_fallback_plan.get("estimated_runtime_seconds") or 0))))
                    budget = max(budget, float(math.ceil(
                        elapsed + float(cpu_fallback_plan.get("resolved_timeout_seconds") or 0))))
                    log(f"[GPU->CPU] Local Whisper switched from GPU to CPU after {format_duration(elapsed)}. GPU "
                        f"failure reason: {reason}. The helper restarted the full source on CPU, so the runtime "
                        f"budget was rebased from {before} to {format_duration(budget)}; estimated total is now "
                        f"{format_duration(estimate)}.", "WARN")
                else:
                    log(f"[GPU->CPU] Local Whisper switched from GPU to CPU after {format_duration(elapsed)}. GPU "
                        f"failure reason: {reason}. The current timeout remains active because this run is using an "
                        "explicit override.", "WARN")
                fallback_handled = True
            last_signature = signature
            last_relay = {"phase": "Transcription", "progress_kind": "indeterminate",
                          "activity": progress_summary(state) or step_name,
                          "provider_stage": str(state.get("stage") or ""),
                          "provider_message": str(state.get("message") or ""), "provider_device": device,
                          "provider_updated_at": str(state.get("updated_at_utc") or "")}
            if relay is not None:
                relay(dict(last_relay))
        reported_at = _updated_at(state, progress_file)
        progress_age = wall() - reported_at if reported_at is not None else elapsed
        if resumed_at is not None:
            # A paused helper reports nothing; the pause is not a stall.
            progress_age = min(progress_age, clock() - resumed_at)
        if next_heartbeat is not None and now >= next_heartbeat:
            remaining_budget = format_duration(max(0.0, budget - elapsed)) if budget > 0 else "unknown"
            if estimate > 0 and elapsed <= estimate:
                remaining = format_duration(max(0.0, estimate - elapsed))
            elif estimate > 0:
                if not estimate_exceeded_logged:
                    log(f"{step_name} exceeded estimate; continuing because helper is active. Hard budget remaining "
                        f"{remaining_budget}.", "WARN")
                    estimate_exceeded_logged = True
                remaining = (f"over estimate by {format_duration(elapsed - estimate)}; hard budget remaining "
                             f"{remaining_budget}")
            else:
                remaining = "unknown"
            summary = progress_summary(state)
            tag = device_tag(device)
            label = f"{tag} {step_name}" if tag else step_name
            log(f"{label} still working... elapsed {format_duration(elapsed)}; estimated total "
                f"{format_duration(estimate) if estimate > 0 else 'unknown'}; estimated remaining {remaining}; "
                f"runtime budget {format_duration(budget) if budget > 0 else 'none'}; last progress update "
                f"{format_duration(progress_age) if reported_at is not None else 'not yet reported'} ago; stall "
                f"watchdog {format_duration(stall_seconds) if stall_seconds > 0 else 'off'}"
                f"{'; helper state ' + summary if summary else ''}", "INFO")
            if relay is not None:
                beat = dict(last_relay) if last_relay is not None else {
                    "phase": "Transcription", "progress_kind": "indeterminate", "activity": summary or step_name,
                    "provider_stage": str((state or {}).get("stage") or ""),
                    "provider_message": str((state or {}).get("message") or ""), "provider_device": device,
                    "provider_updated_at": str((state or {}).get("updated_at_utc") or "")}
                relay({**beat, "heartbeat": True})
            next_heartbeat = now + heartbeat_seconds
        if stall_seconds > 0 and progress_age >= stall_seconds:
            # The whole tree: the helper's own FFmpeg must not keep reading the recording.
            stop_tree(process)
            summary = progress_summary(state)
            message = (f"{step_name} stopped reporting progress for {format_duration(progress_age)}. The stall "
                       f"watchdog is {format_duration(stall_seconds)}.")
            raise WhisperStopped(message + (f" Last helper state: {summary}" if summary else ""))
        if budget > 0 and elapsed >= budget:
            stop_tree(process)
            summary = progress_summary(state)
            message = (f"{step_name} hard runtime budget exceeded after {format_duration(elapsed)}. Budget: "
                       f"{format_duration(budget)}.")
            raise WhisperStopped(message + (f" Last helper state: {summary}" if summary else ""))


# --- One transcription --------------------------------------------------------------------------------------------


def child_command(python: str, src_root: str, request_file: Path, result_file: Path) -> list[str]:
    """``python -m media_manglers whisper-transcribe`` with this copy's own code first on the path."""

    bootstrap = (f"import sys; sys.path.insert(0, {src_root!r}); "
                 "from media_manglers.cli import main; raise SystemExit(main(sys.argv[1:]))")
    return [python, "-c", bootstrap, "whisper-transcribe", "--request-file", str(request_file),
            "--result-file", str(result_file)]


class WhisperRunner:
    """``Invoke-PythonWhisperTranscript`` for one run: plan, calibrate once per recording, transcribe, watch.

    ``helper`` runs a ``media_manglers`` command in this process (``whisper-plan``); ``tool`` runs FFmpeg for the
    calibration sample; ``scratch`` gives a fresh temporary path. The rest is passed through to ``watch``."""

    def __init__(self, *, helper: Callable[[str, dict[str, Any]], dict[str, Any]], log: Log,
                 tool: Callable[[list[str], str, float | None], Any], scratch: Callable[[str, str], Path],
                 ffmpeg_exe: str, heartbeat_seconds: int = 10, explicit_timeout_seconds: int = 0,
                 relay: Relay | None = None, checkpoint: Callable[[], float] | None = None,
                 python: str = "", src_root: str = "",
                 popen: Callable[..., Any] = subprocess.Popen,
                 stop_tree: Callable[[Any], Any] = process_tree.stop_tree,
                 started: Callable[[Any], None] | None = None, ended: Callable[[Any], None] | None = None,
                 clock: Callable[[], float] = time.monotonic, wall: Callable[[], float] = time.time,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.helper, self.log, self.tool, self.scratch = helper, log, tool, scratch
        self.ffmpeg_exe = ffmpeg_exe
        self.heartbeat_seconds = int(heartbeat_seconds or 10)
        self.explicit_timeout_seconds = max(0, int(explicit_timeout_seconds or 0))
        self.relay, self.checkpoint = relay, checkpoint
        self.python = python or sys.executable
        self.src_root = src_root or str(Path(__file__).resolve().parents[2])
        self.popen, self.stop_tree = popen, stop_tree
        self.started, self.ended = started, ended
        self.clock, self.wall, self.sleep = clock, wall, sleep
        self.calibrations: dict[str, dict[str, float]] = {}

    def plan(self, *, source_duration: float, model_name: str, prefer_gpu: bool, task: str = "transcribe",
             explicit_timeout: int | None = None, calibration: dict[str, float] | None = None,
             status: str = "") -> dict[str, Any]:
        """``Get-LocalWhisperAdaptiveRuntimePlan``."""

        payload: dict[str, Any] = {
            "source_duration_seconds": float(source_duration or 0), "effective_duration_seconds": 0,
            "audio_track_count": 0, "transcript_audio_mode": "", "model_name": model_name,
            "gpu_capable": bool(prefer_gpu), "heartbeat_seconds": self.heartbeat_seconds,
            "explicit_timeout_seconds": self.explicit_timeout_seconds if explicit_timeout is None else explicit_timeout,
            "task_name": task,
        }
        if calibration:
            payload["calibration"] = {"sample_duration_seconds": float(calibration["sample_duration_seconds"]),
                                      "elapsed_seconds": float(calibration["elapsed_seconds"])}
        elif status.strip():
            payload["calibration"] = {"reason": status}
        return self.helper("whisper-plan", payload)

    def transcribe(self, request: dict[str, Any], *, source_duration: float) -> dict[str, Any]:
        """Plan, calibrate when the plan asks, then transcribe under the budget. Raises ``WhisperStopped`` or
        ``WhisperHelperFailed`` with the PowerShell version's words; the run's skip comes through unchanged."""

        model = str(request.get("model_name") or "")
        task = str(request.get("task_name") or "transcribe")
        prefer_gpu = bool(request.get("prefer_gpu"))
        first = self.plan(source_duration=source_duration, model_name=model, prefer_gpu=prefer_gpu, task=task)
        calibration: dict[str, float] | None = None
        status = ""
        if self.explicit_timeout_seconds > 0:
            status = EXPLICIT_OVERRIDE_STATUS
        elif first.get("calibration_recommended"):
            key = calibration_cache_key(str(request.get("audio_path") or ""), model, prefer_gpu)
            if key in self.calibrations:
                calibration, status = self.calibrations[key], CACHED_CALIBRATION_STATUS
            else:
                calibration, status = self.calibrate(request, float(first.get("calibration_sample_seconds") or 0))
                if calibration is not None:
                    self.calibrations[key] = calibration
        elif str(first.get("calibration_recommendation_reason") or "").strip():
            status = str(first["calibration_recommendation_reason"])
        plan = (self.plan(source_duration=source_duration, model_name=model, prefer_gpu=prefer_gpu, task=task,
                          calibration=calibration) if calibration is not None else
                self.plan(source_duration=source_duration, model_name=model, prefer_gpu=prefer_gpu, task=task,
                          status=status))
        for message, level in plan_log(task, model, plan):
            self.log(message, level)
        fallback = None
        if prefer_gpu and plan.get("timeout_source") == "adaptive_runtime_budget":
            fallback = self.plan(source_duration=source_duration, model_name=model, prefer_gpu=False, task=task,
                                 explicit_timeout=0, status=CPU_FALLBACK_STATUS)
        step = "Python Whisper translation" if task == "translate" else TRANSCRIBE_STEP
        return self.run_helper(request, step_name=step, timeout=float(plan.get("resolved_timeout_seconds") or 0),
                               stall=float(plan.get("stall_timeout_seconds") or 0),
                               estimate=float(plan.get("estimated_runtime_seconds") or 0), cpu_fallback_plan=fallback)

    def calibrate(self, request: dict[str, Any], sample_seconds: float) -> tuple[dict[str, float] | None, str]:
        """``Invoke-LocalWhisperCalibration``: a short sample of the narration, to measure this PC's speed."""

        if sample_seconds <= 0:
            return None, "calibration sample duration was not usable"
        self.log(f"Running a short Local Whisper calibration sample ({format_duration(sample_seconds)}) to estimate "
                 "this machine's speed...", "INFO")
        folder = self.scratch("media_manglers_whisper_calibration", "")
        try:
            folder.mkdir(parents=True, exist_ok=True)
            sample = folder / "whisper_calibration_sample.mp3"
            done = self.tool([self.ffmpeg_exe, "-y", "-i", str(request.get("audio_path") or ""), "-t",
                              _seconds_text(sample_seconds), "-vn", "-acodec", "libmp3lame", "-b:a", "128k",
                              str(sample)], "Create Whisper calibration sample", CALIBRATION_FFMPEG_SECONDS)
            if getattr(done, "returncode", 1) != 0:
                raise RuntimeError(f"Create Whisper calibration sample failed with exit code "
                                   f"{getattr(done, 'returncode', '')}.")
            sample_plan = self.plan(source_duration=sample_seconds, model_name=str(request.get("model_name") or ""),
                                    prefer_gpu=bool(request.get("prefer_gpu")),
                                    task=str(request.get("task_name") or "transcribe"), explicit_timeout=0)
            began = self.clock()
            try:
                self.run_helper({**request, "audio_path": str(sample), "output_dir": str(folder),
                                 "json_name": "calibration.json", "srt_name": "calibration.srt",
                                 "text_name": "calibration.txt", "initial_prompt": "", "glossary_entries": [],
                                 "narration_speech_mode": "Auto",
                                 "progress_file": str(folder / "whisper_calibration_progress.json")},
                                step_name=CALIBRATION_STEP,
                                timeout=float(sample_plan.get("resolved_timeout_seconds") or 0),
                                stall=float(sample_plan.get("stall_timeout_seconds") or 0),
                                estimate=float(sample_plan.get("estimated_runtime_seconds") or 0))
            finally:
                took = self.clock() - began
            self.log(f"Calibration sample finished in {format_duration(took)} for a "
                     f"{format_duration(sample_seconds)} clip.", "INFO")
            return {"sample_duration_seconds": round(sample_seconds, 3), "elapsed_seconds": round(took, 3)}, \
                "sample calibration completed"
        except Exception as exc:  # noqa: BLE001 - as the PowerShell version: the heuristic is used instead
            if _is_skip(exc):
                raise
            self.log(f"Calibration sample failed. Falling back to the conservative heuristic estimate. {exc}", "WARN")
            return None, str(exc)
        finally:
            remove_scratch(folder, self.log)

    def run_helper(self, request: dict[str, Any], *, step_name: str, timeout: float, stall: float, estimate: float,
                   cpu_fallback_plan: dict[str, Any] | None = None) -> dict[str, Any]:
        """``Invoke-PythonWhisperTranscriptProcess``: the helper as its own program, under the watchdog."""

        folder = self.scratch("media_manglers_whisper_helper", "")
        folder.mkdir(parents=True, exist_ok=True)
        request_file, result_file = folder / "request.json", folder / "result.json"
        output_file, errors_file = folder / "stdout.txt", folder / "stderr.txt"
        progress_file = str(request.get("progress_file") or folder / "progress.json")
        payload = {**request, "progress_file": progress_file,
                   "heartbeat_interval_seconds": max(10, int(request.get("heartbeat_interval_seconds")
                                                             or self.heartbeat_seconds))}
        try:
            safe_write.write_json(request_file, {"payload": payload})
            self.log(step_name, "INFO")
            command = child_command(self.python, self.src_root, request_file, result_file)
            # To files, not pipes: a long transcription writes more than a pipe holds, and nobody reads it meanwhile.
            with open(output_file, "wb") as out, open(errors_file, "wb") as err:
                process = self.popen(command, stdin=subprocess.DEVNULL, stdout=out, stderr=err)
            if self.started is not None:
                self.started(process)
            try:
                watch(process, step_name=step_name, timeout_seconds=timeout, stall_seconds=stall,
                      estimated_seconds=estimate, progress_file=progress_file,
                      heartbeat_seconds=self.heartbeat_seconds, log=self.log, relay=self.relay,
                      cpu_fallback_plan=cpu_fallback_plan, checkpoint=self.checkpoint, stop_tree=self.stop_tree,
                      clock=self.clock, wall=self.wall, sleep=self.sleep)
                code = process.wait()
            finally:
                if self.ended is not None:
                    self.ended(process)
            for path, label in ((output_file, "STDOUT"), (errors_file, "STDERR")):
                try:
                    text = path.read_text(encoding="utf-8", errors="replace").rstrip()
                except OSError:
                    text = ""
                if text:
                    self.log(f"----- {label}: {step_name} -----\n{text}", "INFO")
            try:
                result = read_json_file(str(result_file))
            except (OSError, ValueError):
                result = {}
            if code == 0 and result.get("ok"):
                return dict(result.get("data") or {})
            error = str(result.get("error") or "").strip() or NO_RESULT
            raise WhisperHelperFailed(f"The Whisper helper failed: {error}")
        finally:
            if request.get("progress_file"):
                remove_scratch(Path(str(request["progress_file"])), self.log)
            remove_scratch(folder, self.log)


def remove_scratch(path: Path, log: Log, *, budget: safe_write.StepBudget | None = None) -> None:
    """Remove a temporary file or folder of this run's own, through the shared helper: it waits a short, bounded
    time for a program that holds it for a moment. When one still holds it, the run log names that program and the
    run goes on; the scratch folder is swept later, and nothing of the user's is in it."""

    if not os.path.lexists(path):
        return
    try:
        safe_write.remove_disposable_tree(path, within=path.parent, budget=budget or safe_write.StepBudget())
    except (safe_write.FileInUse, safe_write.FileStepRefused) as exc:
        log(f"A temporary file was left for a later clean-up: {exc}", "WARN")


def _seconds_text(seconds: float) -> str:
    """``"{0:0.###}" -f``: up to three decimals, no trailing zeros."""

    text = f"{float(seconds):.3f}".rstrip("0").rstrip(".")
    return text or "0"


def _is_skip(exc: BaseException) -> bool:
    return type(exc).__name__ == "_Skip"
