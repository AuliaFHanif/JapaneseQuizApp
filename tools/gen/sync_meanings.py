"""Copy corrected meanings from wordlist.jsonl into generated.jsonl.

emit.py takes each row's meaning from generated.jsonl, while build_wordlist.py is the thing
that decides it (JMdict glosses for the matching reading, else the JLPT CSV gloss). When a
build-rule fix changes meanings, this replays them into the generated file instead of paying
for a full LLM regeneration — the parts/structure in generated.jsonl are keyed by word and are
unaffected by a meaning fix.

Usage:  python tools/gen/sync_meanings.py [--write]
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

GEN_DIR = Path(__file__).resolve().parent
OUT_DIR = GEN_DIR / "out"


def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="rewrite generated.jsonl (default: report only)")
    args = ap.parse_args()

    wordlist = {r["word"]: r for r in load_jsonl(OUT_DIR / "wordlist.jsonl")}
    generated = load_jsonl(OUT_DIR / "generated.jsonl")

    changed: list[tuple[str, str, str]] = []
    missing = 0
    for rec in generated:
        src = wordlist.get(rec["word"])
        if not src:
            missing += 1
            continue
        new_meaning = (src.get("meaning") or "").strip()
        if new_meaning and new_meaning != (rec.get("meaning") or "").strip():
            changed.append((rec["word"], (rec.get("meaning") or "")[:40], new_meaning[:40]))
            rec["meaning"] = new_meaning

    print(f"generated rows: {len(generated)} | wordlist rows: {len(wordlist)} | words not in wordlist: {missing}")
    print(f"meanings updated: {len(changed)}")
    for word, old, new in changed[:25]:
        print(f"  {word:<8} {old}  ->  {new}")

    if args.write and changed:
        backup = OUT_DIR / "generated_premeaning_backup.jsonl"
        shutil.copy(OUT_DIR / "generated.jsonl", backup)
        with (OUT_DIR / "generated.jsonl").open("w", encoding="utf-8") as fh:
            for rec in generated:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"wrote {OUT_DIR / 'generated.jsonl'} (backup: {backup.name})")
    elif args.write:
        print("nothing to write")


if __name__ == "__main__":
    main()
