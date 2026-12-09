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
import os
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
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
    """Load the committed HEAD shipped arrays, never a prior over-aggressive working pass."""
    legacy: dict[str, dict] = {}
    for f in sorted(glob.glob(str(DATA_DIR / "questionData_*.js"))):
        relative = f.replace(chr(92), "/")
        repo = str(REPO).replace(chr(92), "/")
        if relative.startswith(repo + "/"):
            relative = relative[len(repo) + 1:]
        proc = subprocess.run(["git", "-C", str(REPO), "show", f"HEAD:{relative}"],
                              capture_output=True, text=True)
        if proc.returncode:
            sys.exit(f"missing HEAD baseline: {relative}")
        text = proc.stdout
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
                reading = "".join(p.get("reading", "") for p in entry.get("parts") or [])
                legacy[w] = {"reading": reading, "level": entry.get("level"),
                             "category": entry.get("category"), "meaning": entry.get("meaning"),
                             "parts": entry.get("parts"), "difficulty": entry.get("difficulty"),
                             "clue": entry.get("clue"),
                             "readings": list(entry.get("readings") or [reading])}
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


def resolve_kanjidic2_path() -> Path:
    candidates: list[Path] = []
    env_path = os.environ.get("KANJIDIC2_PATH")
    if env_path:
        candidates.append(Path(env_path).expanduser())
    candidates.append(REPO / "tools" / "gen" / "data" / "kanjidic2.xml")
    candidates.append(Path(r"C:/Users/fhani/AppData/Local/hermes/cache/scratch/kanjidic/kanjidic2.xml"))
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    expected = REPO / "tools" / "gen" / "data" / "kanjidic2.xml"
    sys.exit(
        f"KANJIDIC2 file not found. Expected {expected}; recreate with: "
        "gzip -dc C:/Users/fhani/Documents/Code/WordSearch/data/raw/kanjidic2.xml.gz > tools/gen/data/kanjidic2.xml"
    )


KANJI_READING_PATH = resolve_kanjidic2_path()


def katakana_to_hiragana(text: str) -> str:
    return "".join(chr(ord(ch) - 0x60) if "\u30A1" <= ch <= "\u30F6" else ch
                   for ch in text)


def load_kanjidic_readings() -> dict[str, dict[str, list[str]]]:
    """Load normalized ON/KUN readings for character-level clue classification."""
    if not KANJI_READING_PATH.is_file():
        sys.exit(f"missing KANJIDIC2 file: {KANJI_READING_PATH}")
    root = ET.parse(KANJI_READING_PATH).getroot()
    out: dict[str, dict[str, list[str]]] = {}
    for block in root.findall("character"):
        character = (block.findtext("literal") or "").strip()
        if not character:
            continue
        on, kun = [], []
        for reading in block.findall("reading_meaning/rmgroup/reading"):
            value = (reading.text or "").strip()
            if not value:
                continue
            if reading.get("r_type") == "ja_on":
                value = katakana_to_hiragana(value)
                if value not in on:
                    on.append(value)
            elif reading.get("r_type") == "ja_kun":
                value = value.strip()
                if value and value not in kun:
                    kun.append(value)
        out[character] = {"ON": on, "KUN": kun}
    return out


def core_displayed_reading(chunk: str, piece: str) -> str:
    """Remove leading/trailing kana that are structural text in the chunk."""
    core = piece
    lead = re.match(r"^[\u3040-\u309f\u30a0-\u30ff]+", chunk)
    if lead:
        kana = lead.group(0)
        if core.startswith(kana):
            core = core[len(kana):]
    tail = re.search(r"[\u3040-\u309f\u30a0-\u30ff]+$", chunk)
    if tail:
        kana = tail.group(0)
        if core.endswith(kana):
            core = core[:-len(kana)]
    return core


def normalize_reading(value: str) -> str:
    """Kana-normalize and remove Kanjidic2 okurigana/direction markers."""
    value = katakana_to_hiragana(value)
    return value.replace(".", "").lstrip("-").rstrip("-")


def is_katakana_reading(value: str) -> bool:
    """True if the value is written in katakana (allowing prolonged sound marks)."""
    return bool(re.search(r"[\u30A1-\u30FF]", value))


def character_reading_match(reading: str, character: str,
                           dictionary: dict[str, dict[str, list[str]]]) -> bool:
    """Tolerant character-level ON/KUN match, including dot and okurigana variants."""
    normalized = normalize_reading(reading)
    if not normalized:
        return False
    for kind in ("ON", "KUN"):
        for raw in dictionary.get(character, {}).get(kind, []):
            options = [normalize_reading(raw)]
            if kind == "KUN" and "." in raw:
                before, after = raw.split(".", 1)
                options.extend((normalize_reading(before), normalize_reading(after)))
            options.extend((raw.lstrip("-").rstrip("-"),))
            for option in dict.fromkeys(v for v in options if v):
                option = normalize_reading(option)
                if normalized == option:
                    return True
                if len(option) >= 2 and (normalized.startswith(option) or normalized.endswith(option)):
                    return True
    return False


def word_reading_match(word: str, reading: str,
                       dictionary: dict[str, dict[str, list[str]]]) -> bool:
    """True only for evidence this reading belongs to some character in this word."""
    for character in dict.fromkeys(ch for ch in word if KANJI_RE.fullmatch(ch)):
        if character_reading_match(reading, character, dictionary):
            return True
    return False


DENYLIST = {
    ("札", "さね"),
    ("直", "あたい"),
    ("地震", "ない"),
    ("二", "いっち"),
}


def reading_belongs_to_other_character(word: str, reading: str,
                                       dictionary: dict[str, dict[str, list[str]]]) -> bool:
    """Retained only as a removed API; cross-character evidence is not proof of a leak."""
    return False


def katakana_sequences(text: str) -> list[str]:
    """Return maximal katakana sequences, including prolonged sound marks."""
    return re.findall(r"[\u30A1-\u30FFー]+", text)


def katakana_originates_from_word(word: str, reading: str) -> bool:
    """Keep katakana when a sequence in the reading is spelled identically in the word."""
    word_sequences = katakana_sequences(word)
    return any(sequence in word_sequences or any(sequence in ws for ws in word_sequences)
               for sequence in katakana_sequences(reading))


def classify_reading_removal(word: str, reading: str,
                             dictionary: dict[str, dict[str, list[str]]]) -> str:
    """Return (a), (b), or '' according to the exhaustive removals-only rule."""
    own_match = word_reading_match(word, reading, dictionary)
    if (is_katakana_reading(reading)
            and not own_match
            and not katakana_originates_from_word(word, reading)):
        return "(a) foreign katakana: not an ON/KUN reading of a character in this word"
    if (word, reading) in DENYLIST:
        return "(b) explicit denylist: demonstrably another word's reading"
    return ""


def exact_reading_match(core: str, characters: list[str], kind: str,
                        dictionary: dict[str, dict[str, list[str]]]) -> bool:
    """True only when character readings concatenate to the whole core exactly."""
    candidate_sets: list[list[str]] = []
    for character in characters:
        options = []
        raw_options = dictionary.get(character, {}).get(kind, [])
        for raw in raw_options:
            option = normalize_reading(raw)
            if option:
                options.append(option)
        if kind == "KUN":
            # A bare one-mora KUN alias that is merely the suffix of a longer
            # dot-bearing KUN reading is structural evidence, not a whole exact read.
            options = [option for option in options
                       if not (len(option) == 1 and any(len(other) > len(option) and
                               normalize_reading(other).endswith(option)
                               for other in raw_options))]
        if not options:
            return False
        candidate_sets.append(list(dict.fromkeys(options)))

    candidates = [""]
    for options in candidate_sets:
        candidates = [prefix + option for prefix in candidates for option in options]
    return core in set(candidates)


def prefix_suffix_reading_match(core: str, characters: list[str], kind: str,
                                dictionary: dict[str, dict[str, list[str]]]) -> bool:
    """Fallback only: require a Kanjidic2 reading to be a prefix or suffix of core."""
    if not core:
        return False
    for character in characters:
        options: list[str] = []
        for raw in dictionary.get(character, {}).get(kind, []):
            # Keep okurigana prefixes/suffixes useful for matching, but do not turn
            # an exact ON match into a KUN match merely from a dot-bearing variant.
            options.append(normalize_reading(raw))
            if kind == "KUN" and "." in raw:
                before, after = raw.split(".", 1)
                options.extend((normalize_reading(before), normalize_reading(after)))
            options.extend((raw.lstrip("-").rstrip("-"),))
        options = list(dict.fromkeys(v for v in options if v))
        if not any(core.startswith(option) or core.endswith(option) for option in options):
            return False
    return True


def classify_entry_parts(parts: list[dict], dictionary: dict[str, dict[str, list[str]]]) -> tuple[str | None, str]:
    """Classify only kanji-bearing parts; unresolved parts are never guessed."""
    types: list[str] = []
    reasons: list[str] = []
    for part in parts:
        chunk = part.get("kanji") or ""
        piece = part.get("reading") or ""
        characters = [ch for ch in chunk if KANJI_RE.fullmatch(ch)]
        if not characters:
            continue
        core = normalize_reading(core_displayed_reading(chunk, piece))

        # Exact reading always wins.  A part is ambiguous exactly only when both
        # sides match exactly (or neither side does and neither has prefix/suffix evidence).
        exact = [kind for kind in ("ON", "KUN")
                 if exact_reading_match(core, characters, kind, dictionary)]
        if len(exact) == 1:
            types.append(exact[0])
        elif len(exact) == 2:
            reasons.append("mixed_exact_match")
        else:
            fallback = [kind for kind in ("ON", "KUN")
                        if prefix_suffix_reading_match(core, characters, kind, dictionary)]
            if len(fallback) == 1:
                types.append(fallback[0])
            elif len(fallback) == 0:
                reasons.append("no_match")
            else:
                reasons.append("mixed_match")

    if not types:
        if reasons:
            return None, "no_match" if "no_match" in reasons else "mixed"
        return None, "no_kanji"
    unique = set(types)
    if len(unique) == 1 and not reasons:
        return next(iter(unique)), ""
    if len(unique) > 1:
        return None, "mixed"
    if reasons:
        return None, "mixed" if "mixed_match" in reasons else "no_match"
    return None, "no_match"


def load_kanji_bank() -> list[str]:
    text = (REPO / "app" / "KanjiBank.js").read_text(encoding="utf-8")
    match = re.search(r"const\s+kanjiDictionary\s*=\s*(\{.*\})\s*;\s*$", text, re.S)
    if not match:
        sys.exit("could not find kanjiDictionary in app/KanjiBank.js")
    bank = json.loads(match.group(1))
    return [k for k in bank if len(k) == 1 and KANJI_RE.fullmatch(k)]


def build_kanji_stats(rows: list[dict], bank: list[str]) -> dict[str, dict]:
    rank = {1: "N5", 2: "N4", 3: "N3", 4: "N2", 5: "N1"}
    result = {}
    for k in sorted(set(bank), key=ord):
        matches = [r for r in rows if k in r["word"]]
        if matches:
            basic = min(int(str(r["level"]).lstrip("N")) for r in matches)
            result[k] = {"level": rank[basic], "words": len(matches)}
        else:
            result[k] = {"level": None, "words": 0}
    return result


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
    # The clue is repaired in emit.py, after parts/readings are final.  This is the
    # source-of-truth boundary: re-running emit always discards model clue output and
    # derives it again from KANJIDIC2 rather than allowing generate.py to reintroduce it.
    kanjidic_readings = load_kanjidic_readings()
    stats = Counter()
    clue_unresolved: list[dict] = []
    review: list[dict] = []
    repaired: list[dict] = []
    alternate_pairs: list[dict] = []
    reading_removals: list[dict] = []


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

        # Deterministic clue repair belongs after parts/readings are final (not in the model
        # generator).  Ambiguous mixed/no-match entries retain their existing clue and are
        # recorded instead of being guessed.
        # The shipped model label is authoritative for genuinely irregular readings.
        # Never infer or overwrite it with ON/KUN evidence.
        rec_clue = rec.get("clue") or ""
        if rec_clue in ("IRREG", "Special or Irregular reading"):
            clue = "IRREG"
            unresolved_reason = ""
        else:
            clue, unresolved_reason = classify_entry_parts(parts, kanjidic_readings)
        if clue is None:
            clue = rec_clue
            clue_unresolved.append({"word": word, "level": rec["level"],
                                    "reason": unresolved_reason,
                                    "kept_clue": rec_clue})

        meaning = (src.get("meaning") or rec["meaning"])
        category = (src.get("category") or rec["category"])
        row = {
            "word": word,
            "reading": reading,
            "meaning": meaning,
            "level": rec["level"],
            "category": category,
            "parts": parts,
            "clue": clue,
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
        # HEAD arrays are the source; emit performs removals only.
        source_readings = list(legacy.get(word, {}).get("readings") or [reading])
        kept_readings: list[str] = []
        for existing in source_readings:
            existing = str(existing).strip()
            if not existing:
                continue
            rule = classify_reading_removal(word, existing, kanjidic_readings)
            if rule:
                reading_removals.append({"word": word, "level": f"N{row['level']}",
                                         "removed": existing, "rule": rule})
            elif existing not in kept_readings:
                kept_readings.append(existing)
        if reading not in kept_readings and not legacy.get(word):
            kept_readings.insert(0, reading)
        row["readings"] = kept_readings
        alternates = kept_readings[1:]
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

    (OUT_DIR / "clue_unresolved.json").write_text(
        json.dumps(clue_unresolved, ensure_ascii=False, indent=1), encoding="utf-8")
    unresolved_by_level: dict[str, Counter] = defaultdict(Counter)
    for item in clue_unresolved:
        unresolved_by_level[f"N{item['level']}"][item["reason"]] += 1
    print("  unresolved clues:", {level: dict(counts) for level, counts in sorted(unresolved_by_level.items())})
    print(f"  unresolved clue entries: {len(clue_unresolved)} -> {OUT_DIR / 'clue_unresolved.json'}")
    (OUT_DIR / "repair_review.json").write_text(json.dumps(review, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  review list: {len(review)} rows -> {OUT_DIR / 'repair_review.json'}")
    # with the reading we actually shipped. Small enough to eyeball, unlike an LLM flag list.
    disagreements = [
        {"word": w, "level": f"N{r['level']}", "shipped_reading": r["reading"],
         "jlpt_list_reading": r["reading_alt"], "category": r["category"]}
        for w, r in sorted(wordlist.items()) if r.get("reading_alt")
    ]
    suspicious_kept = {
        "いにしえ", "とわ", "わけ", "ためし", "すめらぎ", "かぶり", "おみな",
        "むれ", "くだり", "から", "め", "ふひと", "こん", "きんじ", "さぶらい",
    }
    suspicious = []
    for word, entry in sorted(legacy.items(), key=lambda item: (item[1].get("level") or 0, item[0])):
        present = [r for r in entry.get("readings", []) if r in suspicious_kept]
        if present:
            level = entry.get("level")
            level_text = str(level)
            if not level_text.upper().startswith("N"):
                level_text = f"N{level_text}"
            suspicious.append({"word": word, "level": level_text,
                               "readings": present,
                               "why_suspicious": "Archaic, irregular, or character-sharing reading deliberately kept; no (a)/(b) basis for removal."})
    (OUT_DIR / "readings_review.json").write_text(
        json.dumps(suspicious, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  suspicious readings deliberately kept: {len(suspicious)} words -> {OUT_DIR / 'readings_review.json'}")

    (OUT_DIR / "alternate_readings.json").write_text(
        json.dumps(alternate_pairs, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  words accepting an alternate reading: {len(alternate_pairs)} "
          f"-> {OUT_DIR / 'alternate_readings.json'} (review the border cases)")
    (OUT_DIR / "reading_removals.json").write_text(
        json.dumps(reading_removals, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  readings removed by rule: {len(reading_removals)} -> {OUT_DIR / 'reading_removals.json'}")

    if not args.write:
        print("\ndry run — pass --write to rewrite app/data/*")
        return

    backup = backup_legacy()
    print(f"\n  legacy backup: {backup}")

    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        old = legacy.get(r["word"])
        if old:
            emitted = {
                "word": r["word"],
                "meaning": old["meaning"],
                "level": old["level"],
                "category": old["category"],
                "parts": old["parts"],
                "difficulty": old["difficulty"],
                "clue": old["clue"],
                "readings": r["readings"],
            }
            groups[f"N{int(str(old['level']).lstrip('N'))}_{PLURAL[old['category']]}"].append(emitted)
        else:
            groups[f"N{r['level']}_{PLURAL[r['category']]}"].append({
                "word": r["word"], "meaning": r["meaning"], "level": f"N{r['level']}",
                "category": r["category"],
                "parts": [{"kanji": p["kanji"], "reading": p["reading"]} for p in r["parts"]],
                "difficulty": r["difficulty"], "clue": CLUE_LABEL[r["clue"]],
                "readings": r["readings"],
            })

    bank = load_kanji_bank()
    stats = build_kanji_stats(rows, bank)
    stats_text = "// Generated by tools/gen/emit.py; must not be hand-edited.\n" + "const kanjiStats = " + json.dumps(stats, ensure_ascii=False, separators=(",",":")) + ";\n"
    (DATA_DIR / "kanjiStats.js").write_text(stats_text, encoding="utf-8")
    print(f"  kanjiStats entries: {len(stats)} -> app/data/kanjiStats.js")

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
