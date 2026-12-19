"""The program that shows folders is named as each system names it (cross-platform plan, G3).

The Workbench said "Explorer" and "Windows Explorer" on every system.
"""

from __future__ import annotations

import sys
import unittest

from media_manglers_workbench.metadata import METADATA_BY_KEY, file_manager_name


class FileManagerNameTests(unittest.TestCase):
    def test_each_system_has_its_own_name(self) -> None:
        self.assertEqual("File Explorer", file_manager_name("win32"))
        self.assertEqual("Finder", file_manager_name("darwin"))
        self.assertEqual("the file manager", file_manager_name("linux"))

    def test_the_open_output_option_names_this_systems_program(self) -> None:
        description = METADATA_BY_KEY["open_output_in_explorer"].tooltip

        self.assertIn(file_manager_name(), description)
        if sys.platform != "win32":
            self.assertNotIn("Explorer", description)


if __name__ == "__main__":
    unittest.main()
