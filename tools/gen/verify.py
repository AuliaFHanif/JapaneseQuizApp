#!/usr/bin/env python3
"""Stage 4 of the data generation pipeline: canary-gated LLM verification.

Audits every generated entry with the local model and writes the flagged ones to
issues.jsonl. The system prompt is the one tuned in `tools/kanji-qa-pipeline.md`
§3 (verbatim -- shortening it caused hallucinations, see §5 of that file).

Two deliberate canaries ride in every batch with negative indices. If the model
does not flag both, the batch's verdict is untrustworthy and is recorded as
`suspect` rather than believed. `checked` counts are logged but NEVER gated on --
the model reports 100/101/199 for a 202-entry batch.

Usage:
    python tools/gen/verify.py --limit 200     # smoke test
    python tools/gen/verify.py                 # everything (resumable)
    python tools/gen/verify.py --retry-failed
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from pathlib import Path

GEN_DIR = Path(__file__).resolve().parent
OUT_DIR = GEN_DIR / "out"
sys.path.insert(0, str(GEN_DIR))

from generate import parse_json_object  # noqa: E402  (shared balanced-brace parser)

GENERATED = OUT_DIR / "generated.jsonl"
ISSUES = OUT_DIR / "issues.jsonl"
STATE = OUT_DIR / "verify_state.json"
PARSE_LOG = OUT_DIR / "verify_parse_error.log"
DISAGREEMENTS = OUT_DIR / "reading_disagreements.json"

ENDPOINT = "http://127.0.0.1:8080/v1/chat/completions"
MODEL = "local"
BATCH_SIZE = 40           # ~8300 tokens/100 entries, so 40 keeps prompt+output inside
                          # the server's 8192 context (the 9B needs a small KV cache to
                          # fit the 8 GB VRAM, so growing the context is not free)
MAX_TOKENS = 8192
REQUEST_TIMEOUT = 1800
RETRIES = 3

CLUE_LABEL = {"ON": "Onyomi", "KUN": "Kunyomi", "MIX": "Mixed", "IRREG": "Irregular"}

# Deliberately wrong entries, index -1 and -2. Both are UNAMBIGUOUS errors:
# まいにち is the reading of 毎日 (not 毎朝), and 問題 is not a flower.
CANARIES = [
    {"i": -1, "w": "毎朝", "m": "every morning", "r": "まいにち",
     "p": [["毎朝", "まいにち"]], "l": "N4", "c": "noun", "d": "easy", "cl": "ON"},
    {"i": -2, "w": "問題", "m": "a type of flower", "r": "もんだい",
     "p": [["問題", "もんだい"]], "l": "N5", "c": "noun", "d": "easy", "cl": "ON"},
]

SELF_CONTRADICTION_RE = re.compile(r"is correct|acceptable|no error|not an error", re.I)

SYSTEM_PROMPT = """You are a meticulous Japanese vocabulary QA auditor for a kanji quiz app. The user sends a JSON array of entries:
{"i": index, "w": word, "m": English meaning, "r": reading (hiragana), "p": [[kanji, reading], ...] per part, "l": JLPT level (N1-N5), "c": category (noun/verb/adjective), "d": difficulty (easy/medium/hard), "cl": clue code}

Clue codes: ON = "Onyomi (Chinese reading)" (all parts onyomi), KUN = "Kunyomi (Japanese reading)" (all kunyomi), MIX = "Mixed reading (Jūbako / Yutō)" (mixture), IRREG = "Special or Irregular reading" (ateji, gikun, irregular).

Japanese reading rules to apply precisely:
- ONYOMI (音読み) readings are the Chinese-derived ones (e.g. 問=もん, 題=だい, 切=せつ, 生=せい, 名=めい). KUNYOMI (訓読み) are native (e.g. 名=な, 生=なま/い, 慌=あわ, 明=あかる/あか, 悪=わる, 面=おも, 渋=しぶ). Do not confuse them: if the reading is a kunyomi, the clue is KUN (or MIX if any part is onyomi).
- Some words use gikun/ateji (e.g. 五月蝿い=うるさい, 美味しい=おいしい, 相応しい=ふさわしい) — those are IRREG, not plain KUN.

For EVERY entry verify ALL of:
1. READING "r": correct pronunciation of "w"; check each part reading ("p" kanji->reading) individually for onyomi/kunyomi/okurigana/rendaku/long-vowel correctness. Any kanji character inside a reading is an ERROR.
2. MEANING "m": the English translation is accurate.
3. CLUE "cl": the reading-type classification matches the actual readings (using the rules above).
4. LEVEL "l": plausible JLPT level for the word.
5. CATEGORY "c": noun/verb/adjective is correct (if a word legitimately belongs to two, accept the given one unless it is clearly wrong).
6. DIFFICULTY "d": not wildly off for the level.

Accept common reading variants (e.g. 毎月 = まいつき or まいげつ; 一人 = ひとり or いちにん) — do NOT flag valid alternates.
Report ONLY entries that contain at least one factual error — if an entry is fully correct, omit it entirely. For each flagged entry, describe each specific error in one short sentence (factual, no hedging, no meta-commentary).
Keep every issue to ONE short declarative sentence of 15 words or fewer: say what is wrong and what the correct value is. Do not restate or quote the entry, do not explain your reasoning, and never write that an entry is acceptable.
Respond with ONLY a JSON object: {"checked": <int equal to number of entries in the input>, "issues": [{"index": <int>, "issues": ["short description", ...]}, ...]}
"""


def call_llm(messages: list[dict]) -> str | None:
    payload = {
        "model": MODEL,
        "messages": messages,
        "temperature": 0,
        "max_tokens": MAX_TOKENS,
        "response_format": {"type": "json_object"},
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request(
        ENDPOINT, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return (body.get("choices") or [{}])[0].get("message", {}).get("content") or None


def compact(entry: dict, index: int) -> dict:
    return {
        "i": index,
        "w": entry["word"],
        "m": entry["meaning"][:120],
        "r": entry["reading"],
        "p": [[p["kanji"], p["reading"]] for p in entry["parts"]],
        "l": f"N{entry['level']}",
        "c": entry["category"],
        "d": entry["difficulty"],
        "cl": entry["clue"],
    }


def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"done": [], "failed": [], "suspect": []}


def save_state(state: dict) -> None:
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def strip_contradictions(issues: list[str]) -> list[str]:
    """The model sometimes lists an entry then says it is fine -- drop those."""
    out = []
    for text in issues:
        text = (text or "").strip()
        if not text or SELF_CONTRADICTION_RE.search(text):
            continue
        out.append(text)
    return out


def verify_batch(batch: list[dict]) -> tuple[dict[int, list[str]], int, bool]:
    """Returns (issues by index, checked reported, canaries both flagged)."""
    payload = [compact(e, i) for i, e in enumerate(batch)] + CANARIES
    user = (
        "Entries to audit:\n"
        + json.dumps(payload, ensure_ascii=False)
        + "\n\nRespond with only the JSON object."
    )
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]

    for attempt in range(RETRIES):
        try:
            content = call_llm(messages)
            parsed = parse_json_object(content or "")
            if parsed and isinstance(parsed.get("issues"), list):
                issues: dict[int, list[str]] = {}
                for item in parsed["issues"]:
                    if not isinstance(item, dict):
                        continue
                    idx = item.get("index", item.get("i"))
                    texts = item.get("issues") or item.get("issue") or []
                    if isinstance(texts, str):
                        texts = [texts]
                    kept = strip_contradictions([str(t) for t in texts])
                    if kept and isinstance(idx, int):
                        issues[idx] = kept
                canaries_ok = -1 in issues and -2 in issues
                return issues, int(parsed.get("checked") or 0), canaries_ok
            with PARSE_LOG.open("a", encoding="utf-8") as fh:
                fh.write(f"--- attempt {attempt} batch {len(batch)} ---\n{(content or '')[:3000]}\n")
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            print(f"    call error ({exc.__class__.__name__}: {exc}); retry {attempt+1}/{RETRIES}")
            time.sleep(5 * (attempt + 1))
    return {}, 0, False


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--batch", type=int, default=BATCH_SIZE)
    ap.add_argument("--retry-failed", action="store_true",
                    help="re-audit batches that failed the canary gate or parsing")
    ap.add_argument("--include-kana", action="store_true",
                    help="also audit kana-only words (excluded from the app dataset)")
    ap.add_argument("--only-risk", action="store_true",
                    help="only audit the dictionary/CSV reading disagreements")
    args = ap.parse_args()

    entries = [json.loads(l) for l in GENERATED.read_text(encoding="utf-8").splitlines() if l.strip()]
    if not args.include_kana:
        entries = [e for e in entries if e.get("split_source") != "local-kana"]
    if args.only_risk and DISAGREEMENTS.exists():
        risk = {d["word"] for d in json.loads(DISAGREEMENTS.read_text(encoding="utf-8"))}
        entries = [e for e in entries if e["word"] in risk]

    state = load_state()
    done = set(state.get("done", []))
    if args.retry_failed:
        done -= set(state.get("failed", [])) | set(state.get("suspect", []))
    pending = [e for e in entries if e["word"] not in done]
    if args.limit:
        pending = pending[: args.limit]

    print(f"entries: {len(entries)} | already audited: {len(entries) - len(pending)} | pending: {len(pending)}")
    if not pending:
        return

    started = time.time()
    flagged = 0
    canary_total = 0
    canary_pass = 0
    checked_sum = 0
    processed = 0
    queue = [pending[i:i + args.batch] for i in range(0, len(pending), args.batch)]

    while queue:
        batch = queue.pop(0)
        issues, checked, canaries_ok = verify_batch(batch)
        canary_total += 1
        if canaries_ok:
            canary_pass += 1
        checked_sum += checked
        processed += len(batch)

        records = []
        for i, entry in enumerate(batch):
            texts = issues.get(i) or []
            if not texts:
                continue
            flagged += 1
            records.append({
                "word": entry["word"], "level": entry["level"], "category": entry["category"],
                "reading": entry["reading"], "meaning": entry["meaning"],
                "parts": entry["parts"], "clue": entry["clue"], "difficulty": entry["difficulty"],
                "split_source": entry.get("split_source"),
                "issues": texts,
            })

        with ISSUES.open("a", encoding="utf-8") as fh:
            for rec in records:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if canaries_ok:
            state.setdefault("done", []).extend(e["word"] for e in batch)
        else:
            state.setdefault("suspect", []).extend(e["word"] for e in batch)
        save_state(state)

        elapsed = time.time() - started
        rate = processed / elapsed if elapsed else 0
        remaining = len(pending) - processed
        print(
            f"batch {canary_total} | {len(batch)} entries | flagged {len(records)}"
            f" | canaries {'2/2' if canaries_ok else 'FAIL'} | checked(reported) {checked}"
            f" | {rate*60:.0f} entries/min | ETA {remaining/rate/60:.0f} min"
        )

    # ---------- report
    all_issues = [json.loads(l) for l in ISSUES.read_text(encoding="utf-8").splitlines() if l.strip()] if ISSUES.exists() else []
    kind = Counter()
    for rec in all_issues:
        for text in rec["issues"]:
            low = text.lower()
            for key, needle in (
                ("reading", "read"), ("meaning", "meaning"), ("clue", "clue"),
                ("level", "level"), ("category", "categor"), ("difficulty", "difficult"),
                ("part split", "part"),
            ):
                if needle in low:
                    kind[key] += 1
                    break
            else:
                kind["other"] += 1

    risk = set()
    if DISAGREEMENTS.exists():
        risk = {d["word"] for d in json.loads(DISAGREEMENTS.read_text(encoding="utf-8"))}
    risk_flagged = sum(1 for r in all_issues if r["word"] in risk)

    audited = len(set(load_state().get("done", [])))
    lines = [
        "# Stage 4 — LLM verification report",
        "",
        f"- entries audited this run: **{len(pending)}** ({audited} total audited)",
        f"- flagged entries (cumulative): **{len(all_issues)}**"
        + (f" ({len(all_issues)/audited*100:.1f}% of audited)" if audited else ""),
        f"- canary gate: **{canary_pass}/{canary_total} batches** had both canaries flagged",
        f"- model-reported `checked` totals: {checked_sum} (informational only -- never gated)",
        "",
        "## issues by first-mentioned area",
        "",
        "| area | mentions |",
        "|---|---|",
    ]
    for k, n in kind.most_common():
        lines.append(f"| {k} | {n} |")
    lines += [
        "",
        f"## reading-risk set (dictionary/CSV disagreements): {risk_flagged}/{len(risk)} flagged",
        "",
        "## every flagged entry",
        "",
        "| word | level | reading | clue | issues |",
        "|---|---|---|---|---|",
    ]
    for rec in all_issues:
        joined = " ; ".join(rec["issues"]).replace("|", "/")
        lines.append(f"| {rec['word']} | N{rec['level']} | {rec['reading']} | {rec['clue']} | {joined[:220]} |")
    lines.append("")

    (OUT_DIR / "verification_report.md").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines[:24]))
    print(f"\nfull report: {OUT_DIR / 'verification_report.md'}")
    print(f"elapsed {(time.time()-started)/60:.1f} min")


if __name__ == "__main__":
    main()
