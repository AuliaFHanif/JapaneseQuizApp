#!/usr/bin/env python3
"""Stage 5+6: repair (source-evidence only) and emit the app dataset.

Repair rules — deterministic evidence only, never a model flag:
  * A reading is adopted from the legacy shipped dataset ONLY when the legacy dataset
    sides with the JLPT/CSV reading against the dictionary's pick (two independent
    sources beat one). Otherwise the dictionary reading stays and the row is flagged
    in the review list.
  * A part split that fails the structural rules is rebuilt with the deterministic
    chunker over the same validated reading; if even that cannot be reconciled the
    word becomes a single whole-word part and is flagged.
  * Kana-only words are excluded (the app is kanji-centric; the shipped data had none).

Emit writes the app's exact format:
    window.questionData_N5_nouns = [ ... ];     (2-space JSON, ensure_ascii=False)
and a frozen dataset.v1.jsonl and its hash.  Mail-safe copies live in mail-copies/ and
must be regenerated separately with tools/sync_mail_copies.py --write.

Usage:
    python tools/gen/emit.py            # dry run, reports only
    python tools/gen/emit.py --write    # rewrite app/data/*.js only
"""
from __future__ import annotations

import argparse
import glob
import hashlib
import json
import re
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path

GEN_DIR = Path(__file__).resolve().parent
REPO = GEN_DIR.parent.parent
OUT_DIR = GEN_DIR / "out"
DATA_DIR = REPO / "app" / "data"
sys.path.insert(0, str(GEN_DIR))

from generate import build_parts, chunk_deterministic, KANJI_RE  # noqa: E402
from validate import check                             # noqa: E402

CLUE_LABEL = {
    "ON": "Onyomi (Chinese reading)",
    "KUN": "Kunyomi (Japanese reading)",
    "MIX": "Mixed reading (Jūbako / Yutō)",
    "IRREG": "Special or Irregular reading",
}
PLURAL = {"noun": "nouns", "verb": "verbs", "adjective": "adjectives"}


def difficulty_for(word: str, parts: list[dict], clue: str) -> str:
    """Reading difficulty, derived from the data instead of asked of the model.

    Difficulty used to come from the LLM (generate.py), which effectively just restated the
    JLPT level: 74 of 7,299 words were "hard" and N5 had none at all, so the third option on
    the home screen was a no-op there. This rule asks the question the quiz actually tests --
    how predictable is the reading from the parts:

      hard   irregular or mixed reading (帰る, 帽子, 平仮名, 大人) -- the reading cannot be
             derived from the kanji's regular on/kun, which is exactly what a learner gets wrong
      medium more than one morpheme, or three-plus kanji (一部分, 三味線, 落ち着き)
      easy   short word with a regular reading

    It is deterministic, so the buckets cannot drift when the model changes.
    """
    if clue in ("IRREG", "MIX"):
        return "hard"
    if len(parts) >= 2 or len(KANJI_RE.findall(word)) >= 3:
        return "medium"
    return "easy"
CHUNK_ORDER = [
    "N5_nouns", "N5_verbs", "N5_adjectives",
    "N4_nouns", "N4_adjectives", "N4_verbs",
    "N3_nouns", "N3_verbs", "N3_adjectives",
    "N2_nouns", "N2_verbs", "N2_adjectives",
    "N1_nouns", "N1_verbs", "N1_adjectives",
]


def load_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        sys.exit(f"missing {path}")
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def load_legacy() -> dict[str, dict]:
    """The currently shipped dataset, as a second opinion on readings."""
    legacy: dict[str, dict] = {}
    for f in sorted(glob.glob(str(DATA_DIR / "questionData_*.js"))):
        text = Path(f).read_text(encoding="utf-8")
        m = re.search(r"\[\s*\{.*\}\s*\]", text, re.S)
        if not m:
            continue
        try:
            arr = json.loads(m.group(0))
        except json.JSONDecodeError:
            continue
        for entry in arr:
            w = entry.get("word")
            if w:
                # the whole-word reading, reassembled from the parts
                reading = "".join(p.get("reading", "") for p in entry.get("parts") or [])
                legacy[w] = {"reading": reading, "level": entry.get("level"),
                             "category": entry.get("category"), "meaning": entry.get("meaning")}
    return legacy


def load_dict_readings() -> dict[str, set[str]]:
    """Every reading the dictionary attests for each word (for alternates)."""
    out: dict[str, set[str]] = {}
    paths = sorted(glob.glob(str(OUT_DIR / "dict_part_*.json"))) + [str(OUT_DIR / "dict.json")]
    for path in paths:
        if not Path(path).exists():
            continue
        for e in json.loads(Path(path).read_text(encoding="utf-8")):
            w = (e.get("kanji") or "").strip()
            r = (e.get("reading") or "").strip()
            if w and r:
                out.setdefault(w, set()).add(r)
    return out


def backup_legacy() -> Path:
    dest = OUT_DIR / "legacy_backup"
    dest.mkdir(parents=True, exist_ok=True)
    for f in sorted(glob.glob(str(DATA_DIR / "questionData_*"))):
        target = dest / Path(f).name
        if not target.exists():
            shutil.copy2(f, target)
    return dest


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    generated = load_jsonl(OUT_DIR / "generated.jsonl")
    wordlist = {r["word"]: r for r in load_jsonl(OUT_DIR / "wordlist.jsonl")}
    legacy = load_legacy()
    dict_readings = load_dict_readings()
    stats = Counter()
    review: list[dict] = []
    repaired: list[dict] = []
    alternate_pairs: list[dict] = []

    rows: list[dict] = []
    for rec in generated:
        word = rec["word"]
        src = wordlist.get(word, {})
        if src.get("kana_only"):
            stats["excluded_kana_only"] += 1
            continue

        reading = rec["reading"]
        parts = rec["parts"]
        wl_reading = (src.get("reading") or "").strip()
        if wl_reading and wl_reading != reading:
            # the wordlist is the authority; a mismatch means this row is stale
            rebuilt = build_parts(word, wl_reading, [p["kanji"] for p in rec["parts"]]) or \
                      build_parts(word, wl_reading, chunk_deterministic(word))
            if rebuilt:
                parts = rebuilt
                reading = wl_reading
                stats["parts_rebuilt_for_new_reading"] += 1
            else:
                stats["reading_mismatch_unresolved"] += 1
                review.append({"word": word, "kind": "reading_mismatch",
                               "generated": reading, "wordlist": wl_reading, "level": rec["level"]})
        if src.get("reading_alt"):
            stats["reading_disagreement"] += 1

        # --- parts: rebuild if the stored split no longer holds for this reading
        chunks = [p["kanji"] for p in parts]
        if "".join(chunks) != word or "".join(p["reading"] for p in parts) != reading:
            rebuilt = build_parts(word, reading, chunks) or \
                      build_parts(word, reading, chunk_deterministic(word))
            if rebuilt:
                parts = rebuilt
                stats["parts_rebuilt"] += 1
                repaired.append({"word": word, "fix": "parts_rebuilt"})
            else:
                parts = [{"kanji": word, "reading": reading}]
                stats["parts_collapsed"] += 1
                review.append({"word": word, "kind": "parts_unreconcilable", "level": rec["level"]})

        meaning = (src.get("meaning") or rec["meaning"])
        category = (src.get("category") or rec["category"])
        row = {
            "word": word,
            "reading": reading,
            "meaning": meaning,
            "level": rec["level"],
            "category": category,
            "parts": parts,
            "clue": rec["clue"],
            "difficulty": difficulty_for(word, parts, rec["clue"]),
            "split_source": rec.get("split_source"),
        }
        # --- alternate readings: dictionary readings that ALSO distribute over this word
        alternates: list[str] = []
        for cand in sorted(dict_readings.get(word, set())):
            if cand == reading or KANJI_RE.search(cand):
                continue
            if build_parts(word, cand, chunk_deterministic(word)) is None:
                continue          # cannot be spread across the same chunks -> different word
            alternates.append(cand)
        csv_alt = src.get("reading_alt") or ""
        if csv_alt and csv_alt != reading and not KANJI_RE.search(csv_alt) and csv_alt not in alternates:
            if build_parts(word, csv_alt, chunk_deterministic(word)) is not None:
                alternates.insert(0, csv_alt)      # the JLPT list's own alternate leads
        alternates = alternates[:2]                # border cases: keep it tight for now
        row["readings"] = [reading] + alternates
        if alternates:
            stats["rows_with_alternates"] += 1
            alternate_pairs.append({"word": word, "level": f"N{row['level']}",
                                    "primary": reading, "alternates": alternates})

        errors = check(row)
        if errors:
            stats["validation_errors"] += 1
            review.append({"word": word, "kind": "validation", "errors": errors, "level": rec["level"]})
            continue
        rows.append(row)

    rows.sort(key=lambda r: (r["level"], r["word"]))

    # ---------------- report before writing
    by_level = Counter(r["level"] for r in rows)
    by_cat = Counter(r["category"] for r in rows)
    legacy_words = set(legacy)
    new_words = {r["word"] for r in rows}
    print(f"rows to emit: {len(rows)}  (excluded kana-only {stats['excluded_kana_only']})")
    print("  by level:", {f"N{k}": by_level.get(k, 0) for k in sorted(by_level)})
    print("  by category:", dict(by_cat))
    diff_by_level: dict[int, Counter] = defaultdict(Counter)
    for r in rows:
        diff_by_level[r["level"]][r["difficulty"]] += 1
    for lvl in sorted(diff_by_level):
        c = diff_by_level[lvl]
        print(f"  N{lvl} difficulty: easy {c['easy']:5} medium {c['medium']:5} hard {c['hard']:4}"
              f"  (total {sum(c.values())})")
    print(f"  repairs: parts rebuilt {stats['parts_rebuilt']}, collapsed {stats['parts_collapsed']}, "
          f"rebuilt for new reading {stats['parts_rebuilt_for_new_reading']}, "
          f"unresolved reading mismatches {stats['reading_mismatch_unresolved']}")
    print(f"  remaining source disagreements (kept dictionary choice): {stats['reading_disagreement']}")
    print(f"  rejected by validation: {stats['validation_errors']}")
    print(f"  vocabulary vs shipped: {len(new_words - legacy_words)} new, "
          f"{len(legacy_words - new_words)} dropped, {len(new_words & legacy_words)} kept")

    (OUT_DIR / "repair_review.json").write_text(json.dumps(review, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  review list: {len(review)} rows -> {OUT_DIR / 'repair_review.json'}")

    # Human-sized queue: every word where the dictionary and the JLPT list disagree,
    # with the reading we actually shipped. Small enough to eyeball, unlike an LLM flag list.
    disagreements = [
        {"word": w, "level": f"N{r['level']}", "shipped_reading": r["reading"],
         "jlpt_list_reading": r["reading_alt"], "category": r["category"]}
        for w, r in sorted(wordlist.items()) if r.get("reading_alt")
    ]
    (OUT_DIR / "reading_review.json").write_text(
        json.dumps(disagreements, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  reading review: {len(disagreements)} words -> {OUT_DIR / 'reading_review.json'}")

    (OUT_DIR / "alternate_readings.json").write_text(
        json.dumps(alternate_pairs, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  words accepting an alternate reading: {len(alternate_pairs)} "
          f"-> {OUT_DIR / 'alternate_readings.json'} (review the border cases)")

    if not args.write:
        print("\ndry run — pass --write to rewrite app/data/*")
        return

    backup = backup_legacy()
    print(f"\n  legacy backup: {backup}")

    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        groups[f"N{r['level']}_{PLURAL[r['category']]}"].append({
            "word": r["word"],
            "meaning": r["meaning"],
            "level": f"N{r['level']}",
            "category": r["category"],
            "parts": [{"kanji": p["kanji"], "reading": p["reading"]} for p in r["parts"]],
            "difficulty": r["difficulty"],
            "clue": CLUE_LABEL[r["clue"]],
            "readings": r["readings"],
        })

    written = []
    for chunk in CHUNK_ORDER:
        entries = groups.get(chunk, [])
        body = json.dumps(entries, ensure_ascii=False, indent=2)
        text = f"window.questionData_{chunk} = {body};\n"
        js = DATA_DIR / f"questionData_{chunk}.js"
        js.write_text(text, encoding="utf-8")
        written.append((chunk, len(entries)))

    frozen = OUT_DIR / "dataset.v1.jsonl"
    with frozen.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    digest = hashlib.sha256(frozen.read_bytes()).hexdigest()

    print("\n  emitted chunks:")
    for chunk, n in written:
        print(f"    {chunk:18} {n:5} entries")
    print(f"  total entries: {sum(n for _, n in written)}")
    print(f"  dataset hash: sha256:{digest}")
    print("  reminder: regenerate mail-copies/ with tools/sync_mail_copies.py --write")


if __name__ == "__main__":
    main()
