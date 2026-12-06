# Flashcard Quiz Mode — Implementation Plan

**Goal:** Add a self-graded flashcard mode (flip → reveal → "Missed / Got it") covering word→reading+meaning and meaning→word directions, working with levels, custom sets, and the existing word-keyed SRS.

**Architecture:** New standalone page `app/flashcards.html` (no build step) that mirrors the existing quiz pages' boot pattern: `dataManager` for chunks, `customSetManager` for custom sets, `KanjiTracker` (`kanji_srs_data`) for SRS — but replaces typed input with a reveal + self-grade loop. Reuses the sepia design tokens so it looks native.

**Tech Stack:** Plain HTML/CSS/JS (ES6 IIFE), localStorage, no dependencies — same as `quiz.html`/`quiz-meaning.html`.

---

## Current context (verified in this repo)

- **Session boot pattern** (in both `app/quiz.html` and `app/quiz-meaning.html`): parse URL params → `isCustomMode = !!urlParams.get('customSet')` → custom mode loads `dataManager.loadAllQuestionData()`, else `loadQuestionDataByLevel(level)` → build `sessionDeck` (custom: exact set words; normal: category/difficulty filter + weighted SRS pick) → `loadNewWord()` loop → `finishQuiz()` summary.
- **SRS**: `KanjiTracker.recordAttempt(word, level, meaning, isCorrect)` writes `kanji_srs_data[word] = {level, meaning, correctCount, wrongCount, lastAttempt}`. Word-keyed. `stats.html` treats `total >= 10 && acc >= 0.8` as "remembered". Custom-set practice must NOT write (existing convention).
- **Anti-cheat log**: non-custom sessions append to `kanji_session_logs` with `{level, date, questions:[{word, answer}]}`.
- **Reveal data available per entry**: `word`, `meaning`, `level`, `category`, `difficulty`, `clue`, and `parts:[{kanji,reading}]` — full reading = `parts.map(p => p.reading).join('')`; word-level chunk breakdown comes free from `parts`.
- **Entry points that will need a line each:** `index.html` (mode selector), `app/customsets.html` (per-set practice buttons), optional `app/worddetail.html`.
- Design tokens to copy: `--bg-sepia #f9f6f0`, `--text-sepia #4a3f35`, `--text-light #8c7e71`, `--border-sepia #dcd3c6`, `--accent #b25d38`, `--success #5b7a5b`, `--font-jp` mincho stack, `--font-system` Apple stack.

---

## Step-by-step plan

### Task 1: Page skeleton + styles

**Files:** Create `app/flashcards.html`.

**Step 1:** Copy the head/style block from `app/quiz.html` (tokens, `.btn`, header, score board) and add flashcard-specific classes:
```css
.card-stage { perspective: 1200px; }
.flashcard { min-height: 320px; display:flex; align-items:center; justify-content:center;
             background: rgba(0,0,0,0.02); border:1px solid var(--border-sepia);
             border-radius: 14px; cursor: pointer; }
.flashcard .front-word { font-family: var(--font-jp); font-size: 5rem; }
.flashcard .front-meaning { font-size: 1.4rem; }
.reveal-block { text-align:left; width:100%; padding: 24px; }
.grade-row { display:flex; gap:12px; margin-top:24px; }
.grade-row .btn { flex:1; padding:16px; }
.answer-parts { display:flex; flex-wrap:wrap; gap:8px; }
.answer-parts .part { border:1px solid var(--border-sepia); border-radius:8px; padding:6px 10px; }
```
**Step 2:** Body markup: header (back link `←`, `#page-title`, score board `#known` / `#total-questions`), `#customSetBanner` (hidden), `#card-stage`, `#grade-row` (hidden until reveal), `#feedback`, footer links.
**Step 3:** Open it in Edge from `http://127.0.0.1:8765/app/flashcards.html` → expect the static shell, no console errors.

### Task 2: Boot + deck building

**Files:** Modify `app/flashcards.html` (script block).

**Step 1:** Copy the boot block from `app/quiz.html`:
- `urlParams` → `level`, `category` (multi), `difficulty`, `length`, `customSet`, plus new `front` (`word` default | `meaning`).
- Custom mode: `loadAllQuestionData()` + `customSetManager.getSet(id)` → deck = `set.words.map(w => questionData.find(q => q.word === w)).filter(Boolean)`, shuffled; show banner; no SRS writes.
- Normal mode: `loadQuestionDataByLevel(level)` → filter by level/category/difficulty → weighted pick by `tracker.data[wordObj.word]` (copy the exact word-keyed weighting block from `app/quiz.html` lines ~463-484) → take `length`.
**Step 2:** Guard empty deck exactly like the quiz pages (message + "Manage Custom Sets"/"Return Home" button).
**Step 3:** Verify: load `?level=N5&length=10` → console-log deck length 10; load `?customSet=<id>` with a 1-word set → deck length 1.

### Task 3: Card render + flip

**Files:** Modify `app/flashcards.html`.

**Step 1:** `renderCard()`:
- Front (`front=word`): big word (`--font-jp`), plus level/category chip; hint line "tap / space to reveal".
- Front (`front=meaning`): the meaning text (`split('; ')` first sense + "…" if more), level chip.
- Back: word (+reading), meaning (full), clue, chunk breakdown (`parts` → `落ち(おち)` chips), difficulty chip.
**Step 2:** Flip interaction: click on `.flashcard`, `Space`/`Enter` → toggle `#card-stage.revealed` (back face); grade row becomes visible; focus the "Got it" button for keyboard flow.
**Step 3:** Verify in Edge: click flips, space flips, back face shows reading + chunks (`落ち(おち)` / `着き(つき)` style).

### Task 4: Self-grading → SRS + session log

**Files:** Modify `app/flashcards.html`.

**Step 1:** Two grades (keep it honest and simple): **Missed** → `isCorrect=false`, **Got it** → `isCorrect=true`.
```js
function grade(isCorrect) {
  const q = sessionDeck[currentIndex];
  if (!isCustomMode) tracker.recordAttempt(q.word, q.level, q.meaning, isCorrect);
  sessionLog.push({ word: q.word, answer: isCorrect ? 'got-it' : 'missed' });   // non-custom only, appended at finish
  if (isCorrect) known++; document.getElementById('known').textContent = known;
  next();
}
```
**Step 2:** Custom mode: skip `recordAttempt` AND skip `kanji_session_logs` (mirror the quiz pages' `if (!isCustomMode)` guards).
**Step 3:** Verify SRS: in Edge devtools, `JSON.parse(localStorage.getItem('kanji_srs_data'))` → after grading 2 flashcards in a normal session the keys have `correctCount`/`wrongCount` incremented; after a custom-set session the store is unchanged.

### Task 5: Progress + finish summary

**Files:** Modify `app/flashcards.html`.

**Step 1:** Progress text `word i / N`; score board shows "known" count (`#known` / `#total-questions`).
**Step 2:** `finishSummary()` modelled on `quiz.html`'s `finishQuiz()`: "Session Complete", `Known: X / N`, per-word list with ✅/❌ + reading, custom-mode note ("not counted toward SRS"), links: Back to Custom Sets / Home / **Practice again** (`onclick location.reload()`), and "View Stats" only in non-custom mode.
**Step 3:** Verify: run a 3-card deck to the end in Edge → summary lists all three with correct grades.

### Task 6: Direction modes (meaning → word)

**Files:** Modify `app/flashcards.html`.

**Step 1:** Honour `front=meaning`: front shows the English meaning only (ambiguous senses acceptable — show all senses joined); the back shows word + reading + chunks.
**Step 2:** Verify: `?level=N5&front=meaning` → front is English, back reveals 問題 (もんだい).
**Step 3:** (Optional, cheap) "mixed" mode: `front=mixed` alternates per card.

### Task 7: Keyboard + touch polish

**Files:** Modify `app/flashcards.html`.

**Step 1:** Keys: `Space`/`Enter` flip; `1` = Missed, `2` = Got it (only when revealed); `←` = skip (no SRS write); `Esc` = back to home.
**Step 2:** Touch: tap card = flip; horizontal swipe left/right on the revealed card = grade (reuse `touchstart`/`touchend` delta, threshold ~50px).
**Step 3:** Verify: keyboard-only run through 3 cards; simulate a touch swipe via devtools device emulation.

### Task 8: Wire entry points

**Files:** Modify `index.html`, `app/customsets.html`.

**Step 1:** `index.html` — add a third "Quiz Mode" radio `value="flashcards"` labelled `Flashcards`, and in the submit handler set `form.action = 'app/flashcards.html'` for it (keep `mode=reading|meaning` behaviour intact).
**Step 2:** `app/customsets.html` — add a third practice link per set: `<a class="btn small" href="flashcards.html?customSet=<id>">Practice Flashcards</a>` (respect the existing `canPractice` empty-set disabling).
**Step 3:** Verify in Edge: home → Flashcards → cards run; custom set → Practice Flashcards → card for the first set word.

### Task 9: End-to-end verification (Edge, real clicks)

**Step 1:** `python -m http.server 8765 --bind 127.0.0.1` from the repo root.
**Step 2:** E2E script: home → N5 + Flashcards + 10 → flip + grade 3 cards → summary shows 3 results → back home → Custom Sets → set with one word → Practice Flashcards → grade → confirm "not counted toward SRS" banner + no SRS write (devtools check) → `?front=meaning` run.
**Step 3:** Console check: zero JS errors on every page touched.
**Step 4:** Commit.

---

## Files likely to change

- Create: `app/flashcards.html`
- Modify: `index.html` (mode radio + submit branch), `app/customsets.html` (practice link)
- Unchanged: `app/dataManager.js`, `app/customSetManager.js`, `app/data/*`, SRS storage format, `stats.html`

## Tests / validation

- Deck building: level filter, category/difficulty filter, custom set, empty deck message
- SRS: correct/wrong counts increment in normal mode; **zero writes** in custom mode; `kanji_session_logs` appended only in normal mode
- Reveal content: reading = `parts` concat (chunked display), meaning, clue, difficulty
- Both directions (`front=word`, `front=meaning`); keyboard + tap flows
- Stats page still renders the SRS store correctly after a flashcard session

## Risks, tradeoffs, open questions

1. **Two-grade vs four-grade SRS**: starting with Missed/Got-it keeps the existing `correctCount`/`wrongCount` semantics intact (stats.html "remembered" rule unchanged). Four-grade (Again/Hard/Good/Easy) would need a new interval model in `kanji_srs_data` → separate decision, bigger change.
2. **Deck-building duplication**: `quiz.html`/`quiz-meaning.html`/`flashcards.html` would each carry a copy of the weighting block. Accepted for consistency with the codebase's existing style; extracting `app/sessionBuilder.js` is a follow-up refactor task (would touch the two working quiz pages).
3. **Ambiguous senses in meaning→word direction**: multi-sense meanings (e.g. 角 = "angle; bishop (shogi)") can point at several words — show all senses on the front and accept any correct answer on the back; a "one sense only" toggle is a possible follow-up.
4. **Mobile swipe** is untestable via background automation — requires a manual check on a real phone.
5. **No TTS/audio** in scope (would need a speech backend or bundled audio).
