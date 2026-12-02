"""testID ảo: APK không có testID vẫn chạy được flow viết theo testID, nhờ bảng định vị sinh từ source."""

from __future__ import annotations

import importlib
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

virtual = importlib.import_module("apps.test_console.virtual_ids")
extract = importlib.import_module("scripts.kb_extract_locators")
fixed = importlib.import_module("apps.test_console.fixed_hunonic")

PKG = "com.iot.hunonic"
LOCATORS = {"static": {
    "menu-notifications": {"texts": ["Thông báo"], "glyphs": [], "pressable": True},
    "notifications-header": {"texts": ["Thông báo"], "glyphs": [], "pressable": False},
    "home-tab": {"texts": [], "glyphs": ["\U000f02dc"], "pressable": True},
    "alarm-save": {"texts": ["Lưu lại"], "glyphs": [], "pressable": True},
    "scene-name": {"texts": ["Tên ngữ cảnh"], "glyphs": [], "pressable": False},
}}


def node(text="", rid="", clickable=False, cls="android.view.ViewGroup", desc="", children=""):
    return (f'<node package="{PKG}" resource-id="{rid}" text="{text}" content-desc="{desc}" class="{cls}" '
            f'clickable="{str(clickable).lower()}" bounds="[0,0][10,10]">{children}</node>')


def annotate(xml: str, mode="auto", monkeypatch=None) -> ET.Element:
    if monkeypatch:
        monkeypatch.setenv("ARTEMIS_TESTID_MODE", mode)
    root = ET.fromstring(f"<hierarchy>{xml}</hierarchy>")
    virtual.Annotator(LOCATORS, PKG).apply(root)
    return root


def ids(root):
    return {i: el for el in root.iter("node") for i in el.get(virtual.ATTR, "").split()}


def test_text_maps_to_the_clickable_ancestor(monkeypatch):
    root = annotate(node(clickable=True, desc="Thông báo", children=node("Thông báo")), monkeypatch=monkeypatch)
    target = ids(root)["menu-notifications"]
    assert target.get("clickable") == "true"
    assert target.get("resource-id") == f"{PKG}:id/menu-notifications"
    assert fixed.identified("menu-notifications")(dict(target.attrib))


def test_non_pressable_matches_plain_text_only(monkeypatch):
    header = node("Thông báo")  # tiêu đề màn: không nằm trong nút bấm
    root = annotate(header, monkeypatch=monkeypatch)
    assert "notifications-header" in ids(root) and "menu-notifications" not in ids(root)


def test_icon_glyph_finds_the_tab(monkeypatch):
    root = annotate(node(clickable=True, cls="android.widget.Button", children=node("\U000f02dc")),
                    monkeypatch=monkeypatch)
    assert ids(root)["home-tab"].get("class") == "android.widget.Button"


def test_ambiguous_text_is_not_guessed(monkeypatch):
    root = annotate(node(clickable=True, children=node("Lưu lại")) + node(clickable=True, children=node("Lưu lại")),
                    monkeypatch=monkeypatch)
    assert "alarm-save" not in ids(root)


def test_edit_text_field_by_placeholder(monkeypatch):
    root = annotate(node(clickable=True, children=node("Tên ngữ cảnh", cls="android.widget.EditText")),
                    monkeypatch=monkeypatch)
    assert ids(root)["scene-name"].get("class") == "android.widget.EditText"


def test_native_ids_win_in_auto_and_are_stripped_in_virtual(monkeypatch):
    xml = node(clickable=True, rid="menu-notifications", children=node("Thông báo"))
    root = annotate(xml, "auto", monkeypatch)
    assert virtual.ATTR not in next(root.iter("node")).attrib
    root = annotate(xml, "virtual", monkeypatch)
    first = next(root.iter("node"))
    assert first.get("native-id") == "menu-notifications" and "menu-notifications" in first.get(virtual.ATTR)


def test_device_cards_without_testids(monkeypatch):
    card = node(clickable=True, children=node("\U000f0141") + node("Công tắc 8") + node("Mất kết nối"))
    root = annotate(card, monkeypatch=monkeypatch)
    rid = next(root.iter("node")).get("resource-id")
    assert rid == f"{PKG}:id/device-card-vcong-tac-8"
    card_dict = next(root.iter("node"))
    assert fixed.switch_card(root, "Công tắc 8")[2] == "offline" and card_dict is not None


def test_shipped_table_covers_core_flows():
    path = Path(virtual.LOCATOR_DIR) / "hunonic-4.0.30.json"
    table = json.loads(path.read_text(encoding="utf-8"))["static"]
    for test_id in ("home-tab", "rooms-tab", "scenes-tab", "home-menu-tab", "menu-notifications",
                    "menu-manage-houses", "alarm-save", "alarm-time", "device-timers", "auth-login-submit"):
        assert table[test_id]["texts"] or table[test_id]["glyphs"], test_id


def test_load_falls_back_to_the_nearest_older_version():
    table, label = virtual.load("4.0.99")
    assert table and "không có bảng riêng" in label
    assert virtual.load("4.0.30")[1] == "hunonic-4.0.30.json"


# ── Bộ phân tích source ──────────────────────────────────────────────────
class FakeSource:
    files_ = {
        "src/A.js": """
            <MenuItem testID="menu-x" text={translate("notificationText")} onPress={go}/>
            <Header title={translate("home.title")} rightIconTestID="add-x" rightIcon="plus"/>
            <ActionSheet options={[{text: translate('on'), testID: 'opt-on'},
                                   {text: translate('off'), testID: 'opt-off'}]}/>
            <Thing testID={`row-${item.id}`} />
        """,
    }

    def files(self):
        return list(self.files_)

    def read(self, path):
        return self.files_[path]


def test_extractor_reads_props_objects_icons_and_templates():
    vi = {"notificationText": "Thông báo", "home": {"title": "Nhà"}, "on": "Bật", "off": "Tắt"}
    tables = {"MaterialCommunityIcons": {"plus": 0xF0415}}
    result = extract.analyse(FakeSource(), vi, tables)
    static = result["static"]
    assert static["menu-x"]["texts"] == ["Thông báo"] and static["menu-x"]["pressable"]
    assert static["opt-on"]["texts"] == ["Bật"] and static["opt-off"]["texts"] == ["Tắt"]
    assert static["add-x"]["texts"] == [] and static["add-x"]["glyphs"] == ["\U000f0415"]  # không lấy tiêu đề
    assert "row-" in result["dynamic"]
