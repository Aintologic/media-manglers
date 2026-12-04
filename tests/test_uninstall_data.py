"""Installer plan, Stage 6: the uninstaller's "Also remove my settings and library", through the shared safe file helper.

``file-step remove-data`` moves the two data folders to the Recycle Bin, each as a new file step: another program
holding a file is waited for by the clock and named, a folder that holds one of the user's output folders is left in
place and listed, and nothing is deleted for good without Windows asking. The real Recycle Bin is used only in Windows
Sandbox (installer plan 3.9, run 9); here the shell is replaced, and a real rename stands in for it where a held file
must really refuse the move. Holds come from ``tests/outside_holder.py``, never from real antivirus.
"""

from __future__ import annotations

import ctypes
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))
sys.path.insert(0, str(REPO_ROOT / "tests"))

from media_manglers import cli  # noqa: E402
from media_manglers.core import file_steps, safe_write, user_folders  # noqa: E402
from media_manglers.core.safe_write import FileInUse, FileStepRefused, NotRecycled, StepBudget  # noqa: E402
from outside_holder import OutsideHolder  # noqa: E402

FORBIDDEN_ADVICE = ("exclu", "allow list", "allowlist", "whitelist", "turn off", "switch off", "disable",
                    "real-time protection", "antivirus setting", "defender setting")


class DataCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.bin = self.root / "recycle-bin"
        self.bin.mkdir()
        self.env = {user_folders.WORKBENCH_APPDATA_ENV: str(self.root / "roaming"),
                    user_folders.WORKBENCH_LOCALAPPDATA_ENV: str(self.root / "local")}
        patcher = mock.patch.dict(os.environ, self.env)
        patcher.start()
        self.addCleanup(patcher.stop)

    def tearDown(self) -> None:
        for path in self.root.rglob("*"):
            try:
                os.chmod(path, stat.S_IWRITE | stat.S_IREAD)
            except OSError:
                pass
        self.temp.cleanup()

    def _file(self, relative: str, text: str = "data") -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def recycler(self, target: Path) -> None:
        """A stand-in Recycle Bin: the whole folder renamed into a bin folder on the same drive, as the shell does."""
        os.rename(target, self.bin / f"{len(list(self.bin.iterdir()))}-{target.name}")

    def settings(self, values: dict) -> None:
        self._file("roaming/MediaManglers/workbench/settings.json", json.dumps({"settings": values}))


class DataFolderTests(DataCase):
    def test_the_two_data_folders_follow_the_workbench_overrides(self) -> None:
        self.assertEqual(user_folders.data_folders(),
                         [self.root / "roaming" / "MediaManglers", self.root / "local" / "MediaManglers"])
        self.assertEqual(user_folders.addons_root().parent, user_folders.data_folders()[1],
                         "the add-ons are removed first, from inside the local data folder")

    def test_without_overrides_they_are_the_users_app_data_folders(self) -> None:
        with mock.patch.dict(os.environ, {}, clear=False):
            for name in self.env:
                os.environ.pop(name, None)
            roaming, local = user_folders.data_folders()
        self.assertEqual(roaming, user_folders.settings_root() / "MediaManglers")
        self.assertEqual(local, user_folders.local_data_root() / "MediaManglers")


class RemoveDataTests(DataCase):
    def test_both_folders_go_to_the_recycle_bin_and_nothing_else_is_touched(self) -> None:
        self.settings({"output_folder": str(self.root / "Videos" / "Media Mangler")})
        self._file("local/MediaManglers/Workbench/library/raw-bin-library.sqlite", "library")
        output = self._file("Videos/Media Mangler/package/transcript.txt", "an output")
        model = self._file("profile/.cache/whisper/base.en.pt", "a model")
        result = file_steps.remove_data(recycler=self.recycler)
        self.assertEqual(result["left"], [])
        self.assertEqual(len(result["recycled"]), 2)
        self.assertFalse((self.root / "roaming" / "MediaManglers").exists())
        self.assertFalse((self.root / "local" / "MediaManglers").exists())
        self.assertEqual(sorted(path.name for path in self.bin.iterdir()), ["0-MediaManglers", "1-MediaManglers"])
        self.assertTrue((self.bin / "1-MediaManglers" / "Workbench" / "library" / "raw-bin-library.sqlite").is_file(),
                        "the library can be restored from the Recycle Bin")
        self.assertEqual(output.read_text(encoding="utf-8"), "an output")
        self.assertEqual(model.read_text(encoding="utf-8"), "a model")
        self.assertIn("moved to the Recycle Bin", result["message"])

    def test_a_data_folder_holding_an_output_folder_is_left_and_listed(self) -> None:
        inside = self.root / "local" / "MediaManglers" / "my packages"
        self.settings({"output_folder": str(self.root / "Videos"), "recent_output_folders": [str(inside)]})
        package = self._file("local/MediaManglers/my packages/run/transcript.txt", "an output")
        result = file_steps.remove_data(recycler=self.recycler)
        self.assertEqual(result["recycled"], [str(self.root / "roaming" / "MediaManglers")])
        self.assertEqual([item["path"] for item in result["left"]], [str(self.root / "local" / "MediaManglers")])
        self.assertIn("outputs are never removed", result["left"][0]["reason"])
        self.assertEqual(package.read_text(encoding="utf-8"), "an output", "outputs are never touched")

    def test_an_output_folder_named_in_a_profile_protects_it_too(self) -> None:
        self.settings({})
        self._file("roaming/MediaManglers/workbench/profiles/racing.json",
                   json.dumps({"settings": {"race_video_output_folder": str(self.root / "roaming" / "MediaManglers"
                                                                            / "edits")}}))
        result = file_steps.remove_data(recycler=self.recycler)
        self.assertEqual([item["path"] for item in result["left"]], [str(self.root / "roaming" / "MediaManglers")])

    def test_nothing_there_says_so(self) -> None:
        result = file_steps.remove_data(recycler=self.recycler)
        self.assertEqual((result["recycled"], result["left"]), ([], []))
        self.assertEqual(result["message"], "There were no settings or library to remove.")

    def test_a_held_file_is_waited_for_then_named_and_the_folder_stays_whole(self) -> None:
        held = self._file("local/MediaManglers/Workbench/library/raw-bin-library.sqlite", "library")
        self._file("roaming/MediaManglers/workbench/settings.json", "{}")
        with OutsideHolder(held, forever=True) as holder:
            result = file_steps.remove_data(recycler=self.recycler,
                                            budget_factory=lambda: StepBudget(per_file=1.5, per_step=3.0))
        self.assertEqual(result["recycled"], [str(self.root / "roaming" / "MediaManglers")])
        self.assertEqual(len(result["left"]), 1)
        left = result["left"][0]
        self.assertEqual(left["path"], str(self.root / "local" / "MediaManglers"))
        self.assertIn(holder.pid, [item["pid"] for item in left["holders"]])
        self.assertIn(f"(process {holder.pid})", left["reason"])
        self.assertEqual(held.read_text(encoding="utf-8"), "library", "nothing was lost or moved")
        for word in FORBIDDEN_ADVICE:
            self.assertNotIn(word, result["message"].casefold())

    def test_a_brief_hold_is_waited_out(self) -> None:
        held = self._file("local/MediaManglers/Workbench/logs/workbench.log", "log")
        with OutsideHolder(held, seconds=1.0):
            result = file_steps.remove_data(recycler=self.recycler)
        self.assertEqual(result["left"], [])
        self.assertEqual(len(result["recycled"]), 1)


class RecycleTests(DataCase):
    def test_only_a_path_inside_its_folder_is_moved(self) -> None:
        outside = self._file("elsewhere/keep.txt")
        with self.assertRaises(FileStepRefused):
            safe_write.recycle(outside.parent, within=self.root / "local", recycler=self.recycler)
        self.assertTrue(outside.exists())

    def test_a_folder_the_shell_left_in_place_is_reported(self) -> None:
        folder = self._file("local/MediaManglers/x.txt").parent
        with self.assertRaises(NotRecycled):
            safe_write.recycle(folder, within=folder.parent, recycler=lambda path: None)
        self.assertTrue(folder.exists())

    def test_the_shell_is_asked_to_recycle_with_windows_own_permanent_delete_question_on(self) -> None:
        folder = self._file("local/MediaManglers/x.txt").parent
        seen = {}

        class Shell:
            class SHFileOperationW:  # noqa: N801 - the Windows function's own name
                argtypes = None
                restype = None

                def __new__(cls, pointer):
                    operation = pointer._obj
                    seen.update(func=operation.wFunc, flags=operation.fFlags, path=operation.pFrom,
                                to=operation.pTo)
                    return 0

        with mock.patch("ctypes.WinDLL", return_value=Shell()):
            safe_write._shell_recycle(folder)
        self.assertEqual(seen["func"], 3, "FO_DELETE")
        for flag in (0x40, 0x4000, 0x10, 0x400):  # ALLOWUNDO, WANTNUKEWARNING, NOCONFIRMATION, NOERRORUI
            self.assertTrue(seen["flags"] & flag, hex(flag))
        self.assertTrue(seen["path"].startswith(os.path.abspath(str(folder))))
        self.assertIsNone(seen["to"])

    def test_the_shells_answers(self) -> None:
        folder = self._file("local/MediaManglers/x.txt").parent

        def shell(code: int, aborted: bool):
            class Shell:
                class SHFileOperationW:  # noqa: N801
                    argtypes = None
                    restype = None

                    def __new__(cls, pointer):
                        pointer._obj.fAnyOperationsAborted = aborted
                        return code
            return Shell()

        with mock.patch("ctypes.WinDLL", return_value=shell(0, True)):
            with self.assertRaises(NotRecycled):
                safe_write._shell_recycle(folder)
        for code, winerror in ((32, 32), (0x78, 5), (5, 5)):
            with mock.patch("ctypes.WinDLL", return_value=shell(code, False)):
                with self.assertRaises(OSError) as raised:
                    safe_write._shell_recycle(folder)
                self.assertEqual(raised.exception.winerror, winerror)
                self.assertTrue(safe_write._is_hold(raised.exception, folder), "a held file is waited for")
        with mock.patch("ctypes.WinDLL", return_value=shell(0x7C, False)):
            with self.assertRaises(OSError) as raised:
                safe_write._shell_recycle(folder)
            self.assertFalse(safe_write._is_hold(raised.exception, folder))

    def test_the_structure_matches_windows_on_64_bit(self) -> None:
        # SHFILEOPSTRUCTW on x64: hwnd 8, wFunc 4 (+4), pFrom 8, pTo 8, fFlags 2 (+2), fAnyOperationsAborted 4,
        # hNameMappings 8, lpszProgressTitle 8: 56 bytes.
        if ctypes.sizeof(ctypes.c_void_p) != 8:
            self.skipTest("64-bit layout")
        captured = {}

        class Shell:
            class SHFileOperationW:  # noqa: N801
                argtypes = None
                restype = None

                def __new__(cls, pointer):
                    captured["size"] = ctypes.sizeof(pointer._obj)
                    return 0

        folder = self._file("local/MediaManglers/x.txt").parent
        with mock.patch("ctypes.WinDLL", return_value=Shell()):
            safe_write._shell_recycle(folder)
        self.assertEqual(captured["size"], 56)


class CommandTests(DataCase):
    def _run(self, *argv: str) -> int:
        return cli.main(["file-step", *argv])

    def test_remove_data_writes_its_result_in_plain_words_and_fails_while_something_is_left(self) -> None:
        message = self.root / "message.txt"
        answer = {"recycled": ["A"], "left": [{"path": "B", "reason": "it holds your output folder C"}],
                  "message": "Your settings and library were moved to the Recycle Bin: A.\nLeft where it is: B. it"}
        with mock.patch.object(file_steps, "remove_data", return_value=answer):
            code = self._run("remove-data", "--result-file", str(self.root / "r.json"), "--message-file", str(message))
        self.assertEqual(code, 1)
        self.assertEqual(message.read_text(encoding="utf-8").splitlines(), answer["message"].splitlines())
        self.assertFalse(json.loads((self.root / "r.json").read_text(encoding="utf-8"))["ok"])
        answer["left"][0]["holders"] = [{"pid": 7, "name": "scanner.exe", "kind": "program", "service": ""}]
        with mock.patch.object(file_steps, "remove_data", return_value=answer):
            self.assertEqual(self._run("remove-data", "--result-file", str(self.root / "r2.json")), 2)
        answer["left"] = []
        with mock.patch.object(file_steps, "remove_data", return_value=answer):
            self.assertEqual(self._run("remove-data", "--result-file", str(self.root / "r3.json")), 0)

    def test_remove_addons_writes_its_message_too(self) -> None:
        message = self.root / "message.txt"
        self.assertEqual(self._run("remove-addons", "--result-file", str(self.root / "r.json"), "--message-file",
                                   str(message)), 0)
        self.assertEqual(message.read_text(encoding="utf-8").strip(), "There were no downloaded add-ons to remove.")

    def test_a_refusal_gives_its_reason_as_the_message(self) -> None:
        message = self.root / "message.txt"
        with mock.patch.object(file_steps, "remove_addons", side_effect=FileInUse("x could not be removed")):
            self.assertEqual(self._run("remove-addons", "--result-file", str(self.root / "r.json"),
                                       "--message-file", str(message)), 2)
        self.assertEqual(message.read_text(encoding="utf-8").strip(), "x could not be removed")

    def test_the_real_command_runs_in_its_own_python(self) -> None:
        # The uninstaller runs exactly this, hidden: python -B -m media_manglers file-step <action> --message-file F.
        message = self.root / "m.txt"
        env = {**os.environ, "PYTHONPATH": str(REPO_ROOT / "src"), **self.env}
        run = subprocess.run([sys.executable, "-B", "-m", "media_manglers", "file-step", "remove-data",
                              "--message-file", str(message)], capture_output=True, text=True, timeout=120, env=env,
                             cwd=str(self.root), check=False)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(message.read_text(encoding="utf-8").strip(), "There were no settings or library to remove.")


if __name__ == "__main__":
    unittest.main()
