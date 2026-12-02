"""Recipe Test ID: schema, interpreter, slots, kho lưu và tương đương với flow Python cũ.

Thiết bị giả là ``fixed_hunonic.Device`` thật, chỉ thay ``run``: mọi logic đọc cây UI,
chạm theo tâm ``bounds`` và cuộn đều là code thật, nên phép so "recipe vs flow cũ" so
đúng chuỗi lệnh adb mà hai bên sẽ gửi tới điện thoại.
"""

from __future__ import annotations

import ast
import copy
import importlib
import json
from pathlib import Path
import re

import pytest

fixed = importlib.import_module("apps.test_console.fixed_hunonic")
recipes = importlib.import_module("apps.test_console.testid_recipe")

ROOT = Path(__file__).parents[2]
PACKAGE = recipes.PACKAGE


# ── Thiết bị giả ─────────────────────────────────────────────────────────
class Node:
    _next = 0

    def __init__(self, rid="", text="", *children, selected=False, enabled=True, clickable=True):
        Node._next += 1
        top = Node._next * 50
        self.rid, self.text, self.children = rid, text, children
        self.attrs = {
            "selected": str(selected).lower(), "enabled": str(enabled).lower(),
            "clickable": str(clickable).lower(), "bounds": f"[0,{top}][100,{top + 40}]",
        }

    def xml(self) -> str:
        rid = f"{PACKAGE}:id/{self.rid}" if self.rid else ""
        attrs = " ".join(f'{key}="{value}"' for key, value in self.attrs.items())
        inner = "".join(child.xml() for child in self.children)
        return f'<node package="{PACKAGE}" resource-id="{rid}" text="{self.text}" {attrs}>{inner}</node>'


def screen(*nodes: Node) -> str:
    return "<hierarchy>" + "".join(node.xml() for node in nodes) + "</hierarchy>"


class FakeDevice(fixed.Device):
    def __init__(self, screens: dict[str, str], start: str, transitions: dict | None = None):
        super().__init__("adb", "SERIAL")
        self.screens, self.current = screens, start
        self.transitions = transitions or {}
        self.log: list[tuple] = []
        self.typed: list[str] = []

    def _hit(self, x: int, y: int) -> str:
        import xml.etree.ElementTree as ET

        hit = ""
        for element in ET.fromstring(self.screens[self.current]).iter("node"):
            left, top, right, bottom = map(int, re.findall(r"\d+", element.get("bounds")))
            rid = element.get("resource-id", "").rsplit("/", 1)[-1]
            if rid and left <= x <= right and top <= y <= bottom:
                hit = rid
        return hit

    def _go(self, event: str) -> None:
        self.current = self.transitions.get((self.current, event), self.current)

    def run(self, *args):
        self.log.append(args)
        if args[:3] == ("shell", "uiautomator", "dump"):
            return ""
        if args[:2] == ("exec-out", "cat"):
            return self.screens[self.current]
        if args == ("shell", "wm", "size"):
            return "Physical size: 1080x2400"
        if args[:3] == ("shell", "input", "tap"):
            self._go(self._hit(int(args[3]), int(args[4])))
        elif args[:3] == ("shell", "input", "swipe"):
            if args[3:5] == args[5:7]:
                self._go("hold:" + self._hit(int(args[3]), int(args[4])))
            else:
                self._go("swipe")
        elif args[:4] == ("shell", "input", "keyevent", "4"):
            self._go("back")
        elif args[:3] == ("shell", "input", "text"):
            self.typed.append(args[3])
        return ""

    def actions(self) -> list[tuple]:
        return [args for args in self.log if args[:2] == ("shell", "input")]


@pytest.fixture(autouse=True)
def _no_step_capture(monkeypatch):
    monkeypatch.delenv("ARTEMIS_FIXED_STEPS_DIR", raising=False)
    monkeypatch.delenv("ARTEMIS_RECIPE_DRAFT", raising=False)
    monkeypatch.setenv("ARTEMIS_UI_SOURCE", "uiautomator")  # thiết bị giả: không có accessibility helper


def menu_world() -> FakeDevice:
    Node._next = 0
    tabs = lambda menu_selected: (  # noqa: E731
        Node("home-tab", "Trang chủ", selected=not menu_selected),
        Node("home-menu-tab", "Menu", selected=menu_selected),
    )
    screens = {
        "home": screen(*tabs(False), Node("", "Nhà của tôi")),
        "menu": screen(*tabs(True), Node("menu-language-settings", "Ngôn ngữ")),
        "menu_scrolled": screen(*tabs(True), Node("menu-notifications", "Thông báo")),
        "notifications": screen(Node("notifications-header", "Thông báo")),
    }
    return FakeDevice(screens, "home", {
        ("home", "home-menu-tab"): "menu",
        ("menu", "swipe"): "menu_scrolled",
        ("menu_scrolled", "menu-notifications"): "notifications",
    })


def recipe(*steps, **extra) -> dict:
    return {"workflow": "test.flow", "version": 1, "status": "verified", "slots": {}, "steps": list(steps), **extra}


def run(device, data, values=None):
    return recipes.RecipeRunner(device).run(data, values)


# ── Schema ───────────────────────────────────────────────────────────────
def test_valid_recipe_has_no_errors():
    assert recipes.validation_errors(recipe({"op": "assert_exists", "id": "home-tab"})) == []


@pytest.mark.parametrize(
    ("data", "fragment"),
    [
        (recipe({"op": "fly", "id": "a"}), "op không hỗ trợ"),
        (recipe({"op": "tap", "id": "a", "x": 10}, {"op": "wait", "id": "a"}), "toạ độ"),
        (recipe({"op": "tap", "label": "[540,1200]"}, {"op": "wait", "id": "a"}), "toạ độ"),
        (recipe({"op": "tap", "id": "a", "strict": 1}, {"op": "wait", "id": "a"}), "true/false"),
        (recipe({"op": "tap", "id": "a"}), "bước kiểm chứng"),
        (recipe({"op": "wait", "id": "device-card-<id>"}), "<...>"),
        (recipe({"op": "wait", "id_prefix": "device-card-"}), "label"),
        (recipe({"op": "wait", "id": "a", "label": "{device}"}), "chưa khai báo"),
        (recipe({"op": "tap"}, {"op": "wait", "id": "a"}), "cần một trong"),
        (recipe({"op": "back", "id": "a"}, {"op": "wait", "id": "a"}), "trường không hỗ trợ"),
        (dict(recipe({"op": "wait", "id": "a"}), bounds="[0,0][1,1]"), "toạ độ"),
        (dict(recipe({"op": "wait", "id": "a"}), status="ok"), "status"),
        ({"workflow": "x", "version": 1, "status": "unsupported"}, "unsupported_reason"),
        (recipe(), "steps"),
    ],
)
def test_schema_rejects(data, fragment):
    errors = recipes.validation_errors(data)
    assert any(fragment in error for error in errors), errors


# ── Từng op ──────────────────────────────────────────────────────────────
def test_select_tab_taps_only_when_not_selected():
    device = menu_world()
    run(device, recipe({"op": "select_tab", "id": "home-tab"}))
    assert device.actions() == []
    run(device, recipe({"op": "select_tab", "id": "home-menu-tab"}))
    assert [args[2] for args in device.actions()] == ["tap"]
    assert device.current == "menu"


def test_select_tab_fails_when_tab_never_becomes_selected():
    device = FakeDevice({"s": screen(Node("rooms-tab", "Phòng"))}, "s")
    with pytest.raises(recipes.RecipeError, match=r"Bước 1/1 \(select_tab\).*chưa được chọn"):
        run(device, recipe({"op": "select_tab", "id": "rooms-tab"}))


def test_scroll_then_tap_reuses_the_found_node():
    device = menu_world()
    device.current = "menu"
    run(device, recipe(
        {"op": "scroll_to", "id": "menu-notifications"},
        {"op": "tap", "id": "menu-notifications", "strict": True},
        {"op": "assert_exists", "id": "notifications-header"},
    ))
    dumps = sum(1 for args in device.log if args[:2] == ("exec-out", "cat"))
    assert dumps == 3  # trước cuộn, sau cuộn, xác minh — không dump thêm trước khi chạm
    assert device.current == "notifications"


def test_scroll_stops_at_the_end_of_the_list_then_tries_upwards():
    device = menu_world()
    with pytest.raises(recipes.RecipeError, match="sau khi cuộn"):
        run(device, recipe({"op": "scroll_to", "id": "missing"}, {"op": "wait", "id": "x"}))
    swipes = [args for args in device.actions() if args[2] == "swipe"]
    # màn Home không cuộn được: xuống 1 lần thấy không đổi, lên 1 lần thấy không đổi
    assert len(swipes) == 2 and int(swipes[0][4]) > int(swipes[0][6]) and int(swipes[-1][4]) < int(swipes[-1][6])


def test_wait_reports_step_number_and_target():
    device = menu_world()
    with pytest.raises(recipes.RecipeError, match=r"Bước 2/2 \(wait\): Không tìm thấy id='nope'"):
        run(device, recipe({"op": "wait", "id": "home-tab"}, {"op": "wait", "id": "nope"}))


def test_strict_tap_rejects_disabled_or_unclickable():
    device = FakeDevice({"s": screen(Node("save", "Lưu", clickable=False))}, "s")
    with pytest.raises(recipes.RecipeError, match="không thao tác được"):
        run(device, recipe({"op": "tap", "id": "save", "strict": True}, {"op": "wait", "id": "save"}))
    run(device, recipe({"op": "tap", "id": "save"}, {"op": "wait", "id": "save"}))  # lenient: chỉ chặn enabled=false
    disabled = FakeDevice({"s": screen(Node("save", "Lưu", enabled=False))}, "s")
    with pytest.raises(recipes.RecipeError, match="không thao tác được"):
        run(disabled, recipe({"op": "tap", "id": "save"}, {"op": "wait", "id": "save"}))


def test_optional_tap_is_skipped_when_absent():
    device = menu_world()
    run(device, recipe({"op": "tap", "id": "popup-close", "optional": True}, {"op": "wait", "id": "home-tab"}))
    assert device.actions() == []


def test_hold_long_presses_the_node():
    device = FakeDevice(
        {"a": screen(Node("device-card-7", "", Node("", "Đèn"))), "b": screen(Node("menu", "Menu"))},
        "a", {("a", "hold:device-card-7"): "b"},
    )
    run(device, recipe({"op": "hold", "id": "device-card-7"}, {"op": "assert_exists", "id": "menu"}))
    assert device.actions()[0][-1] == "2100"


def test_input_clears_existing_text_and_escapes_spaces():
    device = FakeDevice({"s": screen(Node("scene-name", "abc"))}, "s")
    run(device, recipe(
        {"op": "input", "id": "scene-name", "text": "{name}", "clear": True},
        {"op": "wait", "id": "scene-name"},
        slots={"name": {"required": True}},
    ), {"name": "Test 1"})
    keyevents = [args for args in device.actions() if args[2] == "keyevent"]
    assert keyevents == [("shell", "input", "keyevent", "123", "67", "67", "67")]
    assert device.typed == ["Test%s1"]


def test_back_sends_keyevent_4():
    device = FakeDevice({"a": screen(Node("x", "A")), "b": screen(Node("home-tab", "Home"))}, "a", {("a", "back"): "b"})
    run(device, recipe({"op": "back"}, {"op": "assert_exists", "id": "home-tab"}))
    assert device.current == "b"


def test_assert_text_exact_and_contains():
    device = FakeDevice({"s": screen(Node("account-current", "0999 123"))}, "s")
    run(device, recipe({"op": "assert_text", "id": "account-current", "text": "0999 123"}))
    run(device, recipe({"op": "assert_text", "id": "account-current", "text": "0999", "contains": True}))
    with pytest.raises(recipes.RecipeError, match="không có nội dung"):
        run(device, recipe({"op": "assert_text", "id": "account-current", "text": "0999"}))


def test_assert_absent():
    device = menu_world()
    run(device, recipe({"op": "assert_absent", "id": "notifications-header"}))
    with pytest.raises(recipes.RecipeError, match="vẫn còn"):
        run(device, recipe({"op": "assert_absent", "id": "home-tab"}))


def test_id_prefix_with_label_selects_one_record_and_rejects_duplicates():
    cards = screen(
        Node("device-card-1", "", Node("", "Đèn bếp")),
        Node("device-card-2", "", Node("", "Đèn khách")),
    )
    after = screen(Node("device-settings", "Cài đặt"))
    device = FakeDevice({"list": cards, "detail": after}, "list", {("list", "device-card-2"): "detail"})
    data = recipe(
        {"op": "tap", "id_prefix": "device-card-", "label": "{device}"},
        {"op": "assert_exists", "id": "device-settings"},
        slots={"device": {"required": True}},
    )
    run(device, data, {"device": "đèn khách"})
    assert device.current == "detail"

    twins = screen(Node("device-card-1", "", Node("", "Đèn")), Node("device-card-2", "", Node("", "Đèn")))
    with pytest.raises(recipes.RecipeError, match="cần đúng một"):
        run(FakeDevice({"s": twins}, "s"), data, {"device": "Đèn"})


def test_missing_slot_value_is_rejected_before_any_action():
    device = menu_world()
    data = recipe({"op": "tap", "id_prefix": "device-card-", "label": "{device}"}, {"op": "wait", "id": "x"},
                  slots={"device": {"required": True}})
    with pytest.raises(recipes.RecipeError, match="Thiếu giá trị"):
        run(device, data, {})
    assert device.log == []


def test_done_if_skips_all_steps():
    device = FakeDevice({"s": screen(Node("notifications-header", "Thông báo"))}, "s")
    result = run(device, recipe({"op": "tap", "id": "menu-notifications"}, {"op": "wait", "id": "x"},
                                done_if={"id": "notifications-header"}))
    assert result["skipped"] and device.actions() == []


# ── Tương đương với flow Python cũ ───────────────────────────────────────
def _shipped(workflow: str) -> dict:
    return recipes.load_recipe(ROOT / "kb" / "recipes" / f"{workflow}.json")


@pytest.mark.parametrize("workflow", sorted(fixed.MENU_WORKFLOWS))
def test_menu_recipes_send_the_same_adb_commands_as_python_flow(workflow):
    menu_id, header_id = fixed.MENU_WORKFLOWS[workflow]
    old, new = menu_world(), menu_world()
    for device in (old, new):
        device.screens = {name: xml.replace("menu-notifications", menu_id).replace("notifications-header", header_id)
                          for name, xml in device.screens.items()}
        device.transitions = {(s, e.replace("menu-notifications", menu_id)): t for (s, e), t in device.transitions.items()}
    fixed.open_menu_screen(old, menu_id, header_id)
    run(new, _shipped(workflow))
    assert new.log == old.log
    assert new.current == old.current == "notifications"


@pytest.mark.parametrize("workflow", sorted(fixed.TAB_WORKFLOWS))
def test_tab_recipes_send_the_same_adb_commands_as_python_flow(workflow):
    tab_id = fixed.TAB_WORKFLOWS[workflow]
    def world():
        Node._next = 0
        return FakeDevice(
        {"a": screen(Node(tab_id, "Tab", selected=False)), "b": screen(Node(tab_id, "Tab", selected=True))},
        "a", {("a", tab_id): "b"},
        )
    old, new = world(), world()
    fixed.open_tab(old, tab_id)
    run(new, _shipped(workflow))
    assert new.log == old.log and new.current == "b"


def _contract_ids() -> dict[str, list[str]]:
    tree = ast.parse((ROOT / "artemis/knowledge/hunonic_selectors.py").read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "SELECTORS" for t in node.targets):
            return {key: [part.strip() for part in value.split(",")] for key, value in ast.literal_eval(node.value).items()}
    raise AssertionError


def test_shipped_recipes_are_valid_verified_and_inside_the_test_id_contract():
    contracts = _contract_ids()
    shipped = sorted((ROOT / "kb" / "recipes").glob("*.json"))
    assert len(shipped) >= 9
    for path in shipped:
        data = recipes.load_recipe(path)
        assert data["status"] == "verified" and data["workflow"] == path.stem
        allowed = contracts[data["workflow"]] + contracts.get("navigation.bottom_tabs_overview", [])
        for step in [*data["steps"], data.get("done_if") or {}]:
            if "id" in step:
                assert step["id"] in allowed, (path.name, step)


# ── Slots ────────────────────────────────────────────────────────────────
SLOTTED = recipe(
    {"op": "tap", "id_prefix": "device-card-", "label": "{device}"}, {"op": "wait", "id": "x"},
    slots={"device": {"required": True, "aliases": ["thiết bị"]}, "note": {}},
    goal_pattern=r"đổi tên\s+(?P<device>.+)",
)


def test_slots_from_key_value_alias_and_pattern():
    assert recipes.extract_slots(SLOTTED, "test.flow; thiết bị=Đèn bếp") == {"device": "Đèn bếp", "note": ""}
    assert recipes.extract_slots(SLOTTED, "test.flow; device=Quạt; note=a") == {"device": "Quạt", "note": "a"}
    assert recipes.extract_slots(SLOTTED, "Đổi tên Đèn bếp")["device"] == "Đèn bếp"


def test_missing_required_slot_explains_the_syntax():
    with pytest.raises(recipes.RecipeError, match=r"Thiếu tham số device.*; device=<giá trị>"):
        recipes.extract_slots(SLOTTED, "test.flow")


def test_slot_arguments_round_trip():
    values = {"device": "Đèn = 2", "note": ""}
    assert recipes.parse_slot_arguments(list(recipes.slot_arguments(values))) == values


# ── Kho, nháp, duyệt, định tuyến ─────────────────────────────────────────
@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("ARTEMIS_RECIPES_DIR", str(tmp_path))
    return tmp_path


def test_draft_is_never_used_by_normal_runs(store):
    recipes.save_draft(dict(recipe({"op": "wait", "id": "x"}), workflow="room.sort_rooms"))
    assert recipes.recipe_status("room.sort_rooms") == "draft"
    assert recipes.verified_recipe("room.sort_rooms") is None
    assert "room.sort_rooms" not in recipes.verified_ids()
    with pytest.raises(RuntimeError, match="chưa có bộ thực thi"):
        fixed.resolve_goal("sắp xếp phòng", "room.sort_rooms")


def test_approve_requires_a_passing_run_of_the_same_content(store):
    draft = dict(recipe({"op": "wait", "id": "x"}), workflow="room.sort_rooms")
    recipes.save_draft(draft)
    with pytest.raises(recipes.RecipeError, match="ĐẠT trước khi duyệt"):
        recipes.approve("room.sort_rooms")
    saved = recipes.draft_recipe("room.sort_rooms")
    recipes.record_verification("room.sort_rooms", task_id="t1", passed=False, digest=recipes.recipe_hash(saved))
    with pytest.raises(recipes.RecipeError, match="ĐẠT trước khi duyệt"):
        recipes.approve("room.sort_rooms")
    recipes.record_verification("room.sort_rooms", task_id="t2", passed=True, digest="stale")
    with pytest.raises(recipes.RecipeError, match="đã đổi"):
        recipes.approve("room.sort_rooms")
    recipes.record_verification("room.sort_rooms", task_id="t3", passed=True, digest=recipes.recipe_hash(saved))
    approved = recipes.approve("room.sort_rooms")
    assert approved["status"] == "verified" and approved["verification"]["task_id"] == "t3"
    assert recipes.recipe_status("room.sort_rooms") == "verified"
    assert not (store / "drafts" / "room.sort_rooms.json").exists()
    assert fixed.resolve_goal("sắp xếp phòng", "room.sort_rooms") == ("room.sort_rooms", ())


def test_unsupported_draft_cannot_be_approved(store):
    recipes.save_draft({"workflow": "room.sort_rooms", "version": 1, "status": "unsupported",
                        "unsupported_reason": "cần kéo thả"})
    assert recipes.recipe_status("room.sort_rooms") == "unsupported"
    with pytest.raises(recipes.RecipeError, match="chưa hỗ trợ"):
        recipes.approve("room.sort_rooms")


def test_broken_verified_file_is_ignored(store):
    (store / "room.sort_rooms.json").write_text("{not json", encoding="utf-8")
    assert recipes.verified_recipe("room.sort_rooms") is None


def test_free_text_routes_to_recipe_via_kb_hint():
    assert fixed.resolve_goal("mở trung tâm thông báo", "navigation.open_notifications") == (
        "navigation.open_notifications", ())
    assert fixed.resolve_goal("navigation.open_rooms") == ("navigation.open_rooms", ())


def test_recipe_workflow_with_slots_routes_with_arguments(store):
    data = dict(copy.deepcopy(SLOTTED), workflow="device.rename")
    (store / "device.rename.json").write_text(json.dumps(data), encoding="utf-8")
    assert fixed.resolve_goal("device.rename; thiết bị=Đèn bếp") == (
        "device.rename", ("device=Đèn bếp", "note="))
    with pytest.raises(RuntimeError, match="Thiếu tham số"):
        fixed.resolve_goal("device.rename")
