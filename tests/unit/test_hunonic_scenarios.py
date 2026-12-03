"""Kịch bản kiểm tra theo thời gian: định tuyến câu lệnh, đọc Lịch sử, chấm độ lệch, oracle MQTT.

Thiết bị và đồng hồ là giả: test kiểm phần *quyết định* (mốc, sai số, nguồn sự thật, dọn
dẹp), còn thao tác UI thật đã có test riêng của flow hẹn giờ/công tắc.
"""

from __future__ import annotations

import re
import importlib
import time

import pytest

fixed = importlib.import_module("apps.test_console.fixed_hunonic")
scenarios = importlib.import_module("apps.test_console.hunonic_scenarios")
oracle = importlib.import_module("apps.test_console.hunonic_oracle")

UTC7 = 7 * 3600


# ── Định tuyến câu lệnh ──────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("goal", "expected"),
    [
        ("kiểm tra hẹn giờ bật Ổ cắm 12 chạy đúng giờ", ("timer.verify_fire", ("bật", "Ổ cắm 12", ""))),
        ("Kiểm tra hẹn giờ tắt Công tắc 13 lưu trên server", ("timer.verify_fire", ("tắt", "Công tắc 13", "server"))),
        ("test hẹn giờ bật Công tắc 8 lưu thiết bị có chạy đúng giờ không",
         ("timer.verify_fire", ("bật", "Công tắc 8", "thiết bị"))),
        ('kiểm tra ngữ cảnh "Test cong tac 8 bat 1651" bật Công tắc 8',
         ("scene.verify_press", ("Test cong tac 8 bat 1651", "bật", "Công tắc 8"))),
        ("kiểm tra tự động khi Công tắc 10 bật thì bật Ổ cắm 12",
         ("scene.verify_automation", ("Công tắc 10", "bật", "Ổ cắm 12", "bật"))),
    ],
)
def test_scenario_sentences(goal, expected):
    assert fixed.resolve_goal(goal, "timer.create_device_timer") == expected


def test_kb_hint_does_not_hijack_a_scenario():
    goal = 'kiểm tra ngữ cảnh "Yyy" bật Công tắc 8'
    assert fixed.resolve_goal(goal, "scene.create_press")[0] == "scene.verify_press"


def test_plain_timer_creation_is_unchanged():
    assert fixed.resolve_goal("tạo hẹn giờ cho Ổ cắm 12; giờ=07:30")[0] == "timer.create_device_timer"


# ── Đồng hồ ──────────────────────────────────────────────────────────────
def test_next_slot_is_a_whole_minute_at_least_lead_seconds_ahead(monkeypatch):
    clock = scenarios.PhoneClock(offset=0.0, utc_offset=UTC7)
    monkeypatch.setattr(scenarios.time, "time", lambda: 1_796_120_037.6)  # 17:13:57.6 giờ VN
    slot, hhmm = clock.next_slot(90)
    assert slot % 60 == 0 and slot - 1_796_120_037.6 >= 90
    assert hhmm == "17:16"


def test_clock_reads_offset_and_zone():
    class Phone:
        def run(self, *args):
            return "+0700" if args[-1] == "+%z" else f"{time.time() + 2.5:.6f}"

    clock = scenarios.PhoneClock.read(Phone())
    assert abs(clock.offset - 2.5) < 0.2 and clock.utc_offset == UTC7


# ── Màn Lịch sử ──────────────────────────────────────────────────────────
class Tree:
    def __init__(self, *texts):
        self.texts = texts

    def iter(self, tag):
        return [{"package": fixed.PACKAGE, "text": text} for text in self.texts]


def test_history_rows_are_parsed_in_phone_time():
    clock = scenarios.PhoneClock(0, UTC7)
    tree = Tree("Lịch sử Công tắc 8", "01/12/2026",
                "Công tắc 8 bật bởi Hẹn giờ", "17:56:03 - 01/12/2026",
                "Công tắc 8 tắt bởi Hunonic Admin taodc", "10:35:26 - 01/12/2026",
                "Công tắc 9 bật bởi X", "10:00:00 - 01/12/2026")
    entries = scenarios.parse_history(tree, fixed.PACKAGE, clock, "Công tắc 8")
    assert [(e.state, e.actor) for e in entries] == [("bật", "Hẹn giờ"), ("tắt", "Hunonic Admin taodc")]
    assert time.strftime("%H:%M:%S", time.gmtime(entries[0].epoch + UTC7)) == "17:56:03"


# ── Kịch bản hẹn giờ với UI giả ──────────────────────────────────────────
class FakeClock(scenarios.PhoneClock):
    def __init__(self, start):
        super().__init__(0.0, UTC7)
        self.t = start

    def now(self):
        return self.t


class Flows:
    """Thay ``fixed_hunonic`` ở mức flow: ghi lại thao tác, đẩy đồng hồ giả."""

    PACKAGE = fixed.PACKAGE
    identified, labeled = staticmethod(fixed.identified), staticmethod(fixed.labeled)

    def __init__(self, clock, fire_at=None, fire_state="bật"):
        self.clock, self.fire_at, self.fire_state = clock, fire_at, fire_state
        self.calls = []

    def run_timer(self, device, workflow, name, existing, new_time, action, storage):
        self.calls.append((workflow, new_time or existing, action, storage))
        self.clock.t += 40
        return "alarm-row-server_1" if workflow.endswith("create_device_timer") else None


@pytest.fixture
def timer_run(monkeypatch):
    start = 1_796_120_000.0  # 17:13:20 giờ VN → mốc 17:15
    clock = FakeClock(start)
    flows = Flows(clock)
    history: list = []
    monkeypatch.setattr(scenarios.PhoneClock, "read", classmethod(lambda cls, device: clock))
    monkeypatch.setattr(scenarios.Scenario, "prepare", lambda self, name, state: flows.calls.append(("prepare", state)))
    monkeypatch.setattr(scenarios.Scenario, "history", lambda self, name: list(history))
    monkeypatch.setattr(scenarios.Scenario, "card", lambda self, name: ({}, "device-card-1", "đang tắt"))
    monkeypatch.setattr(scenarios, "_leave_to_list", lambda flows, device: None)
    monkeypatch.setattr(scenarios.Scenario, "wait_until", lambda self, epoch, label: setattr(clock, "t", epoch))
    monkeypatch.setattr(scenarios.time, "sleep", lambda s: None)

    class Device:
        def run(self, *args):
            flows.calls.append(args)
            return ""

    return clock, flows, Device(), history


def _entry(state, epoch):
    return scenarios.HistoryEntry(state, "Hẹn giờ", epoch, f"Công tắc 8 {state} bởi Hẹn giờ")


SLOT = 1_796_120_100.0  # 17:15:00


def test_timer_on_time_passes_and_cleans_up(timer_run, capsys):
    clock, flows, device, history = timer_run
    history.append(_entry("bật", SLOT + 4))
    scenarios.verify_timer_fire(flows, device, "bật", "Công tắc 8", "server")
    out = capsys.readouterr().out
    assert "PASS: hẹn giờ bật Công tắc 8 lúc 17:15 lệch +4.0s" in out
    assert flows.calls[0] == ("prepare", "tắt")  # trạng thái ngược trước khi hẹn
    assert ("timer.create_device_timer", "17:15", "bật", "server") in flows.calls
    assert ("timer.delete_device_timer", "17:15", "", "") in flows.calls


@pytest.mark.parametrize(("fired", "message"), [
    (SLOT + 11, "vượt ±10s"),
    (SLOT - 30, "trước mốc"),
    (None, "hẹn giờ không chạy"),
])
def test_timer_late_early_or_missing_fails(timer_run, fired, message):
    clock, flows, device, history = timer_run
    if fired:
        history.append(_entry("bật", fired))
    with pytest.raises(RuntimeError, match=message):
        scenarios.verify_timer_fire(flows, device, "bật", "Công tắc 8")
    assert ("timer.delete_device_timer", "17:15", "", "") in flows.calls


def test_timer_fails_fast_when_creation_eats_the_lead(timer_run, monkeypatch):
    clock, flows, device, history = timer_run
    original = flows.run_timer

    def slow(*args):
        clock.t += 60
        return original(*args)

    monkeypatch.setattr(flows, "run_timer", slow)
    with pytest.raises(RuntimeError, match="ARTEMIS_TIMER_LEAD_S"):
        scenarios.verify_timer_fire(flows, device, "bật", "Công tắc 8")
    assert ("timer.delete_device_timer", "17:15", "", "") in flows.calls


def test_timer_uses_mqtt_when_available(timer_run, capsys):
    clock, flows, device, history = timer_run
    target = oracle.CloudDevice("1", "Công tắc 8", "switch", "R", "1", "1", "u/1/R/1", "u/1/R/1/ok")

    class Recorder:
        devices = [target]

        def first_state(self, device, state, since):
            return oracle.Event(SLOT + 1.25, "u/1/R/1/ok", "report", '{"turn":1}', "bật")

        def wait_state(self, device, state, since, until):
            return self.first_state(device, state, since)

        def offline_during(self, a, b):
            return False

    history.append(_entry("bật", SLOT + 9))  # phải bị bỏ qua: MQTT chính xác hơn
    scenarios.verify_timer_fire(flows, device, "bật", "Công tắc 8", oracle=Recorder())
    out = capsys.readouterr().out
    assert "lệch +1.2s" in out and "theo MQTT" in out


class AgentTimerFlows(Flows):
    """Form không khớp Test ID → LLM tạo lịch; danh sách hẹn giờ giả để đối chiếu trước/sau."""

    def __init__(self, clock, created_by_agent):
        super().__init__(clock)
        self.rows = {"alarm-row-server_old": ["07:00", "- Bật"]}  # lịch có sẵn, không được đụng
        self.created_by_agent = created_by_agent

    def run_timer(self, device, workflow, name, existing, new_time, action, storage):
        if workflow.endswith("create_device_timer"):
            raise RuntimeError("Không tìm thấy alarm-action-on")
        return super().run_timer(device, workflow, name, existing, new_time, action, storage)

    def open_timer_list(self, device, name):
        self.calls.append(("open_list", name))

    def timer_snapshot(self, device):
        return dict(self.rows)

    def delete_timer_rows(self, device, keys):
        self.calls.append(("delete", tuple(keys)))
        for key in keys:
            self.rows.pop(key, None)
        return list(keys)

    def agent(self, goal):
        self.calls.append(("agent", goal))
        if "thêm một hẹn giờ" in goal:
            hhmm = re.search(r"lúc (\d\d:\d\d)", goal).group(1)
            self.rows.update(self.created_by_agent(hhmm))


def test_agent_timer_extra_rows_are_removed_before_the_slot(timer_run, monkeypatch, capsys):
    clock, _, device, history = timer_run
    flows = AgentTimerFlows(clock, lambda hhmm: {"alarm-row-server_a": ["17:19", "- Bật"],
                                                 "alarm-row-server_b": [hhmm, "- Bật"]})
    monkeypatch.setattr(scenarios, "TIMER_AGENT_LEAD_S", 420)
    history.append(_entry("bật", 1_796_120_460 + 3))  # mốc LLM 17:21 (sau 40s tạo thử + 420s)
    scenarios.verify_timer_fire(flows, device, "bật", "Công tắc 8", agent=flows.agent)
    out = capsys.readouterr().out
    deletes = [call for call in flows.calls if call[0] == "delete"]
    # Lịch thừa bị xoá ngay sau khi LLM lưu; lịch đúng giờ bị xoá khi dọn dẹp.
    assert deletes[0] == ("delete", ("alarm-row-server_a",))
    assert "tạo thừa 1 lịch" in out
    assert set(flows.rows) == {"alarm-row-server_old"}
    assert "trở về 1 lịch như trước" in out
    assert not [c for c in flows.calls if c[0] == "agent" and "xoá" in c[1]]  # không cần LLM để xoá


def test_agent_timer_without_the_requested_time_fails_and_cleans_up(timer_run, capsys):
    clock, _, device, history = timer_run
    flows = AgentTimerFlows(clock, lambda hhmm: {"alarm-row-server_x": ["09:09", "- Bật"]})
    with pytest.raises(RuntimeError, match="không tạo được lịch lúc"):
        scenarios.verify_timer_fire(flows, device, "bật", "Công tắc 8", agent=flows.agent)
    assert set(flows.rows) == {"alarm-row-server_old"}


# ── Ngữ cảnh ─────────────────────────────────────────────────────────────
def test_scene_reaction_within_five_seconds(timer_run, capsys):
    clock, flows, device, history = timer_run
    run = scenarios.Scenario(flows, device)
    history.append(scenarios.HistoryEntry("bật", "Ngữ cảnh", clock.t + 3, "Công tắc 8 bật bởi Ngữ cảnh"))
    scenarios._judge_reaction(run, "Công tắc 8", "bật", clock.t, "ngữ cảnh A")
    assert "PASS: ngữ cảnh A lệch +3.0s, trong ±5s" in capsys.readouterr().out
    history[:] = [scenarios.HistoryEntry("bật", "Ngữ cảnh", clock.t + 7, "x")]
    with pytest.raises(RuntimeError, match="vượt ±5s"):
        scenarios._judge_reaction(run, "Công tắc 8", "bật", clock.t, "ngữ cảnh A")


def test_scene_row_matches_name_and_requires_exactly_one():
    class Element(dict):
        def __init__(self, rid, *children, text=""):
            super().__init__({"package": fixed.PACKAGE, "resource-id": rid, "text": text})
            self.children = children

        def get(self, key, default=None):
            return dict.get(self, key, default)

        def iter(self, tag="node"):
            yield self
            for child in self.children:
                yield from child.iter(tag)

    root = Element("", Element("scene-open-1", Element("", text="Yyy")), Element("scene-open-2", Element("", text="Tg")))

    class Device:
        def tree(self):
            return root

    assert scenarios._scene_row(Flows(None), Device(), "tg") == "2"
    with pytest.raises(RuntimeError, match="đúng một"):
        scenarios._scene_row(Flows(None), Device(), "Không có")


# ── Oracle: giải mã trạng thái ───────────────────────────────────────────
def _device(index="1", count="1"):
    return oracle.CloudDevice("9", "Ổ cắm 12", "switch", "ROOT", index, count, "u/1/ROOT/1", "u/1/ROOT/1/ok")


@pytest.mark.parametrize(("payload", "state"), [
    ({"turn": 1}, "bật"), ({"turn": 2}, "tắt"), ({"turn": "on"}, "bật"), ({"other": 1}, None),
])
def test_payload_state_single_channel(payload, state):
    assert oracle.payload_state(payload, _device()) == state


def test_payload_state_multi_channel_needs_the_right_channel():
    device = _device(index="2", count="4")
    assert oracle.payload_state({"turn": 1}, device) is None  # không nêu kênh: không đoán
    assert oracle.payload_state({"turn": 1, "index": 2}, device) == "bật"
    assert oracle.payload_state({"turn": 1, "index": 3}, device) is None
    assert oracle.payload_state({"2": {"turn": 2}}, device) == "tắt"


def test_signature_matches_the_swift_original():
    # Tính bằng thuật toán Swift của hunonicmqtt (xcrun swift) với khoá giả "A"/"S".
    params = {"phone": "0999", "app_role": "1", "token_id": "t", "home_id": ""}
    assert oracle.signature(params, "A", "S") == "34c0cf238c2472b326c4ec5ebcd4391d"
    assert oracle.signature(dict(reversed(params.items())), "A", "S") == "34c0cf238c2472b326c4ec5ebcd4391d"


def test_device_from_api_reads_mesh_keys():
    raw = {"id": 5, "name": " Đèn ", "root_id": "AAAA", "index_in_root": "2", "num_device": "4",
           "topicsub": "u/15/house/7/gateway/G", "topicpub": "u/15/house/7/gach/1784/ok",
           "gateway_child_info": {"value": '{"netkey":"N","appkey":"K","device_addr":1784}'}}
    device = oracle.CloudDevice.from_api(raw, {"name": "Phòng", "home_name": "Nhà"})
    assert (device.name, device.mode, device.netkey, device.home_name) == ("Đèn", "mesh", "N", "Nhà")


# ── Giải mã MQTT theo payload đo thật (02–03/12/2026) ───────────────────
def _dev(root, index, count):
    return oracle.CloudDevice("1", "x", "switch", "R", str(index), str(count), "t", "t/ok", root_type=root)


@pytest.mark.parametrize(("root", "index", "count", "payload", "state"), [
    # công tắc wifi v3 kênh 1/3
    ("wswitch3v", 1, 3, {"wswitch3v": 0, "action": 1, "u": 1, "act_id": 0, "result": 1}, "bật"),
    ("wswitch3v", 1, 3, {"wswitch3v": 0, "action": 2, "u": 1, "act_id": 0, "result": 1}, "tắt"),
    ("wswitch3v", 2, 3, {"wswitch3v": 0, "action": 1, "u": 1}, None),        # lệnh của kênh khác
    ("wswitch3v", 1, 3, {"wswitch3v": 0, "action": 1, "result": 0}, None),   # thiết bị từ chối
    # bộ đa năng: đầu ra 2/9 điều khiển một kênh
    ("iogateway", 2, 9, {"iogateway": 0, "action": 3, "act_id": 0, "result": 1}, "bật"),
    ("iogateway", 2, 9, {"iogateway": 0, "action": 4, "act_id": 0, "result": 1}, "tắt"),
    ("iogateway", 1, 9, {"iogateway": 0, "action": 3}, None),
    # bộ đa năng: báo trạng thái mọi đầu ra / lệnh nhiều đầu ra (hẹn giờ, ngữ cảnh)
    ("iogateway", 1, 9, {"iogateway": 15, "output": [1, 4, 6, 8, 10, 12, 14, 16]}, "bật"),
    ("iogateway", 2, 9, {"iogateway": 15, "output": [1, 4, 6, 8, 10, 12, 14, 16]}, "tắt"),
    ("iogateway", 3, 9, {"iogateway": 1, "actions": [5]}, "bật"),
    ("iogateway", 4, 9, {"iogateway": 1, "actions": [5]}, None),
    # cảm biến của bộ đa năng không phải trạng thái bật/tắt
    ("iogateway", 2, 9, {"iogateway": 48, "u": 0, "id": 2, "value": 599}, None),
])
def test_switch_action_codes_are_decoded_per_channel(root, index, count, payload, state):
    assert oracle.payload_state(payload, _dev(root, index, count)) == state


def test_timer_falls_back_to_history_when_mqtt_cannot_decode(timer_run, capsys):
    clock, flows, device, history = timer_run
    target = oracle.CloudDevice("1", "Công tắc 8", "switch", "R", "1", "1", "u/1/R/1", "u/1/R/1/ok")

    class Recorder:
        devices = [target]

        def first_state(self, device, state, since):
            return None

        def wait_state(self, device, state, since, until):
            return None

        def offline_during(self, a, b):
            return False

    history.append(_entry("bật", SLOT + 3))
    scenarios.verify_timer_fire(flows, device, "bật", "Công tắc 8", oracle=Recorder())
    out = capsys.readouterr().out
    assert "đối chiếu Lịch sử" in out and "lệch +3.0s" in out and "theo Lịch sử thiết bị" in out


def test_timer_goes_straight_to_llm_when_the_profile_says_the_form_differs(timer_run, monkeypatch, capsys):
    clock, _, device, history = timer_run
    flows = AgentTimerFlows(clock, lambda hhmm: {"alarm-row-off_9": [hhmm, "- Bật"]})
    tried = []
    original = flows.run_timer
    flows.run_timer = lambda *a: (tried.append(a[1]), original(*a))[1]
    monkeypatch.setitem(scenarios.ROOT_TYPES, "bộ đa năng", "iogateway")
    start = clock.t
    history.append(_entry("bật", 1_796_120_460 + 2))  # mốc LLM 17:21: tính từ lúc bắt đầu, không mất 40s thử Test ID
    scenarios.verify_timer_fire(flows, device, "bật", "Bộ đa năng", agent=flows.agent)
    out = capsys.readouterr().out
    assert "hồ sơ app cho iogateway" in out and "Chọn đầu ra" in out
    assert "timer.create_device_timer" not in tried
    assert start == 1_796_120_000.0
