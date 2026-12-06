const fs = require('fs');
const path = require('path');
const vm = require('vm');

const root = path.join(__dirname, '..', '..');
const code = fs.readFileSync(path.join(root, 'app', 'storage.js'), 'utf8');
const store = {};
const warnings = [];
const sandbox = {
    localStorage: {
        getItem: k => (k in store ? store[k] : null),
        setItem: (k, v) => { store[k] = String(v); }
    },
    console: { warn: msg => warnings.push(String(msg)) }
};
sandbox.window = sandbox;
vm.createContext(sandbox);

let fail = 0;
function check(label, ok, detail = '') {
    if (!ok) fail++;
    console.log(`${ok ? 'PASS' : 'FAIL'}  ${label}${detail ? ' - ' + detail : ''}`);
}

try {
    vm.runInContext(code, sandbox);
    const utils = sandbox.window.StorageUtils;

    store.valid = '{"a":1}';
    const valid = utils.parse('valid', null);
    check('valid JSON parses', valid.value.a === 1 && valid.corrupt === false, 'valid');

    const missing = utils.parse('missing', { fallback: true });
    check('missing key uses fallback', missing.corrupt === false && missing.value.fallback === true, 'missing');

    store.garbage = '{bad';
    const garbage = utils.parse('garbage', []);
    check('garbage uses fallback and corrupt=true', garbage.corrupt === true && Array.isArray(garbage.value), 'garbage');

    check('escapeHtml neutralises markup and quotes',
        utils.escapeHtml(`<>&"'`) === '&lt;&gt;&amp;&quot;&#039;', 'escapeHtml');
    check('escapeHtml handles null', utils.escapeHtml(null) === '', 'null');

    let threw = false;
    try { utils.parse('missing', null); utils.parse('garbage', null); } catch (_) { threw = true; }
    check('parse never throws', !threw, 'parse');
} catch (err) {
    fail++;
    console.log(`FAIL  load storage.js - ${err.message}`);
}

if (fail) process.exit(1);
