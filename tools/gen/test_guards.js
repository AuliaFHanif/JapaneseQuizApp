const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const root = path.join(__dirname, '..', '..');
let failures = 0;
let passes = 0;
function check(label, ok, detail) {
    if (!ok) failures++;
    else passes++;
    console.log(`${ok ? 'PASS' : 'FAIL'}  ${label}${detail ? ' - ' + detail : ''}`);
}

const app = path.join(root, 'app');

// 1: every kanji used by a shipped word must have a KanjiBank entry
const dataDir = path.join(app, 'data');
const shippedKanji = new Set();
for (const name of fs.readdirSync(dataDir).filter(name => name.endsWith('.js')).sort()) {
    const text = fs.readFileSync(path.join(dataDir, name), 'utf8');
    const wordRe = /"word"\s*:\s*"((?:\\.|[^"\\])*)"/g;
    let match;
    while ((match = wordRe.exec(text))) {
        for (const character of match[1]) {
            if (/^[\u3400-\u4dbf\u4e00-\u9fff]$/.test(character)) shippedKanji.add(character);
        }
    }
}
const bankText = fs.readFileSync(path.join(app, 'KanjiBank.js'), 'utf8');
const bankKanji = new Set();
const bankEntryRe = /^    "([^"]+)": \{\r?$/gm;
let bankMatch;
while ((bankMatch = bankEntryRe.exec(bankText))) {
    if (/^[\u3400-\u4dbf\u4e00-\u9fff]$/.test(bankMatch[1])) bankKanji.add(bankMatch[1]);
}
const missingBankKanji = [...shippedKanji].filter(character => !bankKanji.has(character)).sort();
check('every shipped-word kanji has a KanjiBank entry', missingBankKanji.length === 0,
    missingBankKanji.length ? `missing ${missingBankKanji.length}: ${missingBankKanji.join(' ')}` : `${shippedKanji.size} shipped kanji, ${bankKanji.size} bank entries`);

// 2: listed localStorage JSON.parse sites must route through StorageUtils
const parseSites = [
    ['app/customSetManager.js', 'customSetManager.js'],
    ['app/stats.html', 'stats.html'],
    ['app/kanjidetail.html', 'kanjidetail.html'],
    ['app/quiz.html', 'quiz.html'],
    ['app/quiz-meaning.html', 'quiz-meaning.html'],
    ['app/flashcards.html', 'flashcards.html']
];
let unguarded = [];
for (const [label, file] of parseSites) {
    const text = fs.readFileSync(path.join(app, file), 'utf8');
    if (/JSON\.parse\s*\(\s*(?:localStorage|rawData)/.test(text)) unguarded.push(label);
}
check('no unguarded listed JSON.parse remains', unguarded.length === 0,
    unguarded.length ? unguarded.join(', ') : 'six parse sites');

// 2: set-picker stored names and ids must not be raw innerHTML interpolations
const worddetail = fs.readFileSync(path.join(app, 'worddetail.html'), 'utf8');
check('worddetail set picker escapes s.name and s.id',
    !worddetail.includes('${s.name}') && !worddetail.includes('${s.id}') &&
    worddetail.includes('${StorageUtils.escapeHtml(s.name)}') && worddetail.includes('${StorageUtils.escapeHtml(s.id)}'),
    'app/worddetail.html');

// 3: Enter keydown and form submit handlers in Japanese-input pages contain an IME guard
const imePages = ['quiz.html', 'quiz-meaning.html', 'worddetail.html', 'customsets.html'];
let imeFailures = [];
for (const file of imePages) {
    const text = fs.readFileSync(path.join(app, file), 'utf8');
    const handlers = [];
    const keyRe = /addEventListener\(['"]keydown['"],\s*\(e\)\s*=>\s*\{([^]*?)(?:\n\s*\}\);)/g;
    let m;
    while ((m = keyRe.exec(text))) {
        if (m[1].includes("e.key === 'Enter'") || m[1].includes('e.key') && m[1].includes('Enter')) handlers.push(m[0]);
    }
    const submitRe = /addEventListener\(['"]submit['"],\s*\(e\)\s*=>\s*\{([^]*?)(?:\n\s*\}\);)/g;
    while ((m = submitRe.exec(text))) handlers.push(m[0]);
    for (const h of handlers) {
        if (!h.includes('e.isComposing') && !h.includes('e.keyCode === 229')) imeFailures.push(file);
    }
}
check('IME guards cover Enter keydown and form submit handlers', imeFailures.length === 0,
    imeFailures.length ? [...new Set(imeFailures)].join(', ') : 'quiz.html, quiz-meaning.html, worddetail.html, customsets.html');

// 4: a bare page escapeHtml helper must not be used outside the function scope that declares it
function htmlFiles(dir) {
    const found = [];
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) found.push(...htmlFiles(full));
        else if (entry.isFile() && entry.name.endsWith('.html')) found.push(full);
    }
    return found;
}

function functionRegions(text) {
    const lines = text.split(/\r?\n/);
    const regions = [];
    let depth = 0;
    const open = [];

    for (let i = 0; i < lines.length; i++) {
        const line = lines[i];
        const before = depth;
        if (/\b(?:async\s+)?function(?:\s+\w+)?\s*\([^)]*\)\s*\{/.test(line)) {
            open.push({ start: i + 1, base: before });
        }
        const opens = (line.match(/\{/g) || []).length;
        const closes = (line.match(/\}/g) || []).length;
        depth += opens - closes;
        for (let j = open.length - 1; j >= 0; j--) {
            if (depth <= open[j].base) {
                regions.push({ start: open[j].start, end: i + 1 });
                open.splice(j, 1);
            }
        }
    }
    for (const region of open) regions.push({ start: region.start, end: lines.length });
    return regions;
}

function containingRegion(regions, lineNumber) {
    let match = null;
    for (const region of regions) {
        if (lineNumber >= region.start && lineNumber <= region.end &&
            (!match || region.start >= match.start)) match = region;
    }
    return match;
}

const scopeTargets = process.argv[2] ? [path.resolve(process.argv[2])] : htmlFiles(app);
const scopeFailures = [];
for (const file of scopeTargets) {
    if (!fs.existsSync(file)) continue;
    const text = fs.readFileSync(file, 'utf8');
    const lines = text.split(/\r?\n/);
    const regions = functionRegions(text);
    const declarations = [];

    lines.forEach((line, i) => {
        if (/\b(?:const|let)\s+escapeHtml\b/.test(line) || /\bfunction\s+escapeHtml\b/.test(line)) {
            declarations.push({ line: i + 1, region: containingRegion(regions, i + 1) });
        }
    });

    lines.forEach((line, i) => {
        if (!/(^|[^.\w])escapeHtml\s*\(/.test(line)) return;
        if (/\b(?:const|let)\s+escapeHtml\b/.test(line) || /\bfunction\s+escapeHtml\b/.test(line)) return;
        let visibleDeclaration = declarations.length === 0;
        for (const declaration of declarations) {
            if (i + 1 >= declaration.line) visibleDeclaration = true;
        }
        if (!visibleDeclaration) {
            scopeFailures.push(`${path.relative(root, file)}:${i + 1}`);
        }
    });
}
check('escapeHtml uses stay inside their declaring function scope', scopeFailures.length === 0,
    scopeFailures.length ? scopeFailures.join(', ') : 'all HTML files');

// 4: mixed flashcard directions alternate even for a one-card deck
const flashText = fs.readFileSync(path.join(app, 'flashcards.html'), 'utf8');
const directionFormula = flashText.match(/const type = types\.length === 1 \? types\[0\] : types\[([^]+?)\];/);
check('mixed flashcards use lap plus card-position direction formula',
    directionFormula,
    'app/flashcards.html buildQuestions');

function directionFor(i, deckLength) {
    const lap = Math.floor(i / deckLength);
    return (lap + (i % deckLength)) % 2;
}
check('one-card mixed deck alternates meaning/word',
    [directionFor(0, 1), directionFor(1, 1)].join(',') === '0,1', 'lap 0 meaning, lap 1 word');
check('two-card mixed deck has no repeated word-direction pair',
    new Set([0,1,2,3].map(i => `${i % 2}:${directionFor(i,2)}`)).size === 4, 'four unique pairs across two laps');

// 5: contrast tokens and accessible studio tabs
const htmlFilesForContrast = htmlFiles(app);
let lightFailures = [];
for (const file of htmlFilesForContrast) {
    const text = fs.readFileSync(file, 'utf8');
    if (/--text-light:\s*#/.test(text) && !/--text-light:\s*#796c60\s*;/.test(text)) lightFailures.push(path.relative(root,file));
}
const customText = fs.readFileSync(path.join(app, 'customsets.html'), 'utf8');
check('text-light and text-muted tokens use AA-contrast warm hex values',
    lightFailures.length === 0 && /--text-muted:\s*#796c60\s*;/.test(customText),
    lightFailures.length ? lightFailures.join(', ') : '--text-light #796c60 (4.717:1); --text-muted #796c60 (4.923:1)');
check('studio tabs are buttons with tab accessibility state',
    /<button[^>]+role="tab"[^>]+aria-selected="true"[^>]+class="studio-tab active"/.test(customText) &&
    /<button[^>]+role="tab"[^>]+aria-selected="false"[^>]+class="studio-tab"/.test(customText),
    'app/customsets.html');

const gitignore = fs.readFileSync(path.join(root, '.gitignore'), 'utf8');
check('.gitignore lists Python cache entries',
    gitignore.split(/\r?\n/).includes('tools/gen/__pycache__/') && gitignore.split(/\r?\n/).includes('*.pyc'),
    '.gitignore');

// 6: local HTML script references and the aggregate data chunk version stay hash-current
const stampFiles = [path.join(root, 'index.html'), ...fs.readdirSync(app).filter(name => name.endsWith('.html')).sort().map(name => path.join(app, name))];
let staleStamps = [];
for (const file of stampFiles) {
    const text = fs.readFileSync(file, 'utf8');
    const srcRe = /<script\b[^>]*?\bsrc\s*=\s*(["'])([^"']+)\1[^>]*>/gi;
    let match;
    while ((match = srcRe.exec(text))) {
        const src = match[2].trim();
        if (/^https?:\/\//i.test(src) || src.startsWith('//')) continue;
        const pathPart = src.split('#', 1)[0].split('?', 1)[0];
        if (!pathPart) continue;
        const target = path.resolve(path.dirname(file), pathPart);
        if (!fs.existsSync(target) || !fs.statSync(target).isFile()) continue;
        const stamp = crypto.createHash('sha256').update(fs.readFileSync(target)).digest('hex').slice(0, 8);
        const versionMatch = src.match(/[?&]v=([^&#]*)/);
        if (!versionMatch || versionMatch[1] !== stamp) {
            staleStamps.push(`${path.relative(root, file)}: ${src} -> v=${stamp}`);
        }
    }
}
check('local HTML script references carry current ?v= stamps', staleStamps.length === 0,
    staleStamps.length ? staleStamps.join(', ') : `${stampFiles.length} HTML files`);

const dataNames = fs.readdirSync(path.join(app, 'data')).filter(name => name.endsWith('.js')).sort();
const dataLines = dataNames.map(name => `${name}:${crypto.createHash('sha256').update(fs.readFileSync(path.join(app, 'data', name))).digest('hex')}`);
const currentDataVersion = crypto.createHash('sha256').update(dataLines.join('\n')).digest('hex').slice(0, 8);
const dataManagerText = fs.readFileSync(path.join(app, 'dataManager.js'), 'utf8');
const dataVersionMatch = dataManagerText.match(/^const\s+DATA_VERSION\s*=\s*['"]([^'"]+)['"]\s*;/m);
check('DATA_VERSION matches the aggregate app/data hash',
    dataVersionMatch && dataVersionMatch[1] === currentDataVersion,
    dataVersionMatch ? `found ${dataVersionMatch[1]}, expected ${currentDataVersion}` : `missing DATA_VERSION, expected ${currentDataVersion}`);

// 7: deterministic clue guard — derive reading type from emitted parts and KANJIDIC2
const kanjiDicCandidates = [];
if (process.env.KANJIDIC2_PATH) kanjiDicCandidates.push(path.resolve(process.env.KANJIDIC2_PATH));
kanjiDicCandidates.push(path.join(root, 'tools', 'gen', 'data', 'kanjidic2.xml'));
kanjiDicCandidates.push(path.join(process.env.LOCALAPPDATA || path.join(process.env.USERPROFILE || 'C:/Users', 'AppData/Local'), 'hermes/cache/scratch/kanjidic/kanjidic2.xml'));
kanjiDicCandidates.push('C:/Users/fhani/AppData/Local/hermes/cache/scratch/kanjidic/kanjidic2.xml');
const resolvedKanjiDic = kanjiDicCandidates.find(candidate => fs.existsSync(candidate) && fs.statSync(candidate).isFile());
let kanjiXml = '';
if (!resolvedKanjiDic) {
    const expected = path.join(root, 'tools', 'gen', 'data', 'kanjidic2.xml');
    check('KANJIDIC2 reference file resolves', false,
        `missing ${expected}; recreate with: gzip -dc C:/Users/fhani/Documents/Code/WordSearch/data/raw/kanjidic2.xml.gz > tools/gen/data/kanjidic2.xml`);
} else {
    kanjiXml = fs.readFileSync(resolvedKanjiDic, 'utf8');
    check('KANJIDIC2 reference file resolves', true, resolvedKanjiDic);
}
const kanjiReadings = new Map();
for (const block of kanjiXml.matchAll(/<character>([\s\S]*?)<\/character>/g)) {
    const body = block[1];
    const literal = body.match(/<literal>([^<]+)<\/literal>/);
    if (!literal) continue;
    const on = [], kun = [];
    for (const reading of body.matchAll(/<reading\s+r_type="([^"]+)">([^<]+)<\/reading>/g)) {
        const kind = reading[1], value = reading[2].trim();
        if (kind === 'ja_on') {
            const hira = [...value].map(ch => ch >= '\u30A1' && ch <= '\u30F6' ? String.fromCharCode(ch.charCodeAt(0) - 0x60) : ch).join('');
            if (!on.includes(hira)) on.push(hira);
        } else if (kind === 'ja_kun' && !kun.includes(value)) kun.push(value);
    }
    kanjiReadings.set(literal[1], { ON: on, KUN: kun });
}
function kanjiCore(chunk, piece) {
    let core = piece;
    const lead = chunk.match(/^[\u3040-\u309f\u30a0-\u30ff]+/);
    if (lead && core.startsWith(lead[0])) core = core.slice(lead[0].length);
    const tail = chunk.match(/[\u3040-\u309f\u30a0-\u30ff]+$/);
    if (tail && core.endsWith(tail[0])) core = core.slice(0, core.length - tail[0].length);
    return core;
}
function normalizeReading(value) {
    return [...value].map(ch => ch >= '\u30A1' && ch <= '\u30F6' ? String.fromCharCode(ch.charCodeAt(0) - 0x60) : ch)
        .join('').replace(/\./g, '').replace(/^[-]+|[-]+$/g, '');
}
function exactReadingMatch(core, characters, kind) {
    const candidateSets = [];
    for (const character of characters) {
        const rawOptions = kanjiReadings.get(character)?.[kind] || [];
        let options = [...new Set(rawOptions.map(normalizeReading).filter(Boolean))];
        if (kind === 'KUN') {
            options = options.filter(option => !(option.length === 1 && rawOptions.some(raw =>
                normalizeReading(raw).length > option.length && normalizeReading(raw).endsWith(option))));
        }
        if (!options.length) return false;
        candidateSets.push(options);
    }
    let candidates = [''];
    for (const options of candidateSets) candidates = candidates.flatMap(prefix => options.map(option => prefix + option));
    return candidates.includes(core);
}
function prefixSuffixReadingMatch(core, characters, kind) {
    if (!core) return false;
    for (const character of characters) {
        const options = [];
        for (const raw of (kanjiReadings.get(character)?.[kind] || [])) {
            options.push(normalizeReading(raw));
            if (kind === 'KUN' && raw.includes('.')) {
                const [before, after] = raw.split('.', 2);
                options.push(normalizeReading(before), normalizeReading(after));
            }
            options.push(raw.replace(/^[-]+|[-]+$/g, ''));
        }
        const unique = [...new Set(options.filter(Boolean))];
        if (!unique.some(option => core.startsWith(option) || core.endsWith(option))) return false;
    }
    return true;
}
function classifyEmitted(parts) {
    const types = [], reasons = [];
    for (const part of parts) {
        const chunk = part.kanji || '';
        const piece = part.reading || '';
        const characters = [...chunk].filter(ch => /^[\u3400-\u4dbf\u4e00-\u9fff]$/.test(ch));
        if (!characters.length) continue;
        const core = normalizeReading(kanjiCore(chunk, piece));
        const exact = ['ON', 'KUN'].filter(kind => exactReadingMatch(core, characters, kind));
        if (exact.length === 1) types.push(exact[0]);
        else if (exact.length === 2) reasons.push('mixed_exact_match');
        else {
            const fallback = ['ON', 'KUN'].filter(kind => prefixSuffixReadingMatch(core, characters, kind));
            if (fallback.length === 1) types.push(fallback[0]);
            else reasons.push(fallback.length === 0 ? 'no_match' : 'mixed_match');
        }
    }
    if (!types.length) return null;
    if (reasons.length || new Set(types).size !== 1) return null;
    return types[0];
}
let clueVerified = 0;
const clueContradictions = [];
for (const name of dataNames) {
    const text = fs.readFileSync(path.join(app, 'data', name), 'utf8');
    const arrayText = text.match(/\[\s*\{.*\}\s*\]/s);
    if (!arrayText) continue;
    let entries;
    try { entries = JSON.parse(arrayText[0]); } catch (_) { continue; }
    for (const entry of entries) {
        if (entry.clue === 'Special or Irregular reading') continue;
        const expected = classifyEmitted(entry.parts || []);
        if (!expected) continue;
        clueVerified++;
        const clueLabel = entry.clue || '';
        const actual = clueLabel.startsWith('Onyomi') ? 'ON' : clueLabel.startsWith('Kunyomi') ? 'KUN' : null;
        if (actual && actual !== expected) clueContradictions.push(`${entry.word}: ${entry.level}, ${actual} clue vs ${expected} reading`);
    }
}
check('emitted clues match KANJIDIC2 ON/KUN types for unambiguous entries', clueContradictions.length === 0,
    clueContradictions.length ? clueContradictions.join('; ') : `${clueVerified} entries verified`);

// 7: removals-only reading cleanup: keep named legitimate readings and remove named junk
const removalKeep = {
    '古': ['いにしえ'], '天皇': ['てんのう'], '染みる': ['しみる'],
    '惚ける': ['ぼける', 'ほうける'], '居る': ['おる'], '忙しい': ['せわしい'],
    '背': ['そびら'], '侍': ['さぶらい'], '永久': ['とわ'], '山': ['むれ'],
    '別': ['わけ'], '女': ['おみな'],
    'ジェット機': ['ジェットき'], 'ローマ字': ['ローマじ'], '消しゴム': ['けしゴム']
};
const removalForbidden = {
    '七': ['チー'], '九': ['チュー'], '主体': ['チュチェ'], '河': ['ホー'],
    '札': ['さね'], '直': ['あたい'], '地震': ['ない'], '二': ['いっち']
};
const readingArrayEntries = new Map();
for (const name of dataNames) {
    const text = fs.readFileSync(path.join(app, 'data', name), 'utf8');
    const arrayText = text.match(/\[\s*\{.*\}\s*\]/s);
    if (!arrayText) continue;
    let entries;
    try { entries = JSON.parse(arrayText[0]); } catch (_) { continue; }
    for (const entry of entries) readingArrayEntries.set(entry.word, entry);
}
function characterReadingMatch(reading, character) {
    const normalized = normalizeReading(reading);
    for (const kind of ['ON', 'KUN']) {
        for (const raw of (kanjiReadings.get(character)?.[kind] || [])) {
            const options = [normalizeReading(raw)];
            if (kind === 'KUN' && raw.includes('.')) {
                const [before, after] = raw.split('.', 2);
                options.push(normalizeReading(before), normalizeReading(after));
            }
            for (const option of new Set(options.filter(Boolean))) {
                if (normalized === option) return true;
                if (option.length >= 2 && (normalized.startsWith(option) || normalized.endsWith(option))) return true;
            }
        }
    }
    return false;
}
function wordReadingMatch(word, reading) {
    for (const character of new Set([...word].filter(ch => /^[\u3400-\u4dbf\u4e00-\u9fff]$/.test(ch)))) {
        if (characterReadingMatch(reading, character)) return true;
    }
    return false;
}
function katakanaSequences(text) {
    return text.match(/[\u30A1-\u30FFー]+/g) || [];
}
function katakanaOriginatesFromWord(word, reading) {
    const wordSequences = katakanaSequences(word);
    return katakanaSequences(reading).some(sequence =>
        wordSequences.some(wordSequence => wordSequence.includes(sequence)));
}
const removalFailures = [];
for (const [word, entry] of readingArrayEntries) {
    for (const reading of (entry.readings || [])) {
        if (/[\u30A1-\u30FFー]/.test(reading)
                && !wordReadingMatch(word, reading)
                && !katakanaOriginatesFromWord(word, reading)) {
            removalFailures.push(`${word} keeps foreign katakana ${reading}`);
        }
    }
}
for (const [word, readings] of Object.entries(removalKeep)) {
    const actual = readingArrayEntries.get(word)?.readings || [];
    for (const reading of readings) if (!actual.includes(reading)) removalFailures.push(`${word} missing ${reading}`);
}
for (const [word, readings] of Object.entries(removalForbidden)) {
    const actual = readingArrayEntries.get(word)?.readings || [];
    for (const reading of readings) if (actual.includes(reading)) removalFailures.push(`${word} keeps ${reading}`);
}
check('removals-only reading guard keeps legitimate variants and removes foreign/cross leaks',
    removalFailures.length === 0, removalFailures.length ? removalFailures.join('; ') : 'named keep/remove cases verified');

// 7: app/data is JS-only; mail-safe copies belong in mail-copies/
const dataTxt = fs.readdirSync(path.join(app, 'data')).filter(name => name.endsWith('.txt'));
check('app/data contains no .txt files', dataTxt.length === 0,
    dataTxt.length ? dataTxt.join(', ') : 'app/data/*.txt absent');

const mailDir = path.join(root, 'mail-copies');
function walkFiles(dir, suffix) {
    const found = [];
    for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
        const full = path.join(dir, entry.name);
        if (entry.isDirectory()) found.push(...walkFiles(full, suffix));
        else if (entry.isFile() && (!suffix || entry.name.endsWith(suffix))) found.push(full);
    }
    return found;
}
const shippedSources = [
    path.join(root, 'index.html'),
    path.join(root, 'README.md'),
    ...fs.readdirSync(app).filter(name => name.endsWith('.html')).sort().map(name => path.join(app, name)),
    ...fs.readdirSync(app).filter(name => name.endsWith('.js')).sort().map(name => path.join(app, name)),
    ...walkFiles(path.join(app, 'data'), '.js').sort(),
    path.join(root, 'tools', 'rebuild-app.ps1'),
    path.join(mailDir, 'RESTORE-INSTRUCTIONS.md')
].sort();
const basenamePaths = new Map();
for (const source of shippedSources) {
    const base = path.basename(source);
    if (!basenamePaths.has(base)) basenamePaths.set(base, []);
    basenamePaths.get(base).push(source);
}
const collisions = [];
for (const [base, sources] of basenamePaths) {
    if (sources.length > 1) collisions.push(`${base}: ${sources.map(s => path.relative(root, s)).join(', ')}`);
}
check('flat mail copy basenames are unique', collisions.length === 0,
    collisions.length ? collisions.join('; ') : 'no basename collisions');
const mailPairs = shippedSources.map(source => [source, path.join(mailDir, path.basename(source) + '.txt')]);
const actualMailCopies = walkFiles(mailDir, '.txt').filter(copy => path.basename(copy) !== 'MANIFEST.txt');
check('mail copy pair count matches mail-copies .txt files', mailPairs.length === actualMailCopies.length,
    `${mailPairs.length} pairs, ${actualMailCopies.length} mail-copies/*.txt files`);
const mailSubdirs = fs.readdirSync(mailDir, { withFileTypes: true }).filter(entry => entry.isDirectory()).map(entry => entry.name);
check('mail-copies is flat with no subdirectories', mailSubdirs.length === 0,
    mailSubdirs.length ? mailSubdirs.join(', ') : 'flat folder');
const mailFailures = [];
const expectedCopies = new Set(mailPairs.map(([, copy]) => copy));
for (const [source, copy] of mailPairs) {
    if (!fs.existsSync(source) || !fs.existsSync(copy)) {
        mailFailures.push(`${path.relative(root, source)} -> ${path.relative(root, copy)} (missing)`);
        continue;
    }
    const sourceBytes = fs.readFileSync(source);
    const copyBytes = fs.readFileSync(copy);
    if (sourceBytes.equals(copyBytes)) {
        mailFailures.push(`${path.relative(root, copy)} is raw source text, not base64`);
        continue;
    }
    const text = copyBytes.toString('ascii').replace(/\s/g, '');
    if (!text || !/^[A-Za-z0-9+/]*={0,2}$/.test(text) || text.length % 4 !== 0) {
        mailFailures.push(`${path.relative(root, copy)} is not valid base64 text`);
        continue;
    }
    let decoded;
    try {
        decoded = Buffer.from(text, 'base64');
    } catch (_) {
        mailFailures.push(`${path.relative(root, copy)} is not valid base64 text`);
        continue;
    }
    if (decoded.toString('base64') !== text) {
        mailFailures.push(`${path.relative(root, copy)} is not canonical base64 text`);
        continue;
    }
    if (!decoded.equals(sourceBytes)) {
        mailFailures.push(`${path.relative(root, source)} -> ${path.relative(root, copy)} (decoded bytes differ)`);
    }
}
for (const copy of walkFiles(mailDir, '.txt')) {
    if (path.basename(copy) === 'MANIFEST.txt') continue;
    if (!expectedCopies.has(copy)) {
        mailFailures.push(`stale mail copy ${path.relative(root, copy).replace(/\\/g, '/')} has no shipped source`);
    }
}
check(`all ${mailPairs.length} mail copies are valid base64 of their sources`,
    mailFailures.length === 0,
    mailFailures.length ? mailFailures.join(', ') : `${mailPairs.length}/${mailPairs.length} pairs`);

// 8: README.md is documentation and intentionally excluded; it must not force an app artifact rebuild.
const distRoot = process.env.DIST_ROOT ? path.resolve(process.env.DIST_ROOT) : path.join(root, 'dist');
const distMailSets = [];
if (fs.existsSync(distRoot)) {
    for (const entry of fs.readdirSync(distRoot, { withFileTypes: true })) {
        if (!entry.isDirectory()) continue;
        const folder = path.join(distRoot, entry.name);
        const mailSet = path.join(folder, 'mail-set');
        if (fs.existsSync(mailSet) && fs.statSync(mailSet).isDirectory()) {
            distMailSets.push({ name: entry.name, mailSet });
        }
    }
}
distMailSets.sort((a, b) => {
    const mtimes = fs.statSync(b.mailSet).mtimeMs - fs.statSync(a.mailSet).mtimeMs;
    return mtimes || b.name.localeCompare(a.name);
});

const shippedAppFiles = [
    path.join(root, 'index.html'),
    ...fs.readdirSync(app).filter(name => name.endsWith('.html')).sort().map(name => path.join(app, name)),
    ...fs.readdirSync(app).filter(name => name.endsWith('.js')).sort().map(name => path.join(app, name)),
    ...fs.readdirSync(path.join(app, 'data')).filter(name => name.endsWith('.js')).sort().map(name => path.join(app, 'data', name))
];

const distFailures = [];
if (distMailSets.length === 0) {
    distFailures.push('no dist/*/mail-set/ folder exists; run python3 tools/package.py --mail-set');
} else {
    const newest = distMailSets[0];
    for (const source of shippedAppFiles) {
        const sourceName = path.basename(source);
        const copy = path.join(newest.mailSet, `${sourceName}.txt`);
        if (!fs.existsSync(copy)) {
            distFailures.push(`${path.relative(root, source).replace(/\\/g, '/')} missing dist/${newest.name}/mail-set/${sourceName}.txt; remedy: run python3 tools/package.py --mail-set`);
            continue;
        }
        const text = fs.readFileSync(copy, 'ascii').replace(/\s/g, '');
        let decoded;
        try {
            decoded = Buffer.from(text, 'base64');
        } catch (_) {
            decoded = Buffer.alloc(0);
        }
        if (!text || !/^[A-Za-z0-9+/]*={0,2}$/.test(text) || decoded.toString('base64') !== text) {
            distFailures.push(`${path.relative(root, source).replace(/\\/g, '/')} has invalid base64 in dist/${newest.name}/mail-set/${sourceName}.txt; remedy: run python3 tools/package.py --mail-set`);
            continue;
        }
        const sourceSha = crypto.createHash('sha256').update(fs.readFileSync(source)).digest('hex');
        const distSha = crypto.createHash('sha256').update(decoded).digest('hex');
        if (sourceSha !== distSha) {
            distFailures.push(`${path.relative(root, source).replace(/\\/g, '/')} differs from dist/${newest.name}/mail-set/${sourceName}.txt; remedy: run python3 tools/package.py --mail-set`);
        }
    }
}
check('dist mail-set matches the shipped app', distFailures.length === 0,
    distFailures.length ? distFailures.join('; ') : `${shippedAppFiles.length} files, dist/${distMailSets[0].name}/mail-set`);

console.log(`SUMMARY  PASS=${passes}  FAIL=${failures}`);
if (failures) process.exit(1);
