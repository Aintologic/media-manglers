"""The ``file-step`` command: new file steps through the one shared helper, ``safe_write`` (installer plan, Stage 2).

A program that is not Python, the installer's uninstaller or later the PowerShell backend, asks for a file step
here instead of doing it itself, so it follows the same rules: a wait measured by the clock (ten seconds per
file, thirty per step), the program holding a file named in plain words, a read-only file or the app's own
hold stopping at once, and nothing ever lost.

    python -m media_manglers file-step remove-addons [--result-file FILE] [--message-file FILE]
    python -m media_manglers file-step remove-data [--result-file FILE] [--message-file FILE]
    python -m media_manglers file-step run --request-file FILE [--result-file FILE]

``remove-addons`` removes the downloaded add-ons folder, which it takes from ``user_folders.addons_root()``
and from nowhere else. ``remove-data`` moves the settings and library folders (``user_folders.data_folders()``) to
the Recycle Bin, for the uninstaller's "Also remove my settings and library" (installer plan, Stage 6); a folder that
holds one of the user's output folders is left in place and listed, because outputs are never removed. ``run``
carries out a list of steps, each with its own budget, and stops at the first that does not succeed.
``--message-file`` writes the result in plain words, one line each, for the uninstaller to show.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Callable, Iterator

from . import safe_write
from .user_folders import addons_root, data_folders, workbench_settings_file

STEP_KINDS = ("remove", "remove_tree", "move", "rename_into_place", "place_checked")
# The settings that name where the app wrote, or writes, the user's results (a folder, a list of folders, or one
# package). A data folder holding one is never recycled. The review work folder is not here: it is temporary work,
# and by default lies in the app's own temp folder.
OUTPUT_SETTINGS = ("output_folder", "recent_output_folders", "last_evidence_package", "race_video_output_folder",
                   "review_evidence_root", "review_inbox_folder")


def remove_addons(*, budget: safe_write.StepBudget | None = None,
                  pause: Callable[[float], None] | None = None) -> dict[str, Any]:
    """Remove every downloaded add-on set, as the uninstaller does. Data, recordings and models are not here.

    A removal cut short leaves the add-ons under a trash name beside their folder; every run removes those too, in
    the same step, and stops naming what is still there, so it never reports success while add-ons are left (M10 of
    the Wave I-A review)."""

    root = addons_root()
    budget = budget or safe_write.StepBudget()
    there = os.path.lexists(root)
    if there:
        safe_write.remove_disposable_tree(root, within=root.parent, budget=budget, pause=pause)
    left = safe_write.remove_trash_beside(root, within=root.parent, budget=budget, pause=pause)
    if there:
        return {"removed": True, "path": str(root), "message": f"Removed the downloaded add-ons ({root})."}
    if left:
        return {"removed": True, "path": str(root),
                "message": f"Removed what an earlier removal of the downloaded add-ons left ({len(left)} folder"
                           f"{'' if len(left) == 1 else 's'} beside {root})."}
    return {"removed": False, "path": str(root), "message": "There were no downloaded add-ons to remove."}


def remove_data(*, pause: Callable[[float], None] | None = None,
                recycler: Callable[[Path], None] | None = None,
                budget_factory: Callable[[], safe_write.StepBudget] = safe_write.StepBudget) -> dict[str, Any]:
    """Move the settings and library folders to the Recycle Bin, each as its own new file step, and say plainly what
    was moved and what was left where it is. Nothing is ever deleted for good unless Windows asked the user first
    (``safe_write.recycle``). Recordings, outputs and the Whisper models are never in these folders; a folder that
    holds a configured output folder anyway is left in place and listed. ``recycler`` and ``budget_factory`` are for
    tests."""

    outputs = _output_folders()
    recycled: list[str] = []
    left: list[dict[str, Any]] = []
    for folder in data_folders():
        if not os.path.lexists(folder):
            continue
        inside = [output for output in outputs if _within_or_same(folder, output)]
        if inside:
            left.append({"path": str(folder), "reason": f"it holds your output folder {inside[0]}, and outputs are "
                                                        "never removed"})
            continue
        try:
            safe_write.recycle(folder, within=folder.parent, budget=budget_factory(), pause=pause, recycler=recycler)
            recycled.append(str(folder))
        except safe_write.FileInUse as exc:
            left.append({"path": str(folder), "reason": str(exc), "holders": holder_data(exc)})
        except OSError as exc:
            left.append({"path": str(folder), "reason": str(exc)})
    lines: list[str] = []
    if recycled:
        lines.append("Your settings and library were moved to the Recycle Bin, so you can restore them from there: "
                     + "; ".join(recycled) + ".")
    for item in left:
        lines.append(f"Left where it is: {item['path']}. {item['reason']}")
    if not lines:
        lines.append("There were no settings or library to remove.")
    return {"recycled": recycled, "left": left, "message": "\n".join(lines)}


def _output_folders() -> list[Path]:
    """Every output folder the saved settings and profiles name (``OUTPUT_SETTINGS``)."""

    settings_file = workbench_settings_file()
    files = [settings_file] + sorted((settings_file.parent / "profiles").glob("*.json"))
    found: list[Path] = []
    for path in files:
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for value in _named_values(saved):
            text = os.path.expandvars(os.path.expanduser(value.strip()))
            if text and os.path.isabs(text):
                found.append(Path(text))
    return found


def _named_values(data: Any) -> Iterator[str]:
    if isinstance(data, dict):
        for key, value in data.items():
            if key in OUTPUT_SETTINGS and isinstance(value, str):
                yield value
            elif key in OUTPUT_SETTINGS and isinstance(value, list):
                yield from (item for item in value if isinstance(item, str))
            else:
                yield from _named_values(value)
    elif isinstance(data, list):
        for item in data:
            yield from _named_values(item)


def _within_or_same(folder: Path, path: Path) -> bool:
    base = os.path.normcase(os.path.abspath(str(folder))).rstrip("\\/")
    other = os.path.normcase(os.path.abspath(str(path))).rstrip("\\/")
    return other == base or other.startswith(base + os.sep)


def message_lines(action: str, ok: bool, data: dict[str, Any], error: str) -> list[str]:
    """The result of a ``file-step`` in plain words, one line each, as the uninstaller shows it."""

    if not ok and error:
        return [error]
    return [line for line in str(data.get("message") or "").splitlines() if line.strip()] or [f"{action}: done."]


def run_step(step: dict[str, Any], *, budget: safe_write.StepBudget | None = None,
             pause: Callable[[float], None] | None = None) -> dict[str, Any]:
    """Carry out one step. Each kind is a shared ``safe_write`` call; nothing here touches a file itself."""

    kind = str(step.get("op") or "")
    budget = budget or safe_write.StepBudget()
    if kind == "remove":
        safe_write.remove(Path(str(step["path"])), pause=pause, budget=budget)
    elif kind == "remove_tree":
        safe_write.remove_disposable_tree(Path(str(step["path"])), within=Path(str(step["within"])), pause=pause,
                                          budget=budget)
    elif kind == "move":
        safe_write.move(Path(str(step["from"])), Path(str(step["to"])), pause=pause, budget=budget)
    elif kind == "rename_into_place":
        safe_write.rename_into_place(Path(str(step["from"])), Path(str(step["to"])), pause=pause, budget=budget)
    elif kind == "place_checked":
        safe_write.place_checked(Path(str(step["from"])), Path(str(step["to"])), str(step["sha256"]),
                                 replace=bool(step.get("replace")), pause=pause, budget=budget)
    else:
        raise ValueError(f"Unknown file step {kind!r}; known steps are {', '.join(STEP_KINDS)}.")
    return {"op": kind, "ok": True}


def run_steps(steps: list[dict[str, Any]], *, pause: Callable[[float], None] | None = None) -> list[dict[str, Any]]:
    """Carry out ``steps`` in order, each with its own budget; the first that fails stops the rest."""

    return [run_step(step, pause=pause) for step in steps]


def holder_data(exc: safe_write.FileInUse) -> list[dict[str, Any]]:
    return [{"pid": holder.pid, "name": holder.name, "kind": holder.kind, "service": holder.service}
            for holder in exc.holders]
