"""The release build's file work (installer plan, Stage 6): one packaged application folder, two editions.

The standard library and the app's own ZIP writer; run with the build's Python (``-I``). Every command writes into a
``.partial`` file and gives it its name only once it is complete and checked, so an interrupted build never leaves a
file that looks finished.

    file-list   --folder STAGE --out LIST.json
                The build-only file list: the SHA-256 and size of every file in the packaged folder. It is never
                shipped; it proves that the portable ZIP and the installed edition hold exactly the files that were
                scanned.
    zip         --folder STAGE --top NAME --list LIST.json --out ZIP
                The portable ZIP: the packaged folder under one top folder, NAME, written by the app's one ZIP writer
                (src/media_manglers/core/zip_writer.py). Every member is read back and checked against the list
                before the ZIP gets its name.
    compare     --list LIST.json --folder INSTALLED [--allow NAME ...] [--report FILE]
                An installed or extracted copy matches the list exactly: no file missing, changed or added (the names
                given with --allow, such as Setup's own uninstaller files, may be added).
    manifest    --manifest SETUP.manifest.txt --stage STAGE --list LIST.json
                The installer holds exactly the listed files: Inno Setup's own compile manifest (OutputManifestFile)
                names every file it packed, with its SHA-256, and they must be the build-only list, no more, no less.
    sha256sums  --folder UPLOAD --out SHA256SUMS.txt
                The checksums, written last, from the exact files to be uploaded, then every file read again and
                confirmed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import zipfile

CHUNK = 1024 * 1024
SOURCE = Path(__file__).resolve().parents[2] / "src"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def list_folder(folder: Path) -> dict[str, dict[str, object]]:
    """Every file under ``folder``, by its path relative to it (forward slashes), with its size and SHA-256."""

    files: dict[str, dict[str, object]] = {}
    for root, dirs, names in os.walk(folder):
        dirs.sort()
        for name in sorted(names):
            path = Path(root) / name
            relative = path.relative_to(folder).as_posix()
            files[relative] = {"size": path.stat().st_size, "sha256": sha256_file(path)}
    return files


def _finish(partial: Path, final: Path) -> None:
    if final.exists():
        raise SystemExit(f"{final} is already there; the build never writes over a finished file.")
    os.rename(partial, final)


def write_json(data: object, out: Path) -> None:
    partial = out.with_name(out.name + ".partial")
    partial.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _finish(partial, out)


def file_list(folder: Path, out: Path) -> dict[str, object]:
    files = list_folder(folder)
    data = {"schema": "media-manglers-build-file-list/1", "files": files, "count": len(files),
            "bytes": sum(int(item["size"]) for item in files.values())}
    write_json(data, out)
    return {"count": data["count"], "bytes": data["bytes"], "out": str(out)}


def read_list(path: Path) -> dict[str, dict[str, object]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("schema") != "media-manglers-build-file-list/1":
        raise SystemExit(f"{path} is not a build-only file list.")
    return dict(data["files"])


def make_zip(folder: Path, top: str, listed: dict[str, dict[str, object]], out: Path) -> dict[str, object]:
    """The portable ZIP of ``folder`` under ``top``, checked member by member against the build-only list."""

    if set(list_folder_names(folder)) != set(listed):
        raise SystemExit("The packaged folder changed after its file list was written; nothing was zipped.")
    partial = out.with_name(out.name + ".partial")
    # The app's one ZIP writer (long-path safe), so there is no second copy of it.
    if str(SOURCE) not in sys.path:
        sys.path.insert(0, str(SOURCE))
    from media_manglers.core import zip_writer  # noqa: PLC0415

    zip_writer.write_zip(partial, [{"source": str(folder), "name": top}], compresslevel=6)
    checked = 0
    with zipfile.ZipFile(partial) as archive:
        names = [info.filename for info in archive.infolist() if not info.is_dir()]
        expected = {f"{top}/{relative}" for relative in listed}
        if set(names) != expected or len(names) != len(expected):
            raise SystemExit("The ZIP does not hold exactly the packaged folder's files.")
        for relative, item in listed.items():
            digest = hashlib.sha256()
            with archive.open(f"{top}/{relative}") as member:
                for block in iter(lambda: member.read(CHUNK), b""):
                    digest.update(block)
            if digest.hexdigest() != item["sha256"]:
                raise SystemExit(f"{relative} in the ZIP does not match the packaged folder.")
            checked += 1
    _finish(partial, out)
    return {"members": checked, "bytes": out.stat().st_size, "sha256": sha256_file(out), "out": str(out)}


def list_folder_names(folder: Path) -> list[str]:
    return [(Path(root) / name).relative_to(folder).as_posix() for root, _dirs, names in os.walk(folder)
            for name in names]


def compare(listed: dict[str, dict[str, object]], folder: Path, allow: list[str]) -> dict[str, object]:
    found = list_folder(folder)
    allowed = {name.casefold() for name in allow}
    missing = sorted(set(listed) - set(found))
    changed = sorted(name for name in listed if name in found and found[name]["sha256"] != listed[name]["sha256"])
    added = sorted(name for name in set(found) - set(listed) if name.casefold() not in allowed)
    extra_allowed = sorted(name for name in set(found) - set(listed) if name.casefold() in allowed)
    return {"match": not (missing or changed or added), "listed": len(listed), "found": len(found),
            "missing": missing, "changed": changed, "added": added, "allowed_extra": extra_allowed}


def manifest_check(manifest: Path, stage: Path, listed: dict[str, dict[str, object]]) -> dict[str, object]:
    """Inno Setup's compile manifest against the build-only list. Its source names are extended-length paths
    (``\\\\?\\C:\\...``) under the packaged folder; each must be a listed file with the listed SHA-256."""

    prefix = os.path.normcase(os.path.abspath(str(stage))).rstrip("\\/") + os.sep
    packed: dict[str, str] = {}
    lines = manifest.read_text(encoding="utf-8-sig").splitlines()
    header = lines[0].split("\t")
    source_at, digest_at = header.index("SourceFilename"), header.index("SHA256Sum")
    outside: list[str] = []
    for line in lines[1:]:
        if not line.strip():
            continue
        fields = line.split("\t")
        source = fields[source_at]
        if source.startswith("\\\\?\\"):
            source = source[4:]
        normal = os.path.normcase(os.path.abspath(source))
        if not normal.startswith(prefix):
            outside.append(source)
            continue
        packed[Path(source[len(prefix):]).as_posix()] = fields[digest_at].lower()
    missing = sorted(set(listed) - set(packed))
    added = sorted(set(packed) - set(listed))
    changed = sorted(name for name in listed if name in packed and packed[name] != listed[name]["sha256"])
    return {"match": not (missing or added or changed or outside), "listed": len(listed), "packed": len(packed),
            "missing": missing, "added": added, "changed": changed, "outside_the_packaged_folder": outside}


def sha256sums(folder: Path, out: Path) -> dict[str, object]:
    files = sorted(path for path in folder.iterdir() if path.is_file() and path.name != out.name)
    lines = [f"{sha256_file(path)}  {path.name}" for path in files]
    partial = out.with_name(out.name + ".partial")
    partial.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    _finish(partial, out)
    # Read every file again and confirm, so nothing changed between the sums and the upload folder.
    for line in out.read_text(encoding="utf-8").splitlines():
        digest, name = line.split("  ", 1)
        if sha256_file(folder / name) != digest:
            raise SystemExit(f"{name} changed after its checksum was written.")
    return {"files": [path.name for path in files], "out": str(out)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("file-list")
    one.add_argument("--folder", required=True)
    one.add_argument("--out", required=True)
    two = sub.add_parser("zip")
    two.add_argument("--folder", required=True)
    two.add_argument("--top", required=True)
    two.add_argument("--list", required=True)
    two.add_argument("--out", required=True)
    three = sub.add_parser("compare")
    three.add_argument("--list", required=True)
    three.add_argument("--folder", required=True)
    three.add_argument("--allow", action="append", default=[])
    three.add_argument("--report", default="")
    four = sub.add_parser("sha256sums")
    four.add_argument("--folder", required=True)
    four.add_argument("--out", required=True)
    five = sub.add_parser("manifest")
    five.add_argument("--manifest", required=True)
    five.add_argument("--stage", required=True)
    five.add_argument("--list", required=True)
    args = parser.parse_args(argv)
    if args.command == "file-list":
        answer = file_list(Path(args.folder), Path(args.out))
    elif args.command == "zip":
        answer = make_zip(Path(args.folder), args.top, read_list(Path(args.list)), Path(args.out))
    elif args.command == "compare":
        answer = compare(read_list(Path(args.list)), Path(args.folder), list(args.allow))
        if args.report:
            Path(args.report).write_text(json.dumps(answer, indent=2) + "\n", encoding="utf-8")
    elif args.command == "manifest":
        answer = manifest_check(Path(args.manifest), Path(args.stage), read_list(Path(args.list)))
    else:
        answer = sha256sums(Path(args.folder), Path(args.out))
    print(json.dumps(answer))
    return 0 if answer.get("match", True) else 1


if __name__ == "__main__":
    sys.exit(main())
