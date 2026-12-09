/* srs.js — the spaced-repetition scheduler, shared by every practice page.
 *
 * Why this exists: quiz.html, quiz-meaning.html and flashcards.html each carried their own
 * copy of KanjiTracker, and the copy had drifted. The maths also had no time dimension at
 * all — the old rule scored a word by its lifetime accuracy (weight 11 for unseen, 3 for a
 * word failed eight times, and 40 consecutive correct answers to clear 0/10), so a word you
 * just missed was less likely to come up than one you had never seen.
 *
 * Model: SM-2 lite. Each word carries reps, intervalDays, easeFactor, lapses and dueAt.
 *   correct -> reps++, interval 1 day, then 3 days, then interval * easeFactor (1, 3, 8, 20…)
 *   wrong   -> lapses++, reps back to 0, ease down 0.2 (floor 1.3), back in 1 day
 * A word counts as REMEMBERED once it is scheduled 14+ days out. Deck building is priority
 * based: due reviews first (most overdue first), then unseen words, then not-yet-due words.
 *
 * Existing localStorage records have only correctCount/wrongCount. Those counters are kept
 * for the cumulative display but confer nothing: a record without scheduling fields is
 * treated as a brand-new card, which is the "no seeded history" behaviour that was chosen.
 */
(function (global) {
    'use strict';

    const STORAGE_KEY = 'kanji_srs_data';
    const DAY_MS = 24 * 60 * 60 * 1000;
    const REMEMBERED_INTERVAL_DAYS = 14;
    const DEFAULT_EASE = 2.5;
    const MIN_EASE = 1.3;
    const MAX_EASE = 2.8;

    function nowMs() { return Date.now(); }

    function load() {
        try {
            const parsed = JSON.parse(global.localStorage.getItem(STORAGE_KEY));
            return (parsed && typeof parsed === 'object') ? parsed : {};
        } catch (err) {
            console.warn('Could not read SRS data', err);
            return {};
        }
    }

    function save(data) {
        try {
            global.localStorage.setItem(STORAGE_KEY, JSON.stringify(data));
            return true;
        } catch (err) {
            // A full quota (or a private-mode browser) must never break a session mid-card.
            console.warn('Could not save SRS progress', err);
            return false;
        }
    }

    function newRecord(level, meaning) {
        return {
            level: level || null,
            meaning: meaning || '',
            reps: 0,
            intervalDays: 0,
            easeFactor: DEFAULT_EASE,
            lapses: 0,
            dueAt: 0,
            lastAttempt: null,
            correctCount: 0,
            wrongCount: 0
        };
    }

    /** Bring a stored record up to the current shape without inventing progress. */
    function normalize(rec) {
        if (!rec || typeof rec !== 'object') return null;
        if (typeof rec.reps !== 'number') rec.reps = 0;
        if (typeof rec.intervalDays !== 'number') rec.intervalDays = 0;
        if (typeof rec.easeFactor !== 'number') rec.easeFactor = DEFAULT_EASE;
        if (typeof rec.lapses !== 'number') rec.lapses = 0;
        if (typeof rec.dueAt !== 'number') rec.dueAt = 0;      // 0 = due now
        if (typeof rec.correctCount !== 'number') rec.correctCount = 0;
        if (typeof rec.wrongCount !== 'number') rec.wrongCount = 0;
        return rec;
    }

    function isRemembered(rec) {
        return !!rec && (rec.intervalDays || 0) >= REMEMBERED_INTERVAL_DAYS;
    }

    function isNew(rec) {
        return !rec || !rec.lastAttempt;
    }

    function isDue(rec, at) {
        const t = (at == null) ? nowMs() : at;
        if (isNew(rec)) return true;
        return (rec.dueAt || 0) <= t;
    }

    function statusOf(rec) {
        if (isNew(rec)) return 'new';
        return isRemembered(rec) ? 'remembered' : 'learning';
    }

    /** Human-readable due date, for tooltips. */
    function dueLabel(rec, at) {
        if (isNew(rec)) return 'new';
        const t = (at == null) ? nowMs() : at;
        const days = Math.round(((rec.dueAt || 0) - t) / DAY_MS);
        if (days <= 0) return 'due now';
        if (days === 1) return 'due tomorrow';
        return 'due in ' + days + ' days';
    }

    /**
     * How far out a correct answer pushes the next review.
     *
     * `source` separates evidence strength. 'typed' is production recall (the quiz pages).
     * 'weak' covers a self-graded "Got it" on a flip card and a 4-option recognition pick:
     * neither proves you could produce the reading, so such answers grow at HALF the usual
     * rate and (see grade) never raise ease. Halving the type-one ladder instead would make
     * weak-only intervals crawl (1, 2, 3, 4, 5) because the halving would compound with the
     * smaller interval it feeds; growing by 1 + (ease-1)/2 keeps it geometric.
     *
     * Resulting ladders, from new:  typed 1, 3, 8, 21, 57, 157
     *                                hinted 1, 3, 8, 20, 50, 125
     *                                weak 1, 2, 4, 7, 12, 21
     */
    function nextIntervalDays(rec, correct, source) {
        if (!correct) return 1;                    // a miss is a miss, whatever produced it
        const reps = (rec.reps || 0) + 1;
        const ease = rec.easeFactor || DEFAULT_EASE;
        if (source === 'weak') {
            if (reps === 1) return 1;
            if (reps === 2) return 2;
            return Math.max(1, Math.round((rec.intervalDays || 1) * (1 + (ease - 1) / 2)));
        }
        if (reps === 1) return 1;
        if (reps === 2) return 3;
        if (source === 'hinted') {
            return Math.max(1, Math.round((rec.intervalDays || 1) * DEFAULT_EASE));
        }
        return Math.max(1, Math.round((rec.intervalDays || 1) * ease));
    }

    /** Grade one answer. Returns the mutated record (also stored in `data`). */
    function grade(data, word, level, meaning, correct, at, source) {
        const t = (at == null) ? nowMs() : at;
        const origin = source === 'weak' || source === 'hinted' ? source : 'typed';
        const rec = normalize(data[word]) || newRecord(level, meaning);

        if (level) rec.level = level;
        if (meaning) rec.meaning = meaning;

        const interval = nextIntervalDays(rec, correct, origin);
        if (correct) {
            rec.reps = (rec.reps || 0) + 1;
            rec.correctCount = (rec.correctCount || 0) + 1;
            if (origin === 'typed') {
                rec.easeFactor = Math.min(MAX_EASE, (rec.easeFactor || DEFAULT_EASE) + 0.05);
            }
        } else {
            rec.reps = 0;
            rec.lapses = (rec.lapses || 0) + 1;
            rec.wrongCount = (rec.wrongCount || 0) + 1;
            rec.easeFactor = Math.max(MIN_EASE, (rec.easeFactor || DEFAULT_EASE) - 0.2);
        }
        rec.intervalDays = interval;
        rec.dueAt = t + interval * DAY_MS;
        rec.lastAttempt = new Date(t).toISOString();

        data[word] = rec;
        return rec;
    }

    function shuffle(list) {
        const a = list.slice();
        for (let i = a.length - 1; i > 0; i--) {
            const j = Math.floor(Math.random() * (i + 1));
            [a[i], a[j]] = [a[j], a[i]];
        }
        return a;
    }

    /**
     * Pick `size` words: due reviews first (most overdue first), then unseen words, then the
     * not-yet-due ones soonest-first so a short deck still fills. New words are NOT capped —
     * that was the chosen behaviour.
     */
    function buildDeck(data, items, size, at) {
        const t = (at == null) ? nowMs() : at;
        const due = [], fresh = [], later = [];

        for (const item of items) {
            const rec = normalize(data[item.word]);
            if (isNew(rec)) fresh.push(item);
            else if (isDue(rec, t)) due.push(item);
            else later.push(item);
        }

        due.sort((a, b) => (data[a.word].dueAt || 0) - (data[b.word].dueAt || 0));
        later.sort((a, b) => (data[a.word].dueAt || 0) - (data[b.word].dueAt || 0));

        const out = [];
        for (const bucket of [due, shuffle(fresh), later]) {
            for (const item of bucket) {
                if (out.length >= size) return out;
                out.push(item);
            }
        }
        return out;
    }

    /** Drop-in replacement for the per-page KanjiTracker copies. */
    class KanjiTracker {
        constructor() {
            this.storageKey = STORAGE_KEY;
            this.data = load();
            Object.keys(this.data).forEach(k => normalize(this.data[k]));
        }

        /**
         * @param {string} [source] 'typed' (default, production recall), 'hinted' (reading clue),
         *   or 'weak' (meaning revealed, self-graded flip, or recognition pick). Hinted answers
         *   grow at the full ladder but never raise ease; weak answers grow at half rate.
         */
        recordAttempt(word, level, meaning, isCorrect, source) {
            const rec = grade(this.data, word, level, meaning, isCorrect, undefined, source);
            this.save();                       // the pages rely on this call to persist
            return rec;
        }

        /** Cumulative attempts, kept for the summary screens. */
        stats(word) {
            const rec = this.data[word] || {};
            const correct = rec.correctCount || 0;
            const wrong = rec.wrongCount || 0;
            const total = correct + wrong;
            return {
                correct, wrong, total,
                accuracy: total ? Math.round((correct / total) * 100) : 0,
                remembered: isRemembered(rec),
                status: statusOf(rec),
                due: dueLabel(rec)
            };
        }

        save() { return save(this.data); }
    }

    global.SRS = {
        STORAGE_KEY,
        DAY_MS,
        REMEMBERED_INTERVAL_DAYS,
        load, save, newRecord, normalize,
        isRemembered, isNew, isDue, statusOf, dueLabel,
        nextIntervalDays, grade, buildDeck, shuffle
    };
    global.KanjiTracker = KanjiTracker;
})(window);
