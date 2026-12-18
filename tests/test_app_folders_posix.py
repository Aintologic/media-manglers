"""The app's own folders and its own tools on macOS and Linux (cross-platform plan, items D1 and D2).

D1: the Workbench's settings, logs and temporary folder follow the same rule as the library and add-ons
(``user_folders``), so on a Mac they are never split between a Windows-style ``~/AppData`` and
``~/Library/Application Support``. D2: Media Manglers' own FFmpeg and private Python are found by this system's
file names (no ``.exe`` and no backslashes off Windows). Windows is unchanged; its own tests cover it.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "src"))

from media_manglers.core import private_runtime, user_folders  # noqa: E402
from media_manglers_workbench import settings as workbench_settings  # noqa: E402
from media_manglers_workbench import tool_sources  # noqa: E402

OVERRIDES = (workbench_settings.APPDATA_OVERRIDE_ENV, workbench_settings.LOCALAPPDATA_OVERRIDE_ENV)


@unittest.skipIf(os.name == "nt", "the macOS and Linux folder rule; Windows keeps APPDATA and LOCALAPPDATA")
class OneFolderRuleTests(unittest.TestCase):
    def _without_overrides(self) -> mock._patch_dict:
        environ = {key: value for key, value in os.environ.items() if key not in OVERRIDES}
        return mock.patch.dict(os.environ, environ, clear=True)

    def test_on_linux_settings_and_logs_follow_the_xdg_folders(self) -> None:
        with tempfile.TemporaryDirectory() as temp, self._without_overrides(), \
                mock.patch.object(sys, "platform", "linux"), \
                mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": f"{temp}/config", "XDG_STATE_HOME": f"{temp}/state",
                                             "APPDATA": f"{temp}/not-this", "LOCALAPPDATA": f"{temp}/not-this"}):
            self.assertEqual(workbench_settings.default_settings_root(), Path(temp, "config", "MediaManglers", "workbench"))
            self.assertEqual(workbench_settings.default_log_folder(),
                             Path(temp, "state", "MediaManglers", "Workbench", "logs"))
            self.assertEqual(workbench_settings.default_temp_folder(),
                             Path(temp, "state", "MediaManglers", "Workbench", "temp"))
            self.assertEqual(workbench_settings.roaming_appdata_root(), user_folders.settings_root())
            self.assertEqual(workbench_settings.local_appdata_root(), user_folders.local_data_root())

    def test_on_macos_everything_is_in_application_support(self) -> None:
        with tempfile.TemporaryDirectory() as temp, self._without_overrides(), \
                mock.patch.object(sys, "platform", "darwin"), mock.patch.object(Path, "home", return_value=Path(temp)):
            support = Path(temp, "Library", "Application Support")
            self.assertEqual(workbench_settings.default_settings_root(), support / "MediaManglers" / "workbench")
            self.assertEqual(workbench_settings.default_log_folder(), support / "MediaManglers" / "Workbench" / "logs")
            self.assertEqual(user_folders.addons_root().parent.parent, support,
                             "the add-ons, the settings and the logs share one place")
            for folder in (workbench_settings.default_settings_root(), workbench_settings.default_log_folder(),
                           workbench_settings.default_temp_folder()):
                self.assertNotIn("AppData", folder.parts)

    def test_the_test_and_build_overrides_still_win(self) -> None:
        with tempfile.TemporaryDirectory() as temp, \
                mock.patch.dict(os.environ, {OVERRIDES[0]: f"{temp}/roaming", OVERRIDES[1]: f"{temp}/local"}):
            self.assertEqual(workbench_settings.roaming_appdata_root(), Path(temp, "roaming"))
            self.assertEqual(workbench_settings.local_appdata_root(), Path(temp, "local"))


class OwnToolNameTests(unittest.TestCase):
    def test_program_names_per_system(self) -> None:
        self.assertEqual(private_runtime.executable_name("ffmpeg", "win32"), "ffmpeg.exe")
        self.assertEqual(private_runtime.executable_name("ffmpeg", "darwin"), "ffmpeg")
        self.assertEqual(private_runtime.executable_name("ffprobe", "linux"), "ffprobe")

    def test_the_private_python_path_per_system(self) -> None:
        app = Path("app")
        self.assertEqual(private_runtime.private_python_path(app, "win32"), app / "runtime" / "python" / "python.exe")
        self.assertEqual(private_runtime.private_python_path(app, "darwin"),
                         app / "runtime" / "python" / "bin" / "python3")


@unittest.skipIf(os.name == "nt", "the macOS and Linux layout of the packaged application folder")
class PosixPackagedFolderTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temp = tempfile.TemporaryDirectory()
        self.app = Path(self._temp.name) / "Media Manglers"
        (self.app / "runtime" / "python" / "bin").mkdir(parents=True)
        (self.app / "runtime" / "ffmpeg" / "bin").mkdir(parents=True)
        (self.app / private_runtime.APP_MARKER).write_text("", encoding="utf-8")
        self.python = self.app / "runtime" / "python" / "bin" / "python3.12"
        self.python.write_text("", encoding="utf-8")
        (self.app / "runtime" / "python" / "bin" / "python3").symlink_to("python3.12")
        for tool in ("ffmpeg", "ffprobe"):
            (self.app / "runtime" / "ffmpeg" / "bin" / tool).write_text("", encoding="utf-8")

    def tearDown(self) -> None:
        self._temp.cleanup()

    def test_our_private_python_is_known_by_its_posix_name_and_folder(self) -> None:
        launcher = self.app / "runtime" / "python" / "bin" / "python3"
        self.assertTrue(private_runtime.is_private_python(launcher))
        self.assertEqual(private_runtime.app_folder(launcher), self.app.resolve())
        self.assertEqual(private_runtime.runtime_folder(launcher), self.app.resolve() / "runtime")
        self.assertEqual(private_runtime.private_python_path(self.app), launcher)

    def test_a_python_elsewhere_is_not_ours(self) -> None:
        other = Path(self._temp.name) / "bin" / "python3"
        other.parent.mkdir()
        other.write_text("", encoding="utf-8")
        self.assertFalse(private_runtime.is_private_python(other))
        (self.app / private_runtime.APP_MARKER).unlink()
        self.assertFalse(private_runtime.is_private_python(self.python), "no packaged application folder around it")

    def test_the_bundled_ffmpeg_and_python_are_found(self) -> None:
        runtime = self.app / "runtime"
        self.assertEqual(tool_sources.bundled_tool("ffmpeg", runtime), str(runtime / "ffmpeg" / "bin" / "ffmpeg"))
        self.assertEqual(tool_sources.bundled_tool("ffprobe", runtime), str(runtime / "ffmpeg" / "bin" / "ffprobe"))
        self.assertEqual(tool_sources.bundled_tool("python", runtime), str(runtime / "python" / "bin" / "python3"))
        for key in ("ffmpeg", "ffprobe", "python"):
            with self.subTest(key=key):
                self.assertTrue(Path(tool_sources.bundled_tool(key, runtime)).exists())
                self.assertNotIn("\\", tool_sources.bundled_tool(key, runtime))
        self.assertEqual(private_runtime.bundled_ffmpeg_path("ffmpeg", self.python),
                         self.app.resolve() / "runtime" / "ffmpeg" / "bin" / "ffmpeg")


if __name__ == "__main__":
    unittest.main()
