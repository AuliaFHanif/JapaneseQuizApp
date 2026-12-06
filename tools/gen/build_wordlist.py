#!/usr/bin/env python3
"""Stage 1 of the data generation pipeline: build the canonical word list.

Joins the JLPT per-level word lists (elzup/jlpt-word-list, tanos-derived) with the
JMdict-derived dictionary cache to produce one record per word carrying everything
that does NOT need an LLM:

    word, reading, meaning, level, category, pos, kana_only, sources

Level comes from the source file (n1.csv = N1 ... n5.csv = N5) -- never from the model.
Category comes from the dictionary POS tags -- never from the model.
The LLM's only remaining job is the part split (and clue/difficulty).

Outputs (tools/gen/out/):
    wordlist.jsonl        one record per word, deduped, sorted by level then word
    wordlist_report.md    counts, drops, and conflict samples for review
    dropped.jsonl         every row rejected, with the reason
"""
from __future__ import annotations

import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

GEN_DIR = Path(__file__).resolve().parent
SRC_DIR = GEN_DIR / "src"
OUT_DIR = GEN_DIR / "out"
DICT_CACHE = OUT_DIR / "dict_all.json"

LEVEL_FILES = {1: "n1.csv", 2: "n2.csv", 3: "n3.csv", 4: "n4.csv", 5: "n5.csv"}

# ---------------------------------------------------------------- POS -> category
# JMdict part-of-speech codes. Only noun/verb/adjective are quiz-able categories, so
# adverbs, interjections, conjunctions, particles and expressions are dropped+reported.
#
# Word order matters: a suru-noun like 下痢 / 一気 / 勉強 is tagged "n,vs" (sometimes with
# vt/vi for transitivity) and IS a noun -- treating the "vs" as a verb misclassified
# hundreds of words (the LLM audit flagged 下痢, 下調べ, 一息, 一気, 一括 as "noun, not
# verb"). So: adjectives first, then true conjugating verbs, then nouns, and only then
# the suru/vi/vt tags for verbs that carry no noun tag at all.
# JMdict's adj-no means 'takes の' (for example noun-like forms in the の pattern), not
# that the entry is itself an adjective.  A noun tag plus adj-no is therefore a noun;
# adj-no-only is the fallback adjective category below so it remains in the dataset
# rather than being dropped, while adj-i/adj-na still win over noun tags.
NOUN_TAGS = {"n", "n-adv", "n-suf", "n-pref", "n-t", "pn", "num", "ctr"}
TRUE_VERB_TAGS = {"v1", "v2", "v4", "v5", "vz", "vr", "vk", "vn", "v-unspec", "vs-i", "vs-s", "aux-v"}
SURU_TAGS = {"vs", "vi", "vt"}
ADJ_TAGS = {"adj-i", "adj-na", "adj-pn", "adj-t", "adj-f", "adj-ku", "adj-shiku"}

KANA_RE = re.compile(r"^[\u3040-\u309f\u30a0-\u30ff\u30fc]+$")
KANJI_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
JA_RE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff]")

NUM_PREFIX_RE = re.compile(r"^\s*[\(\[]?\d{1,2}[\.\)\]]\s+")
# JMdict appends cross-reference labels to the gloss list ("see:", "see also 供");
# they are not meanings and must not survive into the app data.
CROSSREF_RE = re.compile(
    r"^(?:see|see also|cf\.?|compare|syn\.?|ant\.?|abbr\.? of|abbreviation of|"
    r"alt\.? form of|variant of|e\.g\.|esp\.?)\b",
    re.IGNORECASE,
)
PAREN_RE = re.compile(r"[（(][^)）]*[)）]")
ALT_SPLIT_RE = re.compile(r"\s*[,、/;；]\s*")
TILDE_CHARS = "～〜"                      # U+FF5E and U+301C both appear in the source
TILDE_ANY_RE = re.compile(r"[～〜]")
SENSE_LABEL_RE = re.compile(
    r"^\s*(?:usually written using kana alone|word usually written using kana|"
    r"often written with kana|abbr\.?|abbreviation|esp\.?|uk|dated|archaic|archaism|"
    r"poetic|obsolete|obscure|rare|slang|vulgar|colloquial|honorific|humbl|"
    r"sens\.?|sensitive|male term|female term|familiar|sometimes)\b[;:,]?\s*",
    re.IGNORECASE,
)


def pos_codes(pos_field: str) -> list[str]:
    """'1 n' -> ['n'] ; 'v5r vt' -> ['v5r','vt'] ; 'adj-na' -> ['adj-na']"""
    if not pos_field:
        return []
    toks = re.split(r"[\s,;]+", pos_field.strip())
    return [t for t in toks if t and not t.isdigit() and t != "-"]


def category_for(codes: list[str]) -> str | None:
    s = set(codes)
    if s & {"adj-i", "adj-na"}:
        return "adjective"
    if s & TRUE_VERB_TAGS:
        return "verb"
    if s & NOUN_TAGS:
        return "noun"          # suru-nouns (n + vs/vt) are nouns, not verbs
    if s & ADJ_TAGS:
        return "adjective"
    if s & SURU_TAGS:
        return "verb"          # suru/transitive verb listed with no noun tag
    if s & {"adj-no"}:
        return "adjective"     # adj-no-only is accepted but is not a noun-tagged adjective
    return None


def clean_glosses(glossary: list[str]) -> list[str]:
    """Dictionary glosses mix real glosses with example sentences and labels.

    Keep leading English glosses; stop at the first item containing Japanese, since
    example sentences always trail the glosses and come as a ja/en pair.
    """
    out: list[str] = []
    for item in glossary or []:
        if not isinstance(item, str):
            continue
        text = item.strip()
        if not text or JA_RE.search(text):
            break
        if text.endswith((":", "：")) or CROSSREF_RE.match(text):
            continue                       # dangling cross-reference, not a meaning
        prev = None
        while prev != text:                      # strip stacked labels
            prev = text
            text = SENSE_LABEL_RE.sub("", text).strip()
        text = NUM_PREFIX_RE.sub("", text).strip()
        if text and text not in out:
            out.append(text)
    return out


def clean_csv_word(raw: str) -> str:
    """'（花を〜） 生ける, 活ける' -> '生ける' ; '～区' -> '区' ; '在る; 有る' -> '在る'

    The tanos CSVs carry usage notes in parens and list alternative spellings
    separated by , / or ;. Take the first alternative, drop the notes, and reject
    grammar-pattern rows (いくら～ても) that are not vocabulary at all.
    """
    text = PAREN_RE.sub("", raw).strip()
    first = ALT_SPLIT_RE.split(text)[0] if text else ""
    text = (first or text).strip().strip(TILDE_CHARS).strip()
    if TILDE_ANY_RE.search(text):
        return ""                          # affix/grammar pattern: いくら～ても
    return text


def clean_csv_reading(raw: str) -> str:
    """'(はなを～) いける' -> 'いける' ; 'やはり; やっぱり' -> 'やはり'"""
    text = PAREN_RE.sub("", raw or "").strip()
    first = ALT_SPLIT_RE.split(text)[0] if text else ""
    return (first or text).strip().strip(TILDE_CHARS).strip()


def clean_csv_meaning(meaning: str) -> list[str]:
    """CSV meanings are 'a, b, c' / 'a; b' with no sense numbers.

    Split on both , and ; (the app splits meanings on [,;] for matching anyway).
    """
    out: list[str] = []
    for part in re.split(r"[;,]", meaning or ""):
        part = NUM_PREFIX_RE.sub("", part.strip()).strip()
        if part and part not in out:
            out.append(part)
    return out


def load_dict() -> dict[str, list[dict]]:
    """All entries per word, in source order (JMdict orders the primary sense first).

    The word-reading pick used to be "the entry with the most glosses", which chose
    rare senses: 御飯 -> おまんま, 五 -> ウー, 体 -> てい. Keeping every entry lets the
    caller pick by evidence and then take glosses from the entry that matches.
    """
    if not DICT_CACHE.exists():
        sys.exit(f"missing dictionary cache: {DICT_CACHE}")
    entries = json.loads(DICT_CACHE.read_text(encoding="utf-8"))
    by_word: dict[str, list[dict]] = {}
    for e in entries:
        w = (e.get("kanji") or "").strip()
        if not w:
            continue
        by_word.setdefault(w, []).append(e)
    return by_word


def pick_entry(entries: list[dict], reading: str, strict: bool = False) -> dict:
    """The entry matching the chosen reading, richest glosses wins; else the first.

    strict=True returns {} when nothing matches the reading. Falling back to entries[0] hands
    back a DIFFERENT reading of the word, whose glosses describe another sense: the JMdict dump
    has no 水/みず entry at all, only 水/すい "Wednesday" (the weekday abbreviation), so 水 was
    shipped meaning "Wednesday", 月 (つき) meaning "Monday", 一番 (いちばん) meaning "pair;
    couple". For glosses a mismatch must fall through to the JLPT CSV meaning instead.
    """
    matches = [e for e in entries if (e.get("reading") or "").strip() == reading]
    if matches:
        return max(matches, key=lambda e: len(e.get("glossary_en") or []))
    if strict:
        return {}
    return entries[0] if entries else {}


def csv_reading_acceptable(word: str, reading: str) -> bool:
    """A JLPT-list reading is only usable if it is kana and consistent with the word."""
    if not reading or KANJI_RE.search(reading):
        return False
    if reading.endswith("する") and not word.endswith("する"):
        return False                       # the CSV lists the VERB form (世話 -> せわする)
    lead = re.match(r"^[\u3040-\u309f\u30a0-\u30ff]+", word)
    if lead and not reading.startswith(lead.group(0)):
        return False                       # お金持ち cannot be read かねもち
    trail = re.search(r"[\u3040-\u309f\u30a0-\u30ff]+$", word)
    if trail and not reading.endswith(trail.group(0)):
        return False
    return True


def load_overrides() -> dict[str, str]:
    path = GEN_DIR / "overrides.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def load_meaning_overrides() -> dict[str, str]:
    """Hand-reviewed meanings (see the file's _comment for why each one exists)."""
    path = GEN_DIR / "meaning_overrides.json"
    if not path.exists():
        return {}
    return {k: v for k, v in json.loads(path.read_text(encoding="utf-8")).items() if not k.startswith("_")}


def load_level_words() -> list[dict]:
    rows: list[dict] = []
    for level, filename in LEVEL_FILES.items():
        path = SRC_DIR / filename
        if not path.exists():
            sys.exit(f"missing source list: {path}")
        with path.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                raw = (row.get("expression") or "").strip()
                if not raw:
                    continue
                word = clean_csv_word(raw)
                if not word:
                    continue
                affix = raw.startswith("～") or raw.endswith("～")
                rows.append({
                    "word": word,
                    "raw": raw,
                    "affix": affix,
                    "csv_reading": clean_csv_reading(row.get("reading") or ""),
                    "csv_meaning": (row.get("meaning") or "").strip(),
                    "level": level,
                })
    return rows


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dict_by_word = load_dict()
    # Kana-only words (おいしい) are stored in JMdict under their kanji form (美味しい),
    # so index readings too -- but only trust readings that map to ONE kanji form,
    # since かえる -> 帰る/変える/蛙 is otherwise a coin flip.
    overrides = load_overrides()
    meaning_overrides = load_meaning_overrides()
    reading_index: dict[str, set[str]] = {}
    for w, entries_list in dict_by_word.items():
        for e in entries_list:
            r = (e.get("reading") or "").strip()
            if r:
                reading_index.setdefault(r, set()).add(w)
    rows = load_level_words()

    stats: Counter = Counter()
    dropped: list[dict] = []
    records: list[dict] = []
    seen: dict[str, dict] = {}
    disagreements: list[dict] = []

    for row in rows:
        word = row["word"]
        stats["input"] += 1
        if not word:
            stats["drop_empty"] += 1
            continue

        prev = seen.get(word)
        if prev is not None:
            stats["duplicate"] += 1
            if row["level"] >= prev["level"]:
                continue                       # keep the easier-level record
            records.remove(prev)               # new record is easier: replace it
            stats["duplicate_reassigned"] += 1

        entries = dict_by_word.get(word, [])
        if not entries and KANA_RE.match(word):
            candidates = reading_index.get(word) or set()
            if len(candidates) == 1:
                entries = dict_by_word[next(iter(candidates))]
                stats["matched_by_reading"] += 1

        # ---- reading is decided FIRST: the glosses and POS then come from that entry
        dict_reading = (entries[0].get("reading") or "").strip() if entries else ""
        csv_reading = row["csv_reading"]
        dict_reading_usable = bool(dict_reading) and not KANJI_RE.search(dict_reading)
        csv_ok = csv_reading_acceptable(word, csv_reading)
        override = overrides.get(word)
        if override:
            reading = override
            alt_reading = dict_reading if dict_reading != override else ""
            stats["reading_override"] += 1
        elif csv_ok and row["level"] >= 4 and csv_reading != dict_reading:
            # N4/N5: the JLPT list is the pedagogical standard, and the dictionary export
            # demonstrably picked rare senses for beginner words (御飯->おまんま, 五->ウー).
            reading = csv_reading
            alt_reading = dict_reading
            stats["reading_preferred_csv"] += 1
        elif dict_reading_usable:
            reading = dict_reading
            alt_reading = csv_reading if (csv_reading and csv_reading != reading) else ""
        elif csv_ok:
            reading = csv_reading
            alt_reading = ""
            stats["reading_from_csv_fallback"] += 1
        else:
            reading = ""
            alt_reading = ""

        if dict_reading_usable and csv_ok and dict_reading != csv_reading:
            disagreements.append({
                "word": word, "level": row["level"],
                "dict_reading": dict_reading, "csv_reading": csv_reading,
            })
            stats["reading_disagreement"] += 1
        if not reading:
            stats["drop_no_reading"] += 1
            dropped.append({**row, "pos": "", "reason": "reading"})
            continue
        if KANJI_RE.search(reading):
            stats["drop_kanji_reading"] += 1
            dropped.append({**row, "pos": "", "reason": "kanji_in_reading"})
            continue

        entry = pick_entry(entries, reading) if entries else {}
        codes = pos_codes(entry.get("pos", ""))
        category = category_for(codes)
        category_source = "pos" if category else ""

        if category is None and codes:
            # The dictionary knows this word's POS and it is not quiz-able
            # (adverb, interjection, conjunction, particle, expression). Drop it.
            stats["drop_nonquiz_pos"] += 1
            dropped.append({**row, "pos": entry.get("pos", ""), "reason": "pos:" + codes[0]})
            continue

        if category is None:
            # No dictionary POS: infer from morphology and let the LLM verify later.
            if word.endswith("する"):
                category = "verb"
            elif row["csv_meaning"].lower().startswith("to "):
                category = "verb"
            elif word.endswith("い"):
                category = "adjective"          # kana i-adjectives (おいしい, あくどい)
            else:
                category = "noun"
            category_source = "heuristic"
            stats["category_heuristic"] += 1

        gloss_entry = pick_entry(entries, reading, strict=True) if entries else {}
        glosses = clean_glosses(gloss_entry.get("glossary_en", []))
        source_meaning = glosses or clean_csv_meaning(row["csv_meaning"])
        meaning_override = meaning_overrides.get(word)
        if meaning_override:
            source_meaning = [meaning_override]
            stats["meaning_override"] += 1
        if not source_meaning:
            stats["drop_no_meaning"] += 1
            dropped.append({**row, "pos": entry.get("pos", ""), "reason": "meaning"})
            continue

        rec = {
            "word": word,
            "reading": reading,
            "meaning": "; ".join(source_meaning[:6]),
            "level": row["level"],
            "category": category,
            "pos": entry.get("pos", ""),
            "kana_only": bool(KANA_RE.match(word)),
            "in_dict": bool(entry),
            "meaning_source": "dict" if glosses else "csv",
            "category_source": category_source,
            "sources": [f"jlpt{row['level']}"] + (["jmdict"] if entry else []),
        }
        if row["affix"]:
            rec["affix"] = row["raw"]
        if alt_reading and alt_reading != reading:
            rec["reading_alt"] = alt_reading

        records.append(rec)
        seen[word] = rec

    records.sort(key=lambda r: (r["level"], r["word"]))

    jsonl = OUT_DIR / "wordlist.jsonl"
    with jsonl.open("w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    with (OUT_DIR / "dropped.jsonl").open("w", encoding="utf-8") as fh:
        for d in dropped:
            fh.write(json.dumps(d, ensure_ascii=False) + "\n")

    if disagreements:
        (OUT_DIR / "reading_disagreements.json").write_text(
            json.dumps(disagreements, ensure_ascii=False, indent=1), encoding="utf-8"
        )

    by_level = Counter(r["level"] for r in records)
    by_cat = Counter(r["category"] for r in records)
    by_msrc = Counter(r["meaning_source"] for r in records)
    kana = sum(1 for r in records if r["kana_only"])

    report = [
        "# Stage 1 — word list report",
        "",
        f"- input rows: **{stats['input']}**",
        f"- output words: **{len(records)}**",
        f"- with kanji (real part splits): **{len(records) - kana}**",
        f"- kana-only (single part): **{kana}**",
        f"- from dictionary: **{sum(1 for r in records if r['in_dict'])}**",
        "",
        "## by level",
        "",
        "| level | words |",
        "|---|---|",
    ]
    for lv in sorted(by_level):
        report.append(f"| N{lv} | {by_level[lv]} |")
    report += ["", "## by category", "", "| category | words |", "|---|---|"]
    for cat, n in by_cat.most_common():
        report.append(f"| {cat} | {n} |")
    report += ["", "## meaning source", "", "| source | words |", "|---|---|"]
    for src, n in by_msrc.most_common():
        report.append(f"| {src} | {n} |")
    by_csrc = Counter(r["category_source"] for r in records)
    report += ["", "## category source", "", "| source | words |", "|---|---|"]
    for src, n in by_csrc.most_common():
        report.append(f"| {src} | {n} |")
    report += ["", "## drops and fixes", "", "| reason | count |", "|---|---|"]
    for key in sorted(stats):
        if key.startswith("drop") or "fixed" in key:
            report.append(f"| {key} | {stats[key]} |")
    report += [
        f"| duplicates collapsed | {stats['duplicate']} |",
        f"| duplicates reassigned to lower level | {stats['duplicate_reassigned']} |",
        f"| kana words matched via reading index | {stats['matched_by_reading']} |",
        f"| dictionary/CSV reading disagreements (flagged for verify) | {stats['reading_disagreement']} |",
        f"| reading taken from CSV because the dictionary had none usable | {stats['reading_from_csv_fallback']} |",
        "",
    ]

    (OUT_DIR / "wordlist_report.md").write_text("\n".join(report), encoding="utf-8")

    print("\n".join(report))
    print(f"wrote {jsonl} ({len(records)} words)")
    if dropped:
        print(f"wrote {OUT_DIR / 'dropped.jsonl'} ({len(dropped)} rows)")


if __name__ == "__main__":
    main()
