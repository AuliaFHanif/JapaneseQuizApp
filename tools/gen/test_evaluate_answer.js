// Unit test: runs the SHIPPED evaluateAnswer from app/quiz.html against real cases.
// Extracted from the file rather than reimplemented, so it tests the code users get.
const fs = require('fs');
const path = require('path');

const html = fs.readFileSync(path.join(__dirname, '..', '..', 'app', 'quiz.html'), 'utf8');
const start = html.indexOf('function toHiragana');
const end = html.indexOf('function finishQuiz');
if (start < 0 || end < 0) { console.error('could not locate evaluateAnswer in quiz.html'); process.exit(1); }
eval(html.slice(start, end));

const cases = [
  // word, parts, readings, typed answer, expect correct?, expect alternate?
  ['後',  [{ kanji: '後', reading: 'あと' }], ['あと', 'ご', 'のち'], 'あと',   true,  false],
  ['後',  [{ kanji: '後', reading: 'あと' }], ['あと', 'ご', 'のち'], 'ご',     true,  true],
  ['後',  [{ kanji: '後', reading: 'あと' }], ['あと', 'ご', 'のち'], 'のち',   true,  true],
  ['後',  [{ kanji: '後', reading: 'あと' }], ['あと', 'ご', 'のち'], 'あとう', false, false],
  ['主体', [{ kanji: '主体', reading: 'チュチェ' }], ['チュチェ', 'しゅたい'], 'チュチェ', true, false],
  ['主体', [{ kanji: '主体', reading: 'チュチェ' }], ['チュチェ', 'しゅたい'], 'ちゅちぇ', true, false],
  ['主体', [{ kanji: '主体', reading: 'チュチェ' }], ['チュチェ', 'しゅたい'], 'しゅたい', true, true],
  ['落ち着き', [{ kanji: '落ち', reading: 'おち' }, { kanji: '着き', reading: 'つき' }], ['おちつき'], 'おちつき', true, false],
  ['落ち着き', [{ kanji: '落ち', reading: 'おち' }, { kanji: '着き', reading: 'つき' }], ['おちつき'], 'おちとき', false, false],
  ['大人', [{ kanji: '大人', reading: 'おとな' }], ['おとな', 'たいじん'], 'おとな', true, false],
  ['大人', [{ kanji: '大人', reading: 'おとな' }], ['おとな', 'たいじん'], 'たいじん', true, true],
  ['チー', [{ kanji: 'チー', reading: 'チー' }], ['チー'], 'ち', true, false],
  ['チー', [{ kanji: 'チー', reading: 'チー' }], ['チー'], 'ちー', true, false],
  ['ち', [{ kanji: 'ち', reading: 'ち' }], ['ち'], 'つ', false, false],
];

let pass = 0, fail = 0;
for (const [word, parts, readings, answer, wantCorrect, wantAlt] of cases) {
  const r = evaluateAnswer(answer, parts, readings);
  const ok = r.isFullyCorrect === wantCorrect && Boolean(r.isAlternate) === wantAlt;
  ok ? pass++ : fail++;
  console.log(`${ok ? 'PASS' : 'FAIL'}  ${word.padEnd(6)} typed ${answer.padEnd(8)} -> correct=${r.isFullyCorrect}`
    + ` alt=${Boolean(r.isAlternate)}${r.isAlternate ? ' (' + r.matchedReading + ')' : ''}`
    + `${ok ? '' : '   EXPECTED correct=' + wantCorrect + ' alt=' + wantAlt}`);
}
console.log(`\n${pass}/${cases.length} passed`);
process.exit(fail ? 1 : 0);
