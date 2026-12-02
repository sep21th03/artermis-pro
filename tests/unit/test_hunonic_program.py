"""Chương trình test từ câu lệnh tự do: schema, chuẩn hoá, danh mục, kho thiết bị, chọn biến,
bước LLM, định tuyến trên console. Không có tên thiết bị/nhà/tài khoản cố định trong code.
"""

from __future__ import annotations

import importlib
import json
import xml.etree.ElementTree as ET

import pytest

program = importlib.import_module("apps.test_console.hunonic_program")
fixed = importlib.import_module("apps.test_console.fixed_hunonic")
console = importlib.import_module("apps.test_console.server")

PACKAGE = fixed.PACKAGE


@pytest.fixture(scope="module")
def catalog():
    return program.Catalog.load()


# ── Danh mục ─────────────────────────────────────────────────────────────
def test_catalog_has_switches_and_roles(catalog):
    wifi = catalog.entry("wsdatic3v")
    mesh = catalog.entry("GACHwsM")
    assert wifi["connectivity"] == "wifi" and "isTypeSwitch" in wifi["groups"]
    assert mesh["connectivity"] == "lan" and mesh["automation"]["auto_action"]
    assert catalog.matches("GACHwsM", {"kind": "isTypeSwitch", "capability": "auto_condition"})
    assert not catalog.matches("gatewayv2", {"kind": "isTypeSwitch"})
    assert "isTypeSwitch" in catalog.prompt_summary()


# ── Thẻ thiết bị ─────────────────────────────────────────────────────────
def card_xml(cid, root, conn, name, status):
    meta = f'<node package="{PACKAGE}" resource-id="{PACKAGE}:id/device-type-{root}" content-desc="{conn}" text=""/>' if root else ""
    return (f'<node package="{PACKAGE}" resource-id="{PACKAGE}:id/device-card-{cid}" text="">{meta}'
            f'<node package="{PACKAGE}" resource-id="" text="&#xF0141;"/>'
            f'<node package="{PACKAGE}" resource-id="" text="{name}"/>'
            f'<node package="{PACKAGE}" resource-id="" text="{status}"/></node>')


def test_card_info_reads_meta_name_state():
    element = ET.fromstring(card_xml("7", "wsdatic3v", "wifi", "Đèn bếp", "Đang bật"))
    info = program.card_info(element, PACKAGE)
    assert info.pop("bounds") == ""
    assert info == {"id": "7", "name": "Đèn bếp", "status": "Đang bật", "state": "bật", "online": True,
                    "root_type": "wsdatic3v", "connectivity": "wifi"}
    lost = program.card_info(ET.fromstring(card_xml("8", "GACHwsM", "lan", "X", "Mất kết nối")), PACKAGE)
    assert not lost["online"] and lost["state"] == ""


# ── Chọn thiết bị ────────────────────────────────────────────────────────
def inv(*cards):
    return [dict(zip(("id", "name", "root_type", "connectivity", "online"), c), status="", state="") for c in cards]


INVENTORY = inv(
    ("1", "Gateway", "gatewayv2", "lan", True),
    ("2", "Wifi A", "wsdatic3v", "wifi", False),
    ("3", "Wifi B", "wsdatic3v", "wifi", True),
    ("4", "Mesh A", "GACHwsM", "lan", True),
)


def test_pick_prefers_online_and_respects_kind_connectivity_and_exclusion(catalog):
    card, reason = program.pick(INVENTORY, catalog, {"kind": "isTypeSwitch", "connectivity": "wifi"}, set())
    assert card["name"] == "Wifi B" and "2 ứng viên" in reason
    card, _ = program.pick(INVENTORY, catalog, {"kind": "isTypeSwitch", "connectivity": "lan"}, set())
    assert card["name"] == "Mesh A"  # gateway không phải công tắc
    with pytest.raises(program.ProgramError, match="Không có thiết bị khớp.*Nhà đang có"):
        program.pick(INVENTORY, catalog, {"kind": "isTypeSwitch", "connectivity": "lan"}, {"4"})


def test_pick_by_type_word_and_all(catalog):
    card, _ = program.pick(INVENTORY, catalog, {"type": "datic"}, set())
    assert card["name"] == "Wifi B"
    cards, reason = program.pick(INVENTORY, catalog, {"kind": "isTypeSwitch"}, set(), every=True)
    assert [c["name"] for c in cards] == ["Wifi B", "Mesh A"] and "bỏ 1 thẻ mất kết nối" in reason


def test_offline_devices_are_still_picked_for_server_saves(catalog):
    offline = inv(("2", "Wifi A", "wsdatic3v", "wifi", False))
    card, reason = program.pick(offline, catalog, {"connectivity": "wifi"}, set())
    assert card["name"] == "Wifi A" and "tạo/lưu server vẫn chạy" in reason


def test_mixed_wifi_and_mesh_scene_is_saved_on_server(catalog):
    wifi = {"name": "Wifi A", "root_type": "wsdatic3v", "connectivity": "wifi"}
    mesh = {"name": "Mesh A", "root_type": "GACHwsM", "connectivity": "lan"}
    mesh2 = {"name": "Mesh B", "root_type": "GACHwswitch", "connectivity": "lan"}
    assert program.allowed_storage([wifi, mesh], catalog, "contextAuto")[0] == {"server"}
    assert program.allowed_storage([mesh, mesh2], catalog, "contextAuto")[0] == {"server", "device"}
    assert program.storage_scope("Tạo ngữ cảnh tự động: khi A bật thì tắt B, lưu lại.") == "contextAuto"
    assert program.storage_scope("Đổi tên thiết bị A") is None


def test_pick_by_exact_name_without_meta(catalog):
    old_apk = inv(("9", "Công tắc 8", "", "", True))
    card, _ = program.pick(old_apk, catalog, {"name": "cong tac 8"}, set())
    assert card["id"] == "9"
    with pytest.raises(program.ProgramError):
        program.pick(old_apk, catalog, {"kind": "isTypeSwitch"}, set())


# ── Schema và chuẩn hoá ──────────────────────────────────────────────────
EXAMPLE = {"steps": [
    {"op": "login", "account": "0972842548"},
    {"op": "switch_house", "house": "dled"},
    {"op": "pick_device", "as": "wifi_sw", "where": {"kind": "isTypeSwitch", "connectivity": "wifi"}},
    {"op": "pick_device", "as": "mesh_sw", "where": {"kind": "isTypeSwitch", "connectivity": "lan"}, "not": ["wifi_sw"]},
    {"op": "agent", "goal": "Tạo ngữ cảnh tự động: khi $wifi_sw bật thì tắt $mesh_sw.", "uses": ["wifi_sw", "mesh_sw"]},
    {"op": "verify_reaction", "trigger": "$wifi_sw", "trigger_state": "bật", "device": "$mesh_sw", "state": "tắt"},
]}


def test_example_program_is_valid():
    assert program.validation_errors(json.loads(json.dumps(EXAMPLE))) == []


@pytest.mark.parametrize(("step", "fragment"), [
    ({"op": "fly"}, "op không hỗ trợ"),
    ({"op": "set_power", "device": "$x", "state": "bật"}, "dùng trước khi pick_device"),
    ({"op": "create_timer", "device": "A", "action": "bật", "time": "7h"}, "HH:mm"),
    ({"op": "pick_device", "as": "x", "where": {"connectivity": "5g"}}, "connectivity"),
    ({"op": "pick_device", "as": "x", "where": {"color": "đỏ"}}, "where chỉ nhận"),
    ({"op": "login"}, "cần account"),
])
def test_schema_rejects(step, fragment):
    assert any(fragment in error for error in program.validation_errors({"steps": [step]}))


def test_normalize_fixes_on_off_and_missing_dollar():
    raw = json.dumps({"steps": [
        {"op": "pick_device", "as": "$atm", "where": {"kind": "isTypeATM"}},
        {"op": "set_power", "device": "atm", "state": "ON"},
    ]})
    parsed, errors = program.parse_program("```json\n" + raw + "\n```")
    assert errors == [] and parsed["steps"][1] == {"op": "set_power", "device": "$atm", "state": "bật"}
    assert parsed["steps"][0]["as"] == "atm"


def test_compile_repairs_once(catalog):
    answers = ['{"steps": [{"op": "fly"}]}', json.dumps(EXAMPLE)]
    calls = []

    def chat(messages, max_tokens):
        calls.append(messages)
        return answers.pop(0), {"prompt_tokens": 1500, "completion_tokens": 300}

    result = program.compile_goal("đăng nhập ...", chat, catalog)
    assert result["ok"] and result["usage"] == {"prompt_tokens": 3000, "completion_tokens": 600, "calls": 2}
    assert "op không hỗ trợ" in calls[1][-1]["content"]
    assert "isTypeSwitch" in calls[0][0]["content"]  # danh mục nằm trong prompt, không ảnh
    assert all(isinstance(m["content"], str) for m in calls[0])


# ── Thực thi ─────────────────────────────────────────────────────────────
class Flows:
    PACKAGE = PACKAGE
    identified = staticmethod(fixed.identified)

    def __init__(self):
        self.calls = []

    def login_account(self, device, account, house=""):
        self.calls.append(("login", account))

    def switch_house(self, device, house):
        self.calls.append(("house", house))
        return house.title()

    def select_tab(self, device, tab):
        self.calls.append(("tab", tab))


class Device:
    def nodes(self):
        return [{"resource-id": f"{PACKAGE}:id/home-tab"}]

    def run(self, *args):
        return ""


@pytest.fixture
def runner(monkeypatch, catalog):
    flows = Flows()
    monkeypatch.setattr(program, "scan_inventory", lambda f, d: list(INVENTORY))
    monkeypatch.setattr(program.Runner, "_cloud_index", lambda self: {})  # không gọi API thật trong test
    return program.Runner(flows, Device(), "SERIAL", catalog), flows


def test_variables_flow_into_the_llm_step(runner, monkeypatch, capsys):
    run, flows = runner
    seen = {}

    class Process:
        stdout = iter(["Run outcome: task_status=completed, tests(passed=1, failed=0, inconclusive=0, unchecked=0)\n"])

        def wait(self):
            return 0

    def popen(cmd, **kwargs):
        seen["cmd"], seen["env"] = cmd, kwargs["env"]
        return Process()

    monkeypatch.setenv("ARTEMIS_LAUNCHER_JSON", json.dumps(["/x/artemis"]))
    monkeypatch.setenv("ARTEMIS_FIXED_STEPS_DIR", "/tmp/steps")
    monkeypatch.setattr(program.subprocess, "Popen", popen)
    steps = [s for s in json.loads(json.dumps(EXAMPLE))["steps"] if s["op"] != "verify_reaction"]
    run.run({"steps": steps})
    goal = seen["cmd"][2]
    assert goal.startswith('Tạo ngữ cảnh tự động: khi "Wifi B" bật thì tắt "Mesh A". Chọn nơi lưu: Lưu lên server')
    assert "khác loại kết nối" in goal
    assert seen["cmd"][:2] == ["/x/artemis", "run"] and "SERIAL" in seen["cmd"]
    assert "ARTEMIS_FIXED_STEPS_DIR" not in seen["env"]
    assert ("login", "0972842548") in flows.calls and ("house", "dled") in flows.calls
    out = capsys.readouterr().out
    assert "Gán $wifi_sw = Wifi B" in out and "1 bước LLM" in out
    # Checker của bước LLM xác nhận 1 tiêu chí ⇒ có bằng chứng.
    assert "PASS:" in out and "Checker xác minh 1 tiêu chí" in out


def test_llm_step_without_evidence_is_unverified_even_if_login_passed(runner, monkeypatch, capsys):
    run, _ = runner

    class Process:
        stdout = iter(["Run outcome: task_status=completed, tests(passed=0, failed=0, inconclusive=0, unchecked=0)\n"])

        def wait(self):
            return 0

    monkeypatch.setenv("ARTEMIS_LAUNCHER_JSON", '["artemis"]')
    monkeypatch.setattr(program.subprocess, "Popen", lambda cmd, **kw: Process())
    run.run({"steps": [{"op": "login", "account": "0999"}, {"op": "agent", "goal": "Tạo ngữ cảnh X"}]})
    out = capsys.readouterr().out
    assert "PASS:" not in out and "CHƯA XÁC MINH: bước LLM chưa được kiểm chứng: Tạo ngữ cảnh X" in out


def test_failed_llm_step_fails_the_program(runner, monkeypatch):
    run, _ = runner

    class Process:
        stdout = iter(["Task failed: không thấy nút\n"])

        def wait(self):
            return 0

    monkeypatch.setenv("ARTEMIS_LAUNCHER_JSON", '["artemis"]')
    monkeypatch.setattr(program.subprocess, "Popen", lambda cmd, **kw: Process())
    with pytest.raises(RuntimeError, match=r"Bước 1/1 \(agent\): agent LLM không hoàn thành"):
        run.run({"steps": [{"op": "agent", "goal": "làm gì đó"}]})


def test_list_variable_loops_and_single_steps_reject_lists(runner, monkeypatch):
    run, _ = runner
    prepared = []

    class Scenario:
        def __init__(self, flows, device):
            pass

        def prepare(self, name, state):
            prepared.append((name, state))

    monkeypatch.setattr(run, "_scenario", lambda: type("M", (), {"Scenario": Scenario}))
    run.run({"steps": [
        {"op": "pick_device", "as": "sws", "where": {"kind": "isTypeSwitch"}, "all": True},
        {"op": "set_power", "device": "$sws", "state": "tắt"},
    ]})
    assert prepared == [("Wifi B", "tắt"), ("Mesh A", "tắt")]
    with pytest.raises(program.ProgramError, match="cần đúng một"):
        run.name("$sws")


# ── Console ──────────────────────────────────────────────────────────────
def test_direct_workflow_ids_skip_compilation(monkeypatch):
    monkeypatch.syspath_prepend(str(console.BASE_DIR))
    assert console.direct_workflow_id("navigation.open_notifications")
    assert console.direct_workflow_id("timer.verify_fire")
    assert not console.direct_workflow_id("đăng nhập tài khoản 0999")
    assert not console.direct_workflow_id("auth.no_such_flow")


def test_creation_only_prefers_the_right_type_over_online(catalog):
    # "công tắc wifi" để tạo ngữ cảnh: công tắc thật (mất kết nối) thắng bộ đa năng online.
    inventory = inv(("1", "Bộ đa năng", "iogateway", "wifi", True), ("2", "Wifi 1", "wsdatic3v", "wifi", False))
    card, _ = program.pick(inventory, catalog, {"kind": "isTypeSwitch", "connectivity": "wifi"}, set(),
                           prefer_online=False)
    assert card["name"] == "Wifi 1"


def test_variables_used_by_live_steps_need_online(runner, monkeypatch):
    run, _ = runner
    monkeypatch.setattr(run, "_scenario", lambda: type("M", (), {"Scenario": type("S", (), {
        "__init__": lambda self, f, d: None, "prepare": lambda self, n, s: None})}))
    run.run({"steps": [
        {"op": "pick_device", "as": "a", "where": {"connectivity": "wifi"}},
        {"op": "pick_device", "as": "b", "where": {"connectivity": "wifi"}},
        {"op": "set_power", "device": "$b", "state": "bật"},
    ]})
    assert run.needs_online == {"b"} and run.vars["b"]["online"]


def test_agent_step_gets_the_kb_workflow_steps():
    guide = program.workflow_guide("scene.create_automation")
    assert "Các bước chuẩn (scene.create_automation)" in guide and "Nút Lưu" in guide
    assert program.workflow_guide("no.such") == ""
    assert "scene.create_automation" in program.workflow_summary()
