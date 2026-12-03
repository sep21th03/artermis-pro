"""Kịch bản kiểm tra theo thời gian: hẹn giờ chạy đúng giờ, ngữ cảnh chạy đủ nhanh.

Mỗi kịch bản có 5 pha: chuẩn bị (đưa thiết bị về trạng thái *ngược* với kết quả mong
đợi, để một lần ĐẠT không thể là trạng thái có sẵn) → hành động → chờ / kích hoạt →
kiểm chứng → dọn dẹp (luôn chạy, kể cả khi lỗi).

Nguồn sự thật, theo thứ tự tin cậy:

1. **MQTT** (``hunonic_oracle``) — thiết bị tự báo trạng thái, giờ nhận tới mili-giây.
   Chỉ bật khi đã cấu hình tài khoản app-support.
2. **Màn Lịch sử của thiết bị** — server ghi từng lần bật/tắt, giờ tới giây, kèm nguồn
   ("bật bởi ..."). Luôn có, chỉ cần điều khiển app.

Giờ hẹn giờ chạy là mốc tuyệt đối ``HH:mm:00`` nên độ lệch = giờ ghi nhận − mốc, không
phụ thuộc đồng hồ điện thoại. Đồng hồ điện thoại chỉ dùng để chọn mốc.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
import math
import os
import re
import time

TIMER_TOLERANCE_S = float(os.getenv("ARTEMIS_TIMER_TOLERANCE_S", "10"))
SCENE_TOLERANCE_S = float(os.getenv("ARTEMIS_SCENE_TOLERANCE_S", "5"))
#: Thời gian tối thiểu từ lúc bắt đầu tạo hẹn giờ tới mốc (đo: tạo qua UI ~30–45s).
# Tạo hẹn giờ bằng Test ID đo được ~30s (02/12/2026, SM-A066B); dưới 15s tới mốc thì bước tự báo lỗi.
TIMER_LEAD_S = float(os.getenv("ARTEMIS_TIMER_LEAD_S", "60"))

_HISTORY_ENTRY = re.compile(r"^(?P<name>.+?)\s+(?P<state>bật|tắt)(?:\s+bởi\s+(?P<actor>.+))?$", re.IGNORECASE)
_HISTORY_TIME = re.compile(r"^(\d{2}):(\d{2}):(\d{2})\s*-\s*(\d{2})/(\d{2})/(\d{4})$")


def opposite(state: str) -> str:
    return "tắt" if state.casefold() == "bật" else "bật"


def say(message: str) -> None:
    # Console giết task im lặng quá 240s: mỗi pha chờ đều phải in tiến độ.
    print(message, flush=True)


def clock_text(epoch: float) -> str:
    return time.strftime("%H:%M:%S", time.localtime(epoch))


# ── Đồng hồ điện thoại ───────────────────────────────────────────────────
@dataclass
class PhoneClock:
    offset: float  # điện thoại đi trước máy này bao nhiêu giây
    utc_offset: int  # múi giờ điện thoại, giây

    @classmethod
    def read(cls, device) -> PhoneClock:
        samples = []
        for _ in range(3):
            before = time.time()
            output = device.run("shell", "date", "+%s.%N").strip()
            after = time.time()
            try:
                samples.append((after - before, float(output) - (before + after) / 2))
            except ValueError:
                continue
        if not samples:
            raise RuntimeError("Không đọc được giờ điện thoại.")
        zone = device.run("shell", "date", "+%z").strip()
        match = re.fullmatch(r"([+-])(\d{2})(\d{2})", zone)
        utc = (1 if not match or match.group(1) == "+" else -1) * (
            int(match.group(2)) * 3600 + int(match.group(3)) * 60) if match else -time.timezone
        return cls(min(samples)[1], utc)

    def now(self) -> float:
        return time.time() + self.offset

    def wall(self, epoch: float) -> time.struct_time:
        return time.gmtime(epoch + self.utc_offset)

    def epoch_of(self, wall: tuple[int, int, int, int, int, int]) -> float:
        year, month, day, hour, minute, second = wall
        return calendar.timegm((year, month, day, hour, minute, second, 0, 0, 0)) - self.utc_offset

    def next_slot(self, lead: float) -> tuple[float, str]:
        """Mốc phút tròn đầu tiên cách hiện tại ít nhất ``lead`` giây: (epoch, "HH:mm")."""
        local = self.now() + self.utc_offset + lead
        slot = math.ceil(local / 60) * 60
        return slot - self.utc_offset, time.strftime("%H:%M", time.gmtime(slot))


# ── Màn Lịch sử ──────────────────────────────────────────────────────────
@dataclass
class HistoryEntry:
    state: str
    actor: str
    epoch: float
    text: str


def parse_history(tree, package: str, clock: PhoneClock, name: str = "") -> list[HistoryEntry]:
    """Các dòng "<tên> bật|tắt bởi <nguồn>" + "HH:MM:SS - dd/mm/yyyy" theo thứ tự hiển thị."""
    texts = [element.get("text", "").strip() for element in tree.iter("node")
             if element.get("package") == package and element.get("text", "").strip()]
    entries = []
    for current, following in zip(texts, texts[1:]):
        entry, stamp = _HISTORY_ENTRY.match(current), _HISTORY_TIME.match(following)
        if not entry or not stamp:
            continue
        if name and entry.group("name").casefold() != name.casefold():
            continue
        hour, minute, second, day, month, year = map(int, stamp.groups())
        entries.append(HistoryEntry(entry.group("state").casefold(), (entry.group("actor") or "").strip(),
                                    clock.epoch_of((year, month, day, hour, minute, second)), current))
    return entries


_ROOM_COUNT = re.compile(r"^Thiết bị \((\d+)\)$")
#: Tên thiết bị (casefold) → phòng, do chương trình test điền từ danh sách API của nhà đang mở.
ROOT_TYPES: dict[str, str] = {}  # tên thiết bị (gọn, chữ thường) → root_type, từ API
ROOM_HINTS: dict[str, str] = {}


def list_rooms(flows, device) -> list[str]:
    """Tên các phòng có thiết bị, theo ô phòng trên tab Phòng ("<tên>" rồi "Thiết bị (n)")."""
    flows.select_tab(device, "rooms-tab")
    texts = [el.get("text", "").strip() for el in device.tree().iter("node")
             if el.get("package") == flows.PACKAGE and el.get("text", "").strip()]
    rooms = []
    for previous, current in zip(texts, texts[1:]):
        count = _ROOM_COUNT.match(current)
        if count and int(count.group(1)) > 0 and previous not in rooms:
            rooms.append(previous)
    return rooms


def open_room(flows, device, room: str) -> None:
    flows.select_tab(device, "rooms-tab")
    device.tap(device.scroll_to(f"phòng {room}", flows.labeled(room)))
    device.wait(f"màn phòng {room}", lambda n: n.get("resource-id", "").rsplit("/", 1)[-1].startswith("device-card-"))


class Scenario:
    """Thao tác dùng chung cho các kịch bản, trên ``fixed_hunonic.Device``."""

    def __init__(self, flows, device, clock: PhoneClock | None = None, oracle=None):
        self.flows, self.device = flows, device
        self.clock = clock or PhoneClock.read(device)
        self.oracle = oracle  # ``hunonic_oracle.Recorder`` hoặc None
        say(f"Đồng hồ điện thoại lệch máy chủ test {self.clock.offset:+.2f}s.")

    # Thẻ thiết bị trên Trang chủ/Phòng ------------------------------------
    def card(self, name: str):
        flows, device = self.flows, self.device
        match = flows.switch_card(device.tree(), name)
        if not match:
            # "Thiết bị hay dùng" ở Trang chủ trước (cuộn hết danh sách).
            flows.select_tab(device, "home-tab")
            match = self._scan_for(name)
        if not match:
            # Không có ở Trang chủ: vào thẳng phòng của thiết bị (biết từ API); không biết phòng
            # thì mới đi lần lượt từng phòng.
            hint = ROOM_HINTS.get(" ".join(name.split()).casefold())
            rooms = [hint] if hint else list_rooms(flows, device)
            for room in rooms:
                open_room(flows, device, room)
                match = self._scan_for(name)
                if match:
                    break
                device.run("shell", "input", "keyevent", "4")
        if not match:
            raise RuntimeError(f"Không thấy thẻ thiết bị {name} trong nhà đang mở.")
        if match[2] == "offline":
            raise RuntimeError(f"OFFLINE: {name} mất kết nối, không kiểm tra được.")
        return match

    def _scan_for(self, name: str, swipes: int = 8):
        """Cuộn danh sách hiện tại tới khi thấy thẻ ``name`` hoặc hết danh sách."""
        size = self.device.run("shell", "wm", "size").splitlines()[-1]
        width, height = map(int, re.search(r"(\d+)x(\d+)", size).groups())
        previous = None
        for _ in range(swipes):
            tree = self.device.tree()
            match = self.flows.switch_card(tree, name)
            if match:
                return match
            ids = tuple(sorted(el.get("resource-id", "") for el in tree.iter("node")
                               if "device-card-" in el.get("resource-id", "")))
            if ids == previous:
                return None
            previous = ids
            x = str(width // 2)
            self.device.run("shell", "input", "swipe", x, str(height * 3 // 4), x, str(height // 3), "350")
        return None

    def set_state(self, name: str, state: str) -> float:
        """Đặt trạng thái qua UI; trả giờ điện thoại ngay trước lần chạm (hoặc 0 nếu không cần chạm)."""
        node, card_id, current = self.card(name)
        if current == f"đang {state}":
            return 0.0
        before = self.clock.now()
        self.flows.set_switch_power(self.device, state, name, card_id)
        return before

    def prepare(self, name: str, state: str) -> None:
        """Đưa ``name`` về ``state`` và chắc chắn nó đã ở đó (UI + MQTT nếu có)."""
        say(f"Chuẩn bị: đưa {name} về {state}.")
        started = time.time()
        if self.set_state(name, state) and self.oracle:
            device = self.oracle_device(name)
            if device and not self.oracle.wait_state(device, state, started - 1, time.time() + 5):
                say(f"⚠ MQTT không thấy {name} báo {state} (có thể đã ở trạng thái này từ trước).")

    def oracle_device(self, name: str):
        if not self.oracle:
            return None
        return next((d for d in self.oracle.devices if d.name.casefold() == name.casefold()), None)

    # Lịch sử ---------------------------------------------------------------
    def history(self, name: str) -> list[HistoryEntry]:
        """Mở Chi tiết → Lịch sử của thiết bị, đọc rồi quay lại Trang chủ."""
        flows, device = self.flows, self.device
        node, _, _ = self.card(name)
        device.hold(node)
        entry = device.scroll_to("mục Lịch sử", lambda n: flows.identified("device-history")(n)
                                 or flows.labeled("Lịch sử")(n))
        device.tap(entry)
        device.wait("màn Lịch sử", lambda n: n.get("text", "").strip().casefold() == f"lịch sử {name}".casefold())
        entries = []
        for _ in range(3):
            entries = parse_history(device.tree(), flows.PACKAGE, self.clock, name)
            if entries:
                break
            time.sleep(1)
        device.run("shell", "input", "keyevent", "4")
        device.run("shell", "input", "keyevent", "4")
        flows.select_tab(device, "home-tab")
        return entries

    def first_history(self, name: str, state: str, since: float, attempts: int = 3) -> HistoryEntry | None:
        """Lần sớm nhất ``name`` chuyển sang ``state`` từ ``since`` (lịch sử mới nhất ở trên)."""
        for attempt in range(attempts):
            hits = [e for e in self.history(name) if e.state == state and e.epoch >= since]
            if hits:
                return min(hits, key=lambda e: e.epoch)
            if attempt < attempts - 1:
                say("Lịch sử chưa có bản ghi mới, đọc lại sau 5s.")
                time.sleep(5)
        return None

    def wait_until(self, phone_epoch: float, label: str) -> None:
        while (left := phone_epoch - self.clock.now()) > 0:
            say(f"Chờ {label}: còn {left:.0f}s.")
            time.sleep(min(15.0, left))


# ── Kịch bản ─────────────────────────────────────────────────────────────
def _judge(label: str, deviation: float, tolerance: float, source: str, extra: str = "") -> None:
    if abs(deviation) > tolerance:
        raise RuntimeError(f"{label} lệch {deviation:+.1f}s, vượt ±{tolerance:.0f}s (theo {source}){extra}.")
    print(f"PASS: {label} lệch {deviation:+.1f}s, trong ±{tolerance:.0f}s (theo {source}){extra}.")


#: Thời gian dành cho agent LLM tạo hẹn giờ khi form của thiết bị chưa có bộ thực thi Test ID.
TIMER_AGENT_LEAD_S = float(os.getenv("ARTEMIS_TIMER_AGENT_LEAD_S", "420"))


def _leave_to_list(flows, device) -> None:
    """Thoát form dở dang về màn có thanh tab (không lưu gì)."""
    for _ in range(4):
        if any(map(flows.identified("home-tab"), device.nodes())):
            return
        if hasattr(flows, "app_in_foreground") and not flows.app_in_foreground(device):
            return  # app đã thoát: Back thêm cũng vô ích; select_tab sẽ mở lại app
        device.run("shell", "input", "keyevent", "4")
        time.sleep(0.5)


def _device_profiles():
    try:
        import device_profiles
    except ImportError:
        from apps.test_console import device_profiles
    return device_profiles


def _timer_list(run, flows, device, name: str) -> dict:
    """Mở danh sách Hẹn giờ của ``name`` và chụp lại mọi lịch đang có."""
    _leave_to_list(flows, device)
    run.card(name)
    flows.open_timer_list(device, name)
    return flows.timer_snapshot(device)


def _new_timers(before: dict, after: dict) -> dict:
    return {key: labels for key, labels in after.items() if key not in before}


def _keep_one_new_timer(run, flows, device, name: str, before: dict, hhmm: str) -> None:
    new = _new_timers(before, _timer_list(run, flows, device, name))
    at_slot = [key for key, labels in new.items() if hhmm in labels]
    if not at_slot:
        _leave_to_list(flows, device)
        raise RuntimeError(f"LLM không tạo được lịch lúc {hhmm} (lịch mới: "
                           f"{', '.join(' '.join(v[:2]) for v in new.values()) or 'không có'}).")
    extra = [key for key in new if key != at_slot[0]]
    if extra:
        flows.delete_timer_rows(device, extra)
        say(f"⚠ LLM tạo thừa {len(extra)} lịch; đã xoá bằng Test ID trước mốc, giữ {at_slot[0]}.")
    say(f"✔ đúng một lịch mới lúc {hhmm} ({at_slot[0]}).")
    _leave_to_list(flows, device)


def _cleanup_new_timers(run, flows, device, name: str, before: dict, hhmm: str, agent) -> None:
    """Xoá mọi lịch xuất hiện sau khi giao LLM (so danh sách trước/sau), không đụng lịch cũ."""
    try:
        new = _new_timers(before, _timer_list(run, flows, device, name))
        if new:
            flows.delete_timer_rows(device, list(new))
        say(f"Dọn dẹp: đã xoá {len(new)} lịch phát sinh; danh sách hẹn giờ trở về {len(before)} lịch như trước.")
        return
    except RuntimeError as error:
        say(f"⚠ Dọn dẹp bằng Test ID chưa được ({error}); giao LLM xoá lịch {hhmm}.")
    try:
        _leave_to_list(flows, device)
        agent(f'Vào chi tiết thiết bị "{name}", mở Hẹn giờ, xoá hẹn giờ lúc {hhmm}. Không xoá hẹn giờ khác.')
        say("Dọn dẹp: LLM đã xoá hẹn giờ vừa tạo (chưa đối chiếu được danh sách).")
    except RuntimeError as error:
        say(f"⚠ Dọn dẹp: chưa xoá được hẹn giờ {hhmm} ({error}). Xoá tay nếu còn.")


def verify_timer_fire(flows, device, action: str, name: str, storage: str = "", oracle=None,
                      agent=None) -> None:
    """Tạo hẹn giờ ``action`` cho ``name`` ở mốc phút tới, kiểm tra thiết bị đổi trạng thái đúng giờ.

    ``agent(goal)``: khi form hẹn giờ của loại thiết bị này không khớp bộ thực thi Test ID
    (vd thiết bị nhiều đầu ra), việc *tạo* và *xoá* giao cho LLM; việc *đo* vẫn tất định.
    """
    action = action.casefold()
    run = Scenario(flows, device, oracle=oracle)
    run.prepare(name, opposite(action))
    slot, hhmm = run.clock.next_slot(TIMER_LEAD_S)
    where = f", lưu {storage}" if storage else ""
    say(f"Hành động: tạo hẹn giờ {action} {name} lúc {hhmm}{where} (mốc {clock_text(slot)} theo giờ điện thoại).")
    created_at = run.clock.now()
    created = None
    by_agent = False
    try:
        run.card(name)
        try:
            root = ROOT_TYPES.get(" ".join(name.split()).casefold(), "")
            if root and agent is not None:
                mode, reason = _device_profiles().timer_support(root, action)
                if mode == "llm":  # biết trước form không khớp: khỏi thử Test ID ~30s rồi mới giao
                    raise RuntimeError(f"hồ sơ app cho {root}: {reason}")
            created = flows.run_timer(device, "timer.create_device_timer", name, "", hhmm, action, storage)
        except RuntimeError as error:
            if agent is None:
                raise
            say(f"Form hẹn giờ của {name} không khớp bộ thực thi Test ID ({error}); giao việc tạo cho LLM.")
            before_agent = _timer_list(run, flows, device, name)
            say(f"Danh sách hẹn giờ trước khi giao LLM: {len(before_agent)} lịch.")
            _leave_to_list(flows, device)
            slot, hhmm = run.clock.next_slot(TIMER_AGENT_LEAD_S)
            say(f"Mốc mới cho LLM: {hhmm} ({clock_text(slot)}).")
            created, by_agent = "agent", True
            agent(f'Vào chi tiết thiết bị "{name}", mở Hẹn giờ, thêm một hẹn giờ lúc {hhmm} với hành động '
                  f'{action} (nếu thiết bị có nhiều đầu ra thì chọn tất cả đầu ra){where}, rồi Lưu lại. '
                  "Không tạo thêm hẹn giờ nào khác.")
            # LLM có thể lưu thừa (vd bấm Lưu hai lần): giữ đúng một lịch mới lúc hhmm, xoá phần thừa
            # ngay để lịch thừa không chạy trước mốc làm sai phép đo.
            _keep_one_new_timer(run, flows, device, name, before_agent, hhmm)
        margin = slot - run.clock.now()
        if margin < 15:
            raise RuntimeError(f"Tạo hẹn giờ mất {run.clock.now() - created_at:.0f}s, chỉ còn {margin:.0f}s tới mốc; "
                               "tăng ARTEMIS_TIMER_LEAD_S rồi chạy lại.")
        if (live := run.oracle_device(name)) is not None:
            # MQTT thấy sự kiện ngay khi thiết bị báo: dừng chờ luôn, không đợi hết ±10s.
            run.wait_until(slot - TIMER_TOLERANCE_S - 5, f"gần mốc {hhmm}")
            oracle.wait_state(live, action, created_at - run.clock.offset,
                              slot + TIMER_TOLERANCE_S + 2 - run.clock.offset)
        else:
            run.wait_until(slot + TIMER_TOLERANCE_S + 5, f"mốc {hhmm} + {TIMER_TOLERANCE_S:.0f}s")
    finally:
        if created and by_agent:
            _cleanup_new_timers(run, flows, device, name, before_agent, hhmm, agent)
        elif created:
            try:
                flows.run_timer(device, "timer.delete_device_timer", name, hhmm, "", "", "")
                say("Dọn dẹp: đã xoá hẹn giờ vừa tạo.")
            except RuntimeError as error:
                say(f"⚠ Dọn dẹp: chưa xoá được hẹn giờ {hhmm} ({error}). Xoá tay nếu còn.")
        _leave_to_list(flows, device)

    early = slot - TIMER_TOLERANCE_S
    target = run.oracle_device(name)
    if target is not None:
        event = oracle.first_state(target, action, created_at - run.clock.offset)
        if event is not None:
            deviation = event.t + run.clock.offset - slot
            _judge(f"hẹn giờ {action} {name} lúc {hhmm}", deviation, TIMER_TOLERANCE_S, "MQTT")
            return
        gap = " (MQTT có lúc mất kết nối)" if oracle.offline_during(created_at - run.clock.offset, time.time()) else ""
        say(f"⚠ MQTT không thấy {name} chuyển sang {action}{gap}; đối chiếu Lịch sử thiết bị.")

    entry = run.first_history(name, action, created_at - 2)
    if entry is None:
        raise RuntimeError(f"Lịch sử không có lần {name} chuyển sang {action} sau khi tạo hẹn giờ: hẹn giờ không chạy.")
    if entry.epoch < early:
        raise RuntimeError(f"{name} chuyển {action} lúc {clock_text(entry.epoch)}, trước mốc {hhmm} quá "
                           f"{TIMER_TOLERANCE_S:.0f}s ({entry.text}).")
    _judge(f"hẹn giờ {action} {name} lúc {hhmm}", entry.epoch - slot, TIMER_TOLERANCE_S,
           "Lịch sử thiết bị", f"; ghi nhận {clock_text(entry.epoch)} · {entry.text}")


def _scene_row(flows, device, scene: str) -> str:
    matches = []
    for row in device.tree().iter("node"):
        resource = row.get("resource-id", "").rsplit("/", 1)[-1]
        if row.get("package") != flows.PACKAGE or not resource.startswith("scene-open-"):
            continue
        if any(child.get("text", "").strip().casefold() == scene.casefold() for child in row.iter("node")):
            matches.append(resource.removeprefix("scene-open-"))
    if len(matches) != 1:
        raise RuntimeError(f"Cần đúng một ngữ cảnh tên {scene!r} trên danh sách (thấy {len(matches)}).")
    return matches[0]


def verify_scene_press(flows, device, scene: str, action: str, target: str, oracle=None) -> None:
    """Chạm chạy ngữ cảnh ``scene``, kiểm tra ``target`` chuyển ``action`` trong 5s."""
    action = action.casefold()
    run = Scenario(flows, device, oracle=oracle)
    run.prepare(target, opposite(action))
    flows.select_tab(device, "scenes-tab")
    scene_id = _scene_row(flows, device, scene)
    button = device.wait("nút chạy ngữ cảnh", flows.identified(f"scene-run-{scene_id}"))
    tapped = run.clock.now()
    device.tap(button)
    say(f"Kích hoạt: chạy ngữ cảnh {scene} lúc {clock_text(tapped)}.")
    time.sleep(SCENE_TOLERANCE_S + 2)
    flows.select_tab(device, "home-tab")
    _judge_reaction(run, target, action, tapped, f"ngữ cảnh {scene} → {target} {action}")


def verify_scene_automation(flows, device, trigger: str, trigger_state: str, target: str, action: str,
                            oracle=None) -> None:
    """Đổi ``trigger`` sang ``trigger_state``, kiểm tra ngữ cảnh tự động làm ``target`` chuyển ``action`` trong 5s."""
    trigger_state, action = trigger_state.casefold(), action.casefold()
    run = Scenario(flows, device, oracle=oracle)
    run.prepare(target, opposite(action))
    run.prepare(trigger, opposite(trigger_state))
    time.sleep(3)  # để mọi phản ứng của bước chuẩn bị kết thúc trước khi kích hoạt
    tapped = run.set_state(trigger, trigger_state)
    say(f"Kích hoạt: {trigger} {trigger_state} lúc {clock_text(tapped)}.")
    time.sleep(SCENE_TOLERANCE_S + 2)
    # Mốc kích hoạt chuẩn là lúc chính thiết bị điều kiện được ghi nhận đổi trạng thái.
    source = run.oracle_device(trigger)
    if source is not None:
        event = oracle.first_state(source, trigger_state, tapped - run.clock.offset - 1)
        if event:
            tapped = event.t + run.clock.offset
    else:
        entry = run.first_history(trigger, trigger_state, tapped - 2)
        if entry is None:
            raise RuntimeError(f"Lịch sử không ghi nhận {trigger} {trigger_state}: chưa kích hoạt được điều kiện.")
        tapped = entry.epoch
    _judge_reaction(run, target, action, tapped, f"tự động {trigger} {trigger_state} → {target} {action}")


def _judge_reaction(run: Scenario, target: str, action: str, since: float, label: str) -> None:
    device = run.oracle_device(target)
    if device is not None:
        event = run.oracle.first_state(device, action, since - run.clock.offset - 1)
        if event is not None:
            _judge(label, event.t + run.clock.offset - since, SCENE_TOLERANCE_S, "MQTT")
            return
        # Loại thiết bị có định dạng MQTT chưa giải mã được: Lịch sử vẫn đo được.
        say(f"⚠ MQTT không thấy {target} chuyển {action}; đối chiếu Lịch sử thiết bị.")
    entry = run.first_history(target, action, since - 1)
    if entry is None:
        raise RuntimeError(f"Lịch sử không có lần {target} chuyển {action} sau khi kích hoạt: ngữ cảnh không chạy.")
    # Lịch sử chỉ tới giây: độ trễ đo được có sai số ±1s.
    _judge(label, entry.epoch - since, SCENE_TOLERANCE_S, "Lịch sử thiết bị",
           f"; ghi nhận {clock_text(entry.epoch)} · {entry.text} · sai số ±1s")


# ── Oracle MQTT tuỳ chọn ─────────────────────────────────────────────────
def start_oracle(names: list[str], customer: str = "", home: str = ""):
    """Recorder MQTT cho các thiết bị, hoặc None nếu chưa cấu hình (dùng Lịch sử thay thế).

    ``customer``: tài khoản đang mở trong app (tra thiết bị qua tài khoản hỗ trợ)."""
    if os.getenv("ARTEMIS_ORACLE", "auto") == "history":
        return None
    try:
        try:
            import hunonic_oracle as oracle_module
        except ImportError:
            from apps.test_console import hunonic_oracle as oracle_module
        config = oracle_module.OracleConfig.from_env(customer)
        cloud = oracle_module.HunonicCloud(config)
        devices = [cloud.find(name, home) for name in names]
        recorder = oracle_module.Recorder(config, devices).start()
    except Exception as error:  # noqa: BLE001 - MQTT là nguồn bổ sung, Lịch sử vẫn đo được
        if os.getenv("ARTEMIS_ORACLE") == "mqtt":
            raise RuntimeError(f"Oracle MQTT bắt buộc nhưng không dùng được: {error}") from error
        say(f"Oracle: dùng Lịch sử thiết bị (MQTT chưa dùng được: {error}).")
        return None
    say(f"Oracle: MQTT {config.mqtt_host} cho {', '.join(names)}.")
    return recorder
