"""Which version of Find my bug reports runs a Workbench job, and the job the Python version is given (round A1).

The Workbench runs the Python version (``python -m media_manglers find-bug-reports``) and keeps the PowerShell
version (``Video Mangler.ps1 -CodexEvidencePackage``) as the previous version. The choice is made once, before the job
starts, and the page says in plain words which one runs. The previous version runs only when the job needs something
the Python version still refuses (continuing a stopped package, reusing a Full Review transcript, or leaving out a
recording that was skipped after its transcript was written), or when the user turned on "Use the previous version of
Find my bug reports" in Settings > Advanced / Diagnostics.

A failed Python job is never run again on the previous version by itself, and the two versions never write into the
same package: a stopped package made by the Python version is not continued by the previous one.

``python_job`` gives the Python version what ``Video Mangler.ps1`` works out around its batch today, from the same
settings and with the same defaults, so a Workbench run with either version makes the same package.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from typing import Any, Mapping

from media_manglers.core import safe_write

from .command_builder import CommandSpec
from .spelling_words import command_value as spelling_words_command_value

PYTHON = "python"
POWERSHELL = "powershell"
SETTING_KEY = "bug_reports_use_previous_version"
SETTING_LABEL = "Use the previous version of Find my bug reports"
SETTING_TOOLTIP = ("Find my bug reports normally runs its new version. Turn this on to run the previous version "
                   "instead, for example if the new one gives you trouble. Takes effect at the next run.")
PACKAGE_FOLDER = "codex-evidence-package"
RUN_LOG = "codex_evidence_run.log"
# The line the Python version writes near the top of its run log, and the previous version never writes.
PYTHON_LOG_MARK = "] Engine: Python ("
REQUEST_FILE = "find-bug-reports-request.json"
RESULT_FILE = "find-bug-reports-result.json"

PYTHON_NOTICE = "This run uses the new version of Find my bug reports."
SETTING_REASON = (f"you turned on “{SETTING_LABEL}” in Settings > Advanced / Diagnostics")
CONTINUE_REASON = "it continues a stopped package, which only the previous version can do so far"
TRANSCRIPT_REASON = "it reuses a Full Review transcript, which only the previous version can do so far"
LATE_SKIP_REASON = ("a recording was skipped after its transcript was written, and only the previous version can "
                    "leave it out of the package so far")
PYTHON_PACKAGE_REFUSAL = (
    "This stopped package was made by the new version of Find my bug reports, which cannot continue a package yet, "
    "and the previous version never writes into a package the new one made. Press Start fresh to make a new package; "
    "the stopped one stays where it is."
)

# The PowerShell script's own defaults (its param block), used when a setting is blank.
DEFAULT_FRAME_OFFSETS = (-60.0, -30.0, 0.0, 30.0, 90.0, 120.0)
TARGET_REPO_SHAPE = re.compile(r"^[^/\s]+/[^/\s]+$")
TARGET_REPO_MESSAGE = "EvidenceTargetRepo must use owner/repo format, for example example-org/example-project."


@dataclass(frozen=True)
class BackendChoice:
    """One job's version: ``engine`` is PYTHON or POWERSHELL, ``reason`` why the previous version runs ("" for the
    new one), and ``refusal`` set when the job cannot run on either (nothing starts)."""

    engine: str
    reason: str = ""
    refusal: str = ""

    @property
    def notice(self) -> str:
        """What the page says, in plain words, before the job starts."""

        if self.refusal:
            return self.refusal
        if self.engine == PYTHON:
            return PYTHON_NOTICE
        return f"This run uses the previous version of Find my bug reports, because {self.reason}."


def setting_on(settings: Mapping[str, Any]) -> bool:
    value = settings.get(SETTING_KEY)
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def package_engine(run_folder: Path | str | None) -> str:
    """Which version made the package in ``run_folder``: PYTHON, POWERSHELL, or "" when there is no run log yet."""

    if not run_folder:
        return ""
    log = Path(run_folder) / PACKAGE_FOLDER / RUN_LOG
    try:
        with open(log, encoding="utf-8-sig", errors="replace") as handle:
            head = [handle.readline() for _ in range(40)]
    except OSError:
        return ""
    return PYTHON if any(PYTHON_LOG_MARK in line for line in head) else POWERSHELL


def choose_backend(settings: Mapping[str, Any], *, continue_folder: Path | str | None = None,
                   late_skip: bool = False) -> BackendChoice:
    """The version for one job, decided once before it starts. Never changed after a failure."""

    if continue_folder and package_engine(continue_folder) == PYTHON:
        # Before the setting: the previous version must never write into the new one's package.
        return BackendChoice(engine="", refusal=PYTHON_PACKAGE_REFUSAL)
    if setting_on(settings):
        return BackendChoice(POWERSHELL, SETTING_REASON)
    if continue_folder or str(settings.get("evidence_resume_root") or "").strip():
        return BackendChoice(POWERSHELL, CONTINUE_REASON)
    if str(settings.get("existing_transcript_json_path") or "").strip():
        return BackendChoice(POWERSHELL, TRANSCRIPT_REASON)
    if late_skip:
        return BackendChoice(POWERSHELL, LATE_SKIP_REASON)
    return BackendChoice(PYTHON)


# --- The Python version's job ---------------------------------------------------------------------------------------


def _blank(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, (list, tuple, set, dict)):
        return not value
    return False


def _number(value: Any, default: float) -> float:
    if _blank(value):
        return float(default)
    return float(str(value).strip()) if isinstance(value, str) else float(value)


def _whole(value: Any, default: int) -> int:
    return int(round(_number(value, default)))


def _on_off(value: Any, default: bool) -> bool:
    """``_add_bool_parameter``: blank is the default; "Off", "false", "0", "no" are off."""

    if _blank(value):
        return default
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "n", "off"}
    return bool(value)


def _switch(value: Any) -> bool:
    """``_add_switch``: on unless blank or false."""

    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() not in {"", "0", "false", "no", "n", "off"}
    return bool(value)


def _values(value: Any) -> list[str]:
    """``_split_values``: a list as it is, or text split on semicolons and line ends."""

    if _blank(value):
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    text = str(value).strip()
    if "\n" in text or ";" in text:
        return [part.strip() for part in re.split(r"[;\r\n]+", text) if part.strip()]
    return [text]


def _user_path(value: Any) -> str:
    """``Normalize-UserPath``: trimmed, and one pair of surrounding quotes taken off."""

    text = str(value or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    return text


def frame_offsets(value: Any) -> list[float]:
    """``Resolve-EvidenceFrameOffsets``: comma-separated seconds; the script's default list when blank."""

    parts = [part for item in _values(value) for part in str(item).split(",") if part.strip()]
    if not parts:
        return list(DEFAULT_FRAME_OFFSETS)
    offsets = []
    for part in parts:
        try:
            offsets.append(float(part.strip()))
        except ValueError:
            raise ValueError(f"EvidenceFrameOffsets values must be numeric seconds. Could not parse '{part}'.") from None
    return offsets


def _ids(value: Any) -> list[str]:
    return [part.strip() for item in _values(value) for part in str(item).split(",") if part.strip()]


def narration_defaults(language: Any, speech_mode: Any, profile_name: Any) -> tuple[str, str]:
    """``Resolve-MMNarrationTranscriptionDefaults``: with the racing profile a blank language is English and Auto
    speech is Sparse."""

    lang = str(language or "")
    mode = str(speech_mode or "").strip() or "Auto"
    if re.search(r"iracing", str(profile_name or ""), re.IGNORECASE):
        if not lang.strip():
            lang = "en"
        if mode == "Auto":
            mode = "Sparse"
    return lang, mode


def user_config(appdata: str | None = None) -> dict[str, Any]:
    """The local per-user config's ``evidence`` part, as ``Get-MediaManglersUserConfig`` reads it: under the
    Workbench's own settings folder when it was given one. Only read: a missing file is an empty config."""

    root = appdata or os.environ.get("MEDIA_MANGLERS_WORKBENCH_APPDATA") or os.environ.get("APPDATA") or str(
        Path.home() / "AppData" / "Roaming")
    path = Path(root) / "MediaManglers" / "config.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise ValueError(f"Media Manglers config could not be read as JSON: {path}. {exc}") from exc
    evidence = data.get("evidence") if isinstance(data, dict) else None
    return evidence if isinstance(evidence, dict) else {}


def _config_list(value: Any) -> list[str]:
    if value is None:
        return []
    items = value if isinstance(value, list) else [value]
    return [str(item) for item in items]


def python_job(settings: Mapping[str, Any], *, ffmpeg_exe: str, ffprobe_exe: str,
               config: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The ``find-bug-reports`` job for these run settings (``build_bug_report_settings``'s), worked out as
    ``Video Mangler.ps1`` works out its batch's arguments. Raises ValueError, in the script's words, for a setting
    it refuses."""

    config = dict(config or {})
    explicit_repo = str(settings.get("evidence_target_repo") or "").strip()
    target_repo = explicit_repo or str(config.get("targetRepo") or "").strip()
    if target_repo and not TARGET_REPO_SHAPE.match(target_repo):
        raise ValueError(TARGET_REPO_MESSAGE)
    repo_map = _user_path(settings.get("evidence_repo_map_path")) or _user_path(config.get("repoMapPath"))
    markers = _values(settings.get("evidence_custom_markers"))
    terms = _values(settings.get("evidence_custom_domain_terms"))
    if not markers:
        markers = _config_list(config.get("customMarkers"))
    if not terms:
        terms = _config_list(config.get("customDomainTerms"))
    density = str(settings.get("evidence_render_density") or "").strip() or "Compact"
    language, speech_mode = narration_defaults(settings.get("language"), settings.get("narration_speech_mode"),
                                               settings.get("evidence_profile_setup_name"))
    crops = str(settings.get("evidence_panel_crops") or "").strip()
    selections_text = str(settings.get("evidence_audio_stream_selections_json") or "").strip()
    try:
        selections = json.loads(selections_text) if selections_text else {}
    except ValueError as exc:
        raise ValueError(f"The chosen microphone tracks could not be read: {exc}") from exc
    spelling = spelling_words_command_value(settings.get("evidence_transcription_glossary_entries"))
    cadence = settings.get("evidence_frame_cadence_seconds")
    max_frames = settings.get("evidence_max_frames_per_candidate")
    return {
        "schema_version": 1,
        "input_path": str(settings.get("input_path") or ""),
        "output_folder": str(settings.get("output_folder") or ""),
        "ffmpeg_exe": ffmpeg_exe or "ffmpeg",
        "ffprobe_exe": ffprobe_exe or "ffprobe",
        "model_name": str(settings.get("whisper_model") or "").strip() or "base.en",
        "whisper_device": str(settings.get("whisper_device") or "").strip() or "Auto",
        "language_code": language,
        "whisper_timeout_seconds": 0,
        "heartbeat_seconds": 10,
        "recurse": _switch(settings.get("transcript_only_recurse")),
        "overwrite_transcripts": _switch(settings.get("overwrite_transcripts")),
        "pre_context_seconds": _number(settings.get("pre_context_seconds"), 120),
        "post_context_seconds": _number(settings.get("post_context_seconds"), 240),
        "narration_context_pre_seconds": _number(settings.get("narration_context_pre_seconds"), 120),
        "narration_context_post_seconds": _number(settings.get("narration_context_post_seconds"), 600),
        "narration_pause_threshold_seconds": _number(settings.get("narration_pause_threshold_seconds"), 30),
        "narration_stop_at_next_ticket_boundary": _on_off(settings.get("narration_stop_at_next_ticket_boundary"),
                                                          True),
        "fragmented_narration_mode": _on_off(settings.get("fragmented_narration_mode"), True),
        "frame_offsets": frame_offsets(settings.get("evidence_frame_offsets")),
        "audio_stream_index": _whole(settings.get("evidence_audio_stream_index"), 0),
        "audio_stream_selections": selections if isinstance(selections, dict) else {},
        "track_roles": str(settings.get("evidence_track_roles") or ""),
        # As the script: the density's own default unless the setting was given.
        "frame_cadence_seconds": _number(cadence, 1 if density == "Dense" else 15),
        "max_frames_per_candidate": _whole(max_frames, 220 if density == "Dense" else 24),
        "max_items": _whole(settings.get("evidence_max_items"), 50),
        "render_candidate_ids": _ids(settings.get("evidence_render_candidate_ids")),
        "render_outcome_ids": _ids(settings.get("evidence_render_outcome_ids")),
        "stop_after": str(settings.get("evidence_stop_after") or "").strip() or "Package",
        "render_density": density,
        "speech_mode": speech_mode,
        "handoff_mode": str(settings.get("evidence_handoff_mode") or "").strip() or "Local",
        "portable_zip_max_mb": _whole(settings.get("evidence_portable_zip_max_mb"), 100),
        "panel_crop_mode": crops.lower().title() if crops else "Auto",
        "invocation_mode": "standalone",
        "target_repo": target_repo,
        "repo_map_path": repo_map,
        "repo_hint_mode": str(settings.get("evidence_repo_hint_mode") or "").strip() or "auto",
        "custom_markers": markers,
        "custom_domain_terms": terms,
        "transcription_glossary_path": _user_path(settings.get("evidence_transcription_glossary_path")),
        "transcription_glossary_entries": [spelling] if str(spelling or "").strip() else [],
        "audio_stream_selection_confirmed": _switch(settings.get("evidence_audio_stream_selection_confirmed")),
        "preserve_supporting_audio": _switch(settings.get("evidence_preserve_supporting_audio")),
        "panel_role_map_path": _user_path(settings.get("evidence_panel_role_map_path")),
        "run_metadata": {
            "target_project": str(settings.get("evidence_target_project") or ""),
            "target_repository": target_repo,
            "application_version": str(settings.get("evidence_application_version") or ""),
            "profile_setup_name": str(settings.get("evidence_profile_setup_name") or ""),
            "dashboard_revision": str(settings.get("evidence_dashboard_revision") or ""),
            "test_conditions": str(settings.get("evidence_test_conditions") or ""),
            "configuration_notes": str(settings.get("evidence_configuration_notes") or ""),
        },
        "run_control_path": str(settings.get("run_control_path") or ""),
        "low_priority": _switch(settings.get("run_low_priority", True)),
    }


def python_command(resources: Any, run_folder: Path, job: Mapping[str, Any]) -> CommandSpec:
    """Write the job beside the package and return the command that runs it with the Python that has Whisper.

    The runner cannot set PYTHONPATH, so the core's folder is put on the path by the command itself, as the AI
    Video Editor's commands do."""

    root = str(getattr(resources, "backend_source_root", "") or "")
    python = str(getattr(resources, "python_exe", "") or "")
    if not root:
        raise ValueError("The Media Manglers helpers could not be located (python-core/src is missing).")
    if not python:
        raise ValueError("No Python was found to run Find my bug reports. Open Settings > Dependencies and set up "
                         "Speech recognition, then try again.")
    request, result = Path(run_folder) / REQUEST_FILE, Path(run_folder) / RESULT_FILE
    # Through the one shared helper: it waits a moment for a program that holds the file briefly.
    safe_write.write_json(request, {"payload": dict(job)})
    bootstrap = (f"import sys; sys.path.insert(0, {root!r}); "
                 "from media_manglers.cli import main; raise SystemExit(main(sys.argv[1:]))")
    argv = [python, "-c", bootstrap, "find-bug-reports", "--request-file", str(request), "--result-file", str(result)]
    return CommandSpec(argv=argv, preview=f"media_manglers find-bug-reports --request-file {request}")
