"""Installer plan 3.11: the privacy check's "ZIP contents" mode for built releases.

A ZIP file is read through its members, unpacked, with its archive comment and each member's comment and extra
field; a PyInstaller executable through the pieces of its archive and the program bytes around it. The raw compressed
bytes are not read as text, because compressed data is close to random and a large package always holds some byte run
that looks like a path by chance (the v0.11.0 release's opengl32sw.dll). Everything that unpacks is still read.
"""

from __future__ import annotations

import contextlib
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
import zipfile
import zlib

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "tools" / "privacy"))

import privacy_check  # noqa: E402

BS = "\\"
# A synthetic finding, assembled here so the source text holds none.
NOISE = ("C:" + BS + "Users" + BS + "Zedwick" + BS + "notes.txt").encode("ascii")
SECRET = ("token gh" + "p_" + "A1" * 18).encode("ascii")


def _zip(members: dict[str, bytes], comment: bytes = b"", extra: bytes = b"") -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in members.items():
            info = zipfile.ZipInfo(name)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.extra = extra
            archive.writestr(info, data)
        archive.comment = comment
    return buffer.getvalue()


def _with_gap(data: bytes, gap: bytes) -> bytes:
    """``data`` with ``gap`` placed between the members and the central directory, which no member covers: it stands
    for the compressed bytes a real archive is full of."""

    end = data.rindex(b"PK\x05\x06")
    (offset,) = struct.unpack_from("<I", data, end + 16)
    moved = data[:offset] + gap + data[offset:]
    end += len(gap)
    return moved[:end + 16] + struct.pack("<I", offset + len(gap)) + moved[end + 20:]


def _pyinstaller_exe(pieces: list[tuple[str, bytes]], gap: bytes = b"", head: bytes = b"") -> bytes:
    """A minimal PyInstaller executable whose archive starts with ``gap``, bytes no piece covers."""

    body, toc = gap, b""
    for name, payload in pieces:
        packed = zlib.compress(payload)
        encoded = name.encode("utf-8") + b"\x00"
        encoded += b"\x00" * ((16 - (18 + len(encoded)) % 16) % 16)
        toc += struct.pack("!IIIIBc", 18 + len(encoded), len(body), len(packed), len(payload), 1, b"x") + encoded
        body += packed
    cookie = "!8sIIii64s"
    package = body + toc
    trailer = struct.pack(cookie, privacy_check.PYI_MAGIC, len(package) + struct.calcsize(cookie), len(body),
                          len(toc), 312, b"python312.dll")
    return b"MZ" + head + b"\x00" * 200 + package + trailer


class ZipContentsTests(unittest.TestCase):
    def scan(self, data: bytes, zip_contents: bool) -> set[str]:
        scanner = privacy_check.Scanner(None, [], zip_contents=zip_contents)
        scanner.scan_content(data, "package.zip", privacy_check.PACKAGE, "package.zip")
        return {finding.rule.rule_id for finding in scanner.findings}

    def test_the_raw_compressed_bytes_are_skipped_only_in_zip_contents_mode(self) -> None:
        data = _with_gap(_zip({"clean.txt": b"nothing to see"}), b"\x00" + NOISE + b"\x00")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(archive.read("clean.txt"), b"nothing to see", "the archive still opens")
        self.assertIn("user-profile-path", self.scan(data, zip_contents=False))
        self.assertEqual(self.scan(data, zip_contents=True), set())

    def test_every_member_is_still_read_unpacked(self) -> None:
        data = _zip({"a/clean.txt": b"fine", "b/notes.txt": b"see " + SECRET})
        self.assertIn("secret-github-token", self.scan(data, zip_contents=True))

    def test_a_zip_inside_a_zip_is_read_the_same_way(self) -> None:
        inner = _with_gap(_zip({"x.txt": b"clean"}), NOISE)
        outer = _zip({"python312.zip": inner, "y.txt": b"clean"})
        self.assertEqual(self.scan(outer, zip_contents=True), set())
        self.assertIn("secret-github-token",
                      self.scan(_zip({"python312.zip": _zip({"x.txt": SECRET})}), zip_contents=True))

    def test_the_comments_and_extra_fields_are_read(self) -> None:
        self.assertIn("secret-github-token", self.scan(_zip({"x.txt": b"ok"}, comment=SECRET), zip_contents=True))
        extra = struct.pack("<HH", 0xCAFE, len(SECRET)) + SECRET
        self.assertIn("secret-github-token", self.scan(_zip({"x.txt": b"ok"}, extra=extra), zip_contents=True))

    def test_a_pyinstaller_program_is_read_through_its_pieces_and_the_bytes_around_them(self) -> None:
        clean = _pyinstaller_exe([("app.py", b"print('hello')")], gap=NOISE)
        self.assertIn("user-profile-path", self.scan(clean, zip_contents=False))
        self.assertEqual(self.scan(clean, zip_contents=True), set())
        in_piece = _pyinstaller_exe([("app.py", b"key = '" + SECRET + b"'")], gap=NOISE)
        self.assertIn("secret-github-token", self.scan(in_piece, zip_contents=True))
        in_program = _pyinstaller_exe([("app.py", b"ok")], gap=NOISE, head=SECRET)
        self.assertIn("secret-github-token", self.scan(in_program, zip_contents=True))

    def test_the_command_line_takes_the_mode(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "package.zip"
            path.write_bytes(_with_gap(_zip({"clean.txt": b"fine"}), NOISE))
            for argv, expected in ((["paths", str(path)], privacy_check.EXIT_FINDINGS),
                                   (["paths", "--zip-contents", str(path)], privacy_check.EXIT_CLEAN)):
                out = io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                    code = privacy_check.main(argv)
                self.assertEqual(code, expected, out.getvalue())
        args = privacy_check.build_parser().parse_args(["publish", "--zip-contents", "--path", "x"])
        self.assertTrue(args.zip_contents)


if __name__ == "__main__":
    unittest.main()
