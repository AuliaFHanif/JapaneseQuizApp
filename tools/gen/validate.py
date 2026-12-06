#!/usr/bin/env python3
"""Stage 3 of the data generation pipeline: deterministic validation (no LLM).

Runs the free checks over generated.jsonl. Everything that can be decided by
inspection is decided here, so the LLM verification pass only ever looks at
entries that survived.

Usage:
    python tools/gen/validate.py
    python tools/gen/validate.py --file out/generated.jsonl
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

GEN_DIR = Path(__file__).resolve().parent
OUT_DIR = GEN_DIR / "out"
sys.path.insert(0, str(GEN_DIR))

from generate import validate_chunks  # noqa: E402  (shared structural rules)

KANJI_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
PURE_KANA_RE = re.compile(r"^[\u3040-\u309f\u30a0-\u30ff\u30fc\u30fb\u309d\u309e]+$")
SENSE_NUMBER_RE = re.compile(r"^\s*[\(\[]?\d{1,2}[\.\)]\s+(?!\d)")
# A stray trailing digit ("渋い 3"), NOT a legitimate trailing figure ("10,000 to 1").
TRAILING_JUNK_RE = re.compile(r"^\S{1,10}\s+\d{1,2}\s*$")

LEVELS = {1, 2, 3, 4, 5}
CATEGORIES = {"noun", "verb", "adjective"}
CLUES = {"ON", "KUN", "MIX", "IRREG"}
DIFFICULTIES = {"easy", "medium", "hard"}

REQUIRED = ("word", "reading", "meaning", "level", "category", "clue", "difficulty", "parts")


def check(entry: dict) -> list[str]:
    """Return a list of hard errors for one generated entry."""
    errors: list[str] = []

    for field in REQUIRED:
        if entry.get(field) in (None, "", []):
            errors.append(f"missing field: {field}")
    if errors:
        return errors

    word, reading = entry["word"], entry["reading"]
    parts = entry["parts"]

    if entry["level"] not in LEVELS:
        errors.append(f"bad level: {entry['level']!r}")
    if entry["category"] not in CATEGORIES:
        errors.append(f"bad category: {entry['category']!r}")
    if entry["clue"] not in CLUES:
        errors.append(f"bad clue: {entry['clue']!r}")
    if entry["difficulty"] not in DIFFICULTIES:
        errors.append(f"bad difficulty: {entry['difficulty']!r}")

    # ---- reading integrity (the error class that dominated the old data)
    if KANJI_RE.search(reading):
        errors.append(f"reading contains kanji: {reading!r}")
    if reading != "".join(p.get("reading", "") for p in parts):
        errors.append("part readings do not join to the word reading")

    # ---- part integrity
    chunks = [p.get("kanji", "") for p in parts]
    if "".join(chunks) != word:
        errors.append("part chunks do not rebuild the word")
    elif not validate_chunks(word, chunks):
        errors.append("part split violates the chunking rules")
    for p in parts:
        if not p.get("kanji") or not p.get("reading"):
            errors.append("empty part kanji/reading")
            break
        if KANJI_RE.search(p["reading"]) and p["kanji"] != word:
            errors.append(f"part reading contains kanji: {p['reading']!r}")
            break
    if not PURE_KANA_RE.match(reading):
        errors.append(f"reading is not pure kana: {reading!r}")

    # ---- meaning hygiene (the app splits meanings on [,;] for matching)
    meaning = entry["meaning"]
    for sense in meaning.split(";"):
        sense = sense.strip()
        if not sense:
            continue
        if SENSE_NUMBER_RE.match(sense):
            errors.append(f"meaning has a sense number: {sense[:40]!r}")
            break
        if TRAILING_JUNK_RE.search(sense):
            errors.append(f"meaning has trailing junk: {sense[:40]!r}")
            break

    return errors


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", default=str(OUT_DIR / "generated.jsonl"))
    args = ap.parse_args()

    path = Path(args.file)
    if not path.exists():
        sys.exit(f"missing {path}")

    entries = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    wordlist_path = OUT_DIR / "wordlist.jsonl"
    wordlist = {}
    if wordlist_path.exists():
        for line in wordlist_path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                wordlist[rec["word"]] = rec

    bad: list[dict] = []
    error_kinds: Counter = Counter()
    by_source: Counter = Counter()
    by_clue: Counter = Counter()
    by_difficulty: Counter = Counter()
    multi_chunk = 0
    level_mismatch: list[str] = []
    seen: Counter = Counter()

    for entry in entries:
        seen[entry.get("word", "")] += 1
        errors = check(entry)
        if errors:
            bad.append({**entry, "errors": errors})
            for err in errors:
                error_kinds[err.split(":")[0]] += 1
        by_source[entry.get("split_source", "unknown")] += 1
        by_clue[entry.get("clue", "?")] += 1
        by_difficulty[entry.get("difficulty", "?")] += 1
        if len(entry.get("parts") or []) > 1:
            multi_chunk += 1
        src = wordlist.get(entry.get("word", ""))
        if src and src.get("level") != entry.get("level"):
            level_mismatch.append(entry["word"])

    duplicates = {w: n for w, n in seen.items() if n > 1}

    (OUT_DIR / "invalid.jsonl").write_text(
        "\n".join(json.dumps(b, ensure_ascii=False) for b in bad), encoding="utf-8"
    )

    total = len(entries)
    report = [
        "# Stage 3 — deterministic validation",
        "",
        f"- entries checked: **{total}**",
        f"- entries with hard errors: **{len(bad)}** ({len(bad)/total*100:.1f}%)" if total else "- no entries",
        f"- clean: **{total - len(bad)}**",
        "",
        "## split source (how the parts were produced)",
        "",
        "| source | entries | share |",
        "|---|---|---|",
    ]
    for src, n in by_source.most_common():
        report.append(f"| {src} | {n} | {n/total*100:.1f}% |" if total else f"| {src} | {n} |")
    report += [
        "",
        f"- entries with more than one part: **{multi_chunk}** ({multi_chunk/total*100:.1f}%)" if total else "",
        "",
        "## clue distribution",
        "",
        "| clue | entries |",
        "|---|---|",
    ]
    for clue, n in by_clue.most_common():
        report.append(f"| {clue} | {n} |")
    report += ["", "## difficulty distribution", "", "| difficulty | entries |", "|---|---|"]
    for diff, n in by_difficulty.most_common():
        report.append(f"| {diff} | {n} |")

    report += ["", "## error kinds", "", "| kind | count |", "|---|---|"]
    for kind, n in error_kinds.most_common():
        report.append(f"| {kind} | {n} |")
    if not error_kinds:
        report.append("| (none) | 0 |")

    if level_mismatch:
        report += ["", f"## level mismatches vs word list: {len(level_mismatch)}", "",
                   ", ".join(level_mismatch[:20])]
    if duplicates:
        report += ["", f"## duplicate words: {len(duplicates)}", "",
                   ", ".join(list(duplicates)[:20])]

    report += ["", f"invalid entries written to `{OUT_DIR / 'invalid.jsonl'}`", ""]

    text = "\n".join(r for r in report if r != "" or True)
    (OUT_DIR / "validation_report.md").write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
