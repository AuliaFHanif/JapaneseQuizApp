# Mail-safe data copies
These 16 `.txt` files are byte-identical email copies of the app's data banks.
Mail providers reject `.js` attachments, so these transferable copies preserve the 15 `app/data/*.js` banks and `app/KanjiBank.js`.
The canonical sources are `app/data/*.js` and `app/KanjiBank.js`; nothing in the app loads any file here.
Do not delete these mail copies.
Regenerate them with `python3 tools/sync_mail_copies.py --write`.
Verify them with `python3 tools/sync_mail_copies.py --check` (or run the command with no argument).
