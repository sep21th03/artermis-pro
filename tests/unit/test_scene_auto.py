"""Ngữ cảnh Chạy tự động không cần testID: đọc màn chọn thiết bị, nút "+" theo hàng, dòng "tên : trạng thái",
chọn thiết bị theo loại trong danh sách app đã lọc. Cây UI dựng theo dump thật (APK 4.0.30, 02/12/2026)."""

from __future__ import annotations

import importlib
import xml.etree.ElementTree as ET

import pytest

scene_auto = importlib.import_module("apps.test_console.scene_auto")
program = importlib.import_module("apps.test_console.hunonic_program")
fixed = importlib.import_module("apps.test_console.fixed_hunonic")
oracle = importlib.import_module("apps.test_console.hunonic_oracle")

PKG = fixed.PACKAGE
PLUS = scene_auto.PLUS


def node(bounds, text="", desc="", clickable=False, cls="android.widget.TextView", children=""):
    return (f'<node package="{PKG}" resource-id="" class="{cls}" text="{text}" content-desc="{desc}" '
            f'clickable="{str(clickable).lower()}" bounds="{bounds}">{children}</node>')


def picker_item(bounds, name, state=""):
    icon = "\U000f05e0" if state else "\U000f0130"
    label = node("[0,0][1,1]", state) if state else ""
    return node(bounds, desc=f"{icon}, {name} " + (f", {state} " if state else ""), clickable=True,
                cls="android.view.ViewGroup", children=node("[0,0][1,1]", icon) + node("[0,0][1,1]", name + " ") + label)


EDITOR = "".join([
    node("[147,103][573,146]", "Thêm ngữ cảnh chạy tự động"),
    node("[66,235][633,350]", cls="android.widget.EditText", clickable=True),
    node("[41,389][417,427]", "Điều kiện"),
    node("[625,405][679,460]", desc=PLUS, clickable=True, cls="android.view.ViewGroup"),
    node("[150,517][331,553]", "Wifi 1"), node("[150,553][331,583]", "Chưa xếp phòng"),
    node("[331,532][356,568]", ":"), node("[356,535][582,565]", "Bật"),
    node("[38,650][185,688]", "Hành động"),
    node("[629,641][683,696]", desc=PLUS, clickable=True, cls="android.view.ViewGroup"),
    node("[150,733][331,769]", "lux2_1"), node("[331,733][356,769]", ":"), node("[356,735][582,768]", "Tắt"),
    node("[150,769][602,799]", "Chưa xếp phòng"),
    node("[38,857][204,895]", "Thư mục lưu"),
    node("[22,1454][698,1544]", desc="Lưu ngữ cảnh", clickable=True, cls="android.view.ViewGroup",
         children=node("[279,1481][442,1517]", "Lưu ngữ cảnh")),
])

PICKER = "".join([
    node("[250,103][470,146]", "Chọn hành động"),
    picker_item("[46,424][246,623]", "Wifi 1", "Bật"),
    picker_item("[261,424][461,623]", "Wifi 2"),
    picker_item("[46,651][246,850]", "lux2_1"),
    picker_item("[476,651][676,850]", "Bộ đa năng CN 11"),
    picker_item("[261,1106][461,1306]", "Nhóm mặc định"),
    node("[22,1454][698,1544]", desc="Xong", clickable=True, cls="android.view.ViewGroup",
         children=node("[324,1480][396,1518]", "Xong")),
])


class Screen:
    def __init__(self, xml):
        self.root = ET.fromstring(f"<hierarchy>{xml}</hierarchy>")
        self.taps = []

    def tree(self):
        return self.root

    def nodes(self):
        return [n.attrib for n in self.root.iter("node")]

    def tap(self, attrib):
        self.taps.append(attrib)


@pytest.fixture
def editor():
    return scene_auto.SceneAuto(fixed, Screen(EDITOR), say=lambda *_: None)


def test_plus_buttons_are_found_by_their_row(editor):
    assert editor.plus_beside("Điều kiện")["bounds"] == "[625,405][679,460]"
    assert editor.plus_beside("Hành động")["bounds"] == "[629,641][683,696]"
    with pytest.raises(scene_auto.SceneError):
        editor.plus_beside("Thư mục lưu")


def test_editor_rows_pair_name_and_state_on_the_same_line(editor):
    assert editor.editor_rows("Điều kiện", "Hành động") == [("Wifi 1", "bật")]
    assert editor.editor_rows("Hành động", "Thư mục lưu") == [("lux2_1", "tắt")]


def test_picker_items_read_name_and_state():
    picker = scene_auto.SceneAuto(fixed, Screen(PICKER), say=lambda *_: None)
    items = {item.name: item.state for item in picker.picker_items()}
    assert items == {"Wifi 1": "bật", "Wifi 2": "", "lux2_1": "", "Bộ đa năng CN 11": "", "Nhóm mặc định": ""}


def test_scene_name_must_be_ascii(editor):
    with pytest.raises(scene_auto.SceneError, match="ASCII"):
        editor.create("Ngữ cảnh bật", None, None)


# ── Chọn thiết bị theo loại trong danh sách app cho chọn ──────────────────
def cloud(name, root_type, mode, online=True):
    return oracle.CloudDevice(name, name, "switch", "R", "1", "1", "", "", home_name="Mesh 1",
                              root_type=root_type, online=online, netkey="k" if mode == "mesh" else "", appkey="k" if mode == "mesh" else "")


@pytest.fixture
def runner(monkeypatch):
    run = program.Runner(fixed, Screen(""), "S", program.Catalog.load())
    index = {}
    for device in (cloud("Wifi 1", "wsdatic3v", "wifi", online=False), cloud("Wifi 2", "wsdatic3v", "wifi"),
                   cloud("lux2_1", "GACHwswitch", "mesh"), cloud("Bộ đa năng CN 11", "iogateway", "wifi"),
                   cloud("Nhóm mặc định", "GACHDaliMaster", "mesh")):
        index.setdefault(program._fold(device.name), []).append(device)
    monkeypatch.setattr(program.Runner, "_cloud_index", lambda self: index)
    return run


ITEMS = [scene_auto.PickerItem(n, "", {}) for n in ("Wifi 1", "Wifi 2", "lux2_1", "Bộ đa năng CN 11", "Nhóm mặc định")]


def test_choose_by_type_uses_api_root_types(runner):
    taken = set()
    chosen = runner._choose(ITEMS, [{"as": "a", "state": "bật",
                                     "where": {"type": "công tắc", "connectivity": "wifi", "capability": "auto_condition"}}], taken)
    assert chosen == [("Wifi 2", "bật", None)]  # Wifi 2 online được ưu tiên ngang loại; bộ đa năng bị loại
    chosen = runner._choose(ITEMS, [{"as": "b", "state": "tắt", "not": ["a"],
                                     "where": {"connectivity": "lan", "capability": "auto_action"}}], taken)
    assert chosen == [("lux2_1", "tắt", None)]  # công tắc LAN thắng "Nhóm mặc định" (Dali, thêm nhóm Driver LED)
    assert runner.vars["b"]["root_type"] == "GACHwswitch"


def test_named_device_must_be_in_the_picker(runner):
    with pytest.raises(program.ProgramError, match="không có trong màn chọn"):
        runner._choose(ITEMS, [{"device": "Công tắc 99", "state": "bật"}], set())


def test_program_schema_for_scene_parts():
    good = {"steps": [{"op": "create_scene_auto",
                       "conditions": [{"as": "t", "state": "bật", "where": {"connectivity": "wifi"}}],
                       "actions": [{"device": "$t", "state": "tắt"}]}]}
    assert program.validation_errors(good) == []
    bad = {"steps": [{"op": "create_scene_auto", "conditions": [{"state": "on"}], "actions": []}]}
    errors = " ".join(program.validation_errors(bad))
    assert "đúng một trong device hoặc where" in errors and "actions phải là danh sách" in errors
    fixed_up = program.normalize({"steps": [{"op": "create_scene_auto", "conditions": [{"state": "ON", "where": {"name": "x"}}],
                                             "actions": [{"state": "off", "device": "y"}]}]})
    assert fixed_up["steps"][0]["conditions"][0]["state"] == "bật"


def test_offline_devices_make_the_reaction_check_unverified(runner, capsys):
    runner.vars["a"] = {"name": "Wifi 1", "online": False}
    runner.vars["b"] = {"name": "lux2_1", "online": True}
    runner.op_verify_reaction({"trigger": "$a", "trigger_state": "bật", "device": "$b", "state": "tắt"})
    assert runner.unverified_agent and "Wifi 1 mất kết nối" in runner.unverified_agent[0]


def test_picker_choice_ignores_catalog_capability(runner):
    # Danh mục ghi Bộ đa năng không làm hành động được, nhưng app vẫn cho chọn: màn chọn là sự thật.
    chosen = runner._choose(ITEMS, [{"state": "bật", "outputs": [1], "where": {"type": "bộ đa năng",
                                                                              "capability": "auto_action"}}], set())
    assert chosen == [("Bộ đa năng CN 11", "bật", [1])]


def test_find_devices_and_if_branching(runner, monkeypatch, capsys):
    monkeypatch.setattr(program, "_scroll_collect", lambda flows, device, found, room, swipes: found.update({
        "1": {"id": "1", "name": "Wifi 2", "root_type": "", "connectivity": "", "online": True, "status": "", "state": ""}}))
    monkeypatch.setattr(fixed, "select_tab", lambda device, tab: None)
    monkeypatch.setattr(program.Runner, "_api_inventory", lambda self: None)  # chỉ có thẻ Trang chủ
    ran = []
    monkeypatch.setattr(program.Runner, "op_switch_house", lambda self, step: ran.append(step["house"]), raising=False)
    runner.run({"steps": [
        {"op": "find_devices", "as": "mesh", "where": {"type": "công tắc", "connectivity": "lan"}},
        {"op": "switch_house", "house": "A", "if": {"exists": "$mesh"}},
        {"op": "switch_house", "house": "B", "if": {"empty": "$mesh"}},
    ]})
    assert ran == ["B"] and runner.vars["mesh"] == []
    assert "bỏ qua vì điều kiện" in capsys.readouterr().out


def test_if_requires_a_declared_variable():
    errors = program.validation_errors({"steps": [{"op": "login", "account": "1", "if": {"empty": "$x"}}]})
    assert any("if dùng biến chưa khai báo" in e for e in errors)


def _house(monkeypatch, api, home):
    monkeypatch.setattr(program, "_scroll_collect", lambda flows, device, found, room, swipes: found.update(
        {c["name"]: dict({"id": c["name"], "root_type": "", "connectivity": "", "status": "", "state": ""}, **c)
         for c in home}))
    monkeypatch.setattr(fixed, "select_tab", lambda device, tab: None)
    monkeypatch.setattr(program.Runner, "_api_inventory", lambda self: [
        dict({"id": c["name"], "status": "", "state": "", "room": "Phòng khách"}, **c) for c in api])


def test_question_gets_a_detailed_answer_in_the_verdict(runner, monkeypatch, capsys):
    """'xem có công tắc wifi đang online không' → kết luận nêu câu trả lời và từng thiết bị."""
    _house(monkeypatch, api=[
        {"name": "Wifi 1", "root_type": "wsdatic3v", "connectivity": "wifi", "online": True},
        {"name": "Công tắc 13", "root_type": "wswitch3v", "connectivity": "wifi", "online": True},
        {"name": "Công tắc 8", "root_type": "GACHwswitch", "connectivity": "lan", "online": True},
    ], home=[{"name": "Wifi 1", "online": False, "status": "Mất kết nối"},
             {"name": "Công tắc 13", "online": True, "status": "Đang tắt"}])
    runner.run({"steps": [{"op": "find_devices", "as": "sw",
                           "where": {"type": "công tắc", "connectivity": "wifi", "online": True}}]})
    out = capsys.readouterr().out
    assert "PASS: Trả lời: CÓ 1 công tắc wifi đang online: Công tắc 13" in out
    assert "✔ Công tắc 13" in out and "· Wifi 1" in out and "mất kết nối" in out  # Wifi 1 theo thẻ, không theo API
    assert "Công tắc 8" not in out.split("Trả lời:")[1].split("\n")[0]
    assert [c["name"] for c in runner.vars["sw"]] == ["Công tắc 13"]


def test_question_with_no_match_says_why(runner, monkeypatch, capsys):
    _house(monkeypatch, api=[{"name": "Wifi 1", "root_type": "wsdatic3v", "connectivity": "wifi", "online": True}],
           home=[{"name": "Wifi 1", "online": False, "status": "Mất kết nối"}])
    runner.run({"steps": [{"op": "find_devices", "as": "sw",
                           "where": {"type": "công tắc", "connectivity": "wifi", "online": True}}]})
    out = capsys.readouterr().out
    assert "PASS: Trả lời: KHÔNG có công tắc wifi đang online (cùng loại nhưng mất kết nối: Wifi 1)" in out


def test_online_filter_is_validated():
    bad = program.validation_errors({"steps": [{"op": "find_devices", "as": "x", "where": {"online": "yes"}}]})
    assert any("online phải là true/false" in e for e in bad)
    assert not program.validation_errors({"steps": [{"op": "find_devices", "as": "x", "where": {"online": False}}]})
