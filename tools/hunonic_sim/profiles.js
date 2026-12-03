// Dựng hồ sơ hẹn giờ + điều khiển cho MỌI root_type bằng chính mã nguồn của app (mô phỏng, không cần máy).
//
//   node tools/hunonic_sim/profiles.js > kb/hunonic-device-profiles.json
//
// Mỗi root_type:
//   timer.form    loại form hẹn giờ app hiển thị (EditAlarmNew.getRegimesAlarmView + RegimesAlarm):
//                 "action_sheet" | "blind_slider" | "ir_remote" | "fan_oem" | "thief" | "rada_wc"
//   timer.sheet   action sheet mở khi bấm ô Hành động (RegimesAlarm.handlePressActionSheet)
//   timer.options nhãn tiếng Việt của các lựa chọn (đúng như trên màn hình) + testID nếu có
//   timer.outputs true nếu form có "Chọn đầu ra" (bộ đa năng)
//   control       lệnh app gửi khi bật/tắt từ thẻ (HandlerDevice.turnListDevice), kênh 1 và 2:
//                 {channel, transport: "mqtt"|"lan", on: payload, off: payload}
'use strict';
// Mã app in rất nhiều console.log: dồn hết sang stderr để stdout chỉ còn JSON.
console.log = console.info = console.warn = console.debug = (...a) => process.stderr.write(a.map(String).join(' ').slice(0, 300) + '\n');
const path = require('path');
const fs = require('fs');
const {APP, load} = require('./load_app');  // eslint-disable-line no-unused-vars
const ex = require('./extract');

const translate = require('./load_app').viTranslate;

const Const = load('Define/Const.js');
const {FunctionCustom} = load('Common/FunctionCustom.js');
const roots = [...new Set(Object.entries(Const).filter(([k, v]) => k.startsWith('ROOT_TYPE_') && typeof v === 'string').map(([, v]) => v))].sort();

// ── Hẹn giờ: RegimesAlarm ────────────────────────────────────────────────
const REGIMES = 'Components/Alarm/ViewAlarm/RegimesAlarm.js';
const regimesSource = ex.read(REGIMES);
const sheets = ex.sheetOptions(regimesSource);
const helpers = ['handlePressActionSheet', 'getGeneralOptions', 'getBuoyOptions', 'getDriverLedOptions',
  'getDriverLedValueMapping', 'getLedHTOptions', 'getFanWifiOptions', 'getDoorOptions', 'gateOptions']
  .filter(name => regimesSource.includes(`const ${name} =`))
  .map(name => ex.functionSource(regimesSource, name)).join('\n');
const refs = [...regimesSource.matchAll(/const (actionSheet[A-Za-z0-9]*) = useRef\(null\);/g)].map(m => m[1]);
const sheetCases = Object.entries(sheets).map(([ref, expr]) => `${JSON.stringify(ref)}: () => (${expr})`).join(',\n');
const timerBody = `
  const opened = [];
  ${refs.map(r => `const ${r} = {current: {open: () => opened.push(${JSON.stringify(r)})}};`).join('\n  ')}
  const isSaveOnServer = SAVE_ON_SERVER;
  const ledHTMode = Number(DEVICE.ledMode) === 2 ? 2 : 1; // state của component (dòng ledHTMode trong RegimesAlarm)
  ${helpers}
  handlePressActionSheet();
  const SHEETS = {${sheetCases}};
  const sheet = opened[0] || '';
  const options = sheet && SHEETS[sheet] ? SHEETS[sheet]() : [];
  return {sheet, options: (options || []).map(o => ({text: String(o.text), testID: o.testID || ''}))};
`;

function timerForm(DEVICE) {
  if (DEVICE.root_type === Const.ROOT_TYPE_THIEF) return 'thief';
  if (DEVICE.root_type === Const.ROOT_TYPE_RADA_WC) return 'rada_wc';
  if (FunctionCustom.isTypeFanOem(DEVICE.root_type)) return 'fan_oem';
  if ([Const.ROOT_TYPE_BLIND, Const.ROOT_TYPE_BLIND_V2, Const.ROOT_TYPE_BLIND_V3, Const.ROOT_TYPE_CURTAIN_CONTROLLER].includes(DEVICE.root_type)) return 'blind_slider';
  if ([Const.ROOT_TYPE_IR_CHILD, Const.ROOT_TYPE_IR_CHILD_V2, Const.ROOT_TYPE_IR_CHILD_V3, Const.ROOT_TYPE_IR_CHILD_V4, Const.ROOT_TYPE_RF_CHILD].includes(DEVICE.root_type)) return 'ir_remote';
  return 'action_sheet';
}

function timer(DEVICE, server) {
  const form = timerForm(DEVICE);
  const out = {form, outputs: Boolean(FunctionCustom.isTypeIogateway && FunctionCustom.isTypeIogateway(DEVICE.root_type))};
  if (form !== 'action_sheet') return out;
  try {
    Object.assign(out, ex.evaluateIn(REGIMES, timerBody, {DEVICE, translate, SAVE_ON_SERVER: server}));
  } catch (error) {
    out.error = String(error.message || error).slice(0, 200);
  }
  return out;
}

// ── Bật/tắt từ thẻ: HandlerDevice.turnListDevice ─────────────────────────
const HANDLER = 'Components/Device/HandlerDevice.js';
const handlerSource = ex.read(HANDLER);
const turnBody = `
  const sent = [];
  const MqttControlNew = {sendCmd: (device, cmd) => sent.push({transport: 'mqtt', cmd})};
  const controlDeviceLan = (device, cmd) => sent.push({transport: 'lan', cmd});
  const vibrateRun = () => {};
  const setTimeout = fn => fn();
  const checkOnline = () => true;
  const store = {getState: () => ({user: {id: 20244}})};
  ${ex.functionSource(handlerSource, 'turnListDevice')}
  turnListDevice([DEVICE], IS_ON);
  return sent;
`;

function control(DEVICE) {
  const result = [];
  for (const channel of [1, 2]) {
    const device = Object.assign({}, DEVICE, {index_in_root: channel});
    const row = {channel};
    for (const [key, on] of [['on', true], ['off', false]]) {
      try {
        const sent = ex.evaluateIn(HANDLER, turnBody, {DEVICE: device, IS_ON: on});
        if (sent.length) {
          row.transport = sent[0].transport;
          row[key] = sent.map(s => { try { return JSON.parse(s.cmd); } catch (_) { return String(s.cmd); } });
        }
      } catch (error) {
        row.error = String(error.message || error).slice(0, 200);
      }
    }
    result.push(row);
  }
  return result.filter(r => r.on || r.off || r.error);
}

// ── Ngữ cảnh: màn chọn thiết bị ListDeviceSelect ─────────────────────────
// Mỗi lần chạm một thiết bị app gọi handleSelectDevice(item) → changeSelectDevice(item, select);
// nhãn hiển thị là getNameStatusSelect(item). Chạm tối đa 4 lần để thấy vòng nhãn, hoặc app mở
// sheet / màn riêng (DALI, cửa, bộ đa năng…) thay vì đổi nhãn.
const PICKER = 'SelectDevice/ListDeviceSelect.js';
const pickerSource = ex.read(PICKER);
// Mọi `function X(` khai báo ngay trong component (thụt 4 cách): nhãn trạng thái gọi qua nhiều
// hàm phụ (getNameDeviceSensorSelect…). Hàm render JSX cũng được khai báo nhưng không bị gọi.
const pickerFunctions = [...pickerSource.matchAll(/^    function ([A-Za-z0-9_]+)\s*\(/gm)].map(m => m[1])
  .filter(name => !/^(render|View|Item)/.test(name));
const pickerBody = `
  ${pickerFunctions.map(name => {
    try {
      const code = ex.functionSource(pickerSource, name);
      ex.compileCheck(code);  // bỏ hàm cắt ra không trọn (JSX lồng…)
      return code;
    } catch (_) { return ''; }
  }).join('\n')}
  const seen = [];
  for (let i = 0; i < 4; i++) {
    const before = TRACE.length;
    handleSelectDevice(ITEM);
    const opened = TRACE.slice(before).filter(t => t.open || t.navigate || (t.call && /(^|\.)setIsVisible|\.show$|\.open$/.test(t.call)));
    let label = '';
    try { label = String(getNameStatusSelect(ITEM) ?? ''); } catch (e) { label = '!' + e.message.slice(0, 60); }
    seen.push({select: ITEM.select, label, opened: opened.map(t => t.open || (t.navigate ? 'màn ' + t.navigate : t.call))});
    if (opened.length) break;
  }
  return seen;
`;

function picker(DEVICE, TYPE, from) {
  const trace = [];
  const item = Object.assign({}, DEVICE, {select: Const.ACTION_NULL ?? 0, name: 'Thiết bị', isSelect: false});
  const extra = {
    ITEM: item, TRACE: trace, TYPE, from, translate, devices: [item], listDeviceSuggest: [], listDeviceCar: [],
    changeSelectDevice: (d, select) => { d.select = select; },
    isOwenDevice: () => true, flashMessageShowWarning: (m) => trace.push({warn: String(m)}),
    isActionSelect: TYPE === 'TYPE_ACTION', listAction: [], dataActionAC: [], dataActionButton: [],
    allowDeviceTopicByCollection: true, isSelectDaliMasterForLighting: false, isSelectLightingDeviceOnly: false,
  };
  try {
    const steps = ex.evaluateWith(PICKER, pickerBody, extra, trace);
    const warn = trace.find(t => t.warn);
    return {steps, ...(warn ? {warning: warn.warn} : {})};
  } catch (error) {
    return {error: String(error.message || error).slice(0, 200)};
  }
}

const consts = Object.fromEntries(Object.entries(Const).filter(([k, v]) => k.startsWith('ROOT_TYPE_') && typeof v === 'string').map(([k, v]) => [v, k]));
// `type` của thiết bị do server gán (switch, sdoor, mos…): lấy từ danh sách API đã gặp
// (kb/hunonic-device-types.json, chỉ root_type → type); chưa gặp thì công tắc = 'switch', còn lại = root_type.
let apiTypes = {};
try { apiTypes = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'kb', 'hunonic-device-types.json'), 'utf8')); } catch (_) {}
const typeOf = root => apiTypes[root] || (FunctionCustom.isTypeSwitch(root) ? Const.TYPE_SWITCH || 'switch' : root);
const profiles = {};
for (const root of roots) {
  const DEVICE = {root_type: root, type: typeOf(root), index_in_root: 1, num_device: 2, version: 9999, status: 1,
    category: {id: ''}, typeLed: 0, value: '{"turn":2}', topicpub: 'u/1/R/1/ok', topicsub: 'u/1/R/1', id: '1', root_id: '1', meta: '{}',
    // Thiết bị mesh/LAN: địa chỉ trong mạng của gateway (LanCmd.cmdControl đọc device_addr).
    gateway_info: {value: '{"device_addr":4097}'}, gateway_child_info: {value: '{"device_addr":4097}'}};
  profiles[root] = {
    const: consts[root],
    type: DEVICE.type,
    timer: timer(DEVICE, true),
    timer_device_storage: timer(DEVICE, false).options?.map(o => o.text),
    control: control(DEVICE),
    scene: {
      auto_condition: picker(DEVICE, 'TYPE_CONDITION', 'COLLECTION_AUTO'),
      auto_action: picker(DEVICE, 'TYPE_ACTION', 'COLLECTION_AUTO'),
      manual_action: picker(DEVICE, 'TYPE_ACTION', 'COLLECTION_BASE'),
    },
  };
}
let sha = '';
try { sha = require('child_process').execSync('git rev-parse --short HEAD', {cwd: APP}).toString().trim(); } catch (_) {}
process.stdout.write(JSON.stringify({source: `app-hunonic@${sha}`, generated_by: 'tools/hunonic_sim/profiles.js', profiles}, null, 1) + '\n');
