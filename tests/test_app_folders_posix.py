"""The app's own folders on macOS and Linux (cross-platform plan, item D1).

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

from media_manglers.core import user_folders  # noqa: E402
from media_manglers_workbench import settings as workbench_settings  # noqa: E402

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


if __name__ == "__main__":
    unittest.main()
