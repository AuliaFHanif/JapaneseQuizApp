#!/usr/bin/env python3
"""Import missing KanjiBank entries from KANJIDIC2.

This is needed because shipped word banks can contain kanji outside the jouyou list;
the KANJIDIC2 character data provides readings and English glosses for those entries.
KANJIDIC2 can be downloaded from https://www.edrdg.org/kanjidic/kanjidic2.xml.gz
and read by this tool with --kanjidic.
"""
from __future__ import annotations

import argparse
import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


REPO = Path(__file__).resolve().parent.parent.parent
BANK = REPO / "app" / "KanjiBank.js"
DATA = REPO / "app" / "data"
KANJI_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
ENTRY_RE = re.compile(r'^    "([^"]+)": \{\r?$', re.MULTILINE)


def shipped_kanji() -> set[str]:
    kanji: set[str] = set()
    for path in sorted(DATA.glob("*.js")):
        text = path.read_text(encoding="utf-8")
        for match in re.finditer(r'"word"\s*:\s*"((?:\\.|[^"\\])*)"', text):
            raw = match.group(1)
            kanji.update(ch for ch in raw if KANJI_RE.fullmatch(ch))
    return kanji


def bank_kanji(text: str) -> set[str]:
    return {match.group(1) for match in ENTRY_RE.finditer(text)
            if KANJI_RE.fullmatch(match.group(1))}


def katakana_to_hiragana(text: str) -> str:
    return "".join(chr(ord(ch) - 0x60) if "\u30A1" <= ch <= "\u30F6" else ch
                   for ch in text)


def extract_character(root: ET.Element, character: str) -> tuple[str, str, str, str | None]:
    for block in root.findall("character"):
        literal = block.findtext("literal")
        if literal != character:
            continue
        onyomi = []
        kunyomi = []
        meanings = []
        for reading in block.findall("reading_meaning/rmgroup/reading"):
            value = reading.text or ""
            reading_type = reading.get("r_type")
            if reading_type == "ja_on":
                value = katakana_to_hiragana(value)
                if value not in onyomi:
                    onyomi.append(value)
            elif reading_type == "ja_kun" and value not in kunyomi:
                kunyomi.append(value)
        for meaning in block.findall("reading_meaning/rmgroup/meaning"):
            if "m_lang" not in meaning.attrib:
                value = (meaning.text or "").strip().lower()
                if value and value not in meanings:
                    meanings.append(value)
        grade = block.findtext("misc/grade")
        return ", ".join(onyomi), ", ".join(kunyomi), ", ".join(meanings), grade
    raise ValueError(f"{character} not found in KANJIDIC2")


def format_entry(character: str, onyomi: str, kunyomi: str, meaning: str) -> str:
    return (
        f'    "{character}": {{\r\n'
        f'        "onyomi": "{onyomi}",\r\n'
        f'        "kunyomi": "{kunyomi}",\r\n'
        f'        "meaning": "{meaning}"\r\n'
        '    }'
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Import missing kanji into app/KanjiBank.js")
    parser.add_argument("--check", action="store_true", help="Report missing shipped kanji without XML")
    parser.add_argument("--write", action="store_true", help="Add missing entries from KANJIDIC2")
    parser.add_argument("--kanjidic", help="Path to kanjidic2.xml (required with --write)")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.check == args.write:
        print("choose exactly one of --check or --write", file=sys.stderr)
        return 2

    bank_bytes = BANK.read_bytes()
    bank_text = bank_bytes.decode("utf-8")
    shipped = shipped_kanji()
    in_bank = bank_kanji(bank_text)
    missing = sorted(shipped - in_bank)

    bank_count_before = len(in_bank)
    if args.check:
        print(f"missing {len(missing)}: {' '.join(missing)}")
        print(f"shipped kanji count: {len(shipped)}")
        print(f"bank count before/after: {bank_count_before}/{bank_count_before}")
        return 1 if missing else 0

    if args.kanjidic:
        kanjidic = Path(args.kanjidic).expanduser()
    else:
        candidates = []
        env_path = os.environ.get("KANJIDIC2_PATH")
        if env_path:
            candidates.append(Path(env_path).expanduser())
        candidates.append(REPO / "tools" / "gen" / "data" / "kanjidic2.xml")
        candidates.append(Path(r"C:/Users/fhani/AppData/Local/hermes/cache/scratch/kanjidic/kanjidic2.xml"))
        kanjidic = next((candidate for candidate in candidates if candidate.is_file()), None)
        if kanjidic is None:
            expected = REPO / "tools" / "gen" / "data" / "kanjidic2.xml"
            print(f"KANJIDIC2 file not found. Expected {expected}; recreate with: gzip -dc C:/Users/fhani/Documents/Code/WordSearch/data/raw/kanjidic2.xml.gz > tools/gen/data/kanjidic2.xml", file=sys.stderr)
            return 2
    if not kanjidic.is_file():
        print(f"KANJIDIC2 file not found: {kanjidic}", file=sys.stderr)
        return 2

    root = ET.parse(kanjidic).getroot()
    entries = []
    outside_jouyou = 0
    for character in missing:
        onyomi, kunyomi, meaning, grade = extract_character(root, character)
        entries.append(format_entry(character, onyomi, kunyomi, meaning))
        if grade not in {"1", "2", "3", "4", "5", "6", "7", "8"}:
            outside_jouyou += 1
        print(f"added {character}: {onyomi or '(no onyomi)'} | {kunyomi or '(no kunyomi)'} | {meaning}")

    if entries:
        closing = "\r\n};"
        if not bank_text.rstrip().endswith("};"):
            print("could not find KanjiBank closing delimiter", file=sys.stderr)
            return 2

        # Add the entries immediately before the final existing entry.  This keeps every
        # existing byte unchanged: the existing last entry may omit a trailing comma.
        line_matches = list(re.finditer(r'^    "([^"]+)": \{\r?$', bank_text, re.MULTILINE))
        if not line_matches:
            print("could not find a KanjiBank entry", file=sys.stderr)
            return 2
        insert_at = line_matches[-1].start()
        block = ",\r\n".join(entries) + ",\r\n"
        new_text = bank_text[:insert_at] + block + bank_text[insert_at:]

        newline = "\r\n" if "\r\n" in bank_text else "\n"
        if newline == "\n":
            new_text = new_text.replace("\r\n", "\n")
        BANK.write_bytes(new_text.encode("utf-8"))

    bank_count_after = len(bank_kanji(BANK.read_text(encoding="utf-8")))
    print(f"shipped kanji count: {len(shipped)}")
    print(f"bank count before/after: {bank_count_before}/{bank_count_after}")
    print(f"added outside jouyou (grade 9/none): {outside_jouyou}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
