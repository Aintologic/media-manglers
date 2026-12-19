"""File errors in plain words on macOS and Linux (cross-platform plan, F5).

Windows names its refusals by its own error numbers; macOS and Linux use errno. Before, a library on a read-only or
full drive, or one held by another program, got the raw system text there, and a refused library said "Windows
refused access" on a Mac.
"""

from __future__ import annotations

import errno
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from media_manglers.core import downloads, recording_records


@unittest.skipIf(os.name == "nt", "Windows keeps its own words")
class LibraryProblemTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root, True)

    def words(self, exc: BaseException) -> tuple[str, str]:
        return recording_records.plain_problem(exc, self.root)

    def test_a_read_only_drive_is_named(self) -> None:
        problem, step = self.words(OSError(errno.EROFS, "Read-only file system"))

        self.assertIn("can only be read", problem)
        self.assertIn(str(self.root), step)

    def test_a_full_drive_is_named(self) -> None:
        for code in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)):
            with self.subTest(code=code):
                problem, step = self.words(OSError(code, "No space left on device"))

                self.assertEqual("The drive that holds your library is full.", problem)
                self.assertIn("Free some space", step)

    def test_a_library_held_by_another_program_is_named(self) -> None:
        problem, _step = self.words(OSError(errno.EBUSY, "Device or resource busy"))

        self.assertIn("locked by another program", problem)

    def test_a_refused_library_does_not_blame_windows(self) -> None:
        problem, step = self.words(PermissionError(errno.EACCES, "Permission denied"))

        self.assertEqual("Your computer refused access to your library file.", problem)
        self.assertNotIn("Windows", step)
        self.assertIn(str(self.root), step)

    def test_a_drive_that_cannot_be_read_keeps_its_words(self) -> None:
        problem, _step = self.words(OSError(errno.EIO, "Input/output error"))

        self.assertEqual("The drive that holds your library could not be read.", problem)


class DiskFullTests(unittest.TestCase):
    @unittest.skipUnless(hasattr(errno, "EDQUOT"), "the system has no disk quotas")
    def test_a_used_up_share_of_the_drive_is_a_full_drive(self) -> None:
        self.assertTrue(downloads.is_disk_full(OSError(errno.EDQUOT, "Disk quota exceeded")))

    def test_other_errors_are_not_a_full_drive(self) -> None:
        self.assertTrue(downloads.is_disk_full(OSError(errno.ENOSPC, "No space left on device")))
        self.assertFalse(downloads.is_disk_full(OSError(errno.EACCES, "Permission denied")))


if __name__ == "__main__":
    unittest.main()
