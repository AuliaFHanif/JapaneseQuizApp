#!/usr/bin/env python3
"""Stage 2 of the data generation pipeline: generate the app-specific fields.

What the model does: given a word, its library reading and meaning, decide
    - the part split (word-level chunks: 落ち + 着き, not 落 + ち + 着 + き)
    - the clue code (ON / KUN / MIX / IRREG)
    - the difficulty (easy / medium / hard)

What the model must NOT do: invent readings. The per-part readings are DERIVED from
the seeded whole-word reading by `distribute_reading`, and any split whose kana does
not line up with that reading is rejected. This removes the single largest error
class in the old generated data (59 readings that contained kanji).

Batch size defaults to 24 words/call. Output is compact on purpose -- the model
returns kanji chunks only, so ~25 output tokens per word instead of ~120.

Usage:
    python tools/gen/generate.py --limit 48          # pilot
    python tools/gen/generate.py --level 5           # one JLPT level
    python tools/gen/generate.py                     # all pending words
    python tools/gen/generate.py --retry-failed
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

GEN_DIR = Path(__file__).resolve().parent
OUT_DIR = GEN_DIR / "out"
WORDLIST = OUT_DIR / "wordlist.jsonl"
GENERATED = OUT_DIR / "generated.jsonl"
STATE = OUT_DIR / "gen_state.json"
PARSE_LOG = OUT_DIR / "gen_parse_error.log"

ENDPOINT = "http://127.0.0.1:8080/v1/chat/completions"
MODEL = "local"
BATCH_SIZE = 24
MAX_TOKENS = 4096
REQUEST_TIMEOUT = 900
RETRIES = 3

KANJI_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
# Iteration/small-kana marks behave like kanji for chunking: 々 attaches BACKWARD to the
# character it repeats (先々月, 人々, 日々), it never starts a chunk and is never reading kana.
ITER_RE = re.compile(r"[\u3005\u3006\u30f5\u30f6]")
KANA_RE = re.compile(r"[\u3040-\u309f\u30a0-\u30ff]")


def is_kanji_like(ch: str) -> bool:
    return bool(KANJI_RE.match(ch) or ITER_RE.match(ch))
CLUES = {"ON", "KUN", "MIX", "IRREG"}
DIFFICULTIES = {"easy", "medium", "hard"}

SYSTEM_PROMPT = """You are a Japanese lexicographer building data for a kanji quiz app.

For each word the user sends, decide three things:

1. "parts" -- how the word is written breaks into word-level chunks.
   RULES:
   - Merge adjacent kanji into ONE chunk: 問題 -> ["問題"], 世界 -> ["世界"].
   - A kanji that follows a chunk ending in kana starts a NEW chunk: 落ち着き -> ["落ち","着き"], 取り引き -> ["取り","引き"].
   - Okurigana belongs to the chunk it follows: 食べる -> ["食べる"], 待ち遠しい -> ["待ち","遠しい"].
   - Leading kana attaches to the following chunk: お茶 -> ["お茶"], お蔭 -> ["お蔭"].
   - The chunks joined together MUST reproduce the word exactly, character for character. Never add, drop or reorder characters, and never convert kana forms.
   - Do not invent readings here. Give ONLY the chunk text.

2. "clue" -- the reading type, decided ONLY from the parts that contain kanji:
   - "ON"    = every kanji-containing part is read with onyomi: 問題 もんだい, 一切 いっさい, 一見 いっけん, ばい菌 ばいきん (菌 きん).
   - "KUN"   = every kanji-containing part is read with kunyomi: お袋 おふくろ (袋 ふくろ), 一息 ひといき (一 ひと, 息 いき), うたた寝 うたたね (寝 ね), にせ物 にせもの (物 もの), つかの間 つかのま (間 ま).
   - "MIX"   = the kanji-containing parts DISAGREE: at least one uses onyomi and at least one uses kunyomi.
               いい加減 いいかげん (加減 かげん is onyomi), 切ない せつない (切 せつ onyomi + ない kunyomi),
               一変 いっぺん (both onyomi -> ON, not MIX).
   - "IRREG" = ateji or gikun where the reading cannot be derived from the kanji: 五月蝿い うるさい, 美味しい おいしい, 相応しい ふさわしい, 今日 きょう, 大人 おとな.
   Onyomi examples: 問=もん 題=だい 切=せつ 生=せい 名=めい 一=いち/いつ 見=けん 加=か 減=げん 菌=きん.
   Kunyomi examples: 名=な 生=いきる 明=あかる 悪=わる 面=おも 渋=しぶ 袋=ふくろ 息=いき 一=ひと 見=みる 寝=ね.
   Parts written only in kana (お, ばい, にせ, いい) have no onyomi/kunyomi -- ignore them completely
   when choosing the clue; they neither cause MIX nor make a word KUN.
   So お袋 is KUN (only 袋 is kanji, read ふくろ = kunyomi), and ばい菌 is ON (only 菌 is kanji, read きん = onyomi).

3. "difficulty" -- "easy" | "medium" | "hard", judged by how hard the READING is for a learner at the word's JLPT level (a word using its kanji's most common reading is easier than one using a rare onyomi or gikun).

The user gives you the reading (hiragana) and English meaning of every word -- use them to decide, they are authoritative. Never change them.

Answer with ONLY a JSON object, no prose:
{"results":[{"i":<index>,"parts":["chunk1","chunk2"],"clue":"ON","difficulty":"medium"}]}
Include one entry for EVERY index you were given."""


# ------------------------------------------------------------------ chunk helpers
def trailing_kana(chunk: str) -> str:
    """'落ち' -> 'ち' ; '問題' -> '' ; 'お茶' -> ''"""
    m = re.search(r"[\u3040-\u309f\u30a0-\u30ff]+$", chunk)
    return m.group(0) if m else ""


def chunk_deterministic(word: str) -> list[str]:
    """Fallback chunker, matching the repo's word-level rule.

    Adjacent kanji merge (問題, 世界中); a kanji after a chunk that ends in okurigana
    starts a new chunk (落ち|着き, 取り|引き); leading kana attaches forward (お茶).
    """
    chunks: list[str] = []
    for ch in word:
        if not chunks:
            chunks.append(ch)
            continue
        last = chunks[-1]
        has_kanji = any(is_kanji_like(c) for c in last)
        ends_with_kana = bool(KANA_RE.match(last[-1]))
        if is_kanji_like(ch) and has_kanji and ends_with_kana:
            chunks.append(ch)              # new chunk: kanji after okurigana
        else:
            chunks[-1] = last + ch
    return chunks


def distribute_reading(chunks: list[str], reading: str) -> list[str] | None:
    """Split the whole-word reading across the chunks, or None if impossible.

    Each chunk's trailing kana must match the tail of its slice of the reading, so
    落ち|着き over おちつき -> ['おち','つき'], while 落|ち着き -> misaligned (rejected).
    """
    if not chunks or not reading:
        return None
    if len(chunks) == 1:
        return [reading]        # single chunk == the whole word; reading is the whole reading

    out: list[str] = []
    pos = 0
    for idx, chunk in enumerate(chunks):
        tail = trailing_kana(chunk)
        remaining_chunks = len(chunks) - idx - 1
        if idx == len(chunks) - 1:
            piece = reading[pos:]
            if tail and not piece.endswith(tail):
                return None
            if not piece:
                return None
            out.append(piece)
            pos = len(reading)
            continue
        # earliest end position > pos whose slice ends with this chunk's trailing kana,
        # leaving at least one character for each remaining chunk
        found = None
        for end in range(pos + 1, len(reading) - remaining_chunks + 1):
            slice_ = reading[pos:end]
            if tail:
                if slice_.endswith(tail):
                    found = end
                    break
            else:
                # no kana constraint: take the shortest slice that still contains a kanji reading
                found = end
                break
        if found is None:
            return None
        out.append(reading[pos:found])
        pos = found
    return out if pos == len(reading) else None


def leading_kana(chunk: str) -> str:
    """'お茶' -> 'お' ; '問題' -> ''"""
    m = re.match(r"^[\u3040-\u309f\u30a0-\u30ff]+", chunk)
    return m.group(0) if m else ""


def validate_chunks(word: str, chunks: list[str]) -> bool:
    """Structural rules a legal split must satisfy (rejects model junk).

    - the chunks must rebuild the word exactly
    - adjacent kanji must merge into one chunk (問題, not 問|題) -- this is the
      user's onyomi-compound rule
    - no kanji may follow okurigana *inside* a chunk (落ち着 is not a legal chunk;
      it must split 落ち|着)
    - only the first chunk may begin with kana (お茶), and never a later one
    """
    if not chunks or "".join(chunks) != word:
        return False
    for idx, chunk in enumerate(chunks):
        rest = chunk[len(leading_kana(chunk)):]      # skip the leading kana run
        seen_kana = False
        for ch in rest:
            if is_kanji_like(ch):
                if seen_kana:
                    return False
            else:
                seen_kana = True
        if idx > 0:
            if not is_kanji_like(chunk[0]):
                return False                          # only chunk 0 may start with kana
            if is_kanji_like(chunks[idx - 1][-1]):
                return False                          # adjacent kanji must have merged
    return True


def build_parts(word: str, reading: str, chunks: list[str]) -> list[dict] | None:
    """Combine the model's split with derived readings into validated parts."""
    if not chunks or not validate_chunks(word, chunks):
        return None
    readings = distribute_reading(chunks, reading)
    if readings is None or "".join(readings) != reading:
        return None
    parts = []
    for chunk, piece in zip(chunks, readings):
        lead = leading_kana(chunk)
        if lead and not piece.startswith(lead):
            return None                               # お茶 must be read おちゃ, not ちゃお
        if trailing_kana(chunk) and not piece.endswith(trailing_kana(chunk)):
            return None
        parts.append({"kanji": chunk, "reading": piece})
    return parts


# ------------------------------------------------------------------ LLM plumbing
def call_llm(messages: list[dict]) -> tuple[str | None, float]:
    payload = {
        "model": MODEL,
        "messages": messages,
        "temperature": 0,
        "max_tokens": MAX_TOKENS,
        "response_format": {"type": "json_object"},
        "stream": False,
        # without this Qwen3 burns the whole budget on reasoning and returns nothing
        "chat_template_kwargs": {"enable_thinking": False},
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        ENDPOINT, data=data, headers={"Content-Type": "application/json"}
    )
    started = time.time()
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    elapsed = time.time() - started
    content = (body.get("choices") or [{}])[0].get("message", {}).get("content") or ""
    return (content or None), elapsed


def parse_json_object(text: str) -> dict | None:
    """Balanced-brace scan: greedy regexes break on these payloads."""
    if not text:
        return None
    start = text.find("{")
    if start < 0:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(text[start : i + 1])
                except json.JSONDecodeError:
                    return None
    return None


def make_prompt(batch: list[dict]) -> str:
    lines = [
        "Words to process (i = index, w = word, r = hiragana reading, m = English meaning, l = JLPT level, c = category):",
        json.dumps(
            [
                {
                    "i": i,
                    "w": rec["word"],
                    "r": rec["reading"],
                    "m": rec["meaning"][:110],
                    "l": f"N{rec['level']}",
                    "c": rec["category"],
                }
                for i, rec in enumerate(batch)
            ],
            ensure_ascii=False,
        ),
        "",
        'Return {"results":[...]} with one object per index.',
    ]
    return "\n".join(lines)


# ------------------------------------------------------------------ state
def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"done": [], "failed": [], "batches": 0}


def save_state(state: dict) -> None:
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def load_generated() -> dict[str, dict]:
    done: dict[str, dict] = {}
    if GENERATED.exists():
        for line in GENERATED.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rec = json.loads(line)
                done[rec["word"]] = rec
    return done


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="stop after N words")
    ap.add_argument("--level", type=int, default=0, help="only this JLPT level (1-5)")
    ap.add_argument("--batch", type=int, default=BATCH_SIZE)
    ap.add_argument("--retry-failed", action="store_true")
    ap.add_argument("--skip-kana", action="store_true",
                    help="ignore kana-only words (the app's dataset is kanji-only)")
    ap.add_argument("--dry-run", action="store_true", help="prompt preview, no LLM calls")
    args = ap.parse_args()

    if not WORDLIST.exists():
        sys.exit(f"missing {WORDLIST} -- run build_wordlist.py first")

    words = [json.loads(l) for l in WORDLIST.read_text(encoding="utf-8").splitlines() if l.strip()]
    if args.level:
        words = [w for w in words if w["level"] == args.level]
    generated = load_generated()
    state = load_state()

    pending = [w for w in words if w["word"] not in generated]
    if args.skip_kana:
        pending = [w for w in pending if not w["kana_only"]]
    if args.limit:
        pending = pending[: args.limit]

    print(f"wordlist: {len(words)} | already generated: {len(generated)} | pending: {len(pending)}")

    # kana-only words need no model: one part, the whole reading is the chunk
    local = [w for w in pending if w["kana_only"]]
    pending = [w for w in pending if not w["kana_only"]]
    if local:
        with GENERATED.open("a", encoding="utf-8") as fh:
            for rec in local:
                fh.write(json.dumps({
                    "word": rec["word"], "reading": rec["reading"], "meaning": rec["meaning"],
                    "level": rec["level"], "category": rec["category"],
                    "parts": [{"kanji": rec["word"], "reading": rec["reading"]}],
                    "clue": "KUN", "difficulty": "easy", "source": "local-kana",
                    "split_source": "local-kana",
                }, ensure_ascii=False) + "\n")
                generated[rec["word"]] = {"word": rec["word"]}
        print(f"  {len(local)} kana-only words written locally (no LLM)")

    if args.dry_run:
        batch = pending[: args.batch]
        print("\n--- system prompt ---\n" + SYSTEM_PROMPT)
        print("\n--- user prompt ---\n" + make_prompt(batch))
        return

    total_written = 0
    started = time.time()
    batches = 0
    queue = [pending[i : i + args.batch] for i in range(0, len(pending), args.batch)]

    while queue:
        batch = queue.pop(0)
        if len(batch) < 4:                     # too small to be worth a call: fall back
            results = {}
        else:
            results = {}
            for attempt in range(RETRIES):
                try:
                    content, elapsed = call_llm([
                        {"role": "system", "content": SYSTEM_PROMPT},
                        {"role": "user", "content": make_prompt(batch)},
                    ])
                    parsed = parse_json_object(content or "")
                    if parsed and isinstance(parsed.get("results"), list):
                        for item in parsed["results"]:
                            if isinstance(item, dict) and "i" in item:
                                results[int(item["i"])] = item
                        if len(results) >= max(1, len(batch) // 2):
                            break
                    with PARSE_LOG.open("a", encoding="utf-8") as fh:
                        fh.write(f"--- attempt {attempt} batch of {len(batch)} ---\n{(content or '')[:2000]}\n")
                except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
                    print(f"    call error ({exc.__class__.__name__}: {exc}); retry {attempt + 1}/{RETRIES}")
                    time.sleep(5 * (attempt + 1))
                results = {}

        batches += 1
        stats = {"model": 0, "fallback": 0, "unaligned": 0, "missing": 0}
        rows = []
        for i, rec in enumerate(batch):
            item = results.get(i) or {}
            chunks = item.get("parts")
            chunks = [c for c in chunks if isinstance(c, str) and c] if isinstance(chunks, list) else None
            parts = build_parts(rec["word"], rec["reading"], chunks) if chunks else None
            split_source = "model"
            if parts is None:
                # No usable model split, or its kana did not line up with the reading:
                # fall back to the deterministic split over the SAME validated reading.
                parts = build_parts(rec["word"], rec["reading"], chunk_deterministic(rec["word"]))
                split_source = "fallback"
                if parts is None:
                    parts = [{"kanji": rec["word"], "reading": rec["reading"]}]
                    split_source = "unaligned"
            stats[split_source] += 1
            if not item:
                stats["missing"] += 1
            clue = item.get("clue") if item.get("clue") in CLUES else None
            difficulty = item.get("difficulty") if item.get("difficulty") in DIFFICULTIES else None
            rows.append({
                "word": rec["word"],
                "reading": rec["reading"],
                "meaning": rec["meaning"],
                "level": rec["level"],
                "category": rec["category"],
                "parts": parts,
                "clue": clue or "KUN",
                "difficulty": difficulty or "medium",
                "split_source": split_source,
            })

        with GENERATED.open("a", encoding="utf-8") as fh:
            for row in rows:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
                generated[row["word"]] = row
        total_written += len(rows)

        elapsed_total = time.time() - started
        rate = total_written / elapsed_total if elapsed_total else 0
        remaining = len(pending) - total_written
        eta_min = (remaining / rate / 60) if rate else 0
        print(
            f"batch {batches} | +{len(rows)} words | split from model {stats['model']}"
            f" / fallback {stats['fallback']} / unaligned {stats['unaligned']} / no-reply {stats['missing']}"
            f" | {rate*60:.1f} words/min | ETA {eta_min:.0f} min | last call {elapsed:.0f}s"
        )

        state["batches"] = state.get("batches", 0) + 1
        save_state(state)

    print(f"\nwrote {GENERATED} ({total_written} new, {len(generated)} total)")
    print(f"elapsed {(time.time()-started)/60:.1f} min")


if __name__ == "__main__":
    main()
