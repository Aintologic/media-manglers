"""Every readiness row that needs setup offers a way to fix it (Wave I-C, issue #3).

The rows come from the real readiness code, in every situation it can find: nothing installed (a run from the
source), a packaged copy whose own tools were damaged or removed, models missing, damaged or unknown, speech
recognition not set up or no longer loading, yt-dlp and Deno missing or old, and the rows shown before the first
check. For each row that says "Needs setup" (or "Update recommended"), the buttons ``dependencies.row_buttons`` gives
it must start with a fix (Download, Update, Set up, Repair, Approve download, Install guide or Update guide), and
Choose path is never the only one.
"""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "tests"))

from media_manglers.core.user_folders import WORKBENCH_LOCALAPPDATA_ENV  # noqa: E402
from media_manglers_workbench import dependencies, resources  # noqa: E402
from media_manglers_workbench.dependencies import (  # noqa: E402
    FIX_LABELS,
    OPEN_PAGE,
    row_buttons,
    run_dependency_preflight,
)
from media_manglers_workbench.resources import DependencyStatus, RuntimeResources  # noqa: E402
from media_manglers_workbench.tool_sources import ToolLookup  # noqa: E402
from test_workbench_dependencies import FakeDependencyRunner, _payload  # noqa: E402

CHECKED = "2026-12-02T12:00:00+00:00"
# Rows whose "not there" state is not a setup problem: CUDA is optional, CPU fallback follows Whisper and PyTorch,
# and VLC is needed only for one player choice. They still never offer Choose path alone.
NEVER_NEEDS_SETUP = {"cuda", "cpu_fallback", "vlc"}


class WebToolRunner(FakeDependencyRunner):
    """The usual stand-in, which also answers for yt-dlp and Deno with the versions a test gives."""

    def __init__(self, payloads, *, ytdlp: str = "2026.11.23", deno: str = "deno 2.9.8 (stable)",
                 model_state: str | None = None) -> None:
        super().__init__(payloads, model_state=model_state)
        self.ytdlp, self.deno = ytdlp, deno

    def __call__(self, argv, timeout, env):
        name = Path(argv[0]).name.casefold()
        if name.startswith("deno"):
            return subprocess.CompletedProcess(argv, 0, self.deno + "\n", "")
        if name.startswith("yt-dlp"):
            return subprocess.CompletedProcess(argv, 0, self.ytdlp + "\n", "")
        return super().__call__(argv, timeout, env)


class RowButtonWalk(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="row-buttons-")
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        patcher = mock.patch.dict(os.environ, {WORKBENCH_LOCALAPPDATA_ENV: str(self.root / "local")})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.python = self._exe("python/python.exe")
        self.walked: list[DependencyStatus] = []

    def _exe(self, relative: str) -> str:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"MZ")
        return str(path.resolve())

    def _resources(self, **values) -> RuntimeResources:
        base = dict(app_root=REPO_ROOT, script_path=REPO_ROOT / "Video Mangler.ps1",
                    backend_source_root=REPO_ROOT / "src", icon_path=None, powershell_exe=self._exe("ps/powershell.exe"),
                    python_exe=self.python, ffmpeg_exe=self._exe("ff/ffmpeg.exe"), ffprobe_exe=self._exe("ff/ffprobe.exe"),
                    packaged=False, ytdlp_exe=self._exe("web/yt-dlp.exe"), deno_exe=self._exe("web/deno.exe"))
        base.update(values)
        return RuntimeResources(**base)

    def _walk(self, found: RuntimeResources, runner, *, candidates: list[str] | None = None, **options) -> dict:
        result = run_dependency_preflight(found, selected_model="medium", runner=runner, checked_at=CHECKED,
                                          python_candidates=[self.python] if candidates is None else candidates,
                                          vlc_finder=lambda _chosen: "", **options)
        self.walked.extend(result.dependencies)
        return {row.key: row for row in result.dependencies}

    def _assert_every_row_has_a_way_out(self) -> None:
        for row in self.walked:
            buttons = row_buttons(row)
            labels = [label for label, _kind in buttons]
            # A row that is ready may offer Choose path alone (to use another copy); one that is not never does.
            if row.display_status != "Needs setup" and row.status != "update_recommended":
                continue
            with self.subTest(key=row.key, status=row.status, buttons=labels):
                self.assertTrue(buttons, "a row that needs setup always has a button")
                self.assertNotEqual(set(labels), {"Choose path"}, "Choose path is never the only button")
                self.assertIn(labels[0], FIX_LABELS, "the way out comes first")
                if buttons[0][1] == OPEN_PAGE:
                    self.assertEqual(labels[0], "Download")

    # The situations -------------------------------------------------------------------------------------------

    def test_nothing_installed_in_a_run_from_the_source(self) -> None:
        found = self._resources(script_path=None, backend_source_root=None, powershell_exe="", python_exe="",
                                ffmpeg_exe="", ffprobe_exe="", ytdlp_exe="", deno_exe="")
        rows = self._walk(found, WebToolRunner({}), candidates=[])
        for key in ("backend_sidecar", "powershell", "python", "python_helper", "ffmpeg", "ffprobe", "ytdlp", "deno",
                    "whisper", "torch"):
            self.assertEqual(rows[key].display_status, "Needs setup", key)
        self.assertEqual(row_buttons(rows["python"]), [("Download", OPEN_PAGE), ("Choose path", "choose_python")])
        self.assertEqual(row_buttons(rows["ffmpeg"]), [("Download", OPEN_PAGE), ("Choose path", "choose_ffmpeg")])
        self.assertEqual(row_buttons(rows["ytdlp"]), [("Download", "download_tool"), ("Choose path", "choose_ytdlp")])
        self.assertEqual(row_buttons(rows["deno"]), [("Download", "download_tool"), ("Choose path", "choose_deno")])
        self.assertEqual(row_buttons(rows["powershell"])[0][0], "Install guide")
        self.assertEqual(row_buttons(rows["backend_sidecar"])[0], ("Repair", "repair_app"))
        self._assert_every_row_has_a_way_out()

    def test_a_packaged_copy_whose_own_tools_are_damaged_offers_repair(self) -> None:
        runtime = self.root / "app" / "runtime"
        runtime.mkdir(parents=True)  # the program folder is there, its own Python and FFmpeg are not
        found = self._resources(python_exe="", ffmpeg_exe="", ffprobe_exe="", bundled_dir=str(runtime), packaged=True)
        rows = self._walk(found, WebToolRunner({}), candidates=[])
        for key in ("python", "ffmpeg", "ffprobe"):
            self.assertEqual(row_buttons(rows[key]), [("Repair", "repair_app"), ("Choose path", f"choose_{key}")], key)
        self._assert_every_row_has_a_way_out()

    def test_python_without_whisper_or_pytorch(self) -> None:
        payload = _payload(whisper_import_ok=False, torch_import_ok=False, cuda_available=False, error="no whisper")
        self._walk(self._resources(), WebToolRunner({self.python: payload}))
        self._assert_every_row_has_a_way_out()

    def test_models_missing_damaged_or_unknown(self) -> None:
        for state in ("missing", "damaged", "unknown"):
            rows = self._walk(self._resources(), WebToolRunner({self.python: _payload()}, model_state=state))
            model = rows["whisper_model"]
            self.assertEqual(model.display_status, "Needs setup", state)
        self._assert_every_row_has_a_way_out()

    def test_old_web_tools_offer_update_and_a_chosen_one_an_update_guide(self) -> None:
        rows = self._walk(self._resources(), WebToolRunner({self.python: _payload()}, ytdlp="2026.01.02",
                                                           deno="deno 2.1.0 (stable)"))
        self.assertEqual(row_buttons(rows["ytdlp"])[0], ("Update", "download_tool"))
        self.assertEqual(row_buttons(rows["deno"])[0], ("Update", "download_tool"))
        chosen = self._resources().ytdlp_exe
        rows = self._walk(self._resources(), WebToolRunner({self.python: _payload()}, ytdlp="2026.01.02"),
                          configured_ytdlp=chosen)
        self.assertEqual(row_buttons(rows["ytdlp"]), [("Update guide", "install_guide"), ("Download", OPEN_PAGE)])
        self._assert_every_row_has_a_way_out()

    def test_speech_recognition_not_set_up_or_no_longer_loading(self) -> None:
        lock = types.SimpleNamespace(set_id="test", total_bytes=196_521_225)
        rows = [dependencies._speech_row(lock=lock, ready=ready, uses_ours=True, selected_path=self.python,  # noqa: SLF001
                                         kept_note="", checked_at=CHECKED, loads=False) for ready in (False, True)]
        self.walked.extend(rows)
        self.assertEqual({row_buttons(row)[0] for row in rows}, {("Set up", "speech_setup")})
        self._assert_every_row_has_a_way_out()

    def test_the_rows_shown_before_the_first_check(self) -> None:
        with mock.patch.object(resources, "find_tool", return_value=ToolLookup("", "", "")):
            found = resources.discover_runtime_resources({})
        self.walked.extend(found.dependencies)
        self._assert_every_row_has_a_way_out()

    def test_every_kind_of_row_was_walked_while_it_needed_setup(self) -> None:
        # The walk above covers every row the readiness check makes, so a new row cannot slip past this rule.
        for method in (self.test_nothing_installed_in_a_run_from_the_source,
                       self.test_python_without_whisper_or_pytorch, self.test_models_missing_damaged_or_unknown,
                       self.test_speech_recognition_not_set_up_or_no_longer_loading):
            method()
        made = {row.key for row in self.walked}
        needing = {row.key for row in self.walked if row.display_status == "Needs setup"}
        self.assertEqual(made - needing - NEVER_NEEDS_SETUP, set(), "every row was seen needing setup")


if __name__ == "__main__":
    unittest.main()
