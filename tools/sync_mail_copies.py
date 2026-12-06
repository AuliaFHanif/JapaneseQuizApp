#!/usr/bin/env python3
"""Keep mail-safe copies that mirror the whole app byte-identical to their sources."""
from __future__ import annotations

import argparse
import hashlib
import shutil
import sys
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent
MAIL_DIR = REPO / "mail-copies"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def shipped_sources() -> list[Path]:
    """Return exactly the files in the shipped product set, with no tooling files."""
    sources = [REPO / "index.html", REPO / "README.md"]
    sources.extend(sorted((REPO / "app").glob("*.html")))
    sources.extend(sorted((REPO / "app").glob("*.js")))
    sources.extend(sorted((REPO / "app" / "data").glob("*.js")))
    return sorted(set(path for path in sources if path.is_file()), key=lambda path: path.relative_to(REPO).as_posix())


def pairs() -> list[tuple[Path, Path]]:
    mirrored_pairs = []
    for source in shipped_sources():
        relative = source.relative_to(REPO)
        copy = MAIL_DIR / relative.parent / (relative.name + ".txt")
        mirrored_pairs.append((source, copy))
    return mirrored_pairs


def all_copies() -> list[Path]:
    return sorted(
        (copy for copy in MAIL_DIR.rglob("*.txt") if copy.is_file()),
        key=lambda path: path.relative_to(MAIL_DIR).as_posix(),
    )


def stale_copies() -> list[Path]:
    expected = {copy for _, copy in pairs()}
    return [copy for copy in all_copies() if copy not in expected]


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
        elif not copy.is_file():
            mismatches += 1
            issues.append(f"MISSING COPY {copy_label}")
            print(f"FAIL  {source_label} <-> {copy_label} - missing copy")
        elif source.read_bytes() == copy.read_bytes():
            checked += 1
            print(f"PASS  {source_label} <-> {copy_label} - sha256 {sha256(source)}")
        else:
            mismatches += 1
            issues.append(f"MISMATCH {source_label} <-> {copy_label}")
            print(f"FAIL  {source_label} <-> {copy_label} - sha256 {sha256(source)} != {sha256(copy)}")

    for copy in stale_copies():
        mismatches += 1
        copy_label = copy.relative_to(REPO).as_posix()
        issues.append(f"STALE COPY {copy_label}")
        print(f"FAIL  {copy_label} - stale copy has no shipped source")

    total = len(pairs())
    print(f"{checked}/{total} in sync")
    if mismatches:
        for issue in issues:
            print(issue, file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync mail-safe copies of the whole app")
    parser.add_argument("--write", action="store_true",
                        help="copy sources over their mail-safe .txt counterparts")
    parser.add_argument("--check", action="store_true",
                        help="compare sources and copies by SHA-256 (default)")
    args = parser.parse_args()

    if args.write:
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
