# Delivery packaging

Use `--mail-set` when the recipient has no internet and the mail provider blocks archives or `.js` attachments:

```text
python3 tools/package.py --mail-set
```

This stages `dist/KanjiQuiz-<version>/mail-set/` with 33 attach-ready `.txt` base64 copies and `SEND-THIS.txt`. Attach those files individually; never zip the folder. `SEND-THIS.txt` gives the recipient a built-in Windows PowerShell integrity check and restore procedure.

Use the default packaging mode when the recipient can accept a zip or download a file:

```text
python3 tools/package.py
```

The default staging directory is `dist/KanjiQuiz-<version>/`. It keeps the zip, base64 zip text, SHA-256 sums, manifest, and unpack instructions. Email the `.zip.b64.txt` form only when a provider accepts that attachment route.

With `--mail-set`, save all attachments into one Windows folder, rename `rebuild-app.ps1.txt` to `rebuild-app.ps1`, and run:

```text
powershell -ExecutionPolicy Bypass -File .\rebuild-app.ps1
```

The script reconstructs `index.html`, `app/`, and `app/data/`, verifies every restored file against `MANIFEST.txt`, and reports mismatch and missing counts. Open `index.html` afterward. No internet, install, or backend is required.

Existing `--version`, `--out`, and `--allow-dirty` behavior remains unchanged. The staged mail set is copied verbatim from `mail-copies/*.txt` and does not alter those source copies.
