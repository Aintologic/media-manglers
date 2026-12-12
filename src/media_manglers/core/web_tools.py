"""Built-in web video: yt-dlp and Deno, downloaded by Media Manglers itself (Wave I-C, issue #3).

What YouTube needs today, from yt-dlp's own README and its EJS wiki page (checked 2026-12-02): yt-dlp, whose official
Windows program (``yt-dlp.exe``) already carries the yt-dlp-ejs scripts, and an outside JavaScript runtime that runs
them. Deno is the runtime yt-dlp recommends and the only one it turns on by default; its minimum is 2.3.0.

Both come from their publishers' own GitHub releases, into ``tools_folder()`` (``addons_root()\\tools``, beside the
speech libraries the first-launch setup downloads). Nothing is put on PATH, and a copy of the operator's is never
touched. One tool at a time:

1. GitHub's release list names the newest release, the program's file and its size;
2. the publisher's own checksum file for that release (yt-dlp's ``SHA2-256SUMS``, Deno's ``<file>.sha256sum``) gives
   the SHA-256 the file must have. When GitHub states the file's checksum too, the two must agree;
3. the file comes through the one shared downloader (``downloads.download_file``: a ``.partial`` file, checked
   against that SHA-256, then renamed; every certificate checked through Windows) into ``tools_folder()\\downloads``.
   From Deno's ZIP only ``deno.exe`` is taken out;
4. the new program is started once (``--version``) from there, and only one that starts is put in place, replacing
   the copy before it in one step (``safe_write.place_checked``: a program holding the old copy is waited for by the
   clock and named at the deadline). A download that fails, does not match, does not start or cannot be put in place
   leaves the working copy exactly as it was.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any, Callable
import zipfile

from . import downloads, safe_write
from .user_folders import addons_root

TOOLS_FOLDER = "tools"
DOWNLOADS_FOLDER = "downloads"
MARKER_FILE = "web-tools.json"
# The most a release list or a checksum file may be; anything larger is not what GitHub or the publisher sends.
_LIST_LIMIT = 4 * 1024 * 1024
_SUMS_LIMIT = 256 * 1024
# How long a just-downloaded program may take to say its version (yt-dlp unpacks itself the first time it starts).
START_SECONDS = 180
# Deno's own minimum for yt-dlp (yt-dlp's EJS wiki page).
DENO_MINIMUM = (2, 3, 0)
# How old a yt-dlp may be before its row says Update (unchanged from the readiness check's earlier rule).
YTDLP_STALE_DAYS = 90


# When YouTube refuses a download from this network, yt-dlp says "Sign in to confirm you're not a bot" and points to
# command-line options for signing in, which Media Manglers does not offer. Matched on plain letters only: the
# apostrophe may arrive curly, or changed by a console's code page, on its way through the scripts. The scripts'
# own failure line carries the plain words below instead (with Debug details off, yt-dlp's words never reach the
# Workbench), so those words count too.
_BOT_CHECK = re.compile(
    r"confirm\s+you.{0,3}re\s+not\s+a\s+bot|YouTube\s+blocked\s+the\s+download\s+from\s+this\s+network",
    re.IGNORECASE,
)
DOWNLOAD_BLOCKED_TEXT = (
    "YouTube blocked the download from this network: it asked to confirm that you are not a bot, and Media Manglers "
    "cannot sign in to YouTube. Download the video yourself, then choose the downloaded file as the source instead "
    "of the web address."
)


def download_blocked_text(text: str) -> str:
    """The plain-English reason when ``text`` (what yt-dlp printed, or a script's failure line that already says it)
    says YouTube refused the download from this network; "" for any other failure. The scripts keep the same words
    in ``Get-WebDownloadBlockedText``."""

    return DOWNLOAD_BLOCKED_TEXT if _BOT_CHECK.search(str(text or "")) else ""


class WebToolRefused(RuntimeError):
    """A web tool was not downloaded or put in place, for a reason trying again at once does not change. The copy
    already there (if any) was left exactly as it was."""


@dataclass(frozen=True, slots=True)
class WebTool:
    key: str
    name: str
    repo: str
    # The release file, and the publisher's checksum file for the same release.
    asset: str
    sums: str
    # The program's file name in tools_folder(); for a ZIP, also the one file taken out of it.
    exe: str
    member: str = ""
    # About how much one download is, for the first-launch question before anything is asked of GitHub.
    estimate_bytes: int = 0
    licence: str = ""


TOOLS: dict[str, WebTool] = {
    "ytdlp": WebTool("ytdlp", "yt-dlp", "yt-dlp/yt-dlp", "yt-dlp.exe", "SHA2-256SUMS", "yt-dlp.exe",
                     estimate_bytes=24_000_000,
                     licence="The Unlicense (yt-dlp's code); the Windows program includes GPLv3+ parts, so the "
                             "program as a whole is GPLv3+"),
    "deno": WebTool("deno", "Deno", "denoland/deno", "deno-x86_64-pc-windows-msvc.zip",
                    "deno-x86_64-pc-windows-msvc.zip.sha256sum", "deno.exe", member="deno.exe",
                    estimate_bytes=43_000_000, licence="MIT"),
}
# The order a download runs in, and the order the rows and the question name them.
ORDER = ("ytdlp", "deno")


def tools_folder() -> Path:
    """Media Manglers' own folder for the programs it downloads: the ``tools`` folder in ``addons_root()``. It follows
    ``addons_root()`` and its test override, so a test never touches the real one."""

    return addons_root() / TOOLS_FOLDER


def folder_from_request(_payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """For the scripts (the ``web-tools-folder`` helper command): where Media Manglers' own downloaded programs are,
    so the add-ons path keeps its one source. Each tool's path is "" while it is not there."""

    return {"folder": str(tools_folder()),
            **{key: str(tool_path(key)) if tool_path(key).is_file() else "" for key in ORDER}}


def tool_path(key: str) -> Path:
    return tools_folder() / TOOLS[key].exe


def estimate_bytes(keys: list[str] | tuple[str, ...]) -> int:
    return sum(TOOLS[key].estimate_bytes for key in keys if key in TOOLS)


def names(keys: list[str] | tuple[str, ...]) -> str:
    found = [TOOLS[key].name for key in ORDER if key in keys]
    return found[0] if len(found) == 1 else ", ".join(found[:-1]) + " and " + found[-1] if found else ""


# What a copy is -----------------------------------------------------------------------------------------------


def read_marker() -> dict[str, Any]:
    """What was recorded when each tool was put in place: {key: {version, tag, sha256, ...}}."""

    try:
        data = json.loads((tools_folder() / MARKER_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def ytdlp_release_date(version: str) -> datetime | None:
    """yt-dlp's version is its release date (``2026.11.23``, or with a build number after it)."""

    match = re.match(r"^\s*(\d{4})\.(\d{1,2})\.(\d{1,2})", str(version or ""))
    if not match:
        return None
    try:
        return datetime(int(match.group(1)), int(match.group(2)), int(match.group(3)), tzinfo=timezone.utc)
    except ValueError:
        return None


def deno_version(text: str) -> tuple[int, int, int] | None:
    """``deno 2.9.8 (stable, release, x86_64-pc-windows-msvc)`` gives (2, 9, 8)."""

    match = re.search(r"\bdeno\s+(\d+)\.(\d+)\.(\d+)", str(text or ""), re.IGNORECASE)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3))) if match else None


def parse_checksum(text: str, asset: str) -> str:
    """The SHA-256 a publisher's checksum file gives for ``asset``; "" when it gives none.

    Two layouts are read: GNU's ``<hex>  <name>`` (or ``<hex> *<name>``) one file per line, as yt-dlp publishes, and
    PowerShell's ``Algorithm : SHA256`` / ``Hash : <HEX>`` / ``Path : ...\\<name>``, as Deno publishes for Windows.
    """

    lines = str(text or "").splitlines()
    for line in lines:
        match = re.match(r"^\s*([0-9A-Fa-f]{64})\s+\*?(.+?)\s*$", line)
        if match and match.group(2).replace("\\", "/").rsplit("/", 1)[-1] == asset:
            return match.group(1).casefold()
    fields: dict[str, str] = {}
    for line in lines:
        key, sep, value = line.partition(":")
        if sep:
            fields[key.strip().casefold()] = value.strip()
    path = fields.get("path", "").replace("\\", "/").rsplit("/", 1)[-1]
    if (fields.get("algorithm", "").casefold() in {"sha256", "sha-256"} and re.fullmatch(r"[0-9A-Fa-f]{64}", fields.get(
            "hash", "")) and (not path or path == asset)):
        return fields["hash"].casefold()
    return ""


# Asking GitHub ------------------------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Release:
    tag: str
    url: str
    size: int
    sums_url: str
    digest: str = ""


def _read(url: str, opener: downloads.Opener, limit: int, name: str) -> bytes:
    try:
        with opener(url, downloads.TIMEOUT_SECONDS) as response:
            data = response.read(limit + 1)
    except downloads.DownloadFailed:
        raise
    except Exception as exc:  # noqa: BLE001 - every failure is said in plain words
        raise downloads._plain_failure(exc, url, name) from exc  # noqa: SLF001 - the shared downloader's words
    if len(data) > limit:
        raise WebToolRefused(f"{name} was larger than expected, so it was not used. Nothing was changed.")
    return data


def latest_release(tool: WebTool, opener: downloads.Opener = downloads.open_url) -> Release:
    """The newest release of ``tool`` on GitHub: its tag, the program file's address and size, and the address of
    the publisher's checksum file for the same release. Only files from the publisher's own release are accepted."""

    listing = _read(f"https://api.github.com/repos/{tool.repo}/releases/latest", opener, _LIST_LIMIT,
                    f"The list of {tool.name} releases")
    try:
        data = json.loads(listing.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise WebToolRefused(f"GitHub's list of {tool.name} releases could not be read, so nothing was downloaded. "
                             "Try again later.") from exc
    tag = str(data.get("tag_name") or "") if isinstance(data, dict) else ""
    assets = {str(item.get("name") or ""): item for item in (data.get("assets") or [] if tag else [])
              if isinstance(item, dict)}
    prefix = f"https://github.com/{tool.repo}/releases/download/"
    wanted = assets.get(tool.asset) or {}
    sums = assets.get(tool.sums) or {}
    url, sums_url = str(wanted.get("browser_download_url") or ""), str(sums.get("browser_download_url") or "")
    if not tag or not url.startswith(prefix) or not sums_url.startswith(prefix):
        raise WebToolRefused(f"The newest {tool.name} release on GitHub ({tag or 'unnamed'}) does not have "
                             f"{tool.asset} and its checksum file {tool.sums}, so nothing was downloaded. Try again "
                             "later.")
    digest = str(wanted.get("digest") or "")
    return Release(tag=tag, url=url, size=int(wanted.get("size") or 0), sums_url=sums_url,
                   digest=digest.split(":", 1)[1].casefold() if digest.casefold().startswith("sha256:") else "")


def published_checksum(tool: WebTool, release: Release, opener: downloads.Opener = downloads.open_url) -> str:
    text = _read(release.sums_url, opener, _SUMS_LIMIT, f"{tool.name}'s checksum file").decode("utf-8", "replace")
    found = parse_checksum(text, tool.asset)
    if not found:
        raise WebToolRefused(f"{tool.name}'s own checksum file ({tool.sums}, release {release.tag}) gives no "
                             f"checksum for {tool.asset}, so nothing was downloaded. Nothing was changed.")
    if release.digest and release.digest != found:
        raise WebToolRefused(f"GitHub and {tool.name}'s own checksum file give different checksums for {tool.asset} "
                             f"(release {release.tag}), so nothing was downloaded. Nothing was changed.")
    return found


# Starting a program once ------------------------------------------------------------------------------------------


Starter = Callable[[list[str], int], "subprocess.CompletedProcess[str]"]


def start_once(argv: list[str], timeout: int = START_SECONDS) -> subprocess.CompletedProcess[str]:
    """Run ``argv`` with no window, no input and a time limit, and return what it printed."""

    return subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                          timeout=timeout, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def version_of(key: str, exe: str | os.PathLike[str], starter: Starter = start_once) -> str:
    """The version ``exe`` says it is, or "" when it does not start."""

    try:
        result = starter([str(exe), "--version"], START_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return ""
    if result.returncode != 0:
        return ""
    lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    if not lines:
        return ""
    if key == "deno":
        found = deno_version(lines[0])
        return ".".join(str(part) for part in found) if found else ""
    return lines[0]


# Putting one tool in place ------------------------------------------------------------------------------------


def _take_member(archive_path: Path, member: str, target: Path) -> None:
    """Take the one file ``member`` (at the top of the ZIP) out of ``archive_path`` into ``target``; nothing else is
    unpacked, and nothing outside ``target`` is written."""

    with zipfile.ZipFile(archive_path) as archive:
        found = [info for info in archive.infolist() if info.filename == member and not info.is_dir()]
        if len(found) != 1:
            raise WebToolRefused(f"{archive_path.name} does not hold {member} where it should, so it was not used. "
                                 "Nothing was changed.")
        target.unlink(missing_ok=True)
        with archive.open(found[0]) as source, open(target, "wb") as handle:
            for chunk in iter(lambda: source.read(downloads.CHUNK_BYTES), b""):
                handle.write(chunk)
            handle.flush()
            os.fsync(handle.fileno())


def install_tool(key: str, *, opener: downloads.Opener = downloads.open_url, starter: Starter = start_once,
                 report: Callable[[str, str, int, int], None] | None = None,
                 budget: safe_write.StepBudget | None = None) -> dict[str, Any]:
    """Download the newest ``key`` (``ytdlp`` or ``deno``) from its publisher's GitHub release and put it in place in
    ``tools_folder()``. The copy already there is replaced only by one that matched its published checksum and
    started; otherwise it is left exactly as it was and the reason is raised."""

    tool = TOOLS[key]
    folder = tools_folder()
    staging = folder / DOWNLOADS_FOLDER
    target = tool_path(key)

    def say(text: str, done: int = 0, total: int = 0) -> None:
        if report is not None:
            report("web_tools", text, done, total)

    say(f"Asking GitHub for the newest {tool.name}")
    release = latest_release(tool, opener)
    sha256 = published_checksum(tool, release, opener)
    before = read_marker().get(key) or {}
    if target.is_file() and str(before.get("asset_sha256") or "") == sha256 and \
            downloads.has_checked_copy(target, str(before.get("sha256") or "")):
        say(f"{tool.name} {release.tag} is already in place", 1, 1)
        return {"key": key, "name": tool.name, "tag": release.tag, "version": str(before.get("version") or ""),
                "already_newest": True, "path": str(target)}

    def progress(done: int, total: int) -> None:
        say(f"Downloading {tool.name} {release.tag}: {done / 1_000_000:,.0f} MB of {total / 1_000_000:,.0f} MB",
            done, total)

    staging.mkdir(parents=True, exist_ok=True)
    download = downloads.download_file(release.url, staging / tool.asset, sha256, size=release.size, replace=True,
                                       name=f"{tool.name} {release.tag}", opener=opener, progress=progress)
    program = download
    if tool.member:
        program = staging / tool.exe
        _take_member(download, tool.member, program)
    say(f"Checking that {tool.name} {release.tag} starts")
    version = version_of(key, program, starter)
    if not version:
        raise WebToolRefused(f"The downloaded {tool.name} {release.tag} matched its published checksum but did not "
                             f"start, so it was not put in place. The copy you had is unchanged.")
    if key == "deno" and (deno_version(f"deno {version}") or (0, 0, 0)) < DENO_MINIMUM:
        raise WebToolRefused(f"The newest Deno on GitHub says it is {version}, older than the {'.'.join(map(str, DENO_MINIMUM))} "
                             "yt-dlp needs, so it was not put in place. Nothing was changed.")
    program_sha = downloads.sha256_of(program)
    say(f"Putting {tool.name} {release.tag} in place")
    safe_write.place_checked(program, target, program_sha, replace=True, budget=budget or safe_write.StepBudget())
    record = {"version": version, "tag": release.tag, "sha256": program_sha, "asset": tool.asset,
              "asset_sha256": sha256, "source": release.url, "licence": tool.licence,
              "certificates": downloads.verification(),
              "put_in_place_utc": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    marker = read_marker()
    marker[key] = record
    safe_write.write_json(folder / MARKER_FILE, marker)
    _remove_staging(folder)
    return {"key": key, "name": tool.name, "tag": release.tag, "version": version, "already_newest": False,
            "path": str(target), "replaced": bool(before)}


def _remove_staging(folder: Path) -> None:
    staging = folder / DOWNLOADS_FOLDER
    if os.path.lexists(staging):
        try:
            safe_write.remove_disposable_tree(staging, within=folder, budget=safe_write.StepBudget())
        except OSError:
            pass  # removed by the next download; never in the way of a working copy


def install(keys: list[str] | tuple[str, ...], *, opener: downloads.Opener = downloads.open_url,
            starter: Starter = start_once,
            report: Callable[[str, str, int, int], None] | None = None) -> dict[str, Any]:
    """Each of ``keys`` in turn. One that fails never stops the next; each says what happened."""

    results: dict[str, Any] = {}
    for key in [item for item in ORDER if item in keys]:
        try:
            results[key] = {"ok": True, **install_tool(key, opener=opener, starter=starter, report=report)}
        except (OSError, WebToolRefused, ValueError) as exc:
            results[key] = {"ok": False, "key": key, "name": TOOLS[key].name, "error": str(exc),
                            "holders": [holder.name for holder in getattr(exc, "holders", []) or []]
                            if isinstance(exc, safe_write.FileInUse) else []}
    return results
