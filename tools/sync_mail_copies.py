#!/usr/bin/env python3
"""Keep mail-safe .txt copies byte-identical to the app data sources."""
from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
DATA_DIR = REPO / "app" / "data"
MAIL_DIR = REPO / "mail-copies"
KANJI_SOURCE = REPO / "app" / "KanjiBank.js"
KANJI_COPY = MAIL_DIR / "KanjiBank.txt"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def pairs() -> list[tuple[Path, Path]]:
    found = [(source, MAIL_DIR / (source.stem + ".txt"))
             for source in sorted(DATA_DIR.glob("questionData_*.js"))]
    found.append((KANJI_SOURCE, KANJI_COPY))
    return found


def check_pairs() -> int:
    checked = 0
    mismatches = 0
    issues: list[str] = []

    for source, copy in pairs():
        source_label = source.relative_to(REPO).as_posix()
        copy_label = copy.relative_to(REPO).as_posix()
        if not source.is_file():
            mismatches += 1
            issues.append(f"MISSING SOURCE {source_label}")
            print(f"FAIL  {source_label} <-> {copy_label} - missing source")
            continue
        if not copy.is_file():
            mismatches += 1
            issues.append(f"MISSING COPY {copy_label}")
            print(f"FAIL  {source_label} <-> {copy_label} - missing copy")
            continue
        if source.read_bytes() == copy.read_bytes():
            checked += 1
            print(f"PASS  {source_label} <-> {copy_label} - sha256 {sha256(source)}")
        else:
            mismatches += 1
            issues.append(f"MISMATCH {source_label} <-> {copy_label}")
            print(f"FAIL  {source_label} <-> {copy_label} - sha256 {sha256(source)} != {sha256(copy)}")

    print(f"{checked}/16 in sync")
    if mismatches:
        for issue in issues:
            print(issue, file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync mail-safe copies of app data banks")
    parser.add_argument("--write", action="store_true",
                        help="copy sources over their mail-safe .txt counterparts")
    parser.add_argument("--check", action="store_true",
                        help="compare sources and copies by SHA-256 (default)")
    args = parser.parse_args()

    if args.write:
        if not args.check:
            MAIL_DIR.mkdir(parents=True, exist_ok=True)
            for source, copy in pairs():
                if not source.is_file():
                    print(f"FAIL  missing source {source.relative_to(REPO).as_posix()}", file=sys.stderr)
                    continue
                shutil.copyfile(source, copy)
                print(f"WROTE {copy.relative_to(REPO).as_posix()} <- {source.relative_to(REPO).as_posix()}")
    return check_pairs()


if __name__ == "__main__":
    raise SystemExit(main())
