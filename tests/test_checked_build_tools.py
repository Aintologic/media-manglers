"""The build checks every tool it downloads before running, unpacking or installing it.

The packages here are small made-up ones and pip is a stand-in that writes down that it ran, so "nothing ran" is
something these tests see rather than assume. The files, the checks and the refusals are the build's own code.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

from tests.outside_holder import OutsideHolder

REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALLER = REPO_ROOT / "tools" / "installer"
GUI_TOOLS = REPO_ROOT / "tools" / "gui"
sys.path.insert(0, str(INSTALLER))

import checked_tools  # noqa: E402

SITE = "Lib/site-packages"
FAKE_PIP = '''
import pathlib, sys, zipfile
arguments = sys.argv[1:]
pathlib.Path(sys.argv[0]).with_name("pip-ran.txt").write_text(" ".join(arguments))
into = pathlib.Path(arguments[arguments.index("--target") + 1])
wheels = pathlib.Path(arguments[arguments.index("--find-links") + 1])
for line in pathlib.Path(arguments[arguments.index("--requirement") + 1]).read_text().splitlines():
    name, version = line.split(" ")[0].split("==")
    with zipfile.ZipFile(wheels / f"{name}-{version}-py3-none-any.whl") as archive:
        archive.extractall(into)
    (into / f"{name}-{version}.dist-info" / "INSTALLER").write_text("pip")
(into / "bin").mkdir(exist_ok=True)
(into / "bin" / "launcher.exe").write_bytes(b"made by pip")
'''


def _zip(files: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, data in files.items():
            archive.writestr(zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0)), data)
    return buffer.getvalue()


def _wheel(name: str, version: str = "1.0", extra: dict[str, bytes] | None = None) -> bytes:
    files = {f"{name}/__init__.py": f"NAME = {name!r}\n".encode(), **(extra or {}),
             f"{name}-{version}.dist-info/METADATA": f"Name: {name}\nVersion: {version}\n".encode()}
    rows = [f"{path},sha256={base64.urlsafe_b64encode(hashlib.sha256(data).digest()).decode().rstrip('=')},{len(data)}"
            for path, data in files.items()]
    record = f"{name}-{version}.dist-info/RECORD"
    return _zip({**files, record: ("\n".join([*rows, f"{record},,"]) + "\n").encode()})


class CheckedToolsCase(unittest.TestCase):
    route = "Python312"

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="ct-"))  # tests/conftest.py keeps this inside the repository
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.served: dict[str, bytes] = {}
        self.asked: list[str] = []
        pip = io.BytesIO()
        with zipfile.ZipFile(pip, "w") as archive:
            archive.writestr("__main__.py", FAKE_PIP)
        full = {"python.exe": b"full python", "Lib/os.py": b"# os\n",
                "Lib/venv/scripts/nt/python.exe": b"venv python", "Lib/venv/scripts/nt/pythonw.exe": b"venv pythonw"}
        embed = {"python.exe": b"embedded python", "python312.zip": b"library",
                 "python312._pth": b"python312.zip\r\n.\r\n#import site\r\n"}
        self.approved = checked_tools.ApprovedList(
            self._item("Python", "3.12.10", "python-embed.zip", _zip(embed)),
            self._item("Python", "3.12.10", "python-full.zip", _zip(full)),
            self._item("pip", "9.9", "pip-9.9.pyz", pip.getvalue()),
            (self._package("alpha", ["PyInstaller"], {"alpha/__pycache__/x.cpython-310.pyc": b"stale"}),
             self._package("beta", ["PyInstaller"]), self._package("gamma", ["tests"])))
        self.tools = self._tools()

    def _item(self, name: str, version: str, file: str, data: bytes) -> dict[str, object]:
        url = f"https://example.invalid/{file}"
        self.served[url] = data
        return {"name": name, "version": version, "file": file, "url": url, "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest()}

    def _package(self, name: str, used_by: list[str], extra: dict[str, bytes] | None = None) -> dict[str, object]:
        return {**self._item(name, "1.0", f"{name}-1.0-py3-none-any.whl", _wheel(name, extra=extra)), "used_by": used_by}

    def _open(self, url: str, _timeout: float = 0) -> io.BytesIO:
        self.asked.append(url)
        return io.BytesIO(self.served[url])

    def _tools(self, *, download: bool = True, route: str = "") -> checked_tools.Tools:
        return checked_tools.Tools(self.approved, self.root, route or self.route, download, self.root / "src", self._open)

    def _install(self, uses: tuple[str, ...] = ("PyInstaller",)) -> str:
        return checked_tools.prepare(self.tools, list(uses), may_install=True)

    def _refused(self, *words: str, uses: tuple[str, ...] = ("PyInstaller",), install: bool = True) -> str:
        with self.assertRaises(checked_tools.Refused) as caught:
            checked_tools.prepare(self.tools, list(uses), may_install=install)
        for word in words:
            self.assertIn(word, str(caught.exception))
        return str(caught.exception)

    @property
    def pip_ran(self) -> bool:
        return (self.tools.components / "pip" / "pip-ran.txt").exists()

    def _forget_pip_ran(self) -> None:
        (self.tools.components / "pip" / "pip-ran.txt").unlink()


class GenuineFilesTests(CheckedToolsCase):
    def test_genuine_files_are_installed_and_pass_every_later_check(self) -> None:
        self.assertIn("2 approved packages installed and checked", self._install())
        files, bytecode = checked_tools.scan(self.tools.folder)
        self.assertIn(f"{SITE}/alpha/__init__.py", files)
        self.assertEqual(bytecode, [])
        self.assertFalse([name for name in files if "launcher.exe" in name or name.endswith("INSTALLER")],
                         "what pip adds of its own is not kept")
        self._forget_pip_ran()
        self.asked.clear()
        self.assertIn("matches the approved list", self._install())
        self.assertFalse(self.pip_ran, "nothing is installed twice")
        self.assertEqual(self.asked, [], "nothing is fetched twice")

    def test_pip_gets_the_checksums_no_network_and_only_the_checked_folder(self) -> None:
        self._install()
        arguments = (self.tools.components / "pip" / "pip-ran.txt").read_text(encoding="utf-8").split(" ")
        for needed in ("--isolated", "--no-index", "--require-hashes", "--only-binary=:all:", "--find-links"):
            self.assertIn(needed, arguments)
        self.assertNotIn("--no-deps", arguments, "pip itself notices a dependency the list forgot")

    def test_a_tool_added_later_joins_the_ones_already_there(self) -> None:
        self._install()
        self._install(("PyInstaller", "tests"))
        names = {item["name"] for item in checked_tools.installed(self.tools)}
        self.assertEqual(names, {"alpha", "beta", "gamma"})
        # A build that does not need the test tools still accepts them: they are on the list.
        self.assertIn("3 packages", self._install())

    def test_without_permission_nothing_is_fetched_or_installed(self) -> None:
        self.tools = self._tools(download=False)
        with self.assertRaises(checked_tools.Missing) as caught:
            checked_tools.prepare(self.tools, ["PyInstaller"], may_install=False)
        self.assertIn("alpha 1.0, beta 1.0", str(caught.exception))
        with self.assertRaises(checked_tools.Missing) as caught:
            checked_tools.prepare(self.tools, ["PyInstaller"], may_install=True)
        self.assertIn("-AllowToolDownloads", str(caught.exception))
        self.assertEqual(self.asked, [])


class RefusedBeforeAnythingRunsTests(CheckedToolsCase):
    def _nothing_ran(self) -> None:
        self.assertFalse(self.pip_ran, "pip never started")
        self.assertFalse(self.tools.folder.exists(), "no environment was made")

    def test_a_changed_pip_left_by_an_earlier_build(self) -> None:
        pip = checked_tools.checked_file(self.approved.pip, self.tools.components / "pip", download=True, opener=self._open)
        pip.write_bytes(pip.read_bytes() + b"changed")
        self._refused("pip-9.9.pyz is not the approved file", "Nothing was run or installed")
        self._nothing_ran()

    def test_a_changed_pip_download(self) -> None:
        url = str(self.approved.pip["url"])
        self.served[url] = bytes(len(self.served[url]))
        self._refused("pip-9.9.pyz was downloaded from example.invalid but is not the approved file")
        self.assertEqual([path.name for path in (self.tools.components / "pip").iterdir()], [], "it was not kept")
        self._nothing_ran()

    def test_a_changed_package_download(self) -> None:
        url = str(self.approved.packages[1]["url"])
        self.served[url] = bytes(len(self.served[url]))
        self._refused("beta-1.0-py3-none-any.whl", "not the approved file")
        self._nothing_ran()

    def test_a_changed_package_left_by_an_earlier_build(self) -> None:
        wheel = checked_tools.checked_file(self.approved.packages[0], self.tools.packages, download=True, opener=self._open)
        wheel.write_bytes(_wheel("alpha", extra={"alpha/evil.py": b"print('ran')"}))
        self._refused("alpha-1.0-py3-none-any.whl is not the approved file")
        self._nothing_ran()

    def test_a_changed_python(self) -> None:
        archive = self.tools.python_zip()
        archive.write_bytes(b"not python")
        self._refused("python-embed.zip is not the approved file")
        self._nothing_ran()

    def test_a_package_pip_cannot_match_stops_the_build(self) -> None:
        stops = io.BytesIO()
        with zipfile.ZipFile(stops, "w") as archive:
            archive.writestr("__main__.py", "raise SystemExit('No matching distribution found for delta')")
        pip = self._item("pip", "9.9", "pip-9.9.pyz", stops.getvalue())
        self.approved = checked_tools.ApprovedList(self.approved.python, self.approved.python_full, pip, self.approved.packages)
        self.tools = self._tools()
        self._refused("No matching distribution found for delta")
        self.assertFalse(self.tools.folder.exists())


class LeftoverTests(CheckedToolsCase):
    """An environment an earlier build left is never trusted because it exists."""

    def setUp(self) -> None:
        super().setUp()
        self._install()
        self._forget_pip_ran()

    def _still_refused(self, *words: str) -> None:
        # With and without permission to install: a tampered environment is never quietly repaired or built on.
        for install in (False, True):
            message = self._refused(*words, install=install)
            self.assertIn("Nothing was run or installed", message)
            self.assertIn("-Clean -Install", message, "the message says how to start again")
        self.assertFalse(self.pip_ran)

    def test_a_changed_package_file(self) -> None:
        (self.tools.folder / SITE / "alpha" / "__init__.py").write_text("print('ran')\n", encoding="utf-8")
        self._still_refused(f"{SITE}/alpha/__init__.py", "is not the approved file")

    def test_a_package_that_is_not_on_the_list(self) -> None:
        with zipfile.ZipFile(io.BytesIO(_wheel("surprise", "6.6"))) as archive:
            archive.extractall(self.tools.folder / SITE)
        self._still_refused("The package surprise 6.6", "is not on the approved list")

    def test_a_listed_package_in_another_version(self) -> None:
        with zipfile.ZipFile(io.BytesIO(_wheel("beta", "2.0"))) as archive:
            archive.extractall(self.tools.folder / SITE)
        self._still_refused("The package beta 2.0")

    def test_an_added_file_that_python_would_run_at_start_up(self) -> None:
        for name in ("sitecustomize.py", "extra.pth"):
            with self.subTest(name=name):
                added = self.tools.folder / SITE / name
                added.write_text("import os\n", encoding="utf-8")
                self._still_refused(f"{SITE}/{name}", "is not on the approved list")
                added.unlink()

    def test_a_changed_python_or_path_file(self) -> None:
        for name in ("python.exe", "python312._pth"):
            with self.subTest(name=name):
                target = self.tools.folder / name
                before = target.read_bytes()
                target.write_bytes(before + b"x")
                self._still_refused(name, "is not the approved file")
                target.write_bytes(before)

    def test_a_missing_file(self) -> None:
        (self.tools.folder / SITE / "beta" / "__init__.py").unlink()
        self._still_refused(f"{SITE}/beta/__init__.py", "is missing")

    def test_bytecode_is_removed_never_believed(self) -> None:
        cache = self.tools.folder / SITE / "alpha" / "__pycache__"
        cache.mkdir()
        (cache / "__init__.cpython-312.pyc").write_bytes(b"planted")
        checked_tools.prepare(self.tools, ["PyInstaller"], may_install=False)
        self.assertFalse(cache.exists())

    def test_bytecode_outside_its_folder_is_an_unlisted_file(self) -> None:
        (self.tools.folder / SITE / "alpha" / "hidden.pyc").write_bytes(b"planted")
        self._still_refused(f"{SITE}/alpha/hidden.pyc", "is not on the approved list")

    @unittest.skipUnless(os.name == "nt", "a Windows junction")
    def test_a_folder_that_leads_somewhere_else(self) -> None:
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        link = self.tools.folder / SITE / "linked"
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(elsewhere)], check=True, capture_output=True)
        try:
            self._still_refused(f"{SITE}/linked", "is a link to another place")
        finally:
            os.rmdir(link)

    def test_a_clean_start_removes_it_and_installs_afresh(self) -> None:
        (self.tools.folder / SITE / "alpha" / "__init__.py").write_text("changed", encoding="utf-8")
        checked_tools.clean(self.tools)
        self.assertFalse(self.tools.folder.exists())
        self.assertIn("installed and checked", self._install())

    def test_a_clean_start_removes_paths_past_windows_limit_and_an_earlier_unfinished_removal(self) -> None:
        for folder in (self.tools.folder, self.root / ".mm-trash-0123456789ab"):
            deep = Path(checked_tools._long_path(folder / SITE / ("a" * 90) / ("b" * 90) / ("c" * 60)))
            deep.mkdir(parents=True)
            (deep / "file.obj").write_bytes(b"x")
            self.assertGreater(len(str(deep)), 264)
        checked_tools.clean(self.tools)
        self.assertEqual([path.name for path in self.root.iterdir()], ["components"])


class VirtualEnvironmentTests(CheckedToolsCase):
    route = "Venv"

    def test_it_stands_on_the_checked_python_and_sees_nothing_of_the_pc(self) -> None:
        self._install()
        settings = (self.tools.folder / "pyvenv.cfg").read_text(encoding="utf-8")
        self.assertIn(f"home = {self.tools.base}", settings)
        self.assertIn("include-system-site-packages = false", settings)
        self.assertIn("matches the approved list", self._install())

    def test_a_tampered_leftover_is_refused(self) -> None:
        self._install()
        self._forget_pip_ran()
        for target in (self.tools.base / "Lib" / "os.py", self.tools.folder / "pyvenv.cfg",
                       self.tools.folder / SITE / "beta" / "__init__.py"):
            with self.subTest(file=target.name):
                before = target.read_bytes()
                target.write_bytes(before + b"\n# changed\n")
                self._refused(target.name, "is not the approved file")
                target.write_bytes(before)
        self.assertFalse(self.pip_ran)

    def test_a_missing_base_is_refused(self) -> None:
        self._install()
        shutil.rmtree(self.tools.base)
        self._refused("which is missing")


@unittest.skipUnless(os.name == "nt", "Windows file holds")
class HeldFileTests(CheckedToolsCase):
    """A virus scan may hold a new file for a moment: wait a short time, then succeed or stop, naming the holder."""

    def test_a_brief_hold_on_a_new_environment_is_waited_for(self) -> None:
        new = checked_tools._fresh(self.tools)
        (new / "python.exe").write_bytes(b"python")
        with OutsideHolder(new / "python.exe", seconds=0.6):
            checked_tools._put_in_place(self.tools, new, self.tools.folder)
        self.assertEqual((self.tools.folder / "python.exe").read_bytes(), b"python")

    def test_a_long_hold_stops_with_the_holder_named_and_the_file_kept(self) -> None:
        new = checked_tools._fresh(self.tools)
        (new / "python.exe").write_bytes(b"python")
        with OutsideHolder(new / "python.exe", forever=True) as holder:
            with self.assertRaises(OSError) as caught:
                checked_tools._put_in_place(self.tools, new, self.tools.folder)
            self.assertIn(f"(process {holder.pid})", str(caught.exception))
        self.assertTrue((new / "python.exe").exists())
        self.assertFalse(self.tools.folder.exists())


@unittest.skipUnless(os.name == "nt", "Windows PowerShell")
class PowerShellTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="ct-"))  # tests/conftest.py keeps this inside the repository
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def _powershell(self, *lines: str) -> subprocess.CompletedProcess[str]:
        command = "\n".join(("$ErrorActionPreference = 'Stop'; $ProgressPreference = 'SilentlyContinue'",
                             f"$CacheRoot = '{self.root}'", f". '{INSTALLER / 'PinnedFiles.ps1'}'", *lines))
        return subprocess.run(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
                              capture_output=True, text=True, check=False)

    def _part(self, data: bytes, sha256: str = "") -> str:
        source = self.root / "source.bin"
        source.write_bytes(data)
        return (f"$part = [pscustomobject]@{{ name = 'Part'; file = 'part.zip'; url = '{source.as_uri()}'; "
                f"size = {len(data)}; sha256 = '{sha256 or hashlib.sha256(data).hexdigest()}' }}")

    def test_a_pinned_file_is_checked_when_fetched_and_every_time_after(self) -> None:
        get = "Get-PinnedComponent $part 'thing' | Write-Output"
        done = self._powershell(self._part(b"genuine"), get, get)
        self.assertEqual(done.returncode, 0, done.stderr)
        kept = self.root / "thing" / "part.zip"
        self.assertEqual(kept.read_bytes(), b"genuine")
        kept.write_bytes(b"changed")
        again = self._powershell(self._part(b"genuine"), get)
        self.assertNotEqual(again.returncode, 0)
        self.assertIn("part.zip is not the approved file", " ".join(again.stderr.split()))
        self.assertEqual(kept.read_bytes(), b"changed", "it is left for a person to look at")

    def test_a_bad_download_is_refused_and_not_kept(self) -> None:
        done = self._powershell(self._part(b"tampered", "0" * 64), "Get-PinnedComponent $part 'thing'")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("part.zip did not match its pin", " ".join(done.stderr.split()))
        self.assertEqual(list((self.root / "thing").iterdir()), [])

    def test_a_held_file_is_waited_for_then_named(self) -> None:
        held = self.root / "held.bin"
        held.write_bytes(b"x")
        step = f"Invoke-FileStep -Path '{held}' -WaitSeconds {{0}} -Step {{{{ [System.IO.File]::Delete('{held}') }}}}"
        with OutsideHolder(held, forever=True) as holder:
            stopped = self._powershell(step.format(1))
            self.assertNotEqual(stopped.returncode, 0)
            message = " ".join(stopped.stderr.split())
            self.assertIn("held.bin could not be put in place or removed", message)
            self.assertIn(str(holder.pid), message)
        self.assertTrue(held.exists())
        with OutsideHolder(held, seconds=3):
            done = self._powershell("try { [System.IO.File]::Delete('" + str(held) + "'); 'not held' } catch { 'held' }",
                                    step.format(15))
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("held", done.stdout.split(), "the first try really met the hold")
        self.assertFalse(held.exists())

    def _check(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command",
             f"& '{INSTALLER / 'Build-CheckedTools.ps1'}' -BuildRoot '{self.root}' {' '.join(arguments)} | ConvertTo-Json"],
            capture_output=True, text=True, check=False)

    def test_a_changed_python_download_left_behind_never_starts(self) -> None:
        pinned = json.loads((INSTALLER / "components.lock.json").read_text(encoding="utf-8"))["components"]["python"]
        folder = self.root / "components" / "python"
        folder.mkdir(parents=True)
        (folder / pinned["file"]).write_bytes(b"not python")
        done = self._check("-Install")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn(f"{pinned['file']} is not the approved file", " ".join(done.stderr.split()))
        self.assertEqual([path.name for path in self.root.iterdir()], ["components"], "nothing was unpacked")

    def test_an_environment_with_nothing_to_check_it_against_is_not_ready(self) -> None:
        leftover = self.root / "python-3.12.10-embed-amd64"
        leftover.mkdir()
        (leftover / "python.exe").write_bytes(b"left by someone")
        done = self._check()
        self.assertEqual(done.returncode, 0, done.stderr)
        answer = json.loads(done.stdout)
        self.assertFalse(answer["Ready"])
        self.assertIn("cannot be checked", answer["Message"])


class ApprovedListTests(unittest.TestCase):
    def setUp(self) -> None:
        self.lock = json.loads((INSTALLER / "build-tools.lock.json").read_text(encoding="utf-8"))
        self.components = json.loads((INSTALLER / "components.lock.json").read_text(encoding="utf-8"))["components"]
        self.approved = checked_tools.read_list()

    def test_every_tool_has_an_exact_version_an_official_source_and_a_sha256(self) -> None:
        hosts = {"pip": "bootstrap.pypa.io", "python": "www.python.org"}
        items = [(self.approved.python, hosts["python"]), (self.approved.python_full, hosts["python"]),
                 (self.approved.pip, hosts["pip"]),
                 *((item, "files.pythonhosted.org") for item in self.approved.packages)]
        for item, host in items:
            with self.subTest(file=item["file"]):
                self.assertRegex(item["version"], r"^\d+(\.\d+)+$")
                self.assertTrue(item["url"].startswith(f"https://{host}/"), item["url"])
                self.assertEqual(item["url"].rsplit("/", 1)[1], item["file"])
                self.assertRegex(item["sha256"], r"^[0-9a-f]{64}$")
                self.assertGreater(int(item["size"]), 0)

    def test_the_list_covers_each_engine_and_the_tests(self) -> None:
        def names(use: str) -> set[str]:
            return {item["name"].casefold() for item in self.approved.wanted([use])}

        self.assertLessEqual({"pyside6", "pyinstaller", "pyinstaller-hooks-contrib", "pefile", "altgraph",
                              "pywin32-ctypes", "packaging", "setuptools", "shiboken6"}, names("PyInstaller"))
        self.assertLessEqual({"pyside6", "nuitka", "ordered-set", "zstandard"}, names("PySideDeploy"))
        self.assertLessEqual({"pytest", "numpy", "pluggy", "iniconfig", "colorama", "pygments", "truststore"},
                             names("tests"))
        every = [item["name"].casefold() for item in self.approved.packages]
        self.assertEqual(len(every), len(set(every)), "each package once")

    def test_a_package_published_only_as_source_has_its_built_result_approved_too(self) -> None:
        for item in self.approved.packages:
            with self.subTest(name=item["name"]):
                if item["file"].endswith(".whl"):
                    self.assertNotIn("built_wheel", item)
                else:
                    self.assertRegex(item["built_wheel"]["sha256"], r"^[0-9a-f]{64}$")
                    self.assertTrue(item["built_wheel"]["file"].endswith(".whl"))

    def test_the_two_lists_agree(self) -> None:
        packages = {item["name"].casefold(): item for item in self.approved.packages}
        for shared in ("setuptools", "truststore"):
            self.assertEqual(packages[shared]["sha256"], self.components[shared]["sha256"], shared)
        self.assertEqual(self.approved.python["version"], self.approved.python_full["version"])
        self.assertEqual(self.approved.python["version"], "3.12.10")

    def test_the_list_says_how_a_version_changes(self) -> None:
        self.assertIn("Changing a build tool's version", self.lock["how_to_change"])
        self.assertIn("## Changing a build tool's version", (GUI_TOOLS / "README.md").read_text(encoding="utf-8"))


class BuildScriptTests(unittest.TestCase):
    """The build scripts start no tool before the check, and fetch nothing any other way."""

    def setUp(self) -> None:
        self.workbench = (GUI_TOOLS / "Build-VideoManglerWorkbench.ps1").read_text(encoding="utf-8")
        self.release = (INSTALLER / "Build-MediaManglersRelease.ps1").read_text(encoding="utf-8")

    def test_the_workbench_build_checks_the_tools_before_it_starts_one(self) -> None:
        body = self.workbench[self.workbench.index("Assert-PathWithin -Path $officialOutput"):]
        check = body.index("$tools = & $checkedTools")
        self.assertLess(check, body.index("if (-not $tools.Ready)"))
        self.assertLess(body.index("if (-not $tools.Ready)"), body.index("& $buildPython"))
        self.assertNotIn("$buildPython", body[:check])

    def test_a_release_from_an_earlier_build_checks_the_tools_too(self) -> None:
        branch = self.release[self.release.index("if ($SkipWorkbenchBuild) {"):]
        self.assertLess(branch.index("Build-CheckedTools.ps1"), branch.index("else {"))
        before = self.release[self.release.index("# 1. Checks"):self.release.index("if ($SkipWorkbenchBuild) {")]
        self.assertNotRegex(before, r"&\s+\$buildPython|Invoke-Python")

    def test_no_build_script_downloads_or_installs_any_other_way(self) -> None:
        other_ways = re.compile(r"-m pip|pip install|\bmd5\b|assume-yes-for-downloads|mingw64|system-site-packages|"
                                r"Invoke-WebRequest|Invoke-RestMethod|DownloadFile|DownloadString|Start-BitsTransfer|"
                                r"Install-Module|winget", re.IGNORECASE)
        scripts = [path for path in (REPO_ROOT / "tools").rglob("*.ps1") if path.name != "PinnedFiles.ps1"]
        self.assertGreater(len(scripts), 4)
        for path in scripts:
            with self.subTest(script=path.name):
                self.assertEqual(other_ways.findall(path.read_text(encoding="utf-8-sig")), [])


if __name__ == "__main__":
    unittest.main()
