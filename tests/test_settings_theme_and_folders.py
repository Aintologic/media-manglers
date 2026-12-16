"""Settings: the System theme follows Windows, and every folder field has a Browse… button (v0.12.0 usability wave).

System used to draw with Qt's plain colours, an in-between look that was neither Dark nor Light. It now draws with
the app's own Dark or Light theme, whichever matches the app mode Windows is set to, and follows Windows when it
changes while the app is open. The folder fields on Settings (default input, default output, cache, log and
temporary files) could only be typed; each now has Browse… beside it, and typing still works.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from PySide6.QtCore import QDir, Qt  # noqa: E402
from PySide6.QtGui import QPalette  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

from media_manglers_workbench import theme  # noqa: E402
from media_manglers_workbench.app import WorkbenchWindow  # noqa: E402
from media_manglers_workbench.runner import FakeRunner  # noqa: E402
from media_manglers_workbench.settings import SETTINGS_SCHEMA_VERSION  # noqa: E402
from media_manglers_workbench.ui_parts import button_kind  # noqa: E402
from qt_input import bring_to_front, click  # noqa: E402
from tests.test_workbench_review_media_inbox import _ready_resources  # noqa: E402

FOLDER_KEYS = ("default_input_folder", "output_folder", "cache_folder", "log_folder", "temp_folder")


def _hints(scheme: str) -> SimpleNamespace:
    """A stand-in application whose style hints report ``scheme`` ("Dark", "Light" or "Unknown")."""

    return SimpleNamespace(styleHints=lambda: SimpleNamespace(colorScheme=lambda: SimpleNamespace(name=scheme)))


class SystemThemeRuleTests(unittest.TestCase):
    def test_dark_and_light_are_what_they_say(self) -> None:
        for app in (None, _hints("Dark"), _hints("Light")):
            self.assertEqual(theme.resolve_theme(app, "Dark"), "dark")
            self.assertEqual(theme.resolve_theme(app, "Light"), "light")
            self.assertEqual(theme.resolve_theme(app, ""), "dark", "no choice is the default, Dark")

    def test_system_is_the_app_mode_windows_reports(self) -> None:
        self.assertEqual(theme.resolve_theme(_hints("Dark"), "System"), "dark")
        self.assertEqual(theme.resolve_theme(_hints("Light"), " system "), "light")

    def test_when_qt_cannot_tell_windows_own_setting_decides_and_then_dark(self) -> None:
        for light, expected in ((True, "light"), (False, "dark"), (None, "dark")):
            with self.subTest(apps_use_light_theme=light), \
                    patch.object(theme, "windows_apps_use_light_theme", return_value=light):
                self.assertEqual(theme.system_theme(_hints("Unknown")), expected)
                self.assertEqual(theme.system_theme(None), expected)

    def test_windows_own_setting_reads_as_light_dark_or_not_known(self) -> None:
        self.assertIn(theme.windows_apps_use_light_theme(), (True, False, None))
        with patch.object(sys, "platform", "linux"):
            self.assertIsNone(theme.windows_apps_use_light_theme())


class SystemThemeLooksTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self) -> None:
        theme.apply_theme(self.app, "Dark", 100)

    def _assert_drawn_with(self, name: str) -> None:
        tokens = theme.LIGHT_TOKENS if name == "light" else theme.DARK_TOKENS
        self.assertEqual(theme.current_theme(), name)
        palette = self.app.palette()
        self.assertEqual(palette.color(QPalette.ColorRole.Window).name().lower(), tokens["ground"].lower())
        self.assertEqual(palette.color(QPalette.ColorRole.WindowText).name().lower(), tokens["text"].lower())
        self.assertEqual(self.app.styleSheet(), theme.build_stylesheet(name, 100),
                         "the whole stylesheet of that theme: its buttons, arrows and ticks too")

    def test_system_draws_exactly_like_the_theme_windows_is_set_to(self) -> None:
        for windows, expected in (("dark", "dark"), ("light", "light")):
            with self.subTest(windows=windows), patch.object(theme, "system_theme", return_value=windows):
                theme.apply_theme(self.app, "System", 100)
                self._assert_drawn_with(expected)

    def test_no_in_between_look_is_left(self) -> None:
        with patch.object(theme, "system_theme", return_value="dark"):
            theme.apply_theme(self.app, "System", 100)
        self.assertIn("QPushButton", self.app.styleSheet(), "not the one-line font sheet System used to set")
        self.assertNotEqual(self.app.palette().color(QPalette.ColorRole.Window),
                            self.app.style().standardPalette().color(QPalette.ColorRole.Window))


class _WindowCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.windows: list[WorkbenchWindow] = []

    def tearDown(self) -> None:
        for window in self.windows:
            window._closing_after_smoke = True
            window.close()
        self.app.processEvents()
        theme.apply_theme(self.app, "Dark", 100)
        self.temp.cleanup()

    def _window(self, **settings) -> WorkbenchWindow:
        path = self.root / "settings.json"
        path.write_text(json.dumps({"schemaVersion": SETTINGS_SCHEMA_VERSION, "settings": {
            "log_folder": str(self.root / "logs"), "temp_folder": str(self.root / "temp"),
            "output_folder": str(self.root / "out"), **settings}}), encoding="utf-8")
        window = WorkbenchWindow(settings_path=path, profiles_dir=self.root / "profiles", runner_factory=FakeRunner,
                                 resources=_ready_resources())
        self.windows.append(window)
        window.show()
        self.app.processEvents()
        return window


class SystemThemeWindowTests(_WindowCase):
    def test_with_system_chosen_the_app_follows_windows_while_it_is_open(self) -> None:
        with patch.object(theme, "system_theme", return_value="dark"):
            window = self._window(theme="System")
        self.assertEqual(theme.current_theme(), "dark")
        with patch.object(theme, "system_theme", return_value="light"):
            self.app.styleHints().colorSchemeChanged.emit(Qt.ColorScheme.Light)
            self.app.processEvents()
        self.assertEqual(theme.current_theme(), "light")
        self.assertEqual(self.app.palette().color(QPalette.ColorRole.Window).name().lower(),
                         theme.LIGHT_TOKENS["ground"].lower())
        self.assertEqual(window.settings_theme_combo.currentData(), "System", "the setting itself stays System")

    def test_with_dark_chosen_a_windows_change_changes_nothing(self) -> None:
        self._window(theme="Dark")
        with patch.object(theme, "system_theme", return_value="light"):
            self.app.styleHints().colorSchemeChanged.emit(Qt.ColorScheme.Light)
            self.app.processEvents()
        self.assertEqual(theme.current_theme(), "dark")

    def test_a_closed_window_no_longer_follows_windows(self) -> None:
        # A closed window is not deleted at once; it must not set the theme of the window open after it, whatever
        # order the tests (or the windows) come in.
        with patch.object(theme, "system_theme", return_value="dark"):
            earlier = self._window(theme="System")
        earlier._closing_after_smoke = True
        earlier.close()
        self.app.processEvents()
        self._window(theme="Dark")
        with patch.object(theme, "system_theme", return_value="light"):
            self.app.styleHints().colorSchemeChanged.emit(Qt.ColorScheme.Light)
            self.app.processEvents()
        self.assertEqual(theme.current_theme(), "dark")

    def test_the_theme_choice_says_what_system_does(self) -> None:
        window = self._window()
        self.assertIn("follow Windows", window.settings_theme_combo.toolTip())


class SettingsBrowseTests(_WindowCase):
    def _fields(self, window: WorkbenchWindow) -> dict:
        return {
            "default_input_folder": window.settings_default_input_edit,
            "output_folder": window.settings_default_output_edit,
            "cache_folder": window.settings_cache_folder_edit,
            "log_folder": window.settings_log_folder,
            "temp_folder": window.settings_temp_folder,
        }

    def test_every_folder_field_has_a_secondary_browse_button_beside_it(self) -> None:
        window = self._window()
        fields = self._fields(window)
        self.assertEqual(sorted(window.settings_browse_buttons), sorted(FOLDER_KEYS))
        for key, edit in fields.items():
            with self.subTest(key=key):
                button = window.settings_browse_buttons[key]
                self.assertEqual(button.text(), "Browse…")
                self.assertEqual(button_kind(button), "secondary")
                self.assertIs(button.parentWidget(), edit.parentWidget(), "on the field's own row")
                self.assertFalse(edit.isReadOnly(), "typing still works")
                bring_to_front(button)
                self.assertTrue(button.isVisible())
                self.assertGreater(button.mapTo(window, button.rect().topLeft()).x(),
                                   edit.mapTo(window, edit.rect().topRight()).x() - 1, "to the right of the field")

    def test_browse_puts_the_chosen_folder_in_the_field_and_save_keeps_it(self) -> None:
        window = self._window()
        fields = self._fields(window)
        chosen = {key: self.root / "chosen" / key for key in FOLDER_KEYS}
        asked: list[tuple[str, str]] = []

        current = ""

        def pick(_parent, title, start):
            asked.append((title, start))
            # The picker answers with forward slashes, as Qt's does on Windows.
            return chosen[current].as_posix()

        for current in FOLDER_KEYS:
            fields[current].setText(str(self.root / "typed" / current))
            with patch("media_manglers_workbench.ui_parts.QFileDialog.getExistingDirectory", side_effect=pick):
                bring_to_front(window.settings_browse_buttons[current])
                click(window.settings_browse_buttons[current])
            self.assertEqual(fields[current].text(), QDir.toNativeSeparators(chosen[current].as_posix()))
            self.assertEqual(asked[-1][1], str(self.root / "typed" / current), "it opens at the folder typed")
            self.assertTrue(asked[-1][0].startswith("Choose the "), asked[-1][0])

        outcome = window.save_settings_from_page()
        self.assertNotEqual(getattr(outcome, "kind", ""), "failed", getattr(outcome, "message", ""))
        for key in FOLDER_KEYS:
            with self.subTest(key=key):
                self.assertEqual(Path(window.app_settings[key]), chosen[key])

    def test_cancelling_the_picker_changes_nothing(self) -> None:
        window = self._window()
        edit = window.settings_default_output_edit
        edit.setText(str(self.root / "kept"))
        with patch("media_manglers_workbench.ui_parts.QFileDialog.getExistingDirectory", return_value=""):
            bring_to_front(window.settings_browse_buttons["output_folder"])
            click(window.settings_browse_buttons["output_folder"])
        self.assertEqual(edit.text(), str(self.root / "kept"))

    def test_an_empty_cache_field_opens_the_picker_at_the_cache_folder_it_shows(self) -> None:
        window = self._window()
        edit = window.settings_cache_folder_edit
        edit.setText("")
        starts: list[str] = []
        with patch("media_manglers_workbench.ui_parts.QFileDialog.getExistingDirectory",
                   side_effect=lambda _parent, _title, start: starts.append(start) or ""):
            bring_to_front(window.settings_browse_buttons["cache_folder"])
            click(window.settings_browse_buttons["cache_folder"])
        self.assertEqual(starts, [edit.placeholderText()])
        self.assertTrue(starts[0])

    def test_each_browse_button_is_a_plain_push_button_with_a_tooltip(self) -> None:
        window = self._window()
        for key, button in window.settings_browse_buttons.items():
            with self.subTest(key=key):
                self.assertIsInstance(button, QPushButton)
                self.assertIn("You can also type it", button.toolTip())


if __name__ == "__main__":
    unittest.main()
