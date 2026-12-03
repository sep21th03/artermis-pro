// Nạp mã nguồn JS của app Hunonic trong Node (không cần máy, không cần Metro).
//
// Mục đích: chạy *chính hàm của app* (FunctionCustom.isType*, SwitchCmdNew, IoGatewayModuleCmd…)
// để biết mỗi root_type thuộc luồng nào và app gửi lệnh MQTT gì — thay vì chép lại logic bằng tay.
// Mọi module React Native / native / Redux đều được thay bằng một Proxy rỗng: hàm thuần
// (hằng số, phân loại thiết bị, dựng lệnh) vẫn chạy đúng; phần UI/native thì không đụng tới.
'use strict';
const path = require('path');
const Module = require('module');

const APP = process.env.HUNONIC_APP_DIR || path.join(process.env.HOME, 'Developer', 'app-hunonic');
const appRequire = Module.createRequire(path.join(APP, 'package.json'));

// Stub: gọi được, đọc thuộc tính được, dùng làm class được — luôn trả về chính nó.
function stub(name) {
  const fn = function () { return proxy; };
  const proxy = new Proxy(fn, {
    get(_, key) {
      if (key === '__esModule') return true;
      if (key === 'default') return proxy;
      if (key === Symbol.toPrimitive) return () => '';
      if (key === 'then') return undefined; // không phải Promise
      // Redux giả: danh sách rỗng cho mọi slice (room.listDevice…), user cố định.
      if (key === 'getState') return () => ({user: {id: 20244}, device: {}, setting: {}, room: new Proxy({}, {get: () => []}), gateway: new Proxy({}, {get: () => []})});
      return proxy;
    },
    apply() { return proxy; },
    construct() { return proxy; },
  });
  proxy.toString = () => `[stub ${name}]`;
  return proxy;
}

// Module của app chỉ phục vụ UI/trạng thái: thay bằng stub để khỏi kéo cả cây React.
const STUB_APP = [/\/Redux\//, /\/Components\//, /NavigationService/, /\/Translations\//, /Images(\.js)?$/,
  /\/Modal\//, /CheckPlatform/, /\/Assets\//, /\/Theme\//, /\/Navigation\//,
  // Mạng / API / MQTT client: không gọi ra ngoài khi mô phỏng.
  /LinkApi/, /\/Apis\.js$/, /ApiDeviceHandler/, /ActionHandlerBase/, /\/Mqtt[A-Za-z]*\.js$/, /FlagGlobal/, /AsyncStorage/];

// Ngoại lệ trong Components/: file chỉ gồm hằng số / hàm thuần mà màn chọn thiết bị dùng để
// đặt nhãn (getNameSmokeSelect…) — cần chạy thật để mô phỏng đúng nhãn.
const REAL_APP = [/Components\/Collection\/handleCollection\.js$/, /Components\/HomeTab\/CollectionScreen\.js$/,
  /Components\/Collection\/EditCollection\.js$/];

const realResolve = Module._resolveFilename;
Module._resolveFilename = function (request, parent, ...rest) {
  const fromApp = parent && parent.filename && parent.filename.startsWith(path.join(APP, 'src'));
  if (fromApp && !request.startsWith('.') && !request.startsWith('/')) {
    // Thư viện thuần JS (lodash, moment, @babel/runtime, crypto-js...) dùng thật; còn lại
    // (react, react-native*, @react-native*, native module, SDK) là stub.
    const pure = /^(@babel\/runtime|lodash|moment|crypto-js|buffer|base-64|js-sha|md5|uuid|events)(\/|$)/.test(request);
    if (!pure) return `stub:${request}`;
  }
  if (fromApp && request.startsWith('.')) {
    const resolved = realResolve.call(this, request, parent, ...rest);
    if (STUB_APP.some(re => re.test(resolved)) && !REAL_APP.some(re => re.test(resolved))) return `stub:${resolved}`;
    return resolved;
  }
  return realResolve.call(this, request, parent, ...rest);
};
const realLoad = Module._load;
const stubs = new Map();
// Bản dịch tiếng Việt thật (nhãn trên màn hình) thay cho i18n của app; hỗ trợ khoá lồng "a.b" và {{biến}}.
let viCache;
function viTranslate(key, config) {
  viCache = viCache || JSON.parse(require('fs').readFileSync(path.join(APP, 'src/Translations/Language/vi.json'), 'utf8'));
  let text = String(key).split('.').reduce((o, k) => (o && typeof o === 'object' ? o[k] : undefined), viCache);
  if (typeof text !== 'string') text = typeof viCache[key] === 'string' ? viCache[key] : String(key);
  return config ? text.replace(/\{\{\s*(\w+)\s*\}\}/g, (_, k) => (config[k] ?? '')) : text;
}
Module._load = function (request, parent, isMain) {
  let resolved = request;
  try {
    resolved = Module._resolveFilename(request, parent, isMain);
  } catch (error) {
    // Ảnh/asset hoặc module không có trong node_modules máy này: coi như stub.
    if (parent && parent.filename && parent.filename.startsWith(path.join(APP, 'src'))) resolved = `stub:${request}`;
    else throw error;
  }
  if (resolved.startsWith('stub:') && /Translations\/Translate(\.js)?$/.test(resolved)) {
    return {__esModule: true, translate: viTranslate, default: {translate: viTranslate}};
  }
  if (resolved.startsWith('stub:')) {
    if (!stubs.has(resolved)) stubs.set(resolved, stub(resolved.slice(5)));
    return stubs.get(resolved);
  }
  return realLoad.call(this, request, parent, isMain);
};

// Babel của app (flow + JSX + ES module) — chỉ biên dịch file trong src/.
appRequire('@babel/register')({
  cwd: APP,
  only: [p => p.startsWith(path.join(APP, 'src'))],
  extensions: ['.js', '.jsx', '.ts', '.tsx'],
  // Metro bật inline/lazy require: app có import vòng (LanCmd ↔ LedHTCmd) chỉ chạy được khi lazy.
  presets: [[appRequire.resolve('@react-native/babel-preset'), {lazyImportExportTransform: () => true, disableImportExportTransform: false}]],
  babelrc: false,
  configFile: false,
  cache: false,
});
global.__DEV__ = false;

function load(rel) {
  return appRequire(path.join(APP, 'src', rel));
}

module.exports = {APP, load, stub, viTranslate};
