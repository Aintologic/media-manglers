"""Find my bug reports from a Raw bin selection, and a finished screen that says what it found.

Operator requests: right-click recordings in the Raw bin and choose Find my bug reports, to land on that
page with them on its list; and when a run is done, the screen lists what was found in each recording,
says the recordings were saved to the library as done, and offers a clear way back to picking more.
"""

from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QItemSelectionModel, QPoint  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from media_manglers_workbench import bug_reports  # noqa: E402
from media_manglers_workbench.bug_reports import PAGE_NAME as BUG_REPORTS_PAGE  # noqa: E402
from media_manglers_workbench.raw_bin_page import COL_MINED, COL_NAME  # noqa: E402
from media_manglers_workbench.recording_lists import ListsNotSaved  # noqa: E402
from tests.qt_input import bring_to_front, right_click_row  # noqa: E402
from tests.test_recording_marks import store_copy, write_recording  # noqa: E402
import tests.test_workbench_bug_reports as bugs  # noqa: E402

SAID_IN_A = "please make the dashboard bigger and move the fuel number next to the lap timer right now"
NARRATION = {
    "moment_count": 4, "frame_count": 8, "clip_count": 4, "review_video_count": 1,
    "sources": [
        {"source_id": "a", "source_filename": "a.mkv", "moments": [
            {"start_seconds": 5.0, "text": SAID_IN_A},
            {"start_seconds": 125.5, "text": "the pit limiter light is wrong"},
            {"start_seconds": 3725.0, "text": "and again here"},
            {"start_seconds": 3800.0, "text": "one more"},
        ]},
    ],
}


def _write_index(folder: Path, index: dict) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "manifest.json").write_text(json.dumps({"sources": []}), encoding="utf-8")
    (folder / "NARRATION_EVIDENCE.json").write_text(json.dumps(index), encoding="utf-8")
    return folder


class FoundListTests(unittest.TestCase):
    """The list itself: each recording with when you talked and how it began, never the whole package."""

    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_each_recording_lists_its_first_moments_with_their_times_and_words(self) -> None:
        package = _write_index(self.root / "package", NARRATION)
        lines = bug_reports.found_lines(package)
        self.assertEqual(len(lines), 1)
        line = lines[0]
        self.assertTrue(line.startswith("a.mkv, 4 moments: 0:05 \"please make the dashboard bigger"), line)
        self.assertIn("2:05 \"the pit limiter light is wrong\"", line)
        # Past the first hour the hour is shown, as the player shows it.
        self.assertIn("1:02:05 \"and again here\"", line)
        self.assertTrue(line.endswith("; and 1 more"), line)
        self.assertNotIn("one more\"", line)
        # A long sentence is cut short, so one moment cannot fill the screen.
        self.assertNotIn(SAID_IN_A, line)
        self.assertIn("…\"", line)

    def test_many_recordings_end_with_how_many_more_and_silent_ones_are_left_out(self) -> None:
        sources = [{"source_filename": f"r{number}.mkv", "moments": [{"start_seconds": 10, "text": "hello"}]}
                   for number in range(bug_reports.FOUND_RECORDINGS_SHOWN + 2)]
        sources.insert(0, {"source_filename": "quiet.mkv", "moments": []})
        package = _write_index(self.root / "package", {"sources": sources})
        lines = bug_reports.found_lines(package)
        self.assertEqual(len(lines), bug_reports.FOUND_RECORDINGS_SHOWN + 1)
        self.assertFalse(any("quiet.mkv" in line for line in lines))
        self.assertEqual(lines[-1], "and 2 more recordings")

    def test_a_package_without_an_index_lists_nothing(self) -> None:
        self.assertEqual(bug_reports.found_lines(self.root / "nothing-here"), [])
        self.assertEqual(bug_reports.found_lines(None), [])
        summary = bug_reports.RunSummary(status="complete", package_root=None)
        self.assertEqual(bug_reports.found_text(summary), "")


class RawBinToBugReportsTests(unittest.TestCase):
    """The window, driven as the operator drives it, with the Bugs page tests' own window and run helpers.

    They are borrowed, not inherited, so the Bugs page's tests are not collected a second time here.
    """

    setUpClass = vars(bugs.BugReportsPageTests)["setUpClass"]
    tearDown = bugs.BugReportsPageTests.tearDown
    _window = bugs.BugReportsPageTests._window
    _wait_for_results = bugs.BugReportsPageTests._wait_for_results

    def setUp(self) -> None:
        bugs.BugReportsPageTests.setUp(self)
        # Recordings big enough for the library to hash, under the folder the Raw bin watches.
        for name in ("a.mkv", "b.mkv"):
            write_recording(self.recordings / name, seed=ord(name[0]))

    def _raw_bin(self):
        window = self._window()
        for name in ("a.mkv", "b.mkv"):
            store_copy(window.records, self.recordings / name, self.recordings)
        window.navigate("Raw Bin")
        self.app.processEvents()
        page = window.raw_bin_page
        self.assertEqual(page.table.rowCount(), 2)
        return window, page

    def _select_all(self, page) -> None:
        model = page.table.selectionModel()
        for row in range(page.table.rowCount()):
            model.select(page.table.model().index(row, 0),
                         QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows)
        self.app.processEvents()

    def _menu_entry(self, window, page, row: int = 0, *, trigger: bool = True) -> list:
        seen: list = []

        def show(menu, _where) -> None:
            action = next(action for action in menu.actions() if action.objectName() == "rawBinFindBugReports")
            seen.append((action.text(), action.isEnabled()))
            if trigger and action.isEnabled():
                action.trigger()

        bring_to_front(page.table)
        with patch.object(window.video_opener, "_exec_menu", side_effect=show):
            right_click_row(page.table, page.table.model().index(row, 0))
        self.app.processEvents()
        return seen

    def _row_named(self, page, name: str) -> int:
        return next(row for row in range(page.table.rowCount()) if page.table.item(row, COL_NAME).text() == name)

    def test_right_click_a_raw_bin_selection_puts_it_on_the_list_and_opens_find_my_bug_reports(self) -> None:
        window, page = self._raw_bin()
        self._select_all(page)
        seen = self._menu_entry(window, page)
        self.assertEqual(seen, [("Find my bug reports in these 2 recordings", True)])
        bugs_page = window.bug_reports_page
        self.assertIs(window.page_stack.currentWidget(), bugs_page)
        self.assertTrue(window.nav_buttons[BUG_REPORTS_PAGE].isChecked())
        self.assertEqual(sorted(row.path.name for row in bugs_page.rows), ["a.mkv", "b.mkv"])
        self.assertEqual(bugs_page.stack.currentIndex(), 0)
        self.assertTrue(bugs_page.status_sentence.text().startswith("Added 2 recordings from the Raw bin."),
                        bugs_page.status_sentence.text())
        self.assertIn("Press Find bug reports when you are ready.", bugs_page.status_sentence.text())
        # Nothing starts by itself: the operator presses Find bug reports.
        self.assertFalse(bugs_page.running)
        self.assertEqual(bugs.ScriptedBackend.instances, [])
        self.assertTrue(bugs_page.start_button.isEnabled())

        # Again, from the Raw bin: they are on the list already, and nothing is added twice.
        window.navigate("Raw Bin")
        self._select_all(page)
        self._menu_entry(window, page)
        self.assertEqual(len(bugs_page.rows), 2)
        self.assertTrue(bugs_page.status_sentence.text().startswith("Those recordings are already on the list."))

    def test_a_right_click_outside_the_selection_is_about_that_recording_alone(self) -> None:
        window, page = self._raw_bin()
        a_row, b_row = self._row_named(page, "a.mkv"), self._row_named(page, "b.mkv")
        page.table.selectRow(a_row)
        self.app.processEvents()
        seen = self._menu_entry(window, page, b_row)
        self.assertEqual(seen, [("Find my bug reports in this recording", True)])
        self.assertEqual([row.path.name for row in window.bug_reports_page.rows], ["b.mkv"])

    def test_a_missing_recording_cannot_be_sent_and_says_why(self) -> None:
        window, page = self._raw_bin()
        for row in page.rows:
            row["missing"] = True
        page.missing_check.setChecked(True)
        self.app.processEvents()
        page.table.selectRow(0)
        seen = self._menu_entry(window, page)
        self.assertEqual(seen, [("Find my bug reports (missing from your folders)", False)])
        self.assertIs(window.page_stack.currentWidget(), page)
        self.assertEqual(window.bug_reports_page.rows, [])

    def test_a_selection_with_some_missing_sends_the_rest_and_the_page_says_how_many_were_left_out(self) -> None:
        window, page = self._raw_bin()
        for row in page.rows:
            row["missing"] = Path(str(row["path"])).name == "a.mkv"
        page.missing_check.setChecked(True)
        self.app.processEvents()
        self._select_all(page)
        seen = self._menu_entry(window, page)
        self.assertEqual(seen, [("Find my bug reports in this recording", True)])
        bugs_page = window.bug_reports_page
        self.assertIs(window.page_stack.currentWidget(), bugs_page)
        self.assertEqual([row.path.name for row in bugs_page.rows], ["b.mkv"])
        # Said on the page that is in sight, not on the Raw bin's.
        self.assertTrue(bugs_page.status_sentence.text().startswith(
            "Added 1 recording from the Raw bin. 1 recording is missing from your folders, so left out."),
            bugs_page.status_sentence.text())

    def test_with_a_stopped_package_waiting_they_join_it_and_the_page_names_continue(self) -> None:
        window, _page = self._raw_bin()
        bugs_page = window.bug_reports_page
        bugs_page.continue_folder = self.recordings
        outcome = window.find_bug_reports_in([self.recordings / "a.mkv"])
        self.assertEqual(outcome.kind, "done")
        self.assertEqual(bugs_page.start_button.text(), "Continue")
        self.assertIn("Press Continue when you are ready.", bugs_page.status_sentence.text())
        self.assertNotIn("Press Find bug reports", bugs_page.status_sentence.text())

    def test_while_a_bug_report_run_is_going_the_raw_bin_says_so_and_stays(self) -> None:
        window, page = self._raw_bin()
        window.bug_reports_page.running = True
        try:
            page.table.selectRow(0)
            self._menu_entry(window, page)
            self.assertIs(window.page_stack.currentWidget(), page)
            self.assertEqual(window.bug_reports_page.rows, [])
            self.assertIn("busy with a run", page.actions_feedback.text())
            self.assertIn("busy with a run", page.status.text())
        finally:
            window.bug_reports_page.running = False

    def _finish_a_run(self, window):
        bugs.ScriptedBackend.visuals = NARRATION
        bugs.ScriptedBackend.lines = [
            bugs.PROGRESS % ("a.mkv", "Transcription completed: a.mkv"),
            bugs.PROGRESS % ("b.mkv", "Transcription no_narration: b.mkv"),
            "Recordings with no narration, so nothing to report from them:",
            "  - b.mkv: no narration found - your microphone was silent in this recording",
        ]
        page = window.bug_reports_page
        page.start()
        self._wait_for_results(page)
        self.assertEqual(page.stack.currentIndex(), 2)
        return page

    def test_the_finished_screen_lists_what_was_found_and_says_it_is_in_the_library(self) -> None:
        window, raw = self._raw_bin()
        self._select_all(raw)
        self._menu_entry(window, raw)
        page = self._finish_a_run(window)

        found = page.results_found
        self.assertTrue(found.isVisible())
        self.assertTrue(found.text().startswith("What was found."), found.text())
        self.assertIn("• a.mkv, 4 moments: 0:05 \"please make the dashboard bigger", found.text())
        self.assertIn("and 1 more", found.text())
        self.assertIn("The app also marked 1 moment where your words sounded like a bug report or a request.",
                      found.text())

        saved = page.results_saved
        self.assertTrue(saved.isVisible())
        today = date.today().isoformat()
        self.assertEqual(
            saved.text(),
            f"Saved to your library: 2 recordings marked as done on {today}, so Add newest leaves them out next "
            "time.",
        )
        self.assertEqual(saved.property("statusKind"), "")

        # It really is in the library: the Raw bin shows both as mined by Find my bug reports.
        window.navigate("Raw Bin")
        self.app.processEvents()
        mined = {raw.table.item(row, COL_NAME).text(): raw.table.item(row, COL_MINED).text()
                 for row in range(raw.table.rowCount())}
        self.assertEqual(mined, {"a.mkv": "Bugs", "b.mkv": "Bugs: no narration"})

        # The way back is right under the card, not at the foot of the window.
        window.navigate(BUG_REPORTS_PAGE)
        self.app.processEvents()
        again = page.again_button
        self.assertTrue(again.isVisible())
        self.assertEqual(again.text(), "Start over with other recordings", "it keeps its name (UI_RULES section 1)")
        card = page.results_headline.parentWidget()
        view = card.parentWidget()
        gap = again.mapTo(view, QPoint(0, 0)).y() - (card.mapTo(view, QPoint(0, 0)).y() + card.height())
        self.assertLess(gap, 160)
        again.click()
        self.app.processEvents()
        self.assertEqual(page.stack.currentIndex(), 0)
        self.assertEqual(page.rows, [])
        self.assertEqual(page.status_sentence.text(), "Choose the recordings you narrated.")

    def test_a_library_that_could_not_save_is_said_plainly(self) -> None:
        window = self._window()
        page = window.bug_reports_page
        page.add_recordings([self.recordings / "a.mkv", self.recordings / "b.mkv"])
        with patch.object(bug_reports, "mark_processed",
                          side_effect=ListsNotSaved("The library could not save that: database is locked")):
            self._finish_a_run(window)
        self.assertEqual(
            page.results_saved.text(),
            "Not saved to your library. The library could not save that: database is locked. These recordings "
            "may be offered again next time; the package itself is complete.",
        )
        self.assertEqual(page.results_saved.property("statusKind"), "attention")

    def test_a_run_that_built_nothing_says_nothing_was_marked(self) -> None:
        window = self._window()
        page = window.bug_reports_page
        page.add_recordings([self.recordings / "a.mkv"])
        bugs.ScriptedBackend.write_package = False
        bugs.ScriptedBackend.exit_code = 1
        bugs.ScriptedBackend.lines = ["ERROR: the backend stopped"]
        page.start()
        self._wait_for_results(page)
        self.assertFalse(page.results_found.isVisible())
        self.assertEqual(page.results_saved.text(), "Nothing was marked as done in your library, so these "
                                                    "recordings will be offered again next time.")

    def test_from_the_finished_screen_a_raw_bin_selection_starts_a_new_list(self) -> None:
        window, raw = self._raw_bin()
        page = window.bug_reports_page
        page.add_recordings([self.recordings / "a.mkv", self.recordings / "b.mkv"])
        self._finish_a_run(window)
        window.navigate("Raw Bin")
        raw.table.selectRow(self._row_named(raw, "b.mkv"))
        self._menu_entry(window, raw)
        self.assertIs(window.page_stack.currentWidget(), page)
        self.assertEqual(page.stack.currentIndex(), 0)
        self.assertEqual([row.path.name for row in page.rows], ["b.mkv"])
        self.assertEqual(page.saved_text, "")
        self.assertIn("The last run's package stays in its folder, and History keeps its log.",
                      page.status_sentence.text())


if __name__ == "__main__":
    unittest.main()
