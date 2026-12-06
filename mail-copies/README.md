# Reconstruct the Japanese Kanji Quiz App

This folder is a complete mail-safe mirror of the app. Mail providers often reject or strip `.html` and `.js` attachments, so each shipped file is stored with a final `.txt` suffix.

Keeping the folders in this repository preserves the layout automatically. If you receive these files as flat email attachments, follow these steps:

1. Download every `.txt` file.
2. Strip the trailing `.txt` from every filename.
3. Place each reconstructed file in the directory shown below.

## Placement table

| Reconstructed file or pattern | Place in |
|---|---|
| `index.html` | repository root |
| `README.md` | repository root |
| `quiz.html`, `customsets.html`, `dictionary.html`, `flashcards.html`, `kanjidetail.html`, `quiz-meaning.html`, `stats.html`, `worddetail.html` | `app/` |
| `srs.js`, `storage.js`, `dataManager.js`, `customSetManager.js`, `KanjiBank.js` | `app/` |
| `questionData_N1_adjectives.js`, `questionData_N1_nouns.js`, `questionData_N1_verbs.js` | `app/data/` |
| `questionData_N2_adjectives.js`, `questionData_N2_nouns.js`, `questionData_N2_verbs.js` | `app/data/` |
| `questionData_N3_adjectives.js`, `questionData_N3_nouns.js`, `questionData_N3_verbs.js` | `app/data/` |
| `questionData_N4_adjectives.js`, `questionData_N4_nouns.js`, `questionData_N4_verbs.js` | `app/data/` |
| `questionData_N5_adjectives.js`, `questionData_N5_nouns.js`, `questionData_N5_verbs.js` | `app/data/` |

After reconstruction, open `index.html` in a browser.

Verify the 30 copies from a repository checkout with:

```text
python3 tools/sync_mail_copies.py --check
```

For the single-attachment zip-and-base64 option, see `docs/DELIVERY.md`.
