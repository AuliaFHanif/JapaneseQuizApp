#!/usr/bin/env python3
"""Translation bake-off: same novel passages, same prompt, one model per port.

Reports the mechanical axes the bake-off method asks for, plus every output so a
human can rate quality:
  - latency per passage
  - output/input length ratio
  - control-token leakage (BOTH token families)
  - digits preserved
  - commentary leakage ("Here is the translation", "Translation:")

Fixtures: tools/gen/fixtures/translation.json  ({lang: {source, paragraphs:[...]}})

Usage:
    python tools/gen/translate_compare.py --base-url http://127.0.0.1:8083 --label hy-mt3-7b
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

GEN_DIR = Path(__file__).resolve().parent
FIXTURE = GEN_DIR / "fixtures" / "translation.json"
OUT_DIR = GEN_DIR / "out"

LANG_NAME = {"ja": "Japanese", "zh": "Chinese", "ko": "Korean"}

PROMPT = (
    "You are a professional literary translator. Translate the following {lang} passage "
    "into natural, literary English. Preserve character names, honorifics and paragraph "
    "breaks. Output only the translation, with no notes or commentary.\n\n{text}"
)

# Both token families, per the bake-off checklist (one family is never enough).
CONTROL_RE = re.compile(r"<\|[A-Za-z_]+\|>|<start_of_turn>|<end_of_turn>|<bos>|<eos>|</s>")
COMMENTARY_RE = re.compile(
    r"^(here is|here's|sure[,!]|certainly|translation\s*:|english translation)",
    re.IGNORECASE,
)


def call(base_url: str, prompt: str) -> tuple[str, float]:
    payload = {
        "model": "local",
        "messages": [{"role": "user", "content": prompt}],
        "temperature": 0.2,
        "max_tokens": 2048,
        "stream": False,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    req = urllib.request.Request(
        f"{base_url.rstrip('/')}/v1/chat/completions",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=900) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    elapsed = time.time() - t0
    msg = (body.get("choices") or [{}])[0].get("message", {})
    content = msg.get("content") or ""
    # Harmony-style models may put text in a final channel
    if not content and isinstance(msg.get("reasoning_content"), str):
        content = msg["reasoning_content"]
    return content.strip(), elapsed


def digits_of(text: str) -> list[str]:
    return re.findall(r"\d+", text)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", required=True)
    ap.add_argument("--label", required=True)
    ap.add_argument("--langs", default="ja,zh")
    args = ap.parse_args()

    if not FIXTURE.exists():
        sys.exit(f"missing fixture: {FIXTURE}")
    fixtures = json.loads(FIXTURE.read_text(encoding="utf-8"))
    langs = [l.strip() for l in args.langs.split(",") if l.strip() in fixtures]
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    rows = []
    for lang in langs:
        for i, src in enumerate(fixtures[lang]["paragraphs"]):
            prompt = PROMPT.format(lang=LANG_NAME.get(lang, lang), text=src)
            try:
                out, elapsed = call(args.base_url, prompt)
                err = None
            except Exception as exc:                     # noqa: BLE001
                out, elapsed, err = "", 0.0, f"{exc.__class__.__name__}: {exc}"
            ctrl = CONTROL_RE.findall(out or "")
            commentary = bool(COMMENTARY_RE.match((out or "").lstrip()))
            src_digits, out_digits = digits_of(src), digits_of(out or "")
            ratio = (len(out) / len(src)) if src else 0
            row = {
                "task": "translation", "label": args.label, "lang": lang, "idx": i,
                "seconds": round(elapsed, 1),
                "error": err,
                "src_chars": len(src), "out_chars": len(out),
                "length_ratio": round(ratio, 2),
                "control_tokens": len(ctrl),
                "control_sample": ctrl[:3],
                "commentary_leak": commentary,
                "digits_src": len(src_digits), "digits_out": len(out_digits),
                "output": out,
                "source": src,
            }
            rows.append(row)
            status = "ERR" if err else ("CTRL!" if ctrl else ("COMMENT!" if commentary else "ok"))
            print(f"[{args.label}] {lang}#{i}: {status} {elapsed:.1f}s ratio={ratio:.2f} "
                  f"digits {len(src_digits)}->{len(out_digits)}", flush=True)

    out_file = OUT_DIR / "translate_results.jsonl"
    with out_file.open("a", encoding="utf-8") as fh:
        for r in rows:
            r["ts"] = time.strftime("%Y-%m-%d %H:%M:%S")
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")

    ok = [r for r in rows if not r["error"]]
    print(f"\n{args.label}: {len(ok)}/{len(rows)} passages translated, "
          f"control tokens {sum(r['control_tokens'] for r in ok)}, "
          f"commentary leaks {sum(1 for r in ok if r['commentary_leak'])}, "
          f"median {sorted(r['seconds'] for r in ok)[len(ok)//2] if ok else 0}s")
    print(f"appended to {out_file}")


if __name__ == "__main__":
    main()
