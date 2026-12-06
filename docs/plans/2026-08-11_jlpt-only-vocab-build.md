# JLPT-Only Vocabulary Dataset Build — Implementation Plan

> **For Hermes:** Execute task-by-task; keep every long run checkpointed (per-batch `state.json` resume) so an interrupted run never loses more than one batch.

**Goal:** Build a clean, JLPT-only vocabulary bank (N5→N1, ~8–10k words) for the Kanji Quiz app, using dictionary-grade sources for word/reading/meaning and the local LLM for app-specific fields (word-level chunking, clue, difficulty).

**Architecture:** Hybrid. 1) Acquire a curated JLPT word list (level per word). 2) Join each word against JMdict-derived dictionary JSON for reading + POS + English meanings. 3) Transform to the app schema, applying the already-settled rules (word-level chunks, de-numbered meanings). 4) Enrich with the local Qwen3-35B-A3B (`:8080`) in canary-checked batches. 5) Run the existing verification gates (deterministic phase-1 + LLM phase-2) on the final files.

**Tech Stack:** Python 3.12 (git-bash), local llama.cpp OpenAI-compatible API on `127.0.0.1:8080`, pipeline spec in **`tools/kanji-qa-pipeline.md`** (rebuild the scripts from there — the old `%TEMP%` copies were wiped by Windows at shutdown; never stage long runs in `%TEMP%` again).

---

## Current context (verified today)

- App data: 15 files `app/data/questionData_N{1-5}_{nouns,verbs,adjectives}.{js,txt}`, 7,225 entries, but **N1_nouns alone is 2,557 (inflated/junky)**; 222 duplicate words across levels; 59 readings containing kanji; 26 missing fields.
- Data format settled: `{word, meaning, level, category, difficulty, parts:[{kanji,reading}], clue}` with word-level chunking (adjacent kanji merge; kanji after okurigana starts a new chunk) and de-numbered `; `-joined meanings. Reusable logic: chunking + meaning normalization (applied, commit `8ebc6d6`), deterministic QA, and the canary LLM verification harness — **all specified in `tools/kanji-qa-pipeline.md`** (verbatim system prompt, batching/canary/resume design, known fixes to apply on rebuild).
- SRS is word-keyed (`kanji_srs_data`) — dataset changes never touch SRS keys; stats.html reads word keys only.
- Sources found:
  - `github.com/AnchorI/jlpt-kanji-dictionary` — JMdict-derived JSON: `dictionary_part_1..4.json`, entries `{kanji, reading, pos, glossary_en[], glossary_ru[], sequence}` (85,518 entries in part 1 alone). `dictionaries-tags.json` is a tag glossary only (NOT a word list). JMdict is CC-BY-SA — add attribution in README.
  - `github.com/elzup/jlpt-word-list` — N1–N5 word lists (CSV, includes a big "all" list; needs cleaning).
  - `github.com/Bluskyo/JLPT_Vocabulary` — tanos.co.uk-derived json/csv, alternative word list.
- Candidate total scale: N5 ≈ 800, N4 ≈ 1,500, N3 ≈ 3,750, N2 ≈ 6,000, N1 ≈ 10,000 (cumulative list sizes govern actual counts).

## Proposed approach

Fresh build from sources → transform → enrich → verify → emit, replacing the current 7,225 (JLPT-only means no non-JLPT extras). Keep `dataManager.js` CHUNK_NAMES and all frontend code untouched.

---

## Step-by-step plan

### Task 1: Acquire sources (download, hash, pin)

**Files:** `data/raw/` staging dir (gitignored) or `%LocalTemp%\kanji-verify\raw\`.

**Step 1:** Download both word-list repos (zip/tarball) and the 4 dictionary parts:
```bash
mkdir -p "C:\Users\fhani\AppData\Local\Temp\kanji-verify\raw"
curl -sL -o raw/jlpt-word-list.zip https://github.com/elzup/jlpt-word-list/archive/refs/heads/master.zip
curl -sL -o raw/jlpt-vocab-bluskyo.zip https://github.com/Bluskyo/JLPT_Vocabulary/archive/refs/heads/master.zip
curl -sL -o raw/dict_p1.json https://raw.githubusercontent.com/AnchorI/jlpt-kanji-dictionary/main/dictionary_part_1.json
# ... p2, p3, p4
```
**Step 2:** Record SHA-256 hashes and the fetch date in `raw/SOURCES.md` (reproducibility + CC-BY-SA attribution).

**Step 3:** Inspect each word-list format (`python -c ...`), pick the one with (word, reading, level) columns; note the other as fallback. **Exit criteria:** both lists parsed, columns identified.

### Task 2: Build canonical JLPT word list

**Objective:** one word per entry, lowest JLPT level wins (a word listed in N3 and N5 → N5).

**Files:** `raw/wordlist_clean.jsonl` `{word, reading, level}`.

**Step 1:** Parse chosen list; normalize readings (prefer the list's reading; strip variants).
**Step 2:** Dedupe by word → keep lowest level; report words with conflicting readings across levels (resolve: dictionary primary reading wins; log rest).
**Step 3:** Cross-check against the second list — words missing from both are dropped; union taken.
**Step 4:** QA: expected totals per level (N5 ~800 … N1 ~10k); flag levels wildly off the expected scale.
**Exit criteria:** clean list with levels; no duplicate words; per-level counts printed.

### Task 3: Join against dictionary (readings, meanings, POS)

**Objective:** enrich each word with JMdict-grade reading, English meanings, POS.

**Files:** `raw/dictionary_index.jsonl` (built once from the 4 parts, keyed by kanji form).

**Step 1:** Build an index: for each dict entry, map `kanji → {reading, pos, glossary_en}` (keep all senses; primary = first).
**Step 2:** For each list word, look up by exact kanji form; fallback: match by reading alone when the kanji form differs (kana-only entries).
**Step 3:** Map POS → category: `n → noun`, `v* → verb`, `adj-i/adj-na → adjective`. Ambiguous or missing → `noun` default, flagged for the LLM pass.
**Step 4:** Meaning = `glossary_en` joined/cleaned with the existing `normalize_meaning` rules (strip sense numbers, `; `-join, drop lone digits).
**Exit criteria:** every word has reading + meaning + category; unresolved words listed (target < 1%).

### Task 4: Deterministic QA on the joined bank

**Files:** reuse `phase1_check.py` logic against the new bank (not the app files yet).

Checks: duplicate words; reading charset (pure kana); parts placeholder sanity; meaning non-empty; category ∈ {noun, verb, adjective}; level ∈ {N1..N5}.
**Exit criteria:** zero hard errors; issues list saved for the enrichment pass to also fix (e.g. flagged reading mismatches).

### Task 5: LLM enrichment — chunks, clue, difficulty (long run, checkpointed)

**Objective:** generate the app-specific fields for ~8–10k words with the local Qwen model.

**Files:** `enrich.py` (clone of `phase2_verify.py` harness: batches of 200, temperature 0, thinking off, canaries 2/batch, `state.json` resume, append-only output).

**Step 1:** Build the enrichment prompt: input compact entries `{i,w,r,p_guess,l,c}`; output per word: chunk boundaries (word-level rule), clue code (ON/KUN/MIX/IRREG), difficulty (easy/medium/hard); strict JSON.
**Step 2:** Run in background: `python enrich.py all` → ~50 batches × ~4 min ≈ **3–3.5 h**. Checkpoint after every batch (`state.json`); a shutdown loses ≤ 1 batch.
**Step 3:** Apply enrichments deterministically (chunks must re-join to the word; reading concat must be byte-identical).
**Exit criteria:** all batches OK (canaries 2/2), 0 chunks violating join/reading invariants.

### Task 6: Verification gate on final data

**Files:** `phase1_check.py` (against app files), `phase2_verify.py` full canary pass (reuses prompt from earlier session; ~1 batch/4 min).

**Step 1:** Deterministic pass on the emitted js files → zero structural errors.
**Step 2:** Full LLM verification pass (canary-batched) → report of flagged entries (advisory; clue/level calls are debatable by nature).
**Exit criteria:** phase-1 zero errors; LLM flag rate in line with the earlier N1 run (~25%) or better; every flagged entry reviewed before commit.

### Task 7: Emit app files + merge policy

**Files:** write `app/data/questionData_N{1-5}_{nouns,verbs,adjectives}.js` + identical `.txt` (same format as now; `dataManager.js` untouched).

**Step 1:** Group clean bank by (level, category) → 15 files; serialize with the current indented JSON style + `window.questionData_<chunk> = [...]`.
**Step 2:** Merge policy decision (explicit): replace the current 7,225 entirely (JLPT-only). No legacy entries carried over unless missing from the new build (log those for review).
**Step 3:** Regenerate `entries.jsonl` (verification pipeline input) + commit.

### Task 8: End-to-end smoke test

**Step 1:** `python -m http.server 8765`; open `app/customsets.html` in Edge; create a set with one word per level; run Reading quiz + Meaning quiz; verify chunked feedback (落ち/着き style) and meaning matching.
**Step 2:** Check stats page still renders (SRS word keys unchanged).
**Exit criteria:** both quiz modes score correct answers; custom set flow works; stats page clean.

---

## Files likely to change

- `app/data/questionData_*.js` + `*.txt` (15 + 15) — replaced content
- `README.md` — JMdict/CC-BY-SA attribution note
- (unchanged) `app/dataManager.js`, all HTML/JS frontend, SRS logic

## Tests / validation

- Deterministic phase-1: 0 errors on final files
- LLM phase-2 canary pass: 2/2 canaries per batch; full coverage (checked == batch size)
- Invariants: parts join == word; reading concat byte-identical before/after enrichment
- Edge E2E: reading + meaning quiz, custom set, stats page

## Risks, tradeoffs, open questions

1. **Word-list quality** (elzup "all" list is 505k — noisy): canonical list choice is Task 2's first decision; cross-check with Bluskyo/tanos.
2. **Reading selection**: a word with multiple readings (一人 = ひとり/いちにん) — pick dictionary primary; quiz accepts only the stored reading (documented limitation; LLM pass can flag ambiguous ones).
3. **Category ambiguity** (勉強 noun vs suru-verb): default noun; LLM flags.
4. **N1 scale**: real N1 vocabulary ≈ 3.5–4k words; the current 2,557 N1 *nouns* is a symptom of junk generation — new build must be visibly smaller/cleaner.
5. **License**: JMdict data is CC-BY-SA — attribution in README; dataset stays in this repo.
6. **Runtime**: enrichment + verification ≈ 6–7 h total on this machine; both are checkpoint-resumable, safe across shutdowns/reboots (≤ 1 batch ≈ 4 min loss).
