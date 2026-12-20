"""Reference outputs for Find my bug reports (Workflow 3), frozen from synthetic recordings.

Cross-platform plan, item A1: the workflow moves out of ``Video Mangler.ps1`` into Python one piece at a time,
and the Python version must make the same package the PowerShell version makes. This tool runs either version
on the same three synthetic recordings, with Whisper stood in for by fixed words, and turns the package into a
summary that two runs can be compared by: every file's place, and every text and JSON file's content with what
differs from run to run (folders, times, file sizes, the hashes in the recordings' ids) replaced by placeholders.

Usage, from the repository root (any of the three systems):

    python tools/validation/workflow3_reference.py freeze --engine powershell --pwsh PATH --out FILE
    python tools/validation/workflow3_reference.py compare FILE --engine python

``freeze`` writes a summary (``tests/fixtures/workflow3/reference-summary.json`` is the committed one, made by the
PowerShell version). ``compare`` runs an engine and lists every difference from a saved summary. Nothing outside
the scratch folder it is given (default: the checkout's ``AREA51/TEMP/workflow3-reference``) is written.

The recordings are synthetic (FFmpeg's test picture, generated noise and a tone, digital silence); nobody's
recording is used. Their noise is seeded, so the recordings are the same on every run.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import textwrap
from typing import Any, Callable

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src"
SCRIPT = REPO / "Video Mangler.ps1"
PACKAGE_FOLDER = "codex-evidence-package"
LETTERS = ("a", "b", "c")
TEXT_SUFFIXES = {".json", ".jsonl", ".md", ".txt", ".srt", ".csv", ".html", ".log"}
# The run log is written line by line by each engine in its own words; it is compared by its presence only.
PRESENCE_ONLY = {"codex_evidence_run.log"}

# What the stood-in Whisper hears on each recording's narration track (Track 2). Each recording asks for one
# ticket and mentions a second problem, so the detector, the renderer and the package writer all have work.
PROBLEMS = {
    "a": ("brake pedal calibration fault", "steering wheel binding"),
    "b": ("export problem", "dashboard menu"),
    "c": ("lap timer overlay glitch", "replay camera"),
}
# What the stood-in Whisper hears while voice detection probes each track (the shared voice-track tests' words).
PROBE_WORDS = " ".join(["the", "delta", "bar", "keeps", "jumping", "around", "in", "the", "corner"] * 10)


def standin_segments(letter: str) -> list[dict[str, Any]]:
    first, second = PROBLEMS[letter]
    return [
        {"id": 1, "start": 2.0, "end": 6.0, "text": f"Please make this a ticket for the {first}, {letter} one."},
        {"id": 2, "start": 10.0, "end": 14.0, "text": f"The {second} issue is back, {letter} two."},
    ]


def standin_srt(letter: str) -> str:
    first, _second = PROBLEMS[letter]
    return f"1\r\n00:00:02,000 --> 00:00:06,000\r\nPlease make this a ticket for the {first}, {letter} one.\r\n"


def standin_text(letter: str) -> str:
    first, second = PROBLEMS[letter]
    return f"Please make this a ticket for the {first}, {letter} one. The {second} issue is back, {letter} two."


def make_recording(path: Path, ffmpeg: str, seed: int) -> Path:
    """A 20 s mkv shaped like an OBS recording: a picture and three 48 kHz stereo tracks.

    Track 1 is noise loud 80% of the time (a game mix), Track 2 a tone on one second in four (a push-to-talk
    microphone), Track 3 digital silence. The same shape the shared voice-track tests use, with seeded noise."""

    subprocess.run([ffmpeg, "-hide_banner", "-v", "error", "-y",
                    "-f", "lavfi", "-i", "testsrc=size=64x48:rate=5:duration=20",
                    "-f", "lavfi", "-i", f"anoisesrc=d=20:r=48000:a=0.3:seed={seed},"
                                         "volume='if(lt(mod(t,1),0.8),1,0.01)':eval=frame",
                    "-f", "lavfi", "-i", "sine=frequency=300:sample_rate=48000:duration=20,"
                                         "volume='if(lt(mod(t,4),1),1,0)':eval=frame",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                    "-map", "0:v", "-map", "1:a", "-map", "2:a", "-map", "3:a", "-t", "20",
                    "-c:v", "ffv1", "-c:a", "flac", "-ac", "2", "-ar", "48000",
                    "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact", str(path)], check=True)
    return path


def make_recordings(folder: Path, ffmpeg: str) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    return [make_recording(folder / f"{letter}-session.mkv", ffmpeg, seed) for seed, letter in enumerate(LETTERS, 1)]


def write_listing(folder: Path, recordings: list[Path]) -> Path:
    listing = folder / "recordings.mmlist"
    listing.write_text("# Recordings for one bug-report package\n" + "\n".join(str(p) for p in recordings) + "\n",
                       encoding="utf-8")
    return listing


# --- The PowerShell version ---------------------------------------------------------------------------------

_SHIM = textwrap.dedent(
    """
    import sys
    from unittest import mock
    sys.path.insert(0, SRC)
    from media_manglers import cli
    from media_manglers.core import voice_track
    args = sys.argv[1:]

    def transcriber(path):
        text = WORDS.get(path.stem.split('-')[-1], '')
        return [{'text': text, 'no_speech_prob': 0.05, 'avg_logprob': -0.3}] if text else []

    with mock.patch.object(voice_track, 'whisper_transcriber', return_value=transcriber):
        raise SystemExit(cli.main(args[args.index('media_manglers') + 1 :]))
    """
)


def run_powershell(work: Path, pwsh: str, ffmpeg: str, ffprobe: str) -> Path:
    """Run the real ``Invoke-CodexEvidencePackageBatch`` on the synthetic recordings; the package folder."""

    recordings = make_recordings(work / "recordings", ffmpeg)
    listing = write_listing(work, recordings)
    control = work / "run-control.json"
    control.write_text(json.dumps({"pause": False, "skip": []}), encoding="utf-8")
    shim = work / "python_shim.py"
    shim.write_text(f"SRC = {str(SRC)!r}\nWORDS = {{'1': {PROBE_WORDS!r}}}\n" + _SHIM, encoding="utf-8")
    if os.name == "nt":
        launcher = work / "python.cmd"
        launcher.write_text(f'@"{sys.executable}" -I "{shim}" %*\r\n', encoding="ascii")
    else:
        launcher = work / "python"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" -I "{shim}" "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)
    segments = {letter: standin_segments(letter) for letter in LETTERS}

    def ps_string(value: str) -> str:
        return "'" + value.replace("'", "''") + "'"

    def ps_bytes(value: str) -> str:
        return "[System.Convert]::FromBase64String('" + __import__("base64").b64encode(value.encode()).decode() + "')"

    transcripts = "\n".join(
        f"    {ps_string(letter)} = @({ps_bytes(json.dumps({'language': 'en', 'segments': segments[letter]}))}, "
        f"{ps_bytes(standin_srt(letter))}, {ps_bytes(standin_text(letter))})"
        for letter in LETTERS)
    out = work / "out"
    harness = work / "harness.ps1"
    harness.write_text(textwrap.dedent(f"""
        $ErrorActionPreference = 'Stop'
        $tokens = $null; $parseErrors = $null
        $ast = [System.Management.Automation.Language.Parser]::ParseFile({ps_string(str(SCRIPT))}, [ref]$tokens, [ref]$parseErrors)
        foreach ($node in $ast.FindAll({{ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] }}, $false)) {{
            Invoke-Expression $node.Extent.Text
        }}
        $script:MMSkipMessagePrefix = "MM_SKIP_REQUESTED"
        $script:MediaManglersPythonCliInfo = [pscustomobject]@{{ Enabled = $true; Root = {ps_string(str(SRC))}; EntryPoint = '' }}
        $script:MMRunControlPath = {ps_string(str(control))}
        function Write-MMProgressV1 {{ }}
        $script:StandIn = @{{
        {transcripts}
        }}
        function Invoke-PythonWhisperTranscript {{
            param([string]$PythonCommand, [string]$AudioPath, [string]$TranscriptFolder, [string]$ModelName, [string]$LanguageCode,
                [string]$FFmpegExe, [bool]$PreferGpu, [string]$Task, [string]$JsonName, [string]$SrtName, [string]$TextName,
                [string]$InitialPrompt, [string]$NarrationSpeechMode, [double]$SourceDurationSeconds, [int]$HeartbeatSeconds,
                [int]$WhisperTimeoutSeconds, [switch]$InteractiveMode, [switch]$AllowInteractiveLongRunPrompt)
            $parts = $script:StandIn[$JsonName.Substring(0, 1)]
            [System.IO.File]::WriteAllBytes((Join-Path $TranscriptFolder $JsonName), $parts[0])
            [System.IO.File]::WriteAllBytes((Join-Path $TranscriptFolder $SrtName), $parts[1])
            [System.IO.File]::WriteAllBytes((Join-Path $TranscriptFolder $TextName), $parts[2])
        }}
        $result = Invoke-CodexEvidencePackageBatch -InputPath {ps_string(str(listing))} -OutputFolder {ps_string(str(out))} -PythonCommand {ps_string(str(launcher))} -FFmpegExe {ps_string(ffmpeg)} -FFprobeExe {ps_string(ffprobe)} -ModelName 'base.en' -LanguageCode 'en' -CanUseWhisperGpu $false -AudioStreamIndex 2 -PanelCropMode Off
        [System.IO.File]::WriteAllText({ps_string(str(work / "result.json"))}, ($result | Select-Object -Property * -ExcludeProperty ProblemRecordings | ConvertTo-Json -Compress))
    """).strip(), encoding="utf-8")
    env = dict(os.environ, POWERSHELL_TELEMETRY_OPTOUT="1", POWERSHELL_UPDATECHECK="Off")
    process = subprocess.run([pwsh, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
                             capture_output=True, text=True, timeout=1800, env=env)
    (work / "engine.log").write_text(process.stdout + "\n" + process.stderr, encoding="utf-8")
    if process.returncode != 0:
        raise RuntimeError(f"The PowerShell version failed (exit {process.returncode}); see {work / 'engine.log'}")
    return out / PACKAGE_FOLDER


# --- The Python version ---------------------------------------------------------------------------------------------


def run_python(work: Path, ffmpeg: str, ffprobe: str, skip: tuple[str, ...] = ()) -> Path:
    """Run ``media_manglers.workflows.find_bug_reports`` on the same recordings with the same stand-ins.
    ``skip`` names recordings (``b-session.mkv``) the run is told, before it starts, that you skipped."""

    sys.path.insert(0, str(SRC))
    from unittest import mock  # noqa: PLC0415

    from media_manglers.core import voice_track  # noqa: PLC0415
    from media_manglers.workflows import find_bug_reports  # noqa: PLC0415

    recordings = make_recordings(work / "recordings", ffmpeg)
    listing = write_listing(work, recordings)
    control = work / "run-control.json"
    skipped = [str(path) for path in recordings if path.name in skip]
    control.write_text(json.dumps({"pause": False, "skip": skipped}), encoding="utf-8")

    def probe_words(path: Path) -> list[dict[str, Any]]:
        text = PROBE_WORDS if Path(path).stem.split("-")[-1] == "1" else ""
        return [{"text": text, "no_speech_prob": 0.05, "avg_logprob": -0.3}] if text else []

    def whisper(request: dict[str, Any]) -> None:
        letter = request["json_name"][0]
        folder = Path(request["output_dir"])
        transcript = json.dumps({"language": "en", "segments": standin_segments(letter)})
        (folder / request["json_name"]).write_bytes(transcript.encode())
        (folder / request["srt_name"]).write_bytes(standin_srt(letter).encode())
        (folder / request["text_name"]).write_bytes(standin_text(letter).encode())

    job = {"input_path": str(listing), "output_folder": str(work / "out"), "ffmpeg_exe": ffmpeg,
           "ffprobe_exe": ffprobe, "model_name": "base.en", "language_code": "en", "can_use_whisper_gpu": False,
           "audio_stream_index": 2, "panel_crop_mode": "Off", "run_control_path": str(control)}
    with mock.patch.object(voice_track, "whisper_transcriber", return_value=probe_words):
        result = find_bug_reports.run(job, transcriber=whisper)
    (work / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    return Path(result["OutputRoot"])


# --- The summary ------------------------------------------------------------------------------------------------

_TIME = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?")
_VOLATILE_KEYS = {
    "size_bytes", "source_size_bytes", "file_size_bytes", "modified_utc", "source_modified_utc", "generated_at",
    "signature_sha1", "path_hash_or_safe_id", "sha256", "sha1", "elapsed_seconds", "duration_ms", "bytes",
    "application_version", "app_version", "created_at", "updated_at", "started_at", "finished_at", "written_at",
    # The recording's size: FFmpeg 8.1 writes the same synthetic recording 16,732 bytes larger than FFmpeg 6.1.
    "source_size",
}
# A placeholder and the rest of its path, up to a character no path in a package contains (a recording's id is
# already its stand-in, ``a-session-<id>``, by then).
_PLACEHOLDER_PATH = re.compile(r"(<PACKAGE>|<RECORDINGS>|<RUN>)((?:[^\s\"'<>|*?]|<id>|<time>)*)")


def _forward_slashes(text: str) -> str:
    """The part of each path after its placeholder written with ``/``, as the file places already are: Windows
    writes ``<RECORDINGS>\\a-session.mkv`` (or doubled, in escaped text), Linux ``<RECORDINGS>/a-session.mkv``."""

    return _PLACEHOLDER_PATH.sub(lambda m: m.group(1) + m.group(2).replace("\\\\", "/").replace("\\", "/"), text)


def _source_ids(package: Path) -> dict[str, str]:
    """Each recording's id in the package (``a-session-96f00a982a``) mapped to a stable stand-in."""

    try:
        manifest = json.loads((package / "WORKFLOW3_STAGE_MANIFEST.json").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        manifest = {}
    ids: dict[str, str] = {}
    for source in manifest.get("sources") or []:
        for key in ("source_id", "physical_source_id"):
            value = str(source.get(key) or "")
            stem = value.rsplit("-", 1)[0] if re.search(r"-[0-9a-f]{10}$", value) else value
            if value:
                ids[value] = f"{stem}-<id>"
    return ids


def _replacer(package: Path, recordings: Path, run: Path) -> Callable[[str], str]:
    ids = _source_ids(package)
    folders = sorted({(str(package.resolve()), "<PACKAGE>"), (str(recordings.resolve()), "<RECORDINGS>"),
                      (str(run.resolve()), "<RUN>")}, key=lambda item: len(item[0]), reverse=True)

    def replace(text: str) -> str:
        for folder, name in folders:
            text = text.replace(folder, name)
            text = text.replace(folder.replace("\\", "\\\\"), name)
            text = text.replace(folder.replace("\\", "/"), name)
        for value in sorted(ids, key=len, reverse=True):
            text = text.replace(value, ids[value])
        text = _TIME.sub("<time>", text)
        return _forward_slashes(text)

    return replace


def _normalise_json(value: Any, replace: Callable[[str], str], key: str = "") -> Any:
    if key in _VOLATILE_KEYS and value not in (None, "", 0):
        return "<varies>"
    if isinstance(value, dict):
        return {str(k): _normalise_json(v, replace, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalise_json(item, replace, key) for item in value]
    if isinstance(value, str):
        return replace(value)
    if isinstance(value, float):
        return round(value, 3)
    return value


def summarise(package: Path, recordings: Path, run: Path | None = None) -> dict[str, Any]:
    """The package as two runs can compare it: ``{place: content}``, with what varies replaced."""

    package = package.resolve()
    replace = _replacer(package, recordings, run or package.parent.parent)
    files: dict[str, Any] = {}
    for path in sorted(item for item in package.rglob("*") if item.is_file()):
        relative = replace(path.relative_to(package).as_posix())
        if path.name in PRESENCE_ONLY or path.suffix.lower() not in TEXT_SUFFIXES:
            files[relative] = "<file>"
            continue
        text = path.read_text(encoding="utf-8-sig", errors="replace").replace("\r\n", "\n")
        if path.suffix.lower() == ".json":
            try:
                files[relative] = _normalise_json(json.loads(text), replace)
                continue
            except ValueError:
                pass
        if path.suffix.lower() == ".jsonl":
            rows = []
            for line in text.splitlines():
                try:
                    rows.append(_normalise_json(json.loads(line), replace))
                except ValueError:
                    rows.append(replace(line))
            files[relative] = rows
            continue
        files[relative] = replace(text).splitlines()
    return {"schema_version": 1, "workflow": "find-my-bug-reports", "files": files}


def _comparable(value: Any, key: str = "") -> Any:
    """A summary as ``differences`` compares it: what varies, and the slashes after a placeholder, the same on both
    sides. A summary frozen before a key was known to vary still matches without being frozen again."""

    if key in _VOLATILE_KEYS and value not in (None, "", 0):
        return "<varies>"
    if isinstance(value, dict):
        return {k: _comparable(v, str(k)) for k, v in value.items()}
    if isinstance(value, list):
        return [_comparable(item, key) for item in value]
    if isinstance(value, str):
        return _forward_slashes(value)
    return value


def differences(expected: dict[str, Any], actual: dict[str, Any], limit: int = 200) -> list[str]:
    """Every place two summaries differ, one line each (at most ``limit``)."""

    expected, actual = _comparable(expected), _comparable(actual)
    found: list[str] = []

    def walk(left: Any, right: Any, where: str) -> None:
        if len(found) >= limit:
            return
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(set(left) | set(right), key=str):
                if key not in right:
                    found.append(f"{where}/{key}: missing")
                elif key not in left:
                    found.append(f"{where}/{key}: not in the reference")
                else:
                    walk(left[key], right[key], f"{where}/{key}")
        elif isinstance(left, list) and isinstance(right, list):
            if len(left) != len(right):
                found.append(f"{where}: {len(right)} items, the reference has {len(left)}")
            for index, (one, two) in enumerate(zip(left, right)):
                walk(one, two, f"{where}[{index}]")
        elif left != right:
            found.append(f"{where}: {json.dumps(right)[:160]} (the reference: {json.dumps(left)[:160]})")

    walk(expected.get("files", {}), actual.get("files", {}), "")
    return found


# --- The command line ---------------------------------------------------------------------------------------------

def _run_engine(engine: str, work: Path, args: argparse.Namespace) -> Path:
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    ffmpeg = args.ffmpeg or shutil.which("ffmpeg") or "ffmpeg"
    ffprobe = args.ffprobe or shutil.which("ffprobe") or "ffprobe"
    if engine == "powershell":
        pwsh = args.pwsh or shutil.which("pwsh") or shutil.which("powershell") or "powershell"
        return run_powershell(work, pwsh, ffmpeg, ffprobe)
    return run_python(work, ffmpeg, ffprobe)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("freeze", "compare"):
        action = sub.add_parser(name)
        if name == "compare":
            action.add_argument("reference")
        else:
            action.add_argument("--out", required=True)
        action.add_argument("--engine", choices=("powershell", "python"), default="python")
        action.add_argument("--pwsh", default="")
        action.add_argument("--ffmpeg", default="")
        action.add_argument("--ffprobe", default="")
        action.add_argument("--work", default=str(REPO / "AREA51" / "TEMP" / "workflow3-reference"))
    args = parser.parse_args(argv)
    work = Path(args.work).resolve() / args.engine
    package = _run_engine(args.engine, work, args)
    summary = summarise(package, work / "recordings", work)
    if args.action == "freeze":
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(json.dumps(summary, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Wrote the summary of {len(summary['files'])} files to {args.out}")
        return 0
    expected = json.loads(Path(args.reference).read_text(encoding="utf-8"))
    found = differences(expected, summary)
    for line in found:
        print(line)
    print("SAME" if not found else f"DIFFERENT: {len(found)} difference(s)")
    return 0 if not found else 1


if __name__ == "__main__":
    sys.exit(main())
