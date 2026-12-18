"""Cross-platform plan, F1: replacing a file and keeping the old one as a backup on macOS and Linux.

Windows does it in one step (``ReplaceFileW``). Elsewhere it used to be two renames, so for a moment the target's
name was empty and a crash between them left only the backup. These tests check that the target's name always
holds the old file or the new one, and that a drive without hard links still gets a backup.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from media_manglers.core import safe_write


@unittest.skipIf(os.name == "nt", "Windows replaces the file with ReplaceFileW")
class ReplaceFilePosixTests(unittest.TestCase):
    def setUp(self) -> None:
        self._folder = tempfile.TemporaryDirectory()
        self.addCleanup(self._folder.cleanup)
        self.root = Path(self._folder.name)
        self.ledger = self.root / "review-ledger.sqlite"
        self.note = self.root / "note.tmp"
        self.ledger.write_bytes(b"old ledger")
        self.note.write_bytes(b"a short note")
        self.backup = self.root / "review-ledger.sqlite.moved"

    def _replace(self) -> Path:
        return safe_write.replace_file(self.ledger, self.note, self.backup.name, wait=0)

    def test_the_new_file_takes_the_name_and_the_old_one_is_kept_as_the_backup(self) -> None:
        backup = self._replace()
        self.assertEqual(backup, self.backup)
        self.assertEqual(self.ledger.read_bytes(), b"a short note")
        self.assertEqual(self.backup.read_bytes(), b"old ledger")
        self.assertFalse(self.note.exists())

    def test_the_target_name_is_never_empty_while_the_files_change_places(self) -> None:
        seen: list[tuple[str, bool, bytes]] = []
        real_replace, real_rename, real_link = os.replace, os.rename, os.link

        def watch(name, real):
            def call(*args, **kwargs):
                seen.append((name, self.ledger.exists(), self.ledger.read_bytes() if self.ledger.exists() else b""))
                result = real(*args, **kwargs)
                seen.append((name + " done", self.ledger.exists(),
                             self.ledger.read_bytes() if self.ledger.exists() else b""))
                return result
            return call

        with mock.patch.object(os, "replace", watch("replace", real_replace)), \
                mock.patch.object(os, "rename", watch("rename", real_rename)), \
                mock.patch.object(os, "link", watch("link", real_link)):
            self._replace()
        self.assertTrue(seen, "the swap used the file system")
        for step, present, data in seen:
            self.assertTrue(present, f"the ledger's name was empty around {step}")
            self.assertIn(data, (b"old ledger", b"a short note"))

    def test_a_crash_just_before_the_swap_leaves_the_old_file_in_place(self) -> None:
        # The last moment before the new file takes over: the process dies (here, the swap fails).
        with mock.patch.object(os, "replace", side_effect=OSError(errno.EIO, "the drive went away")):
            with self.assertRaises(OSError):
                self._replace()
        self.assertEqual(self.ledger.read_bytes(), b"old ledger")
        self.assertEqual(self.note.read_bytes(), b"a short note")
        self.assertFalse(self.backup.exists(), "a failed swap takes its backup name away again")

    def test_the_backup_shares_the_old_file_when_hard_links_work(self) -> None:
        before = os.stat(self.ledger).st_ino
        self._replace()
        self.assertEqual(os.stat(self.backup).st_ino, before, "the old file itself became the backup")

    def test_a_drive_without_hard_links_gets_a_copy_as_the_backup(self) -> None:
        for code in sorted(safe_write._NO_HARD_LINKS):
            with self.subTest(errno=errno.errorcode.get(code, code)):
                self.ledger.write_bytes(b"old ledger")
                self.note.write_bytes(b"a short note")
                self.backup.unlink(missing_ok=True)
                with mock.patch.object(os, "link", side_effect=OSError(code, os.strerror(code))):
                    self._replace()
                self.assertEqual(self.ledger.read_bytes(), b"a short note")
                self.assertEqual(self.backup.read_bytes(), b"old ledger")
                self.assertFalse(self.note.exists())

    def test_any_other_link_error_changes_nothing(self) -> None:
        with mock.patch.object(os, "link", side_effect=OSError(errno.EACCES, "Permission denied")):
            with self.assertRaises(OSError):
                self._replace()
        self.assertEqual(self.ledger.read_bytes(), b"old ledger")
        self.assertEqual(self.note.read_bytes(), b"a short note")
        self.assertFalse(self.backup.exists())

    def test_a_backup_already_there_is_never_written_over(self) -> None:
        self.backup.write_bytes(b"an older backup")
        with self.assertRaises(safe_write.FileStepRefused):
            self._replace()
        self.assertEqual(self.backup.read_bytes(), b"an older backup")
        self.assertEqual(self.ledger.read_bytes(), b"old ledger")
        self.assertEqual(self.note.read_bytes(), b"a short note")


if __name__ == "__main__":
    unittest.main()
