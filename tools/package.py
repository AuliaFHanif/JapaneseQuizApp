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


def wrap_ascii(text: str, width: int = 78) -> str:
    import textwrap

    output: list[str] = []
    for line in text.split("\n"):
        if not line:
            output.append("")
        elif line.startswith("   ") or (len(line) >= 66 and line[64:66] == "  "):
            output.append(line)
        else:
            output.extend(textwrap.wrap(line, width=width, break_long_words=False,
                                        break_on_hyphens=False) or [""])
    return "\n".join(output)


def write_send_instructions(path: Path, attachments: list[Path], file_count: int | None = None) -> None:
    if file_count is None:
        file_count = len(attachments)
    table_lines = [f"{sha256(item)}  {item.name}" for item in sorted(attachments, key=lambda item: item.name)]
    total_attachment_size = sum(item.stat().st_size for item in attachments)
    send_size = 0

    decode_command = '$b64 = (Get-Content -Raw .\\rebuild-app.ps1.txt) -replace \'\\s\',\'\'; [IO.File]::WriteAllBytes("$PWD\\rebuild-app.ps1", [Convert]::FromBase64String($b64))'
    run_command = 'powershell -ExecutionPolicy Bypass -File .\\rebuild-app.ps1'
    integrity_lines = [
        "$table = @'",
        *table_lines,
        "'@",
        'foreach ($line in ($table -split "`r?`n")) {',
        "  $parts = $line -split '  ', 2",
        "  $actual = (Get-FileHash -LiteralPath $parts[1] -Algorithm SHA256).Hash.ToLower()",
        '  if ($actual -ne $parts[0].ToLower()) { throw "MISMATCH: $($parts[1])" }',
        "}",
        "Write-Host 'All mail attachments passed SHA-256 verification.'",
    ]

    for _ in range(20):
        total_size = total_attachment_size + send_size
        largest = max(attachments, key=lambda item: item.stat().st_size)
        if send_size > largest.stat().st_size:
            largest_name, largest_size = path.name, send_size
        else:
            largest_name, largest_size = largest.name, largest.stat().st_size

        blocks: list[tuple[str, list[str]]] = [
            ("PROSE", [
                "This is the offline mail delivery set for the Kanji Quiz app.",
                "Attachments are separate files, not a zip, because mail providers block archives and .js files.",
                f"The mail set has {file_count} attach-ready files totaling {total_size} bytes.",
                f"The largest file is {largest_name} at {largest_size} bytes.",
            ]),
            ("PROSE", [
                "Recipient procedure (no internet required):",
                f"1. Save all {file_count} mail-copies attachments and SEND-THIS.txt into one empty Windows folder.",
                "2. Open Windows PowerShell in that folder. Do not rename the attachments.",
                "3. Decode rebuild-app.ps1.txt into rebuild-app.ps1. Copy and run this one command:",
            ]),
            ("CODE", [decode_command]),
            ("PROSE", [
                "4. Run the restorer with this one command:",
            ]),
            ("CODE", [run_command]),
            ("PROSE", [
                "5. Success looks like verified 31 | mismatch 0 | missing 0. The restorer also reports Files restored, its Destination, and creates app/ and app/data/ below that destination.",
                "If it reports mismatch instead of mismatch 0, re-download the named attachment listed in the hash table below and return to step 3 or step 4 as appropriate.",
                "6. Open index.html inside the Destination reported by the restorer. No install, server, or internet connection is needed.",
            ]),
            ("PROSE", [
                "Offline integrity check (built-in Windows PowerShell):",
                f"This table has one <sha256>  <filename> line for each of the {file_count} .txt mail attachments. Copy and run this block unchanged:",
            ]),
            ("CODE", integrity_lines),
            ("PROSE", [
                "A successful check prints All mail attachments passed SHA-256 verification.",
                "A mismatch throws MISMATCH: filename; re-download that attachment and keep the filename unchanged.",
                "Manual fallback: the restorer is rebuild-app.ps1.txt, and all attachment names are preserved in the table above.",
            ]),
        ]

        rendered: list[str] = []
        for kind, lines in blocks:
            if kind == "CODE":
                rendered.append("```powershell")
                rendered.extend(lines)
                rendered.append("```")
            else:
                rendered.extend(wrap_ascii("\n".join(lines), width=78).split("\n"))
            rendered.append("")
        text = "\n".join(rendered)

        try:
            text.encode("ascii")
        except UnicodeEncodeError as exc:
            raise RuntimeError("SEND-THIS.txt contains non-ASCII text") from exc

        new_size = len(text.encode("ascii"))
        if new_size == send_size:
            break
        send_size = new_size
    path.write_text(text, encoding="ascii", newline="\n")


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
    discovered_mail_count = len(sorted((REPO / "mail-copies").glob("*.txt"), key=lambda item: item.name))
    parser.add_argument("--version", dest="package_version", default=PACKAGE_VERSION,
                        help="package version (for example 1.0.0)")
    parser.add_argument("--out", dest="out_dir", default=None,
                        help="release output directory (default: <repo>/dist)")
    parser.add_argument("--mail-set", action="store_true",
                        help=f"stage dist/<version>/mail-set with {discovered_mail_count} base64 .txt attachments plus SEND-THIS.txt")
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
        if args.mail_set:
            mail_set_dir = staging / "mail-set"
            if mail_set_dir.exists():
                shutil.rmtree(mail_set_dir)
            mail_set_dir.mkdir(parents=True)

            mail_copies = sorted((REPO / "mail-copies").glob("*.txt"),
                                 key=lambda item: item.name)
            if not mail_copies:
                raise RuntimeError("no mail-copies/*.txt attachments found")
            discovered_names = {copy.name for copy in mail_copies}
            for copy in mail_copies:
                shutil.copyfile(copy, mail_set_dir / copy.name)

            send_path = mail_set_dir / "SEND-THIS.txt"
            staged_copies = [mail_set_dir / copy.name for copy in mail_copies]
            write_send_instructions(send_path, staged_copies)

            staged_txt_names = {item.name for item in mail_set_dir.glob("*.txt")}
            expected_txt_names = discovered_names | {"SEND-THIS.txt"}
            if staged_txt_names != expected_txt_names:
                missing = sorted(expected_txt_names - staged_txt_names)
                extra = sorted(staged_txt_names - expected_txt_names)
                raise RuntimeError(
                    f"staged mail-set mismatch: missing={missing or 'none'}, extra={extra or 'none'}"
                )

            mail_files = sorted((item for item in mail_set_dir.iterdir() if item.is_file()),
                                key=lambda item: item.name)
            mail_total = sum(item.stat().st_size for item in mail_files)
            mail_largest = max(mail_files, key=lambda item: item.stat().st_size)
    except (OSError, RuntimeError, zipfile.BadZipFile) as exc:
        print(f"error: packaging failed: {exc}", file=sys.stderr)
        return 1

    if args.allow_dirty and dirty_shipped:
        print("warning: --allow-dirty; shipped files are dirty:")
        for path in dirty_shipped:
            print(f"  {path}")

    print(f"{version} | files={len(files)} | zip={zip_path.stat().st_size} bytes"
          f" | b64={b64_path.stat().st_size} bytes | send={b64_path}")
    if args.mail_set:
        print(f"attach these, do not zip | files={len(mail_files)} | total={mail_total} bytes"
              f" | largest={mail_largest.name} ({mail_largest.stat().st_size} bytes)"
              f" | path={mail_set_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
