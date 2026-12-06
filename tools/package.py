#!/usr/bin/env python3
"""Package the static quiz app for mail-safe delivery.

Mail providers may reject .js attachments, and one mail attachment is easier to
handle than 16 separate data files. This tool creates one deterministic zip and
one base64 text attachment containing the complete product tree.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path


PACKAGE_VERSION = "1.0.0"
REPO = Path(__file__).resolve().parent.parent


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git_output(*args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(REPO), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode != 0:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(message or "git command failed")
    return result.stdout.decode("utf-8", "replace")


def parse_dirty_status(output: str) -> list[str]:
    records = output.split("\0")
    dirty: list[str] = []
    index = 0
    while index < len(records):
        record = records[index]
        index += 1
        if not record:
            continue
        status = record[:2]
        path = record[3:] if len(record) > 3 else ""
        if path:
            dirty.append(path.replace("\\", "/"))
        if status in ("R ", "RM", "RC", "RD", " C", " R", " RR"):
            # -z emits the destination as the next record for renames/copies.
            if index < len(records) and records[index]:
                destination = records[index].replace("\\", "/")
                index += 1
                if destination:
                    dirty.append(destination)
    return sorted(set(dirty))


def is_shipped(relative: str) -> bool:
    return (relative == "index.html" or relative == "README.md" or
            relative.startswith("app/") or relative.startswith("mail-copies/"))


def shipped_files(repo: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(repo.rglob("*"), key=lambda item: item.as_posix().lower()):
        if not path.is_file():
            continue
        relative = path.relative_to(repo).as_posix()
        if not is_shipped(relative):
            continue
        parts = relative.split("/")
        if ".git" in parts or ".hermes" in parts or "tools/gen/out" in relative:
            continue
        if "node_modules" in parts or "__pycache__" in parts:
            continue
        if path.suffix == ".pyc":
            continue
        files.append(path)
    return files


def write_deterministic_zip(zip_path: Path, files: list[Path], repo: Path) -> None:
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            relative = path.relative_to(repo).as_posix()
            info = zipfile.ZipInfo(relative, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 3
            info.external_attr = (0o100644 & 0xFFFF) << 16
            archive.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def write_unpack(path: Path, zip_name: str, staging_name: str) -> None:
    text = (
        "Kanji Quiz delivery artifact\n"
        "\n"
        "This is the complete static app in a single mail-safe base64 text attachment.\n"
        "\n"
        "Windows PowerShell decode and expand (one line):\n"
        f"$b64=Get-Content -Raw '.\\{zip_name}.b64.txt'; [IO.File]::WriteAllBytes('.\\{zip_name}',[Convert]::FromBase64String(($b64 -replace '\\s',''))); Expand-Archive -LiteralPath '.\\{zip_name}' -DestinationPath '.\\{staging_name}' -Force\n"
        "\n"
        "Python 3 fallback (run both lines):\n"
        f"python3 -c \"import base64,pathlib; b=pathlib.Path('{zip_name}.b64.txt'); pathlib.Path('{zip_name}').write_bytes(base64.b64decode(b.read_text()))\"\n"
        f"python3 -m zipfile -e {zip_name} {staging_name}\n"
        "\n"
        "Verify SHA256SUMS.txt from the same directory as the files.\n"
        "PowerShell:\n"
        "Get-Content .\\SHA256SUMS.txt | ForEach-Object { $line=$_ -split '  ',2; if($line.Count-eq2){$h=(Get-FileHash -LiteralPath $line[1] -Algorithm SHA256).Hash.ToLower(); if($h-ne$line[0]){throw \"SHA256 mismatch: $($line[1])\"}}}; Write-Host \"SHA256 verification passed\"\n"
        "Unix-like shell:\n"
        "sha256sum -c SHA256SUMS.txt\n"
        "\n"
        "The app runs by opening index.html directly in a browser. No install or backend is required.\n"
    )
    path.write_text(text, encoding="utf-8", newline="\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a mail-safe Kanji Quiz release package")
    parser.add_argument("--version", dest="package_version", default=PACKAGE_VERSION,
                        help="package version (for example 1.0.0)")
    parser.add_argument("--out", dest="out_dir", default=None,
                        help="release output directory (default: <repo>/dist)")
    parser.add_argument("--allow-dirty", action="store_true",
                        help="build even when shipped files have local changes")
    args = parser.parse_args()

    if not args.package_version or any(ch.isspace() for ch in args.package_version):
        print("error: --version must be non-empty and contain no spaces", file=sys.stderr)
        return 2

    try:
        short_sha = git_output("rev-parse", "--short", "HEAD").strip()
        status_output = git_output("status", "--porcelain=v1", "-z")
    except RuntimeError as exc:
        print(f"error: unable to inspect git repository: {exc}", file=sys.stderr)
        return 2

    dirty_all = parse_dirty_status(status_output)
    dirty_shipped = [path for path in dirty_all if is_shipped(path)]
    if dirty_shipped and not args.allow_dirty:
        print("error: dirty working tree includes shipped files:", file=sys.stderr)
        for path in dirty_shipped:
            print(f"  {path}", file=sys.stderr)
        print("Pass --allow-dirty to build this working tree.", file=sys.stderr)
        return 2

    date = datetime.now().strftime("%Y%m%d")
    version = f"{args.package_version}-{short_sha}-{date}"
    out_dir = Path(args.out_dir) if args.out_dir else REPO / "dist"
    if not out_dir.is_absolute():
        out_dir = REPO / out_dir
    staging = out_dir / f"KanjiQuiz-{version}"

    try:
        if staging.exists():
            shutil.rmtree(staging)
        staging.mkdir(parents=True, exist_ok=True)

        files = shipped_files(REPO)
        if not files:
            raise RuntimeError("no shipped files found")

        zip_name = f"KanjiQuiz-{version}.zip"
        zip_path = staging / zip_name
        write_deterministic_zip(zip_path, files, REPO)

        b64_name = zip_name + ".b64.txt"
        b64_path = staging / b64_name
        encoded = base64.b64encode(zip_path.read_bytes())
        lines = [encoded[index:index + 76] for index in range(0, len(encoded), 76)]
        b64_path.write_bytes(b"\n".join(lines) + b"\n")

        unpack_path = staging / "UNPACK.txt"
        write_unpack(unpack_path, zip_name, f"KanjiQuiz-{version}")

        manifest_path = staging / "MANIFEST.txt"
        manifest_entries: list[tuple[str, int, str]] = []
        for path in files:
            relative = path.relative_to(REPO).as_posix()
            manifest_entries.append((relative, path.stat().st_size, sha256(path)))
        for path in (zip_path, b64_path, unpack_path):
            manifest_entries.append((path.name, path.stat().st_size, sha256(path)))

        manifest_lines = [f"{relative}|{size}|{digest}" for relative, size, digest in manifest_entries]
        total_size = sum(size for _, size, _ in manifest_entries)
        manifest_lines.append(f"TOTAL|files={len(manifest_entries)}|bytes={total_size}")
        manifest_lines.append("dirty: true" if args.allow_dirty and dirty_shipped else "dirty: false")
        if args.allow_dirty and dirty_shipped:
            for path in dirty_shipped:
                manifest_lines.append(f"dirty_file: {path}")
        manifest_path.write_text("\n".join(manifest_lines) + "\n", encoding="utf-8", newline="\n")

        sums_path = staging / "SHA256SUMS.txt"
        sum_entries = [(relative, sha) for relative, _, sha in manifest_entries]
        sum_entries.append(("MANIFEST.txt", sha256(manifest_path)))
        sums_path.unlink(missing_ok=True)
        sums_path.write_text("".join(f"{digest}  {relative}\n" for relative, digest in sum_entries),
                             encoding="utf-8", newline="\n")
    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
        print(f"error: packaging failed: {exc}", file=sys.stderr)
        return 1

    if args.allow_dirty and dirty_shipped:
        print("warning: --allow-dirty; shipped files are dirty:")
        for path in dirty_shipped:
            print(f"  {path}")

    print(f"{version} | files={len(files)} | zip={zip_path.stat().st_size} bytes"
          f" | b64={b64_path.stat().st_size} bytes | send={b64_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
