"""The build's own tools: every one checked against the approved list before it is run, unpacked or installed.

``Build-CheckedTools.ps1`` runs this. It first checks the pinned Python embeddable package itself, unpacks a fresh
copy, and runs this file with that copy, so what an earlier build left behind is looked at by a Python that is known
to be good and never has to vouch for itself.

    python checked_tools.py --route Python312|Venv --build-root DIR --truststore WHEEL
                            [--use PyInstaller] [--use PySideDeploy] [--use tests]
                            [--clean] [--install] [--download]

The approved list is ``build-tools.lock.json`` (pip, the full Python and every package) with the Python embeddable
package from ``components.lock.json``. Two routes, checked the same way:

    Python312   the embeddable Python with the packages in its ``Lib\\site-packages``;
    Venv        a virtual environment on the full Python from python.org, which the build fetches itself. It sees
                nothing installed on the PC.

An environment is exactly its Python's files plus the files inside the approved packages. A file that is changed,
missing or not on the list stops the build and is named. Bytecode (``__pycache__``) is never trusted: it is removed,
and Python writes it again from the checked source.

The last line printed is JSON: ``state`` is "ready", "missing" (nothing wrong, tools not installed) or "refused".
"""

from __future__ import annotations

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import packaged_runtime  # noqa: E402
from media_manglers.core import downloads, safe_write  # noqa: E402
from media_manglers.core.speech_setup import SetupRefused, _long_path, _member_target, _record  # noqa: E402

TOOLS_LOCK = Path(__file__).with_name("build-tools.lock.json")
COMPONENTS_LOCK = Path(__file__).with_name("components.lock.json")
SITE_PACKAGES = "Lib/site-packages"
BYTECODE = "__pycache__"
# Short names on purpose: PySide6 has file names of 151 characters, pip adds 33 of its own while it unpacks, and Windows
# refuses a path over 259.
NEW_FOLDER, PIP_FOLDER = "new", "p"
START_AGAIN = ("To set the build tools up afresh, run tools\\installer\\Build-CheckedTools.ps1 -Clean -Install "
               "-AllowToolDownloads, then build again.")


class Refused(RuntimeError):
    """Something is not what the approved list says. Nothing was run or installed."""


class Missing(RuntimeError):
    """A tool is not there and this run may not fetch or install it. Nothing is wrong with what is there."""


# The approved list ------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ApprovedList:
    python: dict[str, Any]        # the embeddable Python (components.lock.json, the one the app ships too)
    python_full: dict[str, Any]   # the full Python a virtual environment stands on
    pip: dict[str, Any]
    packages: tuple[dict[str, Any], ...]

    def wanted(self, uses: list[str]) -> list[dict[str, Any]]:
        return [item for item in self.packages if set(item["used_by"]) & set(uses)]


def read_list(tools: Path = TOOLS_LOCK, components: Path = COMPONENTS_LOCK) -> ApprovedList:
    lock = json.loads(Path(tools).read_text(encoding="utf-8"))
    shipped = json.loads(Path(components).read_text(encoding="utf-8"))["components"]
    return ApprovedList(shipped["python"], lock["tools"]["python_full"], lock["tools"]["pip"],
                        tuple(lock["python_packages"]))


def _key(name: str) -> str:
    return re.sub(r"[-_.]+", "_", name).lower()


def _package_key(item: dict[str, Any]) -> str:
    return f"{_key(item['name'])}-{item['version']}".lower()


# Files ------------------------------------------------------------------------------------------------------------


def _sha256(path: Path) -> str:
    return downloads.sha256_of(_long_path(path))


def checked_file(item: dict[str, Any], folder: Path, *, download: bool,
                 opener: downloads.Opener = downloads.open_url) -> Path:
    """The approved file, checked now, whether it was just fetched or left by an earlier build."""

    target = Path(folder) / item["file"]
    if target.exists():
        found = _sha256(target)
        if found != item["sha256"]:
            raise Refused(f"{item['file']} is not the approved file, so it was not used. The approved list says "
                          f"SHA-256 {item['sha256']}; the file has {found}. Nothing was run or installed. Delete "
                          f"{target} and build again with -AllowToolDownloads to fetch it afresh.")
        return target
    if not download:
        raise Missing(f"{item['file']} is needed to check or install the build tools and is not in {folder}. "
                      f"Run again with -AllowToolDownloads to fetch it from {item['url'].split('/')[2]}.")
    print(f"Downloading the approved {item['name']} {item['version']} ({item['file']})", flush=True)
    try:
        return downloads.download_file(item["url"], target, item["sha256"], size=int(item["size"]), opener=opener)
    except safe_write.DownloadNotChecked as exc:
        raise Refused(f"{item['file']} was downloaded from {item['url'].split('/')[2]} but is not the approved file: "
                      f"its SHA-256 is not the one on the approved list. It was deleted. Nothing was run or "
                      f"installed.") from exc


def _remove(path: Path, within: Path, budget: safe_write.StepBudget | None = None) -> None:
    """Remove a folder the build made, and what an earlier removal that was cut short left beside it. In the long form
    of its path: PySide6's longest names pass Windows' limit in an environment that is otherwise fine."""

    safe_write.remove_disposable_tree(Path(_long_path(path)), within=Path(_long_path(within)), budget=budget)


def _is_link(entry: os.DirEntry[str]) -> bool:
    return entry.is_symlink() or entry.is_junction()


def scan(root: Path) -> tuple[dict[str, Path], list[Path]]:
    """Every file under ``root`` by its relative path, and the bytecode folders, which are not looked into."""

    files: dict[str, Path] = {}
    bytecode: list[Path] = []
    waiting = [""]
    while waiting:
        relative = waiting.pop()
        with os.scandir(_long_path(Path(root) / relative)) as entries:
            for entry in entries:
                name = f"{relative}/{entry.name}" if relative else entry.name
                if _is_link(entry):
                    raise Refused(f"{name} in {root} is a link to another place, which the build never makes. Nothing "
                                  f"was run or installed. {START_AGAIN}")
                if entry.is_dir():
                    if entry.name == BYTECODE:
                        bytecode.append(Path(root) / name)
                    else:
                        waiting.append(name)
                else:
                    files[name] = Path(root) / name
    return files, bytecode


def compare(root: Path, expected: dict[str, str]) -> None:
    """Refuse unless ``root`` holds exactly ``expected`` (relative path to SHA-256); then remove its bytecode."""

    files, bytecode = scan(root)
    wanted = {name.casefold(): (name, digest) for name, digest in expected.items()}
    have = {name.casefold(): path for name, path in files.items()}
    unlisted = sorted(name for name in files if name.casefold() not in wanted)
    with ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as pool:
        both = [key for key in wanted if key in have]
        found = dict(zip(both, pool.map(lambda key: _sha256(have[key]), both)))
    changed = sorted(wanted[key][0] for key, digest in found.items() if digest != wanted[key][1])
    gone = sorted(name for key, (name, _digest) in wanted.items() if key not in have)
    for names, what in ((changed, "is not the approved file (it was changed after it was installed)"),
                        (unlisted, "is not on the approved list"), (gone, "is missing")):
        if names:
            more = f" So are {len(names) - 1} more files." if len(names) > 1 else ""
            raise Refused(f"{names[0]} in {root} {what}.{more} Nothing was run or installed. {START_AGAIN}")
    budget = safe_write.StepBudget(per_step=120.0)
    for folder in bytecode:
        _remove(folder, root, budget)


# What an environment holds ----------------------------------------------------------------------------------------


def _zip_files(archive_path: Path) -> dict[str, bytes]:
    with zipfile.ZipFile(archive_path) as archive:
        files: dict[str, bytes] = {}
        for info in archive.infolist():
            if info.is_dir():
                continue
            parts = info.filename.split("/")
            if "\\" in info.filename or ":" in info.filename or any(part in {"", ".", ".."} for part in parts):
                raise Refused(f"{archive_path.name} holds a file with an unsafe name ({info.filename}). Nothing was "
                              f"unpacked.")
            files[info.filename] = archive.read(info)
        return files


def embedded_python(archive: Path, source_folder: Path) -> dict[str, bytes]:
    """The embeddable Python's files, with the one the build changes: its path file also reads site-packages and the
    repository's own code."""

    files = _zip_files(archive)
    lines = ["import site" if line == "#import site" else line
             for line in files["python312._pth"].decode("utf-8").splitlines()]
    if str(source_folder) not in lines:
        lines.append(str(source_folder))
    files["python312._pth"] = ("\r\n".join(lines) + "\r\n").encode("utf-8")
    return files


def virtual_environment(full: dict[str, bytes], base: Path, version: str) -> dict[str, bytes]:
    """A virtual environment that stands on ``base`` and sees no package installed on the PC: what ``python -m venv``
    makes, without the activation scripts."""

    settings = (f"home = {base}\r\ninclude-system-site-packages = false\r\nversion = {version}\r\n"
                f"executable = {base / 'python.exe'}\r\n")
    return {"pyvenv.cfg": settings.encode("utf-8"),
            "Scripts/python.exe": full["Lib/venv/scripts/nt/python.exe"],
            "Scripts/pythonw.exe": full["Lib/venv/scripts/nt/pythonw.exe"]}


def package_files(wheel: Path) -> dict[str, str]:
    """Where each file of an approved (already checked) package goes, and its SHA-256 from the package's own list.
    Command launchers are left out, because the build starts every tool through Python, and so is bytecode a package
    brought along (PySide6 has some)."""

    try:
        with zipfile.ZipFile(wheel) as archive:
            recorded = _record(archive, wheel.name)
            files: dict[str, str] = {}
            for info in archive.infolist():
                relative = _member_target(info.filename, ())
                if relative is None or BYTECODE in relative.split("/"):
                    continue
                if info.filename in recorded:
                    digest = recorded[info.filename]
                    files[relative] = base64.urlsafe_b64decode(digest + "=" * (-len(digest) % 4)).hex()
                else:
                    files[relative] = hashlib.sha256(archive.read(info)).hexdigest()
            return files
    except SetupRefused as exc:
        raise Refused(f"{wheel.name} could not be read as a package: {exc}") from exc


@dataclass(frozen=True)
class Tools:
    """One run's view: the list, where things are, and whether it may fetch what is missing."""

    approved: ApprovedList
    build_root: Path
    route: str
    download: bool
    source_folder: Path = REPO_ROOT / "src"
    opener: downloads.Opener = downloads.open_url

    @property
    def components(self) -> Path:
        return self.build_root / "components"

    @property
    def packages(self) -> Path:
        return self.components / "python-packages"

    @property
    def base(self) -> Path:
        return self.build_root / f"python-{self.approved.python_full['version']}-amd64"

    @property
    def folder(self) -> Path:
        return self.build_root / (f"python-{self.approved.python['version']}-embed-amd64"
                                  if self.route == "Python312" else "venv")

    def python_zip(self) -> Path:
        return checked_file(self.approved.python, self.components / "python", download=self.download,
                            opener=self.opener)

    def full_zip(self) -> Path:
        return checked_file(self.approved.python_full, self.components / "python-full", download=self.download,
                            opener=self.opener)

    def python_files(self) -> dict[str, bytes]:
        if self.route == "Python312":
            return embedded_python(self.python_zip(), self.source_folder)
        return virtual_environment(_zip_files(self.full_zip()), self.base, self.approved.python_full["version"])

    def wheel(self, item: dict[str, Any]) -> Path:
        """The package file to install. One published only as source is built here, from the checked source, by the
        approved setuptools and wheel; the result is on the approved list too."""

        published = checked_file(item, self.packages, download=self.download, opener=self.opener)
        if "built_wheel" not in item:
            return published
        built = {**item, **item["built_wheel"]}
        ready = self.packages / built["file"]
        if not ready.exists():
            print(f"Building the {item['name']} {item['version']} package from its approved source", flush=True)
            by_name = {_key(other["name"]): other for other in self.approved.packages}
            made = packaged_runtime.wheel_from_source(
                published, [self.wheel(by_name[_key(name)]) for name in built["built_with"]],
                self.build_root / "source-build", built["source_date_epoch"])
            if made.name != built["file"] or _sha256(made) != built["sha256"]:
                raise Refused(f"{made.name}, built from {item['file']}, is not the approved result (SHA-256 "
                              f"{_sha256(made)}, the approved list says {built['sha256']}). It was not installed.")
            safe_write.place_checked(made, ready, built["sha256"])
        return checked_file(built, self.packages, download=False)


# Checking and installing --------------------------------------------------------------------------------------------


def _digests(files: dict[str, bytes]) -> dict[str, str]:
    return {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}


def installed(tools: Tools) -> list[dict[str, Any]]:
    """The approved packages that are in the environment. A package that is not on the list, or is there in another
    version, stops the build here, by name."""

    folder = tools.folder / SITE_PACKAGES
    if not folder.is_dir():
        return []
    by_key = {_package_key(item): item for item in tools.approved.packages}
    found = []
    for path in sorted(folder.iterdir()):
        if path.name.casefold().endswith(".dist-info"):
            name, _dash, version = path.name[:-len(".dist-info")].rpartition("-")
            item = by_key.get(f"{_key(name)}-{version}".lower())
            if item is None:
                raise Refused(f"The package {name} {version} in {folder} is not on the approved list. Nothing was run "
                              f"or installed. {START_AGAIN}")
            found.append(item)
    return found


def check_base(tools: Tools) -> None:
    if tools.route == "Venv" and tools.base.exists():
        compare(tools.base, _digests(_zip_files(tools.full_zip())))


def check_environment(tools: Tools, folder: Path, packages: list[dict[str, Any]]) -> None:
    expected = _digests(tools.python_files())
    for item in packages:
        for name, digest in package_files(tools.wheel(item)).items():
            expected[f"{SITE_PACKAGES}/{name}"] = digest
    compare(folder, expected)


def _write_files(folder: Path, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        target = Path(_long_path(folder / name))
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def _pip_install(tools: Tools, pip: Path, packages: list[dict[str, Any]], into: Path) -> None:
    """The approved pip installs the approved files, offline. pip checks every SHA-256 again and works out the
    dependencies itself, so a package the list forgot stops the build here."""

    wheels = {_package_key(item): tools.wheel(item) for item in packages}
    work = tools.build_root / PIP_FOLDER
    if work.exists():
        _remove(work, tools.build_root)
    work.mkdir(parents=True)
    requirements = work / "requirements.txt"
    requirements.write_text("".join(
        f"{item['name']}=={item['version']} --hash=sha256:{item.get('built_wheel', item)['sha256']}\n"
        for item in packages), encoding="utf-8")
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith(("PYTHON", "PIP_"))}
    env.update(PIP_CONFIG_FILE=os.devnull, TMP=str(work), TEMP=str(work))
    command = [sys.executable, "-I", str(pip), "install", "--isolated", "--no-input", "--disable-pip-version-check",
               "--no-cache-dir", "--no-index", "--only-binary=:all:", "--require-hashes", "--no-compile", "--quiet",
               "--find-links", str(tools.packages), "--target", str(into), "--requirement", str(requirements)]
    done = subprocess.run(command, env=env, cwd=str(work), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace", check=False)
    if done.returncode:
        raise Refused(f"pip could not install the approved packages, so nothing was installed: {done.stdout.strip()[-1500:]}")
    # What pip adds of its own (launchers, notes, a rewritten file list) goes, so that the folder holds the approved
    # packages' files and nothing else, and every later check can be exact.
    launchers = into / "bin"
    if launchers.exists():
        _remove(launchers, into)
    for wheel in wheels.values():
        with zipfile.ZipFile(wheel) as archive:
            record = next(name for name in archive.namelist() if re.fullmatch(r"[^/]+\.dist-info/RECORD", name))
            for note in ("INSTALLER", "REQUESTED"):
                (into / record).with_name(note).unlink(missing_ok=True)
            (into / record).write_bytes(archive.read(record))
    _remove(work, tools.build_root)


def _put_in_place(tools: Tools, new: Path, final: Path) -> None:
    if final.exists():
        _remove(final, tools.build_root, safe_write.StepBudget())
    safe_write.rename_into_place(new, final)


def _fresh(tools: Tools) -> Path:
    new = tools.build_root / NEW_FOLDER
    if new.exists():
        _remove(new, tools.build_root)
    new.mkdir(parents=True)
    return new


def install(tools: Tools, packages: list[dict[str, Any]]) -> None:
    """Build the environment beside its final name from checked files, check it, and only then put it in place."""

    pip = checked_file(tools.approved.pip, tools.components / "pip", download=tools.download, opener=tools.opener)
    # Every file is fetched and checked before the first one is run or unpacked.
    python = tools.python_files()
    for item in packages:
        checked_file(item, tools.packages, download=tools.download, opener=tools.opener)
    if tools.route == "Venv" and not tools.base.exists():
        new = _fresh(tools)
        _write_files(new, _zip_files(tools.full_zip()))
        _put_in_place(tools, new, tools.base)
        check_base(tools)
    new = _fresh(tools)
    _write_files(new, python)
    (new / SITE_PACKAGES).mkdir(parents=True, exist_ok=True)
    print(f"Installing {len(packages)} approved packages into {tools.folder}", flush=True)
    _pip_install(tools, pip, packages, new / SITE_PACKAGES)
    check_environment(tools, new, packages)
    _put_in_place(tools, new, tools.folder)


def clean(tools: Tools) -> None:
    """Remove both routes' environments, finished or not. Downloaded files stay: they are checked at every use."""

    names = {tools.base.name, *(Tools(tools.approved, tools.build_root, route, False).folder.name
                                for route in ("Python312", "Venv"))}
    for name in sorted(names | {NEW_FOLDER, PIP_FOLDER, "source-build"}):
        _remove(tools.build_root / name, tools.build_root, safe_write.StepBudget())


def prepare(tools: Tools, uses: list[str], *, may_install: bool) -> str:
    """Check what an earlier build left, then install what is missing if this run may. Returns what was found."""

    present: list[dict[str, Any]] = []
    if tools.folder.exists():
        present = installed(tools)
        check_base(tools)
        if tools.route == "Venv" and not tools.base.exists():
            raise Refused(f"{tools.folder} stands on {tools.base.name}, which is missing. Nothing was run or installed. "
                          f"{START_AGAIN}")
        check_environment(tools, tools.folder, present)
    else:
        check_base(tools)
    wanted = tools.approved.wanted(uses)
    absent = [item for item in wanted if item not in present]
    if tools.folder.exists() and not absent:
        return f"every file of {len(present)} packages and Python {tools.approved.python['version']} matches the approved list"
    if not may_install:
        raise Missing("The build tools are not installed: " + ", ".join(f"{item['name']} {item['version']}" for item in absent))
    everything = [item for item in tools.approved.packages if item in present or item in wanted]
    install(tools, everything)
    return f"{len(everything)} approved packages installed and checked"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--route", choices=("Python312", "Venv"), required=True)
    parser.add_argument("--build-root", required=True)
    parser.add_argument("--truststore", default="")
    parser.add_argument("--use", action="append", default=[], choices=("PyInstaller", "PySideDeploy", "tests"))
    parser.add_argument("--clean", action="store_true")
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--download", action="store_true")
    args = parser.parse_args(argv)
    if args.truststore:
        sys.path.insert(0, args.truststore)  # the checked wheel, read as it is: Windows checks every certificate
    tools = Tools(read_list(), Path(os.path.abspath(args.build_root)), args.route, args.download)
    try:
        if args.clean:
            clean(tools)
        state, message = "ready", prepare(tools, args.use, may_install=args.install)
    except Missing as exc:
        state, message = "missing", str(exc)
    except (Refused, OSError, zipfile.BadZipFile) as exc:
        state, message = "refused", str(exc)
    print(json.dumps({"state": state, "message": message}), flush=True)
    return {"ready": 0, "missing": 3, "refused": 2}[state]


if __name__ == "__main__":
    raise SystemExit(main())
