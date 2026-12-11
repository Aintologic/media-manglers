"""Installer plan, Stage 6: one packaged application folder becomes two editions (the portable ZIP and the per-user
installer), built by tools/installer/Build-MediaManglersRelease.ps1 from tools/installer/MediaManglers.iss.

The file work (the build-only file list, the ZIP checked member by member, the installed copy and Inno's compile
manifest matched against the list, the checksums written last) runs here for real on a small folder. The installer
script and the build script are read for the rules the plan sets; compiling and installing are proven in Windows
Sandbox (installer plan 3.9), never on the build PC.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]
INSTALLER = REPO_ROOT / "tools" / "installer"
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(INSTALLER))

import release_files  # noqa: E402
from media_manglers.core import app_locks  # noqa: E402

ISS = (INSTALLER / "MediaManglers.iss").read_text(encoding="utf-8")
BUILD = (INSTALLER / "Build-MediaManglersRelease.ps1").read_text(encoding="utf-8")
TOOLS_LOCK = json.loads((INSTALLER / "build-tools.lock.json").read_text(encoding="utf-8"))
FORBIDDEN_ADVICE = ("exclu", "allow list", "allowlist", "whitelist", "turn off", "switch off", "disable",
                    "real-time protection", "antivirus setting", "defender setting")


def _setup_section(name: str) -> str:
    match = re.search(rf"^\[{re.escape(name)}\]\s*$(.*?)(?=^\[[A-Za-z]+\]\s*$|\Z)", ISS, re.M | re.S)
    assert match, name
    return match.group(1)


def _directives() -> dict[str, str]:
    found = {}
    for line in _setup_section("Setup").splitlines():
        line = line.strip()
        if line and not line.startswith((";", "#")) and "=" in line:
            key, value = line.split("=", 1)
            found[key.strip()] = value.strip()
    return found


class FileWorkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.stage = self.root / "stage" / "VideoManglerWorkbench"
        for relative, text in (("VideoManglerWorkbench.exe", "program"), ("_internal/base_library.zip", "lib"),
                               ("runtime/python/python.exe", "python"), ("docs/workbench/README.md", "docs"),
                               ("Video Mangler.ps1", "script")):
            path = self.stage / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.listing = self.root / "build-file-list.json"
        release_files.file_list(self.stage, self.listing)
        self.listed = release_files.read_list(self.listing)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_the_file_list_names_every_file_with_its_checksum(self) -> None:
        self.assertEqual(sorted(self.listed), ["Video Mangler.ps1", "VideoManglerWorkbench.exe",
                                               "_internal/base_library.zip", "docs/workbench/README.md",
                                               "runtime/python/python.exe"])
        self.assertEqual(self.listed["VideoManglerWorkbench.exe"]["sha256"], hashlib.sha256(b"program").hexdigest())
        with self.assertRaises(SystemExit):
            release_files.file_list(self.stage, self.listing)  # never written over

    def test_the_portable_zip_holds_exactly_the_folder_under_one_top_folder(self) -> None:
        out = self.root / "portable.zip"
        answer = release_files.make_zip(self.stage, "Media Manglers v0.12.0", self.listed, out)
        self.assertEqual(answer["members"], 5)
        with zipfile.ZipFile(out) as archive:
            names = sorted(archive.namelist())
            archive.extractall(self.root / "extracted")
        self.assertTrue(all(name.startswith("Media Manglers v0.12.0/") for name in names))
        self.assertFalse((self.root / "portable.zip.partial").exists())
        same = release_files.compare(self.listed, self.root / "extracted" / "Media Manglers v0.12.0", [])
        self.assertTrue(same["match"], same)

    def test_a_folder_changed_after_its_list_is_never_zipped(self) -> None:
        (self.stage / "late.txt").write_text("late", encoding="utf-8")
        with self.assertRaises(SystemExit):
            release_files.make_zip(self.stage, "top", self.listed, self.root / "portable.zip")
        self.assertFalse((self.root / "portable.zip").exists())

    def test_an_installed_copy_must_match_the_list_exactly(self) -> None:
        installed = self.root / "installed"
        for relative in self.listed:
            path = installed / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes((self.stage / relative).read_bytes())
        (installed / "unins000.exe").write_text("Setup's own", encoding="utf-8")
        (installed / "unins000.dat").write_text("Setup's own", encoding="utf-8")
        allowed = release_files.compare(self.listed, installed, ["unins000.exe", "unins000.dat"])
        self.assertTrue(allowed["match"], allowed)
        self.assertEqual(allowed["allowed_extra"], ["unins000.dat", "unins000.exe"])
        (installed / "runtime" / "python" / "python.exe").write_text("changed", encoding="utf-8")
        (installed / "_internal" / "zz_obsolete.txt").write_text("left over", encoding="utf-8")
        (installed / "docs" / "workbench" / "README.md").unlink()
        answer = release_files.compare(self.listed, installed, ["unins000.exe", "unins000.dat"])
        self.assertFalse(answer["match"])
        self.assertEqual(answer["changed"], ["runtime/python/python.exe"])
        self.assertEqual(answer["added"], ["_internal/zz_obsolete.txt"])
        self.assertEqual(answer["missing"], ["docs/workbench/README.md"])

    def _manifest(self, rows: list[tuple[str, str]]) -> Path:
        # Inno Setup's OutputManifestFile: tab-separated, the sources as extended-length paths.
        header = ("Index\tSourceFilename\tTimeStamp\tVersion\tSHA256Sum\tOriginalSize\tFirstSlice\tLastSlice\t"
                  "StartOffset\tChunkSuboffset\tChunkCompressedSize\tEncrypted\tISSigKeyID")
        lines = [header] + [f"{i}\t\\\\?\\{source}\t2026-11-15 00:00:00.000 UTC\t\t{digest}\t1\t1\t1\t0\t0\t1\tno\t"
                            for i, (source, digest) in enumerate(rows)]
        path = self.root / "setup.manifest.txt"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return path

    def test_the_installer_holds_exactly_the_scanned_files(self) -> None:
        rows = [(str(self.stage / Path(relative)), item["sha256"]) for relative, item in self.listed.items()]
        good = release_files.manifest_check(self._manifest(rows), self.stage, self.listed)
        self.assertTrue(good["match"], good)
        rows[0] = (rows[0][0], "0" * 64)
        rows.append((str(self.root / "elsewhere.txt"), "1" * 64))
        bad = release_files.manifest_check(self._manifest(rows), self.stage, self.listed)
        self.assertFalse(bad["match"])
        self.assertEqual(len(bad["changed"]), 1)
        self.assertEqual(len(bad["outside_the_packaged_folder"]), 1)

    def test_the_checksums_are_written_last_from_the_exact_files_and_confirmed(self) -> None:
        upload = self.root / "upload"
        upload.mkdir()
        (upload / "MediaManglers-Setup.exe").write_bytes(b"setup")
        (upload / "portable.zip").write_bytes(b"zip")
        answer = release_files.sha256sums(upload, upload / "SHA256SUMS.txt")
        self.assertEqual(answer["files"], ["MediaManglers-Setup.exe", "portable.zip"])
        lines = (upload / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines, [f"{hashlib.sha256(b'setup').hexdigest()}  MediaManglers-Setup.exe",
                                 f"{hashlib.sha256(b'zip').hexdigest()}  portable.zip"])


class InstallerScriptTests(unittest.TestCase):
    def test_per_user_with_no_administrator_rights_into_one_fixed_folder(self) -> None:
        setup = _directives()
        self.assertEqual(setup["PrivilegesRequired"], "lowest")
        self.assertNotIn("PrivilegesRequiredOverridesAllowed", setup)
        self.assertEqual(setup["DefaultDirName"], r"{userpf}\Media Manglers")
        self.assertEqual(setup["DisableDirPage"], "yes")
        self.assertEqual(setup["UsePreviousAppDir"], "no")

    def test_nothing_on_path_and_no_file_types_claimed(self) -> None:
        setup = _directives()
        self.assertEqual(setup["ChangesEnvironment"], "no")
        self.assertEqual(setup["ChangesAssociations"], "no")
        self.assertNotRegex(ISS, r"(?im)^\[Registry\]")
        self.assertNotRegex(ISS, r"(?i)ValueName:\s*\"?Path")

    def test_setup_never_closes_media_manglers_and_asks_at_start_and_again_before_copying(self) -> None:
        setup = _directives()
        self.assertEqual(setup["CloseApplications"], "no")
        self.assertEqual(setup["RestartApplications"], "no")
        self.assertEqual(setup["AppMutex"], app_locks.RUNNING_LOCK)
        self.assertIn(f"RunningLock = '{app_locks.RUNNING_LOCK}';", ISS)
        prepare = ISS[ISS.index("function PrepareToInstall"):ISS.index("{ The uninstaller")]
        self.assertIn("CheckForMutexes(RunningLock)", prepare)
        self.assertIn("Setup changed nothing", prepare)
        running = re.search(r"^SetupAppRunningError=(.*)$", ISS, re.M).group(1)
        self.assertIn("Setup does not close it for you", running)

    def test_update_and_repair_clear_the_folders_setup_owns_before_copying(self) -> None:
        deleted = re.findall(r'Type:\s*filesandordirs;\s*Name:\s*"\{app\}\\([^"]+)"', _setup_section("InstallDelete"))
        for folder in ("_internal", "python-core", "runtime"):
            self.assertIn(folder, deleted)
        files = _setup_section("Files")
        self.assertIn("ignoreversion", files)
        self.assertIn("recursesubdirs", files)

    def test_setups_own_leftovers_from_a_cut_off_update_are_removed_by_the_next_run_and_by_uninstall(self) -> None:
        # Wave I-C, run 7 in Windows Sandbox: an update stopped by a held file left Inno Setup's temporary copy of the
        # new program (is-XXXXXXXXXX.tmp) beside the old one, and neither the repair nor the uninstaller removed it.
        leftovers = r'(?m)^Type:\s*files;\s*Name:\s*"\{app\}\\is-\*\.tmp"\s*$'
        self.assertRegex(_setup_section("InstallDelete"), leftovers)
        self.assertRegex(_setup_section("UninstallDelete"), leftovers)

    def test_an_older_installer_refuses_in_one_sentence(self) -> None:
        self.assertIn("'A newer version of Media Manglers (' + Installed + ') is already installed; this installer "
                      "has the older version ' + ThisVersion + ' and will not replace it.'", ISS)
        start = ISS[ISS.index("function InitializeSetup"):ISS.index("function PrepareToInstall")]
        self.assertIn("CompareVersions(Installed, ThisVersion) > 0", start)
        self.assertIn("Result := False", start)

    def test_uninstall_keeps_data_unless_the_one_unticked_box_is_ticked(self) -> None:
        ask = ISS[ISS.index("function AskAboutData"):ISS.index("function InitializeUninstall")]
        self.assertIn("Box.Caption := 'Also remove my settings and library';", ask)
        self.assertIn("Box.Checked := False;", ask)
        self.assertEqual(ISS.count("TNewCheckBox.Create"), 1, "one box")
        steps = ISS[ISS.index("procedure CurUninstallStepChanged"):]
        self.assertIn("RunFileStep('remove-addons')", steps)
        self.assertIn("if RemoveData then", steps)
        self.assertIn("RunFileStep('remove-data')", steps)
        self.assertLess(steps.index("usUninstall"), steps.index("usPostUninstall"),
                        "the file steps run before Inno removes the program and its Python")
        run = ISS[ISS.index("function RunFileStep"):ISS.index("procedure CurUninstallStepChanged")]
        self.assertIn(r"{app}\runtime\python\pythonw.exe", run, "no console window")
        self.assertIn("SW_HIDE", run)
        self.assertIn("-B -m media_manglers file-step ", run)

    def test_shortcuts_and_the_test_build_title(self) -> None:
        icons = _setup_section("Icons")
        self.assertIn(r'"{autoprograms}\Video Mangler Workbench"', icons)
        self.assertIn(r'"{autodesktop}\Video Mangler Workbench"', icons)
        self.assertNotIn("unchecked", _setup_section("Tasks"), "the desktop shortcut box is ticked by default")
        self.assertIn('#define TitleNote " - Test build - not for public release"', ISS)
        # Setup's title is "Setup - <AppVerName>" while the welcome page is off (Inno's WizardForm); the note is in
        # AppVerName once, and added to the uninstaller's title, which uses the bare AppName.
        setup = _directives()
        self.assertEqual(setup["DisableWelcomePage"], "yes")
        self.assertEqual(setup["AppVerName"], "Media Manglers {#AppVersion}{#TitleNote}")
        self.assertNotIn("SetupWindowTitle=", ISS)
        self.assertIn("UninstallAppFullTitle=%1 Uninstall{#TitleNote}", ISS)

    def test_signing_step_b_is_present_and_switched_off(self) -> None:
        self.assertIn("#ifndef Sign\n  #define Sign 0", ISS)
        self.assertIn("SignTool=mmsign", ISS)
        self.assertIn("SignedUninstaller=no", ISS)

    def test_its_words_never_advise_switching_protection_off(self) -> None:
        texts = re.findall(r"'([^']{20,})'", ISS) + re.findall(r"^[A-Za-z]+=(.{20,})$", _setup_section("Messages"),
                                                                re.M)
        self.assertGreater(len(texts), 8)
        for text in texts:
            for word in FORBIDDEN_ADVICE:
                self.assertNotIn(word, text.casefold(), text)

    def test_the_script_is_plain_ascii(self) -> None:
        # Inno Setup 7 refuses a byte that is not valid in the script's code page.
        (INSTALLER / "MediaManglers.iss").read_bytes().decode("ascii")


class PublicTextTests(unittest.TestCase):
    """The README guidance and the release-notes text of installer plan section 6."""

    def test_the_readme_explains_both_editions(self) -> None:
        readme = " ".join((REPO_ROOT / "README.md").read_text(encoding="utf-8").split())
        for text in ("## Installing Media Manglers on Windows",
                     "its settings and downloads are kept in your Windows user profile, not in the ZIP folder, so "
                     "they do not travel with the folder; both editions share them",
                     "It installs for your Windows account only, needs no administrator rights, and adds a Start "
                     "menu entry and a desktop shortcut.",
                     "To update, run the newer installer. To repair, run the same installer again.",
                     r"`%LOCALAPPDATA%\MediaManglers\addons`",
                     "Uninstalling keeps your data unless you tick \"Also remove my settings and library\".",
                     "choose **More info**, then **Run anyway**",
                     "Windows may block this release; compatibility with Smart App Control has not been verified yet."):
            self.assertIn(text, readme)

    def test_the_release_notes_draft_has_the_plans_sentences(self) -> None:
        notes = " ".join((REPO_ROOT / "docs" / "release-notes" / "RELEASE_NOTES_v0.12.0_DRAFT.txt")
                         .read_text(encoding="utf-8").split())
        for text in ("The portable ZIP now includes the same tools as the installer.",
                     "\"Windows protected your PC\": choose More info, then Run anyway.",
                     "There is no way to allow a single app under Smart App Control.",
                     "Coming from an earlier build", "Older test builds are not supported."):
            self.assertIn(text, notes)
        self.assertNotIn("turn off", notes.casefold())


class BuildScriptTests(unittest.TestCase):
    def test_inno_setup_is_pinned_and_checked_file_by_file(self) -> None:
        inno = TOOLS_LOCK["tools"]["inno_setup"]
        self.assertEqual(inno["version"], "7.1.1")
        self.assertRegex(inno["installer"]["sha256"], r"^[0-9a-f]{64}$")
        self.assertIn("ISCC.exe", inno["files_sha256"])
        self.assertIn("/PORTABLE=1", inno["how_to_obtain"])
        self.assertIn("foreach ($pin in $toolsLock.files_sha256.PSObject.Properties)", BUILD)

    def test_the_steps_run_in_the_plans_order_with_the_checksums_last(self) -> None:
        order = ["# 1. Checks", "# 2. The Workbench", "# 3. The one packaged application folder", "# 4. Signing step A",
                 "# 5. The build-only file list", "# 6. Privacy check", "# 7. The portable ZIP", "# 8. The installer",
                 "# 9. The exact release files", "# 10. Checksums, last", "# 11. What was built"]
        positions = [BUILD.index(step) for step in order]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(BUILD.count("sha256sums --folder $upload"), 1)
        after = BUILD[BUILD.index("# 10. Checksums, last"):]
        self.assertNotIn("Copy-Item", after, "nothing in upload\\ changes after the checksums")

    def test_both_editions_come_from_the_one_folder_and_are_privacy_checked_by_contents(self) -> None:
        self.assertIn("zip --folder $stage", BUILD)
        self.assertIn('"/DStageDir=$stage"', BUILD)
        self.assertIn("paths --zip-contents $stage", BUILD)
        self.assertIn("paths --zip-contents $zip", BUILD)
        self.assertIn("manifest --manifest $manifest --stage $stage --list $fileList", BUILD)

    def test_signing_steps_are_present_and_switched_off(self) -> None:
        self.assertIn('Invoke-SigningStep "A"', BUILD)
        self.assertIn('Invoke-SigningStep "B"', BUILD)
        self.assertIn("[switch]$Sign", BUILD)
        self.assertIn("there is no signing certificate yet", BUILD)

    def test_a_build_not_for_release_says_so_in_both_names(self) -> None:
        self.assertIn('$note = if ($testBuild) { "-Test-build-not-for-public-release" } else { "" }', BUILD)
        self.assertIn('$zipName = "MediaManglers-v$version-portable-windows-x64$note.zip"', BUILD)
        self.assertIn('$setupBase = "MediaManglers-Setup-v$version-windows-x64$note"', BUILD)
        self.assertIn("publish_blockers", BUILD)

    def test_a_clean_build_can_be_marked_for_testing_only(self) -> None:
        # With no FFmpeg publish blocker left, a CLEAN build at VERSION would otherwise look releasable.
        # Not named -TestBuild: PowerShell names ignore case, so it would be the same variable as $testBuild below.
        self.assertIn("[switch]$TestOnly", BUILD)
        self.assertIn('if ($TestOnly) { $notForRelease += "Built for testing only (-TestOnly)." }', BUILD)
        self.assertLess(BUILD.index("if ($TestOnly)"), BUILD.index("$testBuild = $notForRelease.Count -gt 0"))

    def test_every_folder_given_becomes_a_full_path_before_inno_setup_sees_it(self) -> None:
        # ISCC reads a relative path against the script's own folder (tools\installer), not the build's.
        self.assertIn("$OutRoot = Get-FullPath $OutRoot", BUILD)
        self.assertIn("$InnoSetupDir = Get-FullPath $InnoSetupDir", BUILD)
        self.assertLess(BUILD.index("$OutRoot = Get-FullPath $OutRoot"), BUILD.index('$out = Join-Path $OutRoot'))

    def test_temporary_files_stay_in_the_builds_own_folder(self) -> None:
        self.assertIn('$tmp = Join-Path $out "tmp"', BUILD)
        self.assertIn("$env:TMP = $tmp", BUILD)
        self.assertIn("$env:TMP, $env:TEMP = $oldTmp, $oldTemp", BUILD)


if __name__ == "__main__":
    unittest.main()
