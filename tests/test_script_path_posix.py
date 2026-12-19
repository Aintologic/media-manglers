"""The backend script's path on macOS and Linux (cross-platform plan, A3).

The default, and settings saved on Windows, name the script ".\\Video Mangler.ps1". On macOS and Linux a backslash
is part of a file name, so the Workbench looked for a file called ".\\Video Mangler.ps1" in the repository and
did not find the script.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path

from media_manglers_workbench.command_builder import _base_argv
from media_manglers_workbench.job_spec import JobSpec

REPO = Path(__file__).resolve().parents[1]


@unittest.skipIf(os.name == "nt", "Windows reads the backslash as a separator already")
class ScriptPathTests(unittest.TestCase):
    def test_the_default_script_path_finds_the_script(self) -> None:
        spec = JobSpec(repo_root=str(REPO), input_path="x", output_folder="y")

        self.assertTrue(Path(spec.resolved_script_path()).is_file(), spec.resolved_script_path())

    def test_a_script_path_saved_on_windows_with_a_folder_finds_the_script(self) -> None:
        spec = JobSpec(repo_root=str(REPO.parent), script_path=f".\\{REPO.name}\\Video Mangler.ps1",
                       input_path="x", output_folder="y")

        self.assertEqual(str(REPO / "Video Mangler.ps1"), spec.resolved_script_path())

    def test_the_backend_command_names_a_script_that_exists(self) -> None:
        argv = _base_argv({"repo_root": str(REPO)}, "pwsh")

        script = argv[argv.index("-File") + 1]
        self.assertTrue(Path(script).is_file(), script)

    def test_an_absolute_path_is_kept(self) -> None:
        spec = JobSpec(repo_root="/elsewhere", script_path=str(REPO / "Video Mangler.ps1"), input_path="x",
                       output_folder="y")

        self.assertEqual(str(REPO / "Video Mangler.ps1"), spec.resolved_script_path())


if __name__ == "__main__":
    unittest.main()
