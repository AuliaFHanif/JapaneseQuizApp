# Kanji Quiz — Data QA Pipeline (reference)

**Why this file exists:** the working scripts lived in `%TEMP%\kanji-verify\`, which Windows wiped at shutdown — taking the scripts AND ~25 batches of LLM verification findings with them. Everything needed to rebuild the pipeline faithfully is recorded here. **Rule: pipeline scripts and their outputs belong in the repo (or another durable path), never in `%TEMP%`, for any run longer than a few minutes.**

---

## 1. Rebuild inventory (what the pipeline consists of)

| Script | Role | Output |
|---|---|---|
| `qa_extract_check.py` | Parse the 15 `app/data/questionData_*.js`, run deterministic checks, emit normalized entries for the LLM pass | `entries.jsonl`, `problems.json` |
| `qa_llm_verify.py` | Batched canary-verified LLM audit of every entry via local llama.cpp | `issues.jsonl`, `state.json` (resume), `parse_error.log` |
| `qa_report.py` | Join issues + problems into one review report | `kanji-verify-report.md` |
| `resegment.py` | Word-level part chunking + meaning normalization (already applied to the repo in commit `8ebc6d6`) | rewrites the 15 `.js`/`.txt` pairs |

Recommended durable home: `tools/qa/` in this repo, outputs to `tools/qa/out/` (gitignored).

## 2. Deterministic checks (phase 1) — exact list

Per entry: required fields (`word, meaning, level, category, difficulty, clue, parts`) present/non-empty; `level`/`category` match the filename (filename category is **plural**, in-file category **singular**: `adjectives → adjective`); `difficulty ∈ {easy,medium,hard}`; `parts` non-empty with `kanji`+`reading` on each; **`"".join(part.kanji) == word`**; joined reading is pure kana (`^[\u3040-\u30ff\u30fc\u30fb・ゝゞ々]+$` — 々 inside a reading is an error); duplicate words across the whole bank; clue length ≥ 2. Output severity: `error`/`info`.

Baseline recorded before the chunking work (still valid for the pre-rebuild data): **7,225 entries, 307 problems — 222 duplicate words, 59 readings containing kanji, 26 missing fields.**

## 3. LLM verification (phase 2) — exact configuration

- Endpoint `http://127.0.0.1:8080/v1/chat/completions`; model `Qwen3.6-35B-A3B-...-Q4_K_M.gguf` (llama.cpp, RTX 4060 → ~19 tok/s decode, fast prompt eval).
- **`chat_template_kwargs: {"enable_thinking": false}`** — without it the model burns the whole `max_tokens` budget on reasoning and returns empty content.
- `temperature: 0`, `max_tokens: 8192`, `response_format: {"type": "json_object"}` (works on this server), `stream: false`.
- **Batching: 200 entries + 2 canaries per call.** Canaries = deliberately wrong entries with negative indices (`-1`: 毎朝 read `まいちょう`; `-2`: 問題 meaning `a type of flower`). If both aren't flagged, the batch verdict is untrustworthy.
- **Resume:** append `state.json` per batch (`done`/`failed`/`suspect`); `issues.jsonl` is append-only, written only after a batch fully parses. Killing mid-batch loses ≤1 batch (~3-4 min).
- Compact entry format sent to the model:
  `{"i":index,"w":word,"m":meaning,"r":reading,"p":[[kanji,reading],...],"l":level,"c":category,"d":difficulty,"cl":clueCode}`
  Clue codes: `ON`=Onyomi, `KUN`=Kunyomi, `MIX`=Mixed (Jūbako/Yutō), `IRREG`=Special/Irregular (ateji/gikun).
- Expected reply: `{"checked": <int>, "issues": [{"index": n, "issues": ["short factual description", ...]}]}`.

### System prompt (verbatim — quality critical)

```
You are a meticulous Japanese vocabulary QA auditor for a kanji quiz app. The user sends a JSON array of entries:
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
Respond with ONLY a JSON object: {"checked": <int equal to number of entries in the input>, "issues": [{"index": <int>, "issues": ["short description", ...]}, ...]}
```

### Prompt-tuning lessons (hard-won)

1. **Never constrain issue text to "≤12 words"** — that made the model hallucinate (it claimed 名=な is onyomi, 切=せつ is kunyomi, and flagged correct entries). The verbosity IS the reasoning; let it write one sentence per issue.
2. Adding the explicit onyomi/kunyomi/gikun examples above measurably improved precision.
3. The model sometimes lists entries it then concludes are fine ("Clue 'IRREG' is correct") — filter those at report time with `/is correct|acceptable/`.
4. Truncated responses happen: parse with a balanced-brace scanner (not a greedy `\{.*\}` regex) and log raw content to `parse_error.log` on failure.

### Known issues to fix on rebuild

- **`checked` is unreliable**: the model reports 100/101/199 for a 202-entry batch. Do NOT gate on `checked == batch size`; gate on **canaries 2/2** only (which passed in every observed batch) and log the reported `checked` for information.
- **~15% of batches fail JSON parsing** ("unbalanced braces", "Expecting ',' delimiter") even after 1 retry. Rebuild should: retry up to 3×, then re-run the batch **split in half** (100 entries) — smaller outputs parse far more reliably.
- Batches that fail must land in `state.json.failed` and be re-run explicitly at the end (a `--retry-failed` mode).

---

# Generation pipeline (`tools/gen/`) — measured 2026-09

The sections below describe the **new** seed-and-generate pipeline that builds the dataset from scratch (`build_wordlist.py` → `generate.py` → `validate.py` → verify → repair → emit) and supersede the estimates that used to sit in this file.

## 4. Measured throughput + the GPU fix

The AllInOneDevStack llama.cpp is **CPU-only** (no `ggml-cuda.dll` in `C:\ProgramData\AllInOneDevStack\LlamaCpp\`), so it ran a dense 9B at 8.9 tok/s decode / 54 tok/s prompt eval on the Ryzen 5 7600 (6c/12t) — while the RTX 4060 sat idle. Note the inversion: on CPU a **MoE** model beats a dense one (the 35B-A3B did ~19 tok/s because only ~3B params are active per token), but on GPU the dense 9B wins because it fits in 8 GB VRAM and the 35B never will.

Installing the official CUDA build fixes it — `llama-b11000-bin-win-cuda-12.4-x64.zip` + `cudart-llama-bin-win-cuda-12.4-x64.zip` from release **b11000**, extracted together into one folder (`C:\Users\fhani\llama-cuda`). The zips extract flat, and `ggml-cuda.dll` + `cudart64_12.dll` + `cublas64_12.dll` must sit next to `llama-server.exe`:

| config | prompt eval | decode | generation rate |
|---|---|---|---|
| CPU build, 9B Q4 (8 threads) | 54 tok/s | 8.9 tok/s | 14.2 words/min |
| **CUDA build, 9B Q4, `-ngl 99`** | **1,435 tok/s** | **42.7 tok/s** | **112 words/min** |

Launch (fits the 8 GB RTX 4060 — keep the KV cache small):
```bash
llama-server.exe -m <model.gguf> --host 127.0.0.1 --port 8080 -c 8192 --parallel 1 -ngl 99 -t 6
```
`--parallel 1 -c 8192` instead of the default 4 slots × 32k keeps the KV cache off the VRAM budget. Verify with `nvidia-smi` (expect ~6.3 GB used, GPU ~98%) and by grepping the server log for `eval time`.

## 5. Generation prompt: the one wording that works

The model only picks the **split points**, the clue and the difficulty — never readings. Readings are distributed from the seeded whole-word reading by `distribute_reading()` and rejected when the kana don't line up, so the old data's 59 kanji-in-reading errors cannot occur.

**Prompt lesson (costly, do not relearn):** describing kana-only parts (お, ばい, にせ) as *"NEUTRAL"* made the model answer `MIX` for almost everything — 13/24 MIX, **42% clue accuracy**, and it broke even the examples given (お袋 → MIX though 袋=ふくろ is kunyomi). What works enumerates the three cases *with kanji examples* plus an explicit ignore rule:

```
- "ON"  = every kanji-containing part is read with onyomi: 問題, 一切, ばい菌 (菌 きん)
- "KUN" = every kanji-containing part is read with kunyomi: お袋 (袋 ふくろ), 一息 (ひと, いき), つかの間 (間 ま)
- "MIX" = the kanji-containing parts DISAGREE: いい加減 (加減 かげん onyomi), 切ない (せつ + ない)
- kana-only parts (お, ばい, にせ, いい) have no onyomi/kunyomi -- ignore them completely
```

Result on the same 24 words: **22/24 = 92%**, spread 11 ON / 11 KUN / 2 MIX (was 10/1/13). Residual errors observed: お産 (さん onyomi) called KUN; 一変 (いっ+へん) called MIX despite being named as an ON example. Treat clue as advisory: verify + spot-check, never auto-trust.

**Rule: any prompt edit must be re-measured on a fixed sample before a full run.** Both this and the earlier "≤12 words" hallucination regression came from "improving" wording without re-measuring it.

## 6. Structural validation of model splits (free, catches junk)

`validate_chunks()` rejects a proposed split unless all of these hold — anything rejected falls back to the deterministic chunker over the same validated reading:

- chunks rebuild the word exactly;
- adjacent kanji merged into one chunk (問題, not 問|題) — the onyomi-compound rule;
- no kanji after okurigana *inside* a chunk (落ち着 is illegal; it must split 落ち|着き);
- only the first chunk may begin with kana (お茶), never a later one;
- each chunk's leading/trailing kana must actually appear in its assigned reading slice.

Verified against 10 known-good repo cases (落ち着き → 落ち(おち)+着き(つき), 取り引き, 待ち遠しい, お茶, お蔭, 大人, 世界中 …) and 8 adversarial bad splits, all rejected.

### The 9B is not a competent verifier (measured) — never auto-apply its flags

Full audit of 6,373 entries with Qwen3.5-9B: **1,385 flagged (24.7%)**, canary gate only 139/158 batches. Inspecting the flags shows the list is dominated by false positives:

- 38 reading-correction claims: **14 propose a reading byte-identical to the data** (differing only by katakana vs hiragana) — 目録 もくろく → もくろく, 真下 ました → ました, 真っ二つ まっぷたつ → まっぷたつ. Of the other 22, sampled verdicts are mostly wrong: お手上げ おてあげ → "おてだげ" (nonsense), 拝む おがむ → "うけたまわる" (that is 承る, a different word), 小切手 こぎって → "コギテ", 垢 あか → "け".
- It asserts onyomi/kunyomi backwards — "Reading あか is onyomi", "Reading うずめる is onyomi" (both are kunyomi) — and emits mutually contradictory clue claims across batches ("kunyomi, not onyomi" 42× alongside "onyomi but clue is KUN" 18×).
- It flags valid alternates the prompt explicitly says to accept (埋める うずめる/うめる, 増し まし/ます, 故郷 ふるさと/こきょう).

What it *did* usefully produce: the **category** complaints exposed a genuine systematic seeding bug (suru-nouns tagged `n,vs` classified as verbs — 1,190 words reclassified), and the reading-risk cross-check narrowed 258 dictionary/CSV disagreements to 102 worth reviewing.

**Rules.** Treat LLM flags as a review queue, never as automatic fixes. Keep the deterministic gates (schema, invariants, source agreement) as the correctness gate. A flag is only actionable when a deterministic check backs it (POS tags, two sources disagreeing) — "the model disagrees" is not evidence. Re-verify flags with the strongest model available (the 35B-A3B, on which the audit prompt was tuned) before spending human review on them.

---

## 7. Results from the old run (before the wipe)

- Batches 0–24 attempted: **canaries 2/2 in every completed batch**; ~700 issue lines collected (file lost with the wipe).
- Flag rate ≈ 20–25% on the junkier N1 files (e.g. batch 0: 52/200) — consistent with the deterministic findings (222 duplicates, 59 broken readings).
- Sample verified findings (real errors, since re-derivable): 若し read `わかし` (should be `もし`), 明くる read `あかくる` (should be `あくる`), 長 meaning "chief; head" paired with reading なが, 可愛がる categorized as adjective (it's a verb), 切ない clue `ON` (せつ is onyomi + ない is kunyomi → `MIX`).
- Clue classifications (ON/KUN/MIX/IRREG) are frequently debatable — treat those flags as advisory, not automatic fixes.

## 8. Chunking + meaning rules (already applied, commit `8ebc6d6`)

- **Chunk = adjacent-kanji run + attached kana.** Adjacent kanji merge (問題, 世界, 世界中 → one part); a kanji after a chunk ending in kana starts a new part (落ち|着き, 取り|引き); prefix kana attaches forward (お茶, お蔭); 々/ヶ attach backward; multi-char atomic parts (e.g. whole-word readings like 彼方) kept as-is.
- **Invariants that must hold:** `"".join(part.kanji) == word` and the joined reading is **byte-identical** before/after re-chunking.
- **Meaning normalization:** strip sense-number prefixes (`1.`, `(2)`, `2)`, `①`), drop lone-number senses, collapse double spaces, re-join senses with `"; "`. Rationale: `quiz-meaning.html` splits meanings on `[,;]` for matching, so a `"1. "` prefix made those senses unanswerable.
- Verified in Edge: chunked feedback renders as `✅ 落ち (おち) / ✅ 着き (つき)`; `+meaning` mode accepts "calm" against "calm; composure".

## 9. SRS facts (do not break these)

- Store: `kanji_srs_data` in localStorage, **keyed by full word** → `{level, meaning, correctCount, wrongCount, lastAttempt}`.
- `recordAttempt(word, level, meaning, isCorrect)` is the only writer; `stats.html` reads word keys (`total >= 10 && acc >= 0.8` ⇒ remembered).
- **Custom-set practice must never write to SRS** and must not append to `kanji_session_logs`.
- `quiz.html` weighting was fixed in commit `8ebc6d6` to look up `tracker.data[wordObj.word]` (it previously looked up `part.kanji`, which never matched word keys → reading-quiz SRS adaptation was dead). `quiz-meaning.html` was already correct.
