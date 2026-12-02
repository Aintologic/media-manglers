"""Built-in web video (Wave I-C, issue #3): Media Manglers downloads yt-dlp and Deno itself.

Nothing here touches the network or the real add-ons folder: GitHub, the publishers' checksum files and the
programs are served by a stand-in opener, the downloaded program is "started" by a stand-in, and the local app
data override moves the tools folder into a temporary folder. The holds are real: a separate program
(``tests/outside_holder.py``) holds the old copy open the way an antivirus scan does.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock
import zipfile

from media_manglers.cli import main as cli_main
from media_manglers.contracts import CommandEnvelope, read_json_file, write_json_file
from media_manglers.core import downloads, safe_write, web_tools
from media_manglers.core.user_folders import WORKBENCH_LOCALAPPDATA_ENV
from media_manglers_workbench.dependencies import (
    DOWNLOAD_TOOL,
    UPDATE_GUIDE,
    UPDATE_TOOL,
    web_tool_rows,
)
from media_manglers_workbench.resources import RuntimeResources
from media_manglers_workbench.tool_sources import FOUND_CHOSEN, FOUND_DOWNLOADED, find_tool
from tests.outside_holder import OutsideHolder

WINDOWS = os.name == "nt"
YTDLP_BODY = b"MZ the official yt-dlp program, release 2026.11.23\n" * 400
YTDLP_OLD = b"MZ an older yt-dlp that works\n" * 300


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _deno_zip(program: bytes, extra: dict[str, bytes] | None = None) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("deno.exe", program)
        for name, data in (extra or {}).items():
            archive.writestr(name, data)
    return buffer.getvalue()


class FakeGitHub:
    """GitHub's release list, the publisher's checksum file and the program, for one tool at a time."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.calls: list[str] = []

    def release(self, tool: web_tools.WebTool, tag: str, body: bytes, *, published: str | None = None,
                digest: str | None = None, sums_text: str | None = None, host: str = "https://github.com") -> str:
        base = f"{host}/{tool.repo}/releases/download/{tag}/"
        asset_url, sums_url = base + tool.asset, base + tool.sums
        published = _sha(body) if published is None else published
        if sums_text is None:
            sums_text = (f"{'0' * 64}  some-other-file.zip\n{published}  {tool.asset}\n" if tool.key == "ytdlp" else
                         f"\r\nAlgorithm : SHA256\r\nHash      : {published.upper()}\r\n"
                         f"Path      : C:\\a\\deno\\deno\\target\\release\\{tool.asset}\r\n\r\n")
        assets = [{"name": tool.asset, "browser_download_url": asset_url, "size": len(body),
                   **({"digest": f"sha256:{digest}"} if digest else {})},
                  {"name": tool.sums, "browser_download_url": sums_url, "size": len(sums_text)}]
        self.files[f"https://api.github.com/repos/{tool.repo}/releases/latest"] = json.dumps(
            {"tag_name": tag, "assets": assets}).encode("utf-8")
        self.files[asset_url] = body
        self.files[sums_url] = sums_text.encode("utf-8")
        return asset_url

    def __call__(self, url: str, _timeout: float):
        self.calls.append(url)
        if url not in self.files:
            raise downloads.DownloadFailed(f"not served in this test: {url}")
        body = self.files[url]

        class Response(io.BytesIO):
            headers = {"Content-Length": str(len(body))}

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                self.close()

        return Response(body)


class FakeStarter:
    """Stands in for starting the downloaded program once: it answers ``--version`` as that program would."""

    def __init__(self, answers: dict[str, tuple[int, str]] | None = None) -> None:
        self.answers = answers or {"yt-dlp.exe": (0, "2026.11.23\n"),
                                   "deno.exe": (0, "deno 2.9.8 (stable, release, x86_64-pc-windows-msvc)\nv8 14.1\n")}
        self.started: list[str] = []

    def __call__(self, argv: list[str], _timeout: int) -> subprocess.CompletedProcess[str]:
        self.started.append(argv[0])
        code, text = self.answers[Path(argv[0]).name]
        return subprocess.CompletedProcess(argv, code, stdout=text, stderr="")


class _Base(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="web-tools-")
        self.addCleanup(self.temp.cleanup)
        patcher = mock.patch.dict(os.environ, {WORKBENCH_LOCALAPPDATA_ENV: self.temp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.github = FakeGitHub()
        self.starter = FakeStarter()
        self.ytdlp, self.deno = web_tools.TOOLS["ytdlp"], web_tools.TOOLS["deno"]

    def _install(self, key: str = "ytdlp", **kwargs):
        return web_tools.install_tool(key, opener=self.github, starter=self.starter, **kwargs)

    def _old_copy(self, data: bytes = YTDLP_OLD, key: str = "ytdlp") -> Path:
        """A working copy put in place by an earlier download, with its record."""

        target = web_tools.tool_path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        marker = {key: {"version": "2026.06.01", "tag": "2026.06.01", "sha256": _sha(data),
                        "asset": web_tools.TOOLS[key].asset, "asset_sha256": _sha(data)}}
        (web_tools.tools_folder() / web_tools.MARKER_FILE).write_text(json.dumps(marker), encoding="utf-8")
        return target

    def _assert_old_copy_kept(self, target: Path, data: bytes = YTDLP_OLD) -> None:
        self.assertEqual(target.read_bytes(), data, "the working copy is exactly as it was")
        self.assertEqual(web_tools.read_marker()["ytdlp"]["version"], "2026.06.01", "its record is unchanged")
        self.assertEqual(list(web_tools.tools_folder().glob("*.partial")), [])


class ChecksumFileTests(unittest.TestCase):
    def test_yt_dlps_gnu_layout_gives_the_line_for_its_program_only(self) -> None:
        text = f"{'a' * 64}  yt-dlp_linux\n{'B' * 64} *yt-dlp.exe\n{'c' * 64}  yt-dlp_macos\n"
        self.assertEqual(web_tools.parse_checksum(text, "yt-dlp.exe"), "b" * 64)
        self.assertEqual(web_tools.parse_checksum(text, "deno.zip"), "")

    def test_denos_powershell_layout_is_read_and_must_name_the_same_file(self) -> None:
        text = f"\r\nAlgorithm : SHA256\r\nHash      : {'D' * 64}\r\nPath      : C:\\a\\x\\deno-x86_64-pc-windows-msvc.zip\r\n"
        self.assertEqual(web_tools.parse_checksum(text, "deno-x86_64-pc-windows-msvc.zip"), "d" * 64)
        self.assertEqual(web_tools.parse_checksum(text, "deno-aarch64-pc-windows-msvc.zip"), "")

    def test_versions_are_read_the_way_each_program_says_them(self) -> None:
        self.assertEqual(web_tools.deno_version("deno 2.9.8 (stable, release, x86_64-pc-windows-msvc)"), (2, 9, 8))
        self.assertIsNone(web_tools.deno_version("v8 14.1"))
        self.assertEqual(web_tools.ytdlp_release_date("2026.11.23").date().isoformat(), "2026-11-23")
        self.assertIsNone(web_tools.ytdlp_release_date("nightly"))


class FreshDownloadTests(_Base):
    def test_a_fresh_download_puts_the_checked_program_in_its_own_tools_folder(self) -> None:
        self.github.release(self.ytdlp, "2026.11.23", YTDLP_BODY, digest=_sha(YTDLP_BODY))
        result = self._install()
        target = web_tools.tool_path("ytdlp")
        self.assertEqual(target, Path(self.temp.name) / "MediaManglers" / "addons" / "tools" / "yt-dlp.exe")
        self.assertEqual(target.read_bytes(), YTDLP_BODY)
        self.assertFalse(result["already_newest"])
        self.assertEqual(result["version"], "2026.11.23")
        record = web_tools.read_marker()["ytdlp"]
        self.assertEqual((record["tag"], record["asset_sha256"], record["sha256"]),
                         ("2026.11.23", _sha(YTDLP_BODY), _sha(YTDLP_BODY)))
        self.assertTrue(record["source"].startswith("https://github.com/yt-dlp/yt-dlp/releases/download/"))
        self.assertIn("GPLv3+", record["licence"])
        self.assertFalse((web_tools.tools_folder() / web_tools.DOWNLOADS_FOLDER).exists(), "nothing is left staged")
        self.assertEqual(len(self.starter.started), 1, "the new program was started once before it was put in place")
        self.assertNotEqual(Path(self.starter.started[0]), target, "and it was started where it was downloaded")

    def test_the_newest_copy_already_in_place_is_not_downloaded_again(self) -> None:
        asset_url = self.github.release(self.ytdlp, "2026.11.23", YTDLP_BODY)
        self._install()
        self.github.calls.clear()
        result = self._install()
        self.assertTrue(result["already_newest"])
        self.assertNotIn(asset_url, self.github.calls)

    def test_only_deno_exe_is_taken_out_of_denos_zip(self) -> None:
        program = b"MZ deno program\n" * 500
        self.github.release(self.deno, "v2.9.8", _deno_zip(program, {"../escape.exe": b"x", "readme.txt": b"y"}))
        result = self._install("deno")
        self.assertEqual(web_tools.tool_path("deno").read_bytes(), program)
        self.assertEqual(result["version"], "2.9.8")
        self.assertEqual(sorted(path.name for path in web_tools.tools_folder().iterdir()),
                         ["deno.exe", web_tools.MARKER_FILE])
        self.assertFalse((Path(self.temp.name) / "MediaManglers" / "addons" / "escape.exe").exists())

    def test_nothing_is_put_on_path_or_anywhere_outside_the_tools_folder(self) -> None:
        self.github.release(self.ytdlp, "2026.11.23", YTDLP_BODY)
        before = os.environ.get("PATH")
        self._install()
        self.assertEqual(os.environ.get("PATH"), before)
        written = sorted(path.relative_to(self.temp.name).as_posix() for path in Path(self.temp.name).rglob("*")
                         if path.is_file())
        self.assertEqual(written, ["MediaManglers/addons/tools/web-tools.json", "MediaManglers/addons/tools/yt-dlp.exe"])


class RefusedDownloadTests(_Base):
    def test_a_program_that_does_not_match_its_published_checksum_is_refused_and_the_old_copy_kept(self) -> None:
        target = self._old_copy()
        self.github.release(self.ytdlp, "2026.11.23", YTDLP_BODY, published=_sha(b"what the publisher published"))
        with self.assertRaises(OSError) as caught:
            self._install()
        self.assertIsInstance(caught.exception, safe_write.DownloadNotChecked)
        self.assertIn("did not match its published checksum", str(caught.exception))
        self._assert_old_copy_kept(target)
        self.assertEqual(self.starter.started, [], "a program that does not match is never started")

    def test_github_and_the_publisher_disagreeing_about_the_checksum_downloads_nothing(self) -> None:
        asset_url = self.github.release(self.ytdlp, "2026.11.23", YTDLP_BODY, digest="e" * 64)
        with self.assertRaises(web_tools.WebToolRefused):
            self._install()
        self.assertNotIn(asset_url, self.github.calls)

    def test_a_checksum_file_that_does_not_name_the_program_downloads_nothing(self) -> None:
        asset_url = self.github.release(self.ytdlp, "2026.11.23", YTDLP_BODY, sums_text=f"{'a' * 64}  yt-dlp_linux\n")
        with self.assertRaises(web_tools.WebToolRefused):
            self._install()
        self.assertNotIn(asset_url, self.github.calls)

    def test_a_release_file_from_anywhere_but_the_publishers_own_release_is_refused(self) -> None:
        asset_url = self.github.release(self.ytdlp, "2026.11.23", YTDLP_BODY, host="https://example.invalid")
        with self.assertRaises(web_tools.WebToolRefused):
            self._install()
        self.assertNotIn(asset_url, self.github.calls)

    def test_a_download_that_does_not_start_is_never_put_in_place(self) -> None:
        target = self._old_copy()
        self.github.release(self.ytdlp, "2026.11.23", YTDLP_BODY)
        self.starter.answers["yt-dlp.exe"] = (1, "")
        with self.assertRaises(web_tools.WebToolRefused) as caught:
            self._install()
        self.assertIn("did not start", str(caught.exception))
        self._assert_old_copy_kept(target)

    def test_a_deno_older_than_yt_dlp_needs_is_never_put_in_place(self) -> None:
        self.github.release(self.deno, "v2.2.0", _deno_zip(b"MZ old deno"))
        self.starter.answers["deno.exe"] = (0, "deno 2.2.0 (stable)\n")
        with self.assertRaises(web_tools.WebToolRefused):
            self._install("deno")
        self.assertFalse(web_tools.tool_path("deno").exists())

    def test_one_tool_failing_never_stops_the_other(self) -> None:
        self.github.release(self.ytdlp, "2026.11.23", YTDLP_BODY, published="0" * 64)
        self.github.release(self.deno, "v2.9.8", _deno_zip(b"MZ deno"))
        results = web_tools.install(["deno", "ytdlp"], opener=self.github, starter=self.starter)
        self.assertEqual(list(results), ["ytdlp", "deno"], "always in the same order")
        self.assertFalse(results["ytdlp"]["ok"])
        self.assertIn("did not match", results["ytdlp"]["error"])
        self.assertTrue(results["deno"]["ok"])


@unittest.skipUnless(WINDOWS, "Windows refuses to replace a file another program holds open")
class HeldUpdateTests(_Base):
    def test_an_update_waits_for_a_brief_antivirus_style_hold_on_the_old_copy_then_completes(self) -> None:
        target = self._old_copy()
        self.github.release(self.ytdlp, "2026.11.23", YTDLP_BODY)
        with OutsideHolder(target, seconds=1.5) as holder:
            result = self._install(budget=safe_write.StepBudget(per_file=10, per_step=30))
            holder.wait_released()
        self.assertTrue(result["replaced"])
        self.assertEqual(target.read_bytes(), YTDLP_BODY)
        self.assertEqual(web_tools.read_marker()["ytdlp"]["tag"], "2026.11.23")

    def test_an_update_held_past_its_time_keeps_the_old_copy_and_says_who_holds_it(self) -> None:
        target = self._old_copy()
        self.github.release(self.ytdlp, "2026.11.23", YTDLP_BODY)
        with OutsideHolder(target, forever=True):
            with self.assertRaises(safe_write.FileInUse) as caught:
                self._install(budget=safe_write.StepBudget(per_file=1.0, per_step=2.0))
        self._assert_old_copy_kept(target)
        self.assertIn("yt-dlp.exe", str(caught.exception))
        self.assertTrue(caught.exception.holders, "the program holding it is named")
        self.assertTrue(all(holder.kind != "app" for holder in caught.exception.holders))

    def test_a_held_update_through_the_setup_says_so_and_names_the_holder(self) -> None:
        target = self._old_copy()
        self.github.release(self.ytdlp, "2026.11.23", YTDLP_BODY)
        with OutsideHolder(target, forever=True), \
                mock.patch.object(safe_write, "StepBudget", lambda: _ShortBudget()):
            results = web_tools.install(["ytdlp"], opener=self.github, starter=self.starter)
        self.assertFalse(results["ytdlp"]["ok"])
        self.assertTrue(results["ytdlp"]["holders"])
        self._assert_old_copy_kept(target)


class _ShortBudget(safe_write.StepBudget):
    def __init__(self) -> None:
        super().__init__(per_file=1.0, per_step=2.0)


class HelperCommandTests(_Base):
    """``Video Mangler.ps1`` asks the ``web-tools-folder`` helper command where Media Manglers' own yt-dlp and Deno
    are, so the add-ons path keeps its one source. The command is run through the helper's own entry point."""

    def _ask(self) -> tuple[int, dict]:
        request = Path(self.temp.name) / "web-tools-folder.request.json"
        result = Path(self.temp.name) / "web-tools-folder.result.json"
        write_json_file(request, CommandEnvelope(payload={}).to_dict())
        code = cli_main(["web-tools-folder", "--request-file", str(request), "--result-file", str(result)])
        return code, read_json_file(result)

    def test_before_any_download_it_names_the_tools_folder_and_no_program(self) -> None:
        code, result = self._ask()
        self.assertEqual(code, 0, result)
        self.assertEqual(Path(result["data"]["folder"]), web_tools.tools_folder())
        self.assertTrue(Path(result["data"]["folder"]).is_relative_to(Path(self.temp.name)),
                        "it follows the data override, so it never names the real add-ons folder here")
        self.assertEqual((result["data"]["ytdlp"], result["data"]["deno"]), ("", ""))
        self.assertFalse(web_tools.tools_folder().exists(), "asking creates nothing")

    def test_it_names_each_program_only_once_that_program_is_there(self) -> None:
        own = self._old_copy()
        code, result = self._ask()
        self.assertEqual(code, 0, result)
        self.assertEqual(Path(result["data"]["ytdlp"]), own)
        self.assertEqual(result["data"]["deno"], "", "Deno is not there yet")
        web_tools.tool_path("deno").write_bytes(b"MZ deno")
        self.assertEqual(Path(self._ask()[1]["data"]["deno"]), web_tools.tool_path("deno"))


class LookupOrderTests(unittest.TestCase):
    """The path the user chose, then Media Manglers' own copy, then PATH."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="web-tools-lookup-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.tools = root / "tools"
        self.tools.mkdir()
        self.own = self.tools / "yt-dlp.exe"
        self.own.write_bytes(b"own")
        self.chosen = root / "mine" / "yt-dlp.exe"
        self.chosen.parent.mkdir()
        self.chosen.write_bytes(b"chosen")
        self.on_path = str(root / "path" / "yt-dlp.exe")

    def _find(self, chosen: str = "", key: str = "ytdlp"):
        return find_tool(key, chosen, downloaded_dir=self.tools, which=lambda _name: self.on_path,
                         environ={}, expand=lambda _pattern: [])

    def test_the_path_the_user_chose_wins(self) -> None:
        found = self._find(str(self.chosen))
        self.assertEqual((found.path, found.found_by), (str(self.chosen), "chosen"))

    def test_without_a_choice_media_manglers_own_copy_comes_before_path(self) -> None:
        found = self._find()
        self.assertEqual((found.path, found.found_by), (str(self.own), "downloaded"))

    def test_a_chosen_path_that_is_gone_gives_way_and_says_so(self) -> None:
        found = self._find(str(self.chosen.parent / "gone.exe"))
        self.assertEqual(found.path, str(self.own))
        self.assertIn("Your chosen path is missing", found.note)

    def test_path_is_used_only_when_there_is_no_own_copy(self) -> None:
        self.own.unlink()
        self.assertEqual(self._find().found_by, "PATH")

    def test_deno_is_looked_up_the_same_way(self) -> None:
        (self.tools / "deno.exe").write_bytes(b"own deno")
        self.assertEqual(self._find(key="deno").path, str(self.tools / "deno.exe"))


class ReadinessRowTests(unittest.TestCase):
    """The yt-dlp and Deno rows: Download when missing, Update when old, and a chosen copy is never replaced."""

    CHECKED = "2026-12-02T12:00:00+00:00"

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="web-tools-rows-")
        self.addCleanup(self.temp.cleanup)
        patcher = mock.patch.dict(os.environ, {WORKBENCH_LOCALAPPDATA_ENV: self.temp.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.versions: dict[str, str] = {}

    def _program(self, path: Path, version: str) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"MZ")
        self.versions[str(path)] = version
        return str(path)

    def _runner(self, argv, _timeout, _env):
        return subprocess.CompletedProcess(argv, 0, stdout=self.versions[argv[0]] + "\n", stderr="")

    def _rows(self, *, ytdlp: str = "", deno: str = "", chosen_ytdlp: str = "", chosen_deno: str = ""):
        resources = RuntimeResources(app_root=Path(self.temp.name), script_path=None, backend_source_root=None,
                                     icon_path=None, powershell_exe="", python_exe="", ffmpeg_exe="",
                                     ffprobe_exe="", packaged=False, ytdlp_exe=ytdlp, deno_exe=deno)
        rows = web_tool_rows(resources, configured_ytdlp=chosen_ytdlp, configured_deno=chosen_deno,
                             runner=self._runner, timestamp=self.CHECKED)
        return {row.key: row for row in rows}

    def test_missing_tools_offer_download(self) -> None:
        rows = self._rows()
        for key in ("ytdlp", "deno"):
            self.assertEqual(rows[key].status, "needs_setup")
            self.assertEqual((rows[key].action_label, rows[key].action_kind),
                             (DOWNLOAD_TOOL["action_label"], DOWNLOAD_TOOL["action_kind"]))
            self.assertFalse(rows[key].required)
        self.assertIn("official GitHub release", rows["ytdlp"].detail)
        self.assertEqual(rows["deno"].name, "Deno (for YouTube)")

    def test_an_old_own_copy_offers_update_and_a_new_one_is_ready(self) -> None:
        own = self._program(web_tools.tool_path("ytdlp"), "2026.06.01")
        deno = self._program(web_tools.tool_path("deno"), "deno 2.9.8 (stable)")
        rows = self._rows(ytdlp=own, deno=deno)
        self.assertEqual(rows["ytdlp"].status, "update_recommended")
        self.assertEqual((rows["ytdlp"].action_label, rows["ytdlp"].action_kind),
                         (UPDATE_TOOL["action_label"], UPDATE_TOOL["action_kind"]))
        self.assertEqual(rows["ytdlp"].found_by, FOUND_DOWNLOADED)
        self.assertEqual((rows["deno"].status, rows["deno"].version), ("ready", "2.9.8"))
        self.versions[own] = "2026.11.23"
        self.assertEqual(self._rows(ytdlp=own, deno=deno)["ytdlp"].status, "ready")

    def test_an_old_copy_the_user_chose_is_never_replaced_only_explained(self) -> None:
        mine = self._program(Path(self.temp.name) / "mine" / "yt-dlp.exe", "2026.01.02")
        rows = self._rows(ytdlp=mine, chosen_ytdlp=mine)
        self.assertEqual(rows["ytdlp"].found_by, FOUND_CHOSEN)
        self.assertEqual((rows["ytdlp"].action_label, rows["ytdlp"].action_kind),
                         (UPDATE_GUIDE["action_label"], UPDATE_GUIDE["action_kind"]))
        self.assertIn("does not change it", rows["ytdlp"].detail)

    def test_a_deno_older_than_yt_dlp_needs_offers_update(self) -> None:
        deno = self._program(Path(self.temp.name) / "path" / "deno.exe", "deno 2.1.4 (stable)")
        row = self._rows(deno=deno)["deno"]
        self.assertEqual(row.status, "update_recommended")
        self.assertEqual(row.action_label, "Update")
        self.assertIn("2.3.0", row.detail)


REPO_ROOT = Path(__file__).resolve().parents[1]
_INVOKER_FUNCTIONS = ("Get-ToolSource", "Get-DownloadedToolPath", "Resolve-CommandOrPath", "Resolve-DenoPath",
                      "Resolve-YtDlpInvoker")


def _script_invoker(tools: Path, *, preferred: str = "yt-dlp", deno: str = "", path_dir: Path) -> dict[str, object]:
    """Run ``Video Mangler.ps1``'s own Resolve-YtDlpInvoker, with the tools folder the helper would name, nothing on
    PATH and no install folders, and return what it chose and whether it asked the helper."""

    names = ", ".join(f"'{name}'" for name in _INVOKER_FUNCTIONS)
    ps = f"""
$ErrorActionPreference = 'Stop'
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile('{REPO_ROOT / 'Video Mangler.ps1'}', [ref]$tokens, [ref]$errors)
$names = @({names})
$ast.FindAll({{ param($n) $n -is [System.Management.Automation.Language.FunctionDefinitionAst] -and $names -contains $n.Name }}, $true) |
    ForEach-Object {{ Invoke-Expression $_.Extent.Text }}
$script:asked = 0
function Write-Log {{ param($Message, $Level) }}
function Get-DownloadedToolsRoot {{ $script:asked++; return '{tools}' }}
function Get-ToolStandardLocations {{ param($Key) return @() }}
function Invoke-ExternalCapture {{ return [PSCustomObject]@{{ ExitCode = 1 }} }}
$env:PATH = '{path_dir}'
$invoker = Resolve-YtDlpInvoker -PreferredCommand '{preferred}' -PythonCommand 'no-python-here' -DenoPath '{deno}'
@{{ FilePath = $invoker.FilePath; Arguments = @($invoker.Arguments); Asked = $script:asked }} | ConvertTo-Json -Compress
"""
    harness = tools.parent / "invoker.ps1"
    harness.write_text(ps, encoding="utf-8")
    completed = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(harness)],
                               capture_output=True, text=True, check=False, timeout=120)
    if completed.returncode != 0:
        raise AssertionError(completed.stderr or completed.stdout)
    return json.loads(completed.stdout.strip().splitlines()[-1])


@unittest.skipUnless(WINDOWS, "runs the script's own PowerShell functions")
class ScriptInvokerTests(unittest.TestCase):
    """``Video Mangler.ps1`` uses the same order, and always points yt-dlp at the Deno it found."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="web-tools-script-")
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.tools, self.empty, self.mine = root / "tools", root / "empty-path", root / "mine"
        for folder in (self.tools, self.empty, self.mine):
            folder.mkdir()
        for folder in (self.tools, self.mine):
            (folder / "yt-dlp.exe").write_bytes(b"MZ")
            (folder / "deno.exe").write_bytes(b"MZ")

    def test_media_manglers_own_copies_are_used_and_yt_dlp_is_pointed_at_its_deno(self) -> None:
        found = _script_invoker(self.tools, path_dir=self.empty)
        self.assertEqual(Path(found["FilePath"]), self.tools / "yt-dlp.exe")
        self.assertEqual(found["Arguments"], ["--js-runtimes", f"deno:{self.tools / 'deno.exe'}"])

    def test_paths_the_workbench_passes_win_and_the_helper_is_not_asked(self) -> None:
        found = _script_invoker(self.tools, preferred=str(self.mine / "yt-dlp.exe"), deno=str(self.mine / "deno.exe"),
                                path_dir=self.empty)
        self.assertEqual(Path(found["FilePath"]), self.mine / "yt-dlp.exe")
        self.assertEqual(found["Arguments"], ["--js-runtimes", f"deno:{self.mine / 'deno.exe'}"])
        self.assertEqual(found["Asked"], 0)

    def test_without_any_deno_yt_dlp_gets_no_runtime_argument(self) -> None:
        (self.tools / "deno.exe").unlink()
        found = _script_invoker(self.tools, path_dir=self.empty)
        self.assertEqual(Path(found["FilePath"]), self.tools / "yt-dlp.exe")
        self.assertEqual(found["Arguments"], [])


class StartCheckTests(unittest.TestCase):
    """A YouTube address needs Deno before Start; other web addresses do not."""

    def test_youtube_addresses_are_recognised(self) -> None:
        from media_manglers_workbench.app import _is_youtube_url

        for url in ("https://www.youtube.com/watch?v=abc", "https://youtu.be/abc", "http://m.youtube.com/shorts/x",
                    "https://music.youtube.com/watch?v=1", "https://www.youtube-nocookie.com/embed/x"):
            self.assertTrue(_is_youtube_url(url), url)
        for url in ("https://vimeo.com/1", "https://notyoutube.com/watch", "https://youtube.com.example.org/x",
                    "C:\\videos\\youtube.com.mp4", ""):
            self.assertFalse(_is_youtube_url(url), url)


if __name__ == "__main__":
    unittest.main()
