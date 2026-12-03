// Lấy một số hàm/biểu thức ra khỏi file nguồn của app rồi chạy chúng với đúng các giá trị
// mà file đó import (đã nạp thật qua load_app), trừ những tên ta cố ý thay (bắt lệnh gửi đi,
// bỏ setTimeout…). Dùng cho hàm nằm *bên trong* component React (vd handlePressActionSheet của
// RegimesAlarm) — không render được component nhưng logic bên trong là JS thuần.
'use strict';
const fs = require('fs');
const path = require('path');
const {APP, load} = require('./load_app');
const babel = require(require.resolve('@babel/core', {paths: [APP]}));

function parseImports(source) {
  const bindings = [];
  const re = /^import\s+([\s\S]*?)\s+from\s+["']([^"']+)["'];?/gm;
  let m;
  while ((m = re.exec(source))) {
    const [, clause, spec] = m;
    if (clause.startsWith('type ')) continue;
    let rest = clause.trim();
    const named = rest.match(/\{([\s\S]*)\}/);
    const head = rest.replace(/\{[\s\S]*\}/, '').replace(/,\s*$/, '').trim();
    if (head.startsWith('* as ')) bindings.push({spec, local: head.slice(5).trim(), name: '*'});
    else if (head) bindings.push({spec, local: head.replace(/,$/, '').trim(), name: 'default'});
    if (named) {
      for (const part of named[1].split(',')) {
        const item = part.replace(/\/\/.*$/gm, '').trim();
        if (!item || item.startsWith('type ')) continue;
        const [name, local] = item.split(/\s+as\s+/);
        bindings.push({spec, local: (local || name).trim(), name: name.trim()});
      }
    }
  }
  return bindings;
}

function importValues(file, source) {
  const values = {};
  const modules = {};
  for (const {spec, local, name} of parseImports(source)) {
    let mod;
    try {
      const target = spec.startsWith('.') ? path.relative(path.join(APP, 'src'), path.resolve(path.dirname(file), spec)) : null;
      mod = modules[spec] = modules[spec] || (target ? load(target) : load(`../node_modules/${spec}`));
    } catch (error) {
      mod = require('./load_app').stub(spec);
    }
    values[local] = name === '*' ? mod : name === 'default' ? (mod && mod.__esModule ? mod.default : mod) : mod[name];
  }
  return values;
}

// Đoạn từ vị trí `start` tới hết khối cân bằng ngoặc đầu tiên (bỏ qua chuỗi/comment/template).
function balanced(source, start, open = '{') {
  const close = {'{': '}', '(': ')', '[': ']'}[open];
  let i = source.indexOf(open, start), depth = 0;
  for (; i < source.length; i++) {
    const c = source[i], n = source[i + 1];
    if (c === '/' && n === '/') { i = source.indexOf('\n', i); continue; }
    if (c === '/' && n === '*') { i = source.indexOf('*/', i) + 1; continue; }
    if (c === '"' || c === "'" || c === '`') {
      for (i++; i < source.length && source[i] !== c; i++) if (source[i] === '\\') i++;
      continue;
    }
    if (c === open) depth++;
    else if (c === close && --depth === 0) return source.slice(start, i + 1);
  }
  throw new Error(`Không khớp ngoặc từ vị trí ${start}`);
}

// `const NAME = (...) => {...}` hoặc `function NAME(...) {...}` hoặc `export function NAME`.
function functionSource(source, name) {
  const decl = new RegExp(`(?:export\\s+)?(?:const|let)\\s+${name}\\s*=\\s*(?:async\\s*)?(?:\\([^)]*\\)|[A-Za-z_]+)\\s*=>\\s*`, 'm');
  let m = decl.exec(source);
  if (m) {
    const bodyStart = m.index + m[0].length;
    const body = source[bodyStart] === '{' ? balanced(source, bodyStart) : balanced(source, bodyStart, source[bodyStart]);
    return source.slice(m.index, bodyStart).replace(/^export\s+/, '') + body + ';';
  }
  m = new RegExp(`(?:export\\s+)?(?:async\\s+)?function\\s+${name}\\s*\\(`, 'm').exec(source);
  if (m) {
    const brace = source.indexOf('{', source.indexOf(')', m.index));
    return source.slice(m.index, brace).replace(/^export\s+/, '') + balanced(source, brace);
  }
  throw new Error(`Không thấy hàm ${name}`);
}

// Biểu thức `options={...}` của <ActionSheetCustom ref={REF} ...>.
function sheetOptions(source) {
  const sheets = {};
  const starts = [...source.matchAll(/<ActionSheetCustom\b/g)].map(m => m.index);
  starts.forEach((start, i) => {
    const end = starts[i + 1] ?? source.length;
    const block = source.slice(start, end);
    const ref = block.match(/ref=\{([A-Za-z0-9_]+)\}/);
    const at = block.indexOf('options={');
    if (!ref || at < 0) return;
    sheets[ref[1]] = balanced(block, at + 'options='.length).slice(1, -1).trim();
  });
  return sheets;
}

function compile(code) {
  return babel.transformSync(code, {
    babelrc: false, configFile: false, cwd: APP,
    presets: [[require.resolve('@react-native/babel-preset', {paths: [APP]}), {disableImportExportTransform: true}]],
    sourceType: 'script', parserOpts: {allowReturnOutsideFunction: true},
  }).code;
}

// Chạy `body` (mã JS, có thể return) trong phạm vi gồm mọi import của `rel` + `extra`.
const scopes = new Map();
const compiled = new Map();
function evaluateIn(rel, body, extra = {}) {
  if (!scopes.has(rel)) {
    const file = path.join(APP, 'src', rel);
    scopes.set(rel, importValues(file, fs.readFileSync(file, 'utf8')));
  }
  const scope = Object.assign({require: require('module').createRequire(path.join(APP, 'src', rel))}, scopes.get(rel), extra);
  const names = Object.keys(scope).filter(n => /^[A-Za-z_$][\w$]*$/.test(n)).sort();
  const key = rel + '\0' + names.join(',') + '\0' + body;
  if (!compiled.has(key)) compiled.set(key, new Function(...names, compile(`return (function(){${body}\n})();`)));
  return compiled.get(key)(...names.map(n => scope[n]));
}

// Như evaluateIn nhưng mọi tên tự do không có trong import/extra (ref, state, hàm UI của component)
// được cấp một "đầu dò": gọi được, .current.open() được, và ghi lại vào `trace` để biết app đã
// mở sheet nào / chuyển màn nào. Cần thiết cho hàm bên trong component lớn (ListDeviceSelect).
function probe(name, trace) {
  const fn = function (...args) { trace.push({call: name, args: args.map(a => (typeof a === 'object' ? '[obj]' : a)).slice(0, 2)}); return undefined; };
  return new Proxy(fn, {
    get(_, key) {
      if (key === 'current') return {open: () => trace.push({open: name}), close: () => {}, show: () => trace.push({open: name})};
      if (key === 'navigate' || key === 'push') return (screen) => trace.push({navigate: String(screen)});
      if (typeof key === 'symbol') return undefined;
      return probe(`${name}.${String(key)}`, trace);
    },
  });
}

const withCompiled = new Map();
function evaluateWith(rel, body, extra = {}, trace = []) {
  if (!scopes.has(rel)) {
    const file = path.join(APP, 'src', rel);
    scopes.set(rel, importValues(file, fs.readFileSync(file, 'utf8')));
  }
  const imports = scopes.get(rel);
  const scope = new Proxy({}, {
    has: (_, key) => typeof key === 'string' && key !== 'undefined' && key !== 'arguments',
    get(_, key) {
      if (key === Symbol.unscopables) return undefined;
      if (key in extra) return extra[key];
      if (key in imports) return imports[key];
      if (key in globalThis) return globalThis[key];
      return probe(String(key), trace);
    },
    set(_, key, value) { extra[key] = value; return true; },
  });
  if (!withCompiled.has(body)) {
    // Babel có thể chèn biến helper (var _x = require(...)) trước biểu thức: gán vào biến rồi trả về.
    const code = babel.transformSync(`var __entry = function(){ with (__scope) { return (function(){${body}\n})(); } };`, {
      babelrc: false, configFile: false, cwd: APP, sourceType: 'script',
      presets: [[require.resolve('@react-native/babel-preset', {paths: [APP]}), {disableImportExportTransform: true}]],
      parserOpts: {strictMode: false},
    }).code.replace(/^"use strict";/, '');
    withCompiled.set(body, new Function('__scope', 'require', `${code}\nreturn __entry;`));
  }
  return withCompiled.get(body)(scope, require('module').createRequire(path.join(APP, 'src', rel)))();
}

function compileCheck(code) {
  babel.transformSync(code, {babelrc: false, configFile: false, cwd: APP, sourceType: 'script',
    presets: [[require.resolve('@react-native/babel-preset', {paths: [APP]}), {disableImportExportTransform: true}]]});
}

module.exports = {compileCheck, evaluateWith, parseImports, importValues, functionSource, sheetOptions, evaluateIn, balanced, read: rel => fs.readFileSync(path.join(APP, 'src', rel), 'utf8')};
