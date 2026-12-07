# Reconstruct the Japanese Kanji Quiz App

This folder is a flat, mail-proof attachment set for the app. Every shipped app file is stored with a final `.txt` suffix, and all 32 copies sit directly in this folder so they can be attached together. The **content** of each `.txt` file is base64 of the exact source bytes, not raw HTML, JavaScript, or Markdown. This is deliberate because mail providers replace HTML/text attachment payloads that trigger content scanners with warning or replacement text. Base64 contains no HTML tags or script signatures and survives CRLF/whitespace mangling. The additional `RESTORE-INSTRUCTIONS.md.txt` copy carries these instructions to the recipient.

There are no `app/` or `app/data/` subdirectories here. The included restore script performs the placement automatically. The manual placement table below is the fallback when PowerShell restoration is unavailable.

## Recreate the app automatically

1. Download every attachment, including `RESTORE-INSTRUCTIONS.md.txt`.
2. From the folder containing `rebuild-app.ps1.txt`, run:

```text
powershell -ExecutionPolicy Bypass -File .\rebuild-app.ps1
```

If your mail application did not expose the script as a runnable file, reconstruct `rebuild-app.ps1.txt` as `rebuild-app.ps1` first. The script strips whitespace and base64-decodes every copy to exact bytes, detects this flat layout, and restores app content to `restored-app` by default. It ignores `RESTORE-INSTRUCTIONS.md.txt` because that delivery document is not app content, and it verifies the app files against `MANIFEST.txt`. The single-file `tools/package.py` zip-and-base64 route is recommended for sending.

Use `-Source`, `-Destination`, `-Force`, or `-NoVerify` when needed.

## Manual fallback placement

If the script cannot run:

1. Download every app `.txt` attachment.
2. Base64-decode each copy to recover the original exact file bytes.
3. Strip the trailing `.txt` from each decoded filename.
4. Place each reconstructed app file in the directory shown below. Do not strip or place `RESTORE-INSTRUCTIONS.md.txt`; it is a delivery document only.

## Placement table

| Reconstructed file or pattern | Place in |
|---|---|
| `index.html` | repository root |
| `README.md` | repository root |
| `rebuild-app.ps1` | repository root |
| `quiz.html`, `customsets.html`, `dictionary.html`, `flashcards.html`, `kanjidetail.html`, `quiz-meaning.html`, `stats.html`, `worddetail.html` | `app/` |
| `srs.js`, `storage.js`, `dataManager.js`, `customSetManager.js`, `KanjiBank.js` | `app/` |
| `questionData_N1_adjectives.js`, `questionData_N1_nouns.js`, `questionData_N1_verbs.js` | `app/data/` |
| `questionData_N2_adjectives.js`, `questionData_N2_nouns.js`, `questionData_N2_verbs.js` | `app/data/` |
| `questionData_N3_adjectives.js`, `questionData_N3_nouns.js`, `questionData_N3_verbs.js` | `app/data/` |
| `questionData_N4_adjectives.js`, `questionData_N4_nouns.js`, `questionData_N4_verbs.js` | `app/data/` |
| `questionData_N5_adjectives.js`, `questionData_N5_nouns.js`, `questionData_N5_verbs.js` | `app/data/` |

After reconstruction, open `index.html` in a browser.

Verify the 32 app-and-tool copies from a repository checkout with:

```text
python3 tools/sync_mail_copies.py --check
```

For the single-attachment zip-and-base64 option, see `docs/DELIVERY.md`.
