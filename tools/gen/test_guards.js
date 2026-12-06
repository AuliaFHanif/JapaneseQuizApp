const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..', '..');
let failures = 0;
function check(label, ok, detail) {
    if (!ok) failures++;
    console.log(`${ok ? 'PASS' : 'FAIL'}  ${label}${detail ? ' - ' + detail : ''}`);
}

const app = path.join(root, 'app');

// 1: listed localStorage JSON.parse sites must route through StorageUtils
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

// 5: gitignore entries
const gitignore = fs.readFileSync(path.join(root, '.gitignore'), 'utf8');
check('.gitignore lists Python cache entries',
    gitignore.split(/\r?\n/).includes('tools/gen/__pycache__/') && gitignore.split(/\r?\n/).includes('*.pyc'),
    '.gitignore');

// 6: app/data is JS-only; mail-safe copies belong in mail-copies/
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
check('mail copy pair count is 32', mailPairs.length === 32, `${mailPairs.length} pairs`);
const mailSubdirs = fs.readdirSync(mailDir, { withFileTypes: true }).filter(entry => entry.isDirectory()).map(entry => entry.name);
check('mail-copies is flat with no subdirectories', mailSubdirs.length === 0,
    mailSubdirs.length ? mailSubdirs.join(', ') : 'flat folder');
const mailFailures = [];
const expectedCopies = new Set(mailPairs.map(([, copy]) => copy));
for (const [source, copy] of mailPairs) {
    if (!fs.existsSync(source) || !fs.existsSync(copy) ||
        !fs.readFileSync(source).equals(fs.readFileSync(copy))) {
        mailFailures.push(`${path.relative(root, source)} -> ${path.relative(root, copy)}`);
    }
}
for (const copy of walkFiles(mailDir, '.txt')) {
    if (path.basename(copy) === 'MANIFEST.txt') continue;
    if (!expectedCopies.has(copy)) {
        mailFailures.push(`stale mail copy ${path.relative(root, copy).replace(/\\/g, '/')} has no shipped source`);
    }
}
check(`all ${mailPairs.length} mail copies are byte-identical to their sources`,
    mailFailures.length === 0,
    mailFailures.length ? mailFailures.join(', ') : `${mailPairs.length}/${mailPairs.length} pairs`);

if (failures) process.exit(1);
