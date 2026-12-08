#!/usr/bin/env python3
"""Upload a local folder's files to a Musher codebase without sending their bytes through the conversation.

    python3 codebase_upload.py manifest DIR [--exclude NAME ...] [--keep NAME ...] > manifest.json
    python3 codebase_upload.py put DIR UPLOADS.json [UPLOADS.json ...] [the same --exclude and --keep]

`manifest` hashes every file under DIR and prints JSON with two lists:

- `contents`: one `{"sha256", "sizeBytes"}` per distinct content, in batches of
  at most 200 (`contentBatches`), each batch the `body.contents` of one
  `open_codebase_upload` call;
- `files`: one `{"path", "blobDigest", "executable"}` per file, in batches of at
  most 100 (`fileBatches`), each batch the `body.files` of one
  `write_codebase_files` call.

`put` reads the answers `open_codebase_upload` gave (each saved to a file, as
the tool returned it) and PUTs each content that is not already stored, from
DIR, with the headers the answer names. It prints how many it sent and never
prints a URL: each one is a credential.

Skipped by default: `.git`, `node_modules`, `.venv`, `__pycache__` and every
`.env*` file, plus anything named with `--exclude`. `--keep node_modules` keeps
a skipped directory, for dependencies vendored there. Symbolic links are skipped.

Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

DEFAULT_EXCLUDES = (".git", "node_modules", ".venv", "__pycache__")
CONTENTS_PER_CALL = 200
FILES_PER_CALL = 100


def excluded(name: str, extra: set[str], keep: frozenset[str] = frozenset()) -> bool:
    if name in keep:
        return False
    return name in DEFAULT_EXCLUDES or name in extra or name.startswith(".env")


KEEP: frozenset[str] = frozenset()


def walk(root: Path, extra: set[str]) -> list[Path]:
    found: list[Path] = []
    for directory, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not excluded(d, extra, KEEP) and not (Path(directory) / d).is_symlink())
        for name in sorted(filenames):
            path = Path(directory) / name
            if not excluded(name, extra, KEEP) and path.is_file() and not path.is_symlink():
                found.append(path)
    return found


def digest(path: Path) -> str:
    sha = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            sha.update(chunk)
    return "sha256:" + sha.hexdigest()


def batches(items: list[dict], size: int) -> list[list[dict]]:
    return [items[start:start + size] for start in range(0, len(items), size)]


def manifest(root: Path, extra: set[str]) -> dict:
    files: list[dict] = []
    contents: dict[str, int] = {}
    for path in walk(root, extra):
        value = digest(path)
        contents[value] = path.stat().st_size
        files.append({
            "path": path.relative_to(root).as_posix(),
            "blobDigest": value,
            "executable": os.access(path, os.X_OK),
        })
    declared = [{"sha256": value, "sizeBytes": size} for value, size in contents.items()]
    return {
        "fileCount": len(files),
        "totalBytes": sum(contents.values()),
        "contentBatches": batches(declared, CONTENTS_PER_CALL),
        "fileBatches": batches(files, FILES_PER_CALL),
    }


def by_digest(root: Path, extra: set[str]) -> dict[str, Path]:
    return {digest(path): path for path in walk(root, extra)}


def put(root: Path, answers: list[Path], extra: set[str]) -> int:
    local = by_digest(root, extra)
    sent = stored = 0
    failures: list[str] = []
    for answer in answers:
        document = json.loads(answer.read_text(encoding="utf-8"))
        for item in document.get("uploads", []):
            if item.get("alreadyStored") or not item.get("upload"):
                stored += 1
                continue
            path = local.get(item["digest"])
            if path is None:
                failures.append(f"{item['digest']}: no file under {root} has this content")
                continue
            upload = item["upload"]
            headers = dict(upload.get("headers") or {})
            headers.setdefault("Content-Length", str(path.stat().st_size))
            with path.open("rb") as handle:
                request = urllib.request.Request(  # noqa: S310 (the URL the platform signed)
                    upload["url"], data=handle, method=upload.get("method", "PUT"), headers=headers
                )
                try:
                    with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310
                        response.read()
                    sent += 1
                except OSError as error:
                    failures.append(f"{path.relative_to(root).as_posix()}: {error}")
    print(json.dumps({"uploaded": sent, "alreadyStored": stored, "failed": failures}, indent=2))
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("manifest", "put"):
        command = sub.add_parser(name)
        command.add_argument("root", type=Path)
        if name == "put":
            command.add_argument("answers", type=Path, nargs="+")
        command.add_argument("--exclude", action="append", default=[], help="a file or directory name to skip")
        command.add_argument("--keep", action="append", default=[], help="a name skipped by default to keep")
    args = parser.parse_args()
    root = args.root.resolve()
    if not root.is_dir():
        print(f"codebase_upload: {root} is not a directory", file=sys.stderr)
        return 2
    extra = set(args.exclude)
    global KEEP  # noqa: PLW0603 (one flag, read by walk)
    KEEP = frozenset(args.keep)
    if args.command == "manifest":
        json.dump(manifest(root, extra), sys.stdout, indent=2)
        print()
        return 0
    return put(root, args.answers, extra)


if __name__ == "__main__":
    sys.exit(main())
