/* Unit tests for app/srs.js — run: node tools/gen/test_srs.js
 *
 * Covers the scheduling maths (interval progression, lapse handling, the remembered
 * threshold), that legacy counter-only records confer nothing, and the deck priority order.
 */
const fs = require('fs');
const path = require('path');

const store = {};
globalThis.window = {
    localStorage: {
        getItem: k => (k in store ? store[k] : null),
        setItem: (k, v) => { store[k] = String(v); },
        removeItem: k => { delete store[k]; }
    }
};

const srsPath = path.join(__dirname, '..', '..', 'app', 'srs.js');
eval(fs.readFileSync(srsPath, 'utf8'));
const S = window.SRS;
const DAY = S.DAY_MS;

let fail = 0;
function check(label, got, want) {
    const ok = JSON.stringify(got) === JSON.stringify(want);
    if (!ok) fail++;
    console.log(`${ok ? 'PASS' : 'FAIL'}  ${label}` + (ok ? '' : `\n        got  ${JSON.stringify(got)}\n        want ${JSON.stringify(want)}`));
}

// --- interval progression over a correct streak (ease rises 0.05 per success: 1, 3, 8, 21, 57)
const data = {};
let t = Date.UTC(2026, 0, 1);
const intervals = [];
for (let i = 0; i < 5; i++) {
    S.grade(data, '後', 'N5', 'after', true, t);
    intervals.push(data['後'].intervalDays);
    t += data['後'].intervalDays * DAY;
}
check('correct streak intervals', intervals, [1, 3, 8, 21, 57]);
check('remembered once interval >= 14', S.isRemembered(data['後']), true);
check('remembered threshold is 14 days', S.REMEMBERED_INTERVAL_DAYS, 14);

// --- a lapse resets the streak without erasing history
const easeBefore = data['後'].easeFactor;
S.grade(data, '後', 'N5', 'after', false, t);
check('lapse sends reps to 0', data['後'].reps, 0);
check('lapse schedules tomorrow', data['後'].intervalDays, 1);
check('lapse lowers ease', data['後'].easeFactor < easeBefore, true);
check('counters keep accumulating', [data['後'].correctCount, data['後'].wrongCount], [5, 1]);
check('a lapse no longer counts as remembered', S.isRemembered(data['後']), false);

// --- legacy records (counters only) confer nothing: no seeded history
const legacy = S.normalize({ level: 'N5', meaning: 'x', correctCount: 8, wrongCount: 0, lastAttempt: '2026-01-01T00:00:00Z' });
check('legacy 8/8 is not remembered', S.isRemembered(legacy), false);
check('legacy record is due now', S.isDue(legacy, t), true);

// --- the old rule ranked a word failed eight times below an unseen one; both are now just due
const failed8 = S.normalize({ correctCount: 0, wrongCount: 8, lastAttempt: '2026-01-01T00:00:00Z' });
check('0/8 is due, same as unseen', [S.isDue(failed8, t), S.isDue(null, t)], [true, true]);

// --- deck priority: most overdue, then new, then not yet due
const now = Date.UTC(2026, 5, 1);
const dd = {
    overdue5: { intervalDays: 3, dueAt: now - 5 * DAY, reps: 2, lastAttempt: 'x' },
    overdue1: { intervalDays: 3, dueAt: now - 1 * DAY, reps: 2, lastAttempt: 'x' },
    future: { intervalDays: 30, dueAt: now + 20 * DAY, reps: 5, lastAttempt: 'x' }
};
const items = [{ word: 'future' }, { word: 'overdue1' }, { word: 'new1' }, { word: 'overdue5' }, { word: 'new2' }];
const deck = S.buildDeck(dd, items, 5, now).map(x => x.word);
console.log('        deck order: ' + deck.join(' -> '));
check('most overdue first', deck[0], 'overdue5');
check('second most overdue next', deck[1], 'overdue1');
check('new words before not-yet-due', deck.indexOf('new1') < deck.indexOf('future'), true);
check('deck respects the requested size', S.buildDeck(dd, items, 2, now).length, 2);

check('dueLabel', [S.dueLabel({ lastAttempt: 'x', dueAt: now + 2 * DAY }, now), S.dueLabel(null, now), S.dueLabel({ lastAttempt: 'x', dueAt: now - DAY }, now)],
    ['due in 2 days', 'new', 'due now']);

// --- storage round-trip
const tracker = new window.KanjiTracker();
tracker.recordAttempt('水', 'N5', 'water', true);
check('recordAttempt persists a full record', Object.keys(S.load()['水']).sort(),
    ['correctCount', 'dueAt', 'easeFactor', 'intervalDays', 'lapses', 'lastAttempt', 'level', 'meaning', 'reps', 'wrongCount']);

// --- evidence strength: typed production, hinted, vs weak (meaning / recognition)
const typedData = {}, hintedData = {}, weakData = {};
let tt = Date.UTC(2026, 0, 1);
const typedLadder = [], hintedLadder = [], weakLadder = [];
for (let i = 0; i < 6; i++) {
    S.grade(typedData, 'w', 'N5', 'x', true, tt);
    S.grade(hintedData, 'w', 'N5', 'x', true, tt, 'hinted');
    S.grade(weakData, 'w', 'N5', 'x', true, tt, 'weak');
    typedLadder.push(typedData['w'].intervalDays);
    hintedLadder.push(hintedData['w'].intervalDays);
    weakLadder.push(weakData['w'].intervalDays);
    tt += 60 * DAY;
}
console.log('        typed ladder:  ' + typedLadder.join(', '));
console.log('        hinted ladder: ' + hintedLadder.join(', '));
console.log('        weak ladder:   ' + weakLadder.join(', '));
check('typed ladder', typedLadder, [1, 3, 8, 21, 57, 157]);
check('hinted ladder', hintedLadder, [1, 3, 8, 20, 50, 125]);
check('weak ladder climbs slower but still geometrically', weakLadder, [1, 2, 4, 7, 12, 21]);
check('weak answers never raise ease', weakData['w'].easeFactor, 2.5);
check('hinted answers never raise ease', hintedData['w'].easeFactor, 2.5);
check('typed answers do raise ease', typedData['w'].easeFactor > 2.5, true);

// --- persisted hinted answer
const hintedStore = new window.KanjiTracker();
hintedStore.recordAttempt('木', 'N5', 'tree', true, 'hinted');
check('persisted hinted record',
    (() => { const r = S.load()['木']; return [r.intervalDays, r.easeFactor, r.reps]; })(),
    [1, 2.5, 1]);

// remembered timing: typed gets there on the 4th correct, weak on the 6th
const typed4 = {}, weak4 = {}, weak6 = {};
for (let i = 0; i < 4; i++) { S.grade(typed4, 'w', 'N5', 'x', true, tt); S.grade(weak4, 'w', 'N5', 'x', true, tt, 'weak'); }
for (let i = 0; i < 6; i++) S.grade(weak6, 'w', 'N5', 'x', true, tt, 'weak');
check('after 4 corrects: typed remembered, weak not',
    [S.isRemembered(typed4['w']), S.isRemembered(weak4['w'])], [true, false]);
check('after 6 corrects: weak remembered too', S.isRemembered(weak6['w']), true);

// a lapse is a lapse regardless of source
const lapseTyped = {}, lapseWeak = {};
S.grade(lapseTyped, 'w', 'N5', 'x', true, tt); S.grade(lapseTyped, 'w', 'N5', 'x', false, tt + DAY);
S.grade(lapseWeak, 'w', 'N5', 'x', true, tt, 'weak'); S.grade(lapseWeak, 'w', 'N5', 'x', false, tt + DAY, 'weak');
check('a miss behaves the same for both sources',
    [lapseTyped['w'].intervalDays, lapseWeak['w'].intervalDays,
     lapseTyped['w'].reps, lapseWeak['w'].reps], [1, 1, 0, 0]);

console.log(fail === 0 ? '\nALL PASS' : `\n${fail} FAILURE(S)`);
process.exit(fail ? 1 : 0);
