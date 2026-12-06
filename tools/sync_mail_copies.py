#!/usr/bin/env python3
"""Keep flat mail-safe copies byte-identical to the derived shipped sources."""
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
    """Derive the shipped product set, plus explicitly included delivery documents."""
    sources = [REPO / "index.html", REPO / "README.md"]
    sources.extend(sorted((REPO / "app").glob("*.html")))
    sources.extend(sorted((REPO / "app").glob("*.js")))
    sources.extend(sorted((REPO / "app" / "data").glob("*.js")))
    sources.append(REPO / "tools" / "rebuild-app.ps1")

    # This document is attachment content, but is deliberately not app content.
    # Its source lives in mail-copies itself, so derive its mail-safe copy from
    # an explicit delivery-document entry rather than from app directories.
    sources.append(MAIL_DIR / "RESTORE-INSTRUCTIONS.md")
    return sorted(set(path for path in sources if path.is_file()), key=lambda path: path.relative_to(REPO).as_posix())


def pairs() -> list[tuple[Path, Path]]:
    flat_pairs = []
    by_basename: dict[str, list[Path]] = {}

    for source in shipped_sources():
        basename = source.name
        by_basename.setdefault(basename, []).append(source)

    for basename, sources in by_basename.items():
        if len(sources) > 1:
            names = ", ".join(source.relative_to(REPO).as_posix() for source in sources)
            raise RuntimeError(
                f"FLAT MAIL-COPY COLLISION: shipped files share basename {basename!r}: {names}"
            )

    for source in shipped_sources():
        copy = MAIL_DIR / (source.name + ".txt")
        flat_pairs.append((source, copy))
    return flat_pairs


def all_copies() -> list[Path]:
    return sorted(
        (copy for copy in MAIL_DIR.rglob("*.txt") if copy.is_file() and copy.name != "MANIFEST.txt"),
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
    manifest_path = MAIL_DIR / "MANIFEST.txt"
    if manifest_path.is_file():
        if manifest_path.read_text(encoding="utf-8") == manifest_text():
            print(f"PASS  mail-copies/MANIFEST.txt - {total} files")
        else:
            mismatches += 1
            issues.append("STALE MANIFEST mail-copies/MANIFEST.txt")
            print("FAIL  mail-copies/MANIFEST.txt - stale manifest")
    else:
        mismatches += 1
        issues.append("MISSING mail-copies/MANIFEST.txt")
        print("FAIL  mail-copies/MANIFEST.txt - missing manifest")

    print(f"{checked}/{total} in sync")
    if mismatches:
        for issue in issues:
            print(issue, file=sys.stderr)
        return 1
    return 0


def manifest_text() -> str:
    lines = ["# SHA-256 manifest for shipped files"]
    app_sources = [source for source in shipped_sources() if source != MAIL_DIR / "RESTORE-INSTRUCTIONS.md"]
    for source in app_sources:
        relative = source.relative_to(REPO).as_posix()
        if source == REPO / "tools" / "rebuild-app.ps1":
            relative = "rebuild-app.ps1"
        lines.append(f"{relative}\t{sha256(source)}")
    lines.append(f"COUNT\t{len(app_sources)}")
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync mail-safe copies of the whole app")
    parser.add_argument("--write", action="store_true",
                        help="copy sources over their mail-safe .txt counterparts")
    parser.add_argument("--check", action="store_true",
                        help="compare sources and copies by SHA-256 (default)")
    args = parser.parse_args()

    try:
        pair_list = pairs()
    except RuntimeError as exc:
        print(f"FAIL  {exc}", file=sys.stderr)
        return 1

    if args.write:
        MAIL_DIR.mkdir(parents=True, exist_ok=True)
        for source, copy in pair_list:
            if not source.is_file():
                print(f"FAIL  missing source {source.relative_to(REPO).as_posix()}", file=sys.stderr)
                continue
            copy.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, copy)
            print(f"WROTE {copy.relative_to(REPO).as_posix()} <- {source.relative_to(REPO).as_posix()}")
        manifest = MAIL_DIR / "MANIFEST.txt"
        manifest.write_text(manifest_text(), encoding="utf-8", newline="")
        print(f"WROTE {manifest.relative_to(REPO).as_posix()} - {len(pair_list)} shipped files")
    return check_pairs()


if __name__ == "__main__":
    raise SystemExit(main())
