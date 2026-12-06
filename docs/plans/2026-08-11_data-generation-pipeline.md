# Data Generation Pipeline (local LLM) — Implementation Plan

> **For Hermes:** Build this as repo-owned scripts under `tools/gen/`; never stage long runs in `%TEMP%` (it was wiped mid-project once and took the scripts AND ~700 findings with it).

**Goal:** Generate the complete app dataset (word, meaning, level, category, word-level `parts`, difficulty, clue) for every target word with the local model, with generation → verification → repair → freeze gates, so bad data cannot reach `app/data/`.

**Architecture:** Three-phase pipeline over a canonical word list: **(2) batched generation → (3) free deterministic validation → (4) batched LLM verification (canary-gated) → (5) targeted repair of only flagged entries → (6) freeze + emit app files.** Every stage is resumable via an append-only JSONL + `state.json`, because a 10k-word run is ~20 hours of wall clock on this machine.

**Tech stack:** Python 3 (git-bash), llama.cpp OpenAI-compatible endpoint `http://127.0.0.1:8080` (Qwen3.6-35B-A3B Q4_K_M, RTX 4060 → ~19 tok/s decode, fast prompt eval), existing QA harness spec in `tools/kanji-qa-pipeline.md`.

---

## Current context and hard lessons (measured this session)

The existing 7,225 entries are the control group — they were produced by generation without strong gates, and this is what came out:

| Defect in current data | Count | Cause |
|---|---|---|
| Duplicate words across levels (人 in N1 *and* N5) | 222 | no cross-file dedupe |
| Readings containing kanji (`かなた此かた`, `其れで`) | 59 | model wrote the reading from the spelling |
| Missing/empty fields | 26 | no schema gate |
| Numbered meanings (`"1. influence; 2. potent"`) | 98 | prompt had no output contract |
| Inflated/junk N1 (2,557 N1 "nouns" vs ~3.5k real N1 vocab) | — | level assignment left to the model |
| Clue misclassifications (切ない=ON but せつ is onyomi + ない kunyomi → MIX) | ~20% of flags | no on/kun rules in prompt |

Operational lessons already paid for (do not relearn these):
1. **`enable_thinking: false` is mandatory** — otherwise Qwen3 burns the whole `max_tokens` budget on reasoning and returns empty content.
2. **Prompt-tuning trap:** constraining the model to "≤12 words" of explanation made it hallucinate (it claimed 名=な is onyomi). Verbose one-sentence verdicts are the *reasoning*; do not compress them.
3. **Batching, not per-word.** Batches of 200 entries verified with 2 canaries: canaries caught 2/2 in every completed batch. Per-word requests would be ~15× slower for identical coverage (math below).
4. **~15% of 200-entry batches fail JSON parsing.** Retry 3×, then **split the batch in half** (100) — smaller outputs parse reliably.
5. **Parse with a balanced-brace scanner**, not a greedy `\{.*\}` regex; log raw failures.
6. **`checked` counts from the model are unreliable** (100/101/199 for a 202 batch). Gate on canaries only.
7. **SRS is word-keyed.** Word spellings are effectively permanent keys — regenerating data must not alter them, or SRS history orphans.

## Sourcing strategies (pick one before Stage 2)

| | A. Dictionary-seeded hybrid *(recommended)* | B. Pure generation (as proposed) |
|---|---|---|
| word + reading + meaning | from JMdict-derived data (human-curated) | model writes all three |
| model generates | `parts` chunking, `clue`, `difficulty`, `level`, `category` | everything |
| Reading-error risk | ~0 (readings are dictionary data) | the current data proves this fails (59 broken readings) |
| Meaning quality | dictionary-grade | fluent but drifts; numbered/truncated senses observed |
| Cost | ~40% of B (smaller outputs) | full |
| Evidence | this is what JMdict is for | 7,225 entries of counter-examples |

**Recommendation: A.** Generation is only genuinely needed for the app-specific fields; readings and meanings have authoritative sources. B remains viable but must run the full gate stack, and I would expect a 15-25% flag rate (i.e. an extra repair cycle on ~2k entries).

---

## The cost model that decides the design (be honest about this)

Generation output per entry ≈ 120 tokens (word, reading, meaning, 1-4 `parts`, clue, difficulty, level, category). At ~19 tok/s decode:

| Approach | Calls for 10,000 words | Wall clock |
|---|---|---|
| **Per word** (generate, then verify, then next — as proposed) | 10,000 gen + 10,000 verify = **20,000 calls** × ~2-4 min | **~600-1,300 hours (weeks)** |
| **Batched 40 words/call** | 250 gen + 50 verify = **300 calls** × ~4.5 min | **~22 hours** |
| **Batched + repair-only-flagged (~12%)** | 300 + ~30 repair | ~24 hours |
| **Dictionary-seeded (A): 40 words/call, smaller outputs** | 250 + 50 | **~14-16 hours** |

The per-word loop is not slower because of overhead — it is slower because each call pays the same prompt processing and pays the model's full attention cost for one item's worth of output. **Batching is not an optimization here, it is the difference between feasible and not.**

---

## Pipeline stages (each independently resumable)

### Stage 1 — Canonical word list
**Files:** `tools/gen/out/wordlist.jsonl` (`{word, reading, level, source}`), built by `tools/gen/build_wordlist.py`.
- Sources (verified available): `github.com/elzup/jlpt-word-list` (N1-N5 CSVs), `github.com/Bluskyo/JLPT_Vocabulary` (tanlos-derived), `github.com/AnchorI/jlpt-kanji-dictionary` (JMdict-derived `{kanji, reading, pos, glossary_en}`; cache already at `C:\tmp\jlpt_dict_p1.json`).
- Dedupe by word → **lowest JLPT level wins**; report cross-level reading conflicts.
- Sanity totals: N5 ≈ 800, N4 ≈ 1,500, N3 ≈ 3,750, N2 ≈ 6,000, N1 ≈ 10,000 cumulative.
- **Gate:** no duplicate words; per-level counts within ±25% of expectation; every word has a reading.

### Stage 2 — Generation (batched)
**Files:** `tools/gen/generate.py` → append-only `out/generated.jsonl`, `out/gen_state.json`.
- Input: 40 words + their source reading/meaning (strategy A) or bare words (strategy B).
- Output contract (strict JSON, one object per word):
  `{"word","meaning","level","category","difficulty","clue","parts":[{"kanji","reading"}]}`
- Settings (proven): `temperature: 0`, `max_tokens: 6144`, `response_format: {"type":"json_object"}`, `chat_template_kwargs: {"enable_thinking": false}`.
- Prompt must state: `parts` are **word-level chunks** (adjacent kanji merge; a kanji after okurigana starts a new chunk), the clue codes and their exact meanings (ON/KUN/MIX/IRREG with on/kun examples — this measurably reduced clue errors), pure-kana words are one part, and **"".join(part.kanji) == word"** as a hard rule.
- Resume: skip words already present in `generated.jsonl`; flush per batch; retry 3× then halve the batch.
- Log throughput per batch (tokens/s, s/word) so the first 200 words give a real ETA.

### Stage 3 — Deterministic validation (free, no LLM)
**Files:** `tools/gen/validate.py` (adapt the check list in `tools/kanji-qa-pipeline.md`).
Checks: required fields; `"".join(parts.kanji) == word`; joined reading is pure kana (`^[\u3040-\u30ff\u30fc\u30fb・ゝゞ々]+$`); `difficulty ∈ {easy,medium,hard}`; `category ∈ {noun,verb,adjective}`; level == word-list level; meaning non-empty, no `^\d+[.)]` sense numbers, no lone trailing digits; duplicate words across the whole set.
**Gate:** this must be 0 hard errors *before* spending LLM time — most generation defects die here for free.

### Stage 4 — LLM verification (batched, canary-gated)
**Files:** `tools/gen/verify.py` → `out/issues.jsonl`, `out/verify_state.json`.
- 200 entries + **2 canaries** per call (canary 1: 毎朝 read `まいちょう`; canary 2: 問題 meaning "a type of flower"). If both are not flagged, the batch verdict is untrustworthy → re-run.
- Verbatim prompt is in `tools/kanji-qa-pipeline.md` §3 (it includes the on/kun/gikun rules that fixed the hallucination problem). Do not shorten it.
- Verifies: reading correctness per part, meaning accuracy, clue classification, level plausibility, category, difficulty sanity. Reading variants (毎月 まいつき/まいげつ) must NOT be flagged.
- Repair triggers on: `reading`, `meaning`, `parts` issues **plus** `clue`/`level`/`category` issues after review (clue calls are advisory — ~20% are debatable).
- **Gate:** canaries 2/2 in every batch; `checked` logged but not gated.

### Stage 5 — Repair (only flagged entries)
**Files:** `tools/gen/repair.py`.
- Small batches (5-10 entries) with the specific issue text fed back: "this entry was rejected because X — return the corrected entry".
- Cap: 2 repair rounds; anything still failing goes to `out/needs_human.jsonl` rather than looping.
- Re-run Stage 3 + Stage 4 on repaired entries only.

### Stage 6 — Freeze + emit
**Files:** `tools/gen/emit.py` → `app/data/questionData_N{1-5}_{nouns,verbs,adjectives}.{js,txt}` (same format as now, so `dataManager.js` is untouched) + `out/dataset.v1.jsonl` as the frozen source of truth.
- **Stable word strings** (SRS keys depend on them) — never re-spell a word between versions.
- **Kana-only words are excluded from the emitted dataset** (user decision, confirmed). The app is strictly kanji-centric: the shipped 7,225 entries contain zero kana-only words, and such a card would show no kanji at all. `wordlist.jsonl` keeps them flagged `kana_only: true` for completeness, but emit drops every entry with `kana_only == true` (~1,024 of 7,314).
- Emit only after: Stage 3 = 0 errors, Stage 4 flag rate ≤ agreed threshold, and a **2% random human spot-check** passes.
- Commit with the dataset hash in the message; keep the raw JSONL in the repo so future changes never require re-generation.

---

## Step-by-step tasks

### Task 1: Pilot (de-risk before committing hours) — **do this first**
**Objective:** measure real throughput and defect rate on 200 words before running 10,000.
1. Build Stage 1 for N5 only (`tools/gen/build_wordlist.py --level N5`).
2. Run Stage 2 on 200 N5 words with `--limit 200`; record s/word and tokens/s.
3. Run Stage 3 → count deterministic defects.
4. Run Stage 4 → count LLM flags; confirm canaries 2/2.
5. **Report:** extrapolated total wall clock for 10k, defect rate, repair volume. **Decision point:** proceed / switch strategy A↔B / adjust batch size.
**Exit criteria:** a written ETA table backed by measured numbers, not estimates.

### Task 2: Full Stage 1 word list (all levels)
Dedupe, lowest-level-wins, cross-check both sources, emit `wordlist.jsonl` + per-level counts.

### Task 3: Generation run (batched, background, checkpointed)
`python tools/gen/generate.py --all` in a tracked background process; poll progress; expect ~250 calls. If the machine reboots, resume is one command (state file).
**Gate:** `generated.jsonl` covers 100% of the word list.

### Task 4: Validation + verification runs
`validate.py` → fix/flag → `verify.py` (50 calls) → issues report grouped by type and file.

### Task 5: Repair round(s) and final gates
Repair flagged entries (≤2 rounds), re-validate, human spot-check 2% (say 100-200 entries by eye), then freeze.

### Task 6: Emit, commit, smoke test
Emit the 15 js+txt pairs, run the app in Edge (reading quiz, meaning quiz, flashcards both directions, custom set), verify stats/SRS still keyed correctly, commit with the dataset hash.

---

## Robustness requirements (non-negotiable)

1. **Resumable everything:** append-only JSONL + `state.json` per stage; a crash/reboot loses ≤1 batch.
2. **Durable location:** scripts in `tools/gen/`, outputs in `tools/gen/out/` (repo). Never `%TEMP%`.
3. **Canary gate on every LLM verification batch** — a model that says "all fine" must be detectable.
4. **Retry ladder:** 3 retries → halve the batch → mark failed and continue; failed batches get an explicit re-run pass (a `--retry-failed` mode, which the previous harness lacked).
5. **Idempotency:** regenerating a word must overwrite its record, not append a second one.
6. **Size caps:** keep each call under ~16k prompt tokens to stay inside the 65k context with headroom.
7. **Progress + ETA logging** every batch: `batch k/n | s/word | ETA | flags | canaries`.
8. **No silent partial success:** every stage prints counts and refuses to advance if coverage < 100%.

## Risks and open questions

1. **Self-verification bias** — the same model checking its own output will confirm its own errors. Mitigations built in: blind verification (the verifier sees the entry as data, never the generator's reasoning), canaries, deterministic cross-checks, and dictionary-seeded readings (strategy A) which removes the highest-risk field from generation entirely. Worth knowing: this is exactly why the current 59 broken readings exist.
2. **The 22-hour run is a real commitment** — it must be started when the machine can stay awake; the plan makes it resumable rather than fast.
3. **Level assignment** — JLPT level for a word is community-curated, not official; prefer the source list's level over the model's opinion, and use the model only for missing words.
4. **Meaning length/style** — dictionary glosses are terse; generated meanings are wordy. Both work with the meaning quiz (which splits on `;`), but mixing sources in one dataset will look inconsistent. Pick one primary source per field.
5. **Which scale?** JLPT-only (~8-10k words, ~22h) vs full JMdict (~190k words, ~17 days batched — not viable on this hardware). Recommend JLPT-only; expand later from the same pipeline.
6. **Model choice** — Qwen3.6-35B-A3B at 19 tok/s is the bottleneck; a smaller Q4 model (e.g. a 7-14B) would roughly triple throughput at some quality cost. The pilot should measure whether quality holds, since throughput is the binding constraint.
