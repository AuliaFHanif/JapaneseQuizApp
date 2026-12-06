#!/usr/bin/env python3
"""Model bake-off on the app's OWN tasks, using the app's own prompts.

Two tasks, both taken verbatim from the production scripts:

1. GENERATION  (tools/gen/generate.py SYSTEM_PROMPT + make_prompt)
   Fixed 24-word fixture; scored on clue accuracy vs a hand annotation, whether the
   model's part split survives the structural validator, JSON validity, latency.

2. VERIFICATION (tools/gen/verify.py SYSTEM_PROMPT + compact)
   40 real entries + the 2 canaries; scored on whether both canaries are caught
   (the gate), how many entries get flagged, and latency.

Per the llama-cpp bake-off method: same prompt character-for-character, one model per
server port, and numbers reported per task rather than one blended score.

Usage:
    python tools/gen/bakeoff.py --base-url http://127.0.0.1:8080 --label qwen3.5-9b
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

GEN_DIR = Path(__file__).resolve().parent
OUT_DIR = GEN_DIR / "out"
sys.path.insert(0, str(GEN_DIR))

import generate  # noqa: E402
import verify    # noqa: E402

FIXTURE_WORDS = [
    "いい加減", "うたた寝", "お使い", "お供", "お宮", "お手上げ", "お産", "お袋",
    "つかの間", "にせ物", "ばい菌", "一切", "一別", "一同", "一変", "一律",
    "一心", "一息", "一括", "一様", "一気", "一目", "一筋", "一見",
]

# Hand annotation by the operator (not a dictionary field) -- the same labels the
# Qwen3.5-9B baseline was scored against, so the comparison is apples to apples.
EXPECTED_CLUE = {
    "いい加減": "MIX", "うたた寝": "KUN", "お使い": "KUN", "お供": "KUN",
    "お宮": "KUN", "お手上げ": "KUN", "お産": "ON", "お袋": "KUN",
    "つかの間": "KUN", "にせ物": "KUN", "ばい菌": "ON", "一切": "ON",
    "一別": "ON", "一同": "ON", "一変": "ON", "一律": "ON", "一心": "ON",
    "一息": "KUN", "一括": "ON", "一様": "ON", "一気": "ON", "一目": "ON",
    "一筋": "KUN", "一見": "ON",
}

VERIFY_SAMPLE = 40


def load_fixture() -> list[dict]:
    rows = [json.loads(l) for l in (OUT_DIR / "wordlist.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    by_word = {r["word"]: r for r in rows}
    missing = [w for w in FIXTURE_WORDS if w not in by_word]
    if missing:
        sys.exit(f"fixture words missing from wordlist: {missing}")
    return [by_word[w] for w in FIXTURE_WORDS]


def load_verify_sample() -> list[dict]:
    rows = [json.loads(l) for l in (OUT_DIR / "generated.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()]
    rows = [r for r in rows if r.get("split_source") != "local-kana"]
    return rows[:VERIFY_SAMPLE]


def run_generation(batch: list[dict], label: str) -> dict:
    t0 = time.time()
    content, call_elapsed = generate.call_llm([
        {"role": "system", "content": generate.SYSTEM_PROMPT},
        {"role": "user", "content": generate.make_prompt(batch)},
    ])
    elapsed = time.time() - t0
    parsed = generate.parse_json_object(content or "")
    items = {}
    if parsed and isinstance(parsed.get("results"), list):
        for item in parsed["results"]:
            if isinstance(item, dict) and "i" in item:
                items[int(item["i"])] = item

    clue_ok = clue_total = 0
    parts_ok = parts_total = 0
    answers = {}
    for i, rec in enumerate(batch):
        item = items.get(i) or {}
        clue = item.get("clue")
        answers[rec["word"]] = clue
        clue_total += 1
        if clue == EXPECTED_CLUE[rec["word"]]:
            clue_ok += 1
        chunks = item.get("parts")
        chunks = [c for c in chunks if isinstance(c, str) and c] if isinstance(chunks, list) else None
        if chunks:
            parts_total += 1
            if generate.build_parts(rec["word"], rec["reading"], chunks) is not None:
                parts_ok += 1

    return {
        "task": "generation",
        "label": label,
        "json_ok": bool(parsed and items),
        "items_returned": len(items),
        "items_expected": len(batch),
        "clue_correct": clue_ok,
        "clue_total": clue_total,
        "clue_accuracy": round(clue_ok / clue_total, 3) if clue_total else 0,
        "splits_valid": parts_ok,
        "splits_proposed": parts_total,
        "seconds": round(elapsed, 1),
        "call_seconds": round(call_elapsed, 1),
        "words_per_min": round(len(batch) / elapsed * 60, 1) if elapsed else 0,
        "answers": answers,
    }


def run_verification(sample: list[dict], label: str) -> dict:
    t0 = time.time()
    issues, checked, canaries_ok = verify.verify_batch(sample)
    elapsed = time.time() - t0
    real_flags = {k: v for k, v in issues.items() if k >= 0}
    return {
        "task": "verification",
        "label": label,
        "canaries_flagged": int(canaries_ok),
        "canary_gate": "PASS" if canaries_ok else "FAIL",
        "flagged": len(real_flags),
        "flagged_pct": round(len(real_flags) / len(sample) * 100, 1) if sample else 0,
        "reported_checked": checked,
        "seconds": round(elapsed, 1),
        "sample_issues": {str(k): v for k, v in list(real_flags.items())[:3]},
    }


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--skip-verify", action="store_true")
    args = ap.parse_args()

    # point both production clients at this candidate
    generate.ENDPOINT = f"{args.base_url.rstrip('/')}/v1/chat/completions"
    verify.ENDPOINT = generate.ENDPOINT

    fixture = load_fixture()
    print(f"[{args.label}] generation task: {len(fixture)} words ...", flush=True)
    gen = run_generation(fixture, args.label)
    print(f"  json={gen['json_ok']} items={gen['items_returned']}/{gen['items_expected']} "
          f"clue={gen['clue_correct']}/{gen['clue_total']} ({gen['clue_accuracy']*100:.0f}%) "
          f"splits_valid={gen['splits_valid']}/{gen['splits_proposed']} "
          f"{gen['seconds']}s ({gen['words_per_min']}/min)", flush=True)

    results = [gen]
    if not args.skip_verify:
        sample = load_verify_sample()
        print(f"[{args.label}] verification task: {len(sample)} entries + 2 canaries ...", flush=True)
        ver = run_verification(sample, args.label)
        print(f"  canaries={ver['canary_gate']} flagged={ver['flagged']} "
              f"({ver['flagged_pct']}%) {ver['seconds']}s", flush=True)
        results.append(ver)

    out = OUT_DIR / "bakeoff_results.jsonl"
    with out.open("a", encoding="utf-8") as fh:
        for r in results:
            r["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"appended to {out}")


if __name__ == "__main__":
    main()
