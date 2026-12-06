# Delivery packaging

`tools/package.py` builds a complete mail-safe release of the static Japanese quiz app. It exists because the app uses `.js` data banks and mail providers may reject `.js` attachments; a `.txt` base64 wrapper carries the entire app in one attachment.

## Build

From the repository root:

```text
python3 tools/package.py
```

The default output is `dist/KanjiQuiz-<version>/`. `<version>` is:

```text
<package-version>-<git short sha>-<YYYYMMDD>
```

The package version starts at `1.0.0`. Override it with:

```text
python3 tools/package.py --version X.Y.Z
```

Use `--out DIR` to replace the default `dist/` output directory. The other output directory is resolved relative to the repository unless it is absolute.

The tool refuses to package local changes to shipped files (for example `index.html`, `README.md`, or `app/**`). It prints the changed paths and asks for `--allow-dirty`.

```text
python3 tools/package.py --allow-dirty
```

An allowed dirty build records `dirty: true` and the dirty shipped paths in `MANIFEST.txt` and prints a warning. Dirty builds are reproducibility caveats, not clean releases.

## Artifact contents

The staging directory contains:

- `KanjiQuiz-<version>.zip` - the product tree, with `index.html` at the archive root, `app/` beside it, and `README.md` included.
- `KanjiQuiz-<version>.zip.b64.txt` - base64 of the zip. This is the file to attach to email.
- `SHA256SUMS.txt` - SHA-256 hashes for the shipped product files and release files.
- `MANIFEST.txt` - shipped paths, byte sizes, SHA-256 hashes, and a total count/size footer.
- `UNPACK.txt` - copy-pasteable recipient instructions.

The zip includes `app/data/*.js`, `app/KanjiBank.js`, and the complete 32-file flat mail-safe attachment set in `mail-copies/` (every shipped product file plus `mail-copies/RESTORE-INSTRUCTIONS.md.txt`). The copies are single-folder `.txt` attachments; the restore script or `mail-copies/RESTORE-INSTRUCTIONS.md` reconstructs the `app/` and `app/data/` placement. The delivery instructions remain outside the restored app tree. It excludes `.git`, `.hermes`, `tools/gen/out`, `dist`, `node_modules`, `__pycache__`, and `*.pyc`.

## Recipient use

Email only `KanjiQuiz-<version>.zip.b64.txt` rather than the zip itself. The recipient should save `SHA256SUMS.txt` alongside the attachment and follow `UNPACK.txt`.

A Windows PowerShell line decodes and expands the attachment. A Python 3 fallback works on other platforms. On Windows, the hash check can use `Get-FileHash`; on Unix-like shells, `sha256sum -c SHA256SUMS.txt` verifies the listed files.

After unpacking, open `index.html` directly in a browser. The app needs no install and no backend.

## Determinism

Zip entries are sorted by relative path, use a fixed entry timestamp of `1980-01-01 00:00:00`, and use fixed read/write permissions and DEFLATE compression. This makes the zip byte-identical across runs from the same unchanged commit and packaging inputs. The tool uses Python's standard `zipfile` support, so no external zip implementation is involved.

## Deliberate limit

This is a single-attachment package and does not split base64 output for large payloads. If the final b64 text exceeds a mail provider's per-attachment limit, the maintainer must either use a provider with a higher limit or arrange a non-email transfer. That larger-payload policy is intentionally not invented by this small tool.
