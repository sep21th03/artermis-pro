"""Mô phỏng cho MỌI root_type (không cần máy): hồ sơ trong kb/hunonic-device-profiles.json
được dựng bằng cách chạy chính mã JS của app (tools/hunonic_sim/profiles.js).

- MQTT/LAN: payload bật/tắt app gửi cho kênh 1 và 2 → bộ giải mã phải đọc đúng trạng thái của
  đúng kênh, và không nhận nhầm payload của kênh kia.
- Hẹn giờ: action sheet app mở cho từng loại → bộ thực thi chọn đúng hàng theo nhãn, kể cả khi
  APK không có testID.
- Ngữ cảnh: vòng nhãn khi chạm thiết bị trong màn chọn → bộ thực thi biết trước số lần chạm,
  và loại nào mở màn riêng thì báo rõ thay vì chạm mãi.
"""
from __future__ import annotations

import sys
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "apps" / "test_console"))

import device_profiles  # noqa: E402
import fixed_hunonic as fixed  # noqa: E402
import hunonic_oracle as oracle  # noqa: E402

PROFILES = device_profiles.load()
ADDR = "4097"  # địa chỉ mesh giả mà profiles.js gán cho thiết bị LAN


def _device(root: str, channel: int) -> oracle.CloudDevice:
    return oracle.CloudDevice("1", "x", "switch", "R", str(channel), "2", "t", "t/ok",
                              root_type=root, device_addr=ADDR)


CONTROL_CASES = [
    (root, row["channel"], state, payload)
    for root, profile in sorted(PROFILES.items())
    for row in profile["control"]
    for state, key in (("bật", "on"), ("tắt", "off"))
    for payload in row.get(key) or []
]


def test_profiles_cover_every_root_type_of_the_app():
    assert len(PROFILES) >= 150
    assert not [root for root, p in PROFILES.items() if "error" in p["timer"]]
    assert not [root for root, p in PROFILES.items() for row in p["control"] if "error" in row]


@pytest.mark.parametrize(("root", "channel", "state", "payload"), CONTROL_CASES,
                         ids=[f"{r}-k{c}-{s}" for r, c, s, _ in CONTROL_CASES])
def test_every_control_payload_the_app_sends_is_decoded(root, channel, state, payload):
    assert oracle.payload_state(payload, _device(root, channel)) == state
    other = 2 if channel == 1 else 1
    decoded = oracle.payload_state(payload, _device(root, other))
    # DALI master / SwDled bật-tắt cả mạng (610/617) không có kênh: kênh khác cũng đổi theo.
    if str(payload.get("gateway")) not in {"610", "617"}:
        assert decoded is None, f"kênh {other} nhận nhầm lệnh của kênh {channel}"


def test_control_families_are_reported():
    families = device_profiles.control_families()
    assert {"mqtt-action", "lan-50"} <= set(families)
    assert "wswitch3v" in families["mqtt-action"] and "GACHwswitch" in families["lan-50"]


# ── Hẹn giờ: action sheet ────────────────────────────────────────────────
def _sheet_tree(options: list[dict], with_ids: bool) -> ET.Element:
    """Cây UI giống ActionSheetCustom trên máy (đo 02/12/2026): tiêu đề + mỗi lựa chọn là một hàng."""
    root = ET.Element("hierarchy")
    sheet = ET.SubElement(root, "node", package=fixed.PACKAGE, bounds="[0,849][720,1572]")
    ET.SubElement(sheet, "node", package=fixed.PACKAGE, text="Chọn hành động", bounds="[242,905][478,948]")
    for index, option in enumerate(options):
        top = 973 + index * 105
        attrs = {"package": fixed.PACKAGE, "clickable": "true", "content-desc": option["text"],
                 "bounds": f"[30,{top}][690,{top + 103}]"}
        if with_ids:
            attrs["resource-id"] = option["testID"] or f"action-sheet-option-{index}"
        row = ET.SubElement(sheet, "node", **attrs)
        ET.SubElement(row, "node", package=fixed.PACKAGE, text=option["text"], bounds=attrs["bounds"])
    return root


class SheetDevice:
    def __init__(self, tree):
        self._tree, self.tapped = tree, []

    def tree(self):
        return self._tree

    def tap(self, node):
        self.tapped.append(node["content-desc"])


TIMER_CASES = [
    (root, option["text"], with_ids)
    for root, profile in sorted(PROFILES.items())
    if profile["timer"]["form"] == "action_sheet"
    for option in profile["timer"].get("options", [])[:-1]  # bỏ "Huỷ"
    for with_ids in (True, False)
]


@pytest.mark.parametrize(("root", "label", "with_ids"), TIMER_CASES,
                         ids=[f"{r}-{l}-{'testid' if w else 'apk'}" for r, l, w in TIMER_CASES])
def test_timer_action_is_picked_by_label_for_every_type(root, label, with_ids):
    options = PROFILES[root]["timer"]["options"]
    device = SheetDevice(_sheet_tree(options, with_ids))
    assert fixed.sheet_option(device, label) == label.casefold()
    assert device.tapped == [label]


def test_timer_sheet_missing_action_is_reported_with_the_choices():
    options = PROFILES["wswitch3v"]["timer"]["options"]
    with pytest.raises(RuntimeError, match="không có lựa chọn 'Mở cửa'.*Bật"):
        fixed.sheet_option(SheetDevice(_sheet_tree(options, True)), "Mở cửa")


def test_timer_support_matrix():
    support = {root: device_profiles.timer_support(root, "bật") for root in PROFILES}
    assert support["wswitch3v"] == ("testid", "")
    assert support["GACHwswitch"][0] == "testid"
    assert support["iogateway"][0] == "llm" and "đầu ra" in support["iogateway"][1]
    assert support["GACHDaliMaster"][0] == "label"  # sheet DALI không có testID: chọn theo nhãn
    assert all(mode in {"testid", "label", "llm", "none"} for mode, _ in support.values())


# ── Ngữ cảnh: vòng nhãn trong màn chọn thiết bị ──────────────────────────
@pytest.mark.parametrize("mode", ["auto_condition", "auto_action", "manual_action"])
def test_scene_picker_cycle_is_known_for_switches(mode):
    for root in ("wswitch3v", "GACHwswitch", "wsdatic3v"):
        plan = device_profiles.scene_plan(root, mode, "bật")
        assert plan == {"taps": 1, "kind": "cycle", "labels": ["Bật", "Tắt", "Không chọn"]}
        assert device_profiles.scene_plan(root, mode, "tắt")["taps"] == 2


def test_scene_picker_types_with_their_own_screen_are_flagged():
    plan = device_profiles.scene_plan("iogateway", "auto_action", "bật")
    assert plan["taps"] == 0 and "màn" in plan["reason"]


# ── Bộ thực thi dùng hồ sơ ───────────────────────────────────────────────
import scene_auto  # noqa: E402


class PickerScene(scene_auto.SceneAuto):
    """Màn chọn giả: mỗi lần chạm đổi nhãn theo đúng vòng nhãn mô phỏng của root_type."""

    def __init__(self, root, cycle):
        super().__init__(fixed, None, say=lambda *_: None, root_types={"Thiết bị A": root})
        self.cycle, self.index, self.taps = cycle, -1, 0
        self.device = self

    def _find_item(self, name, swipes=8):
        label = self.cycle[self.index].casefold() if self.index >= 0 else ""
        return scene_auto.PickerItem(name, "" if label == "không chọn" else label, {"bounds": "[0,0][1,1]"})

    def tap(self, node):
        self.taps += 1
        self.index = (self.index + 1) % len(self.cycle)

    def _outputs_screen(self):
        return False

    def nodes(self):
        return []


@pytest.mark.parametrize(("root", "state", "taps"), [
    ("wswitch3v", "bật", 1), ("wswitch3v", "tắt", 2), ("GACHwswitch", "tắt", 2),
    ("blindwifi", "rèm đóng", 2), ("GACHsms", "phát hiện khói", 1), ("GACHocs", "đóng cửa", 2),
])
def test_scene_picker_reaches_the_state_with_the_simulated_number_of_taps(root, state, taps, monkeypatch):
    monkeypatch.setattr(scene_auto.time, "sleep", lambda s: None)
    cycle = device_profiles.scene_cycle(root, "auto_action")["labels"]
    scene = PickerScene(root, cycle)
    scene.mode = "auto_action"
    assert scene.set_item_state("Thiết bị A", state) == state
    assert scene.taps == taps


def test_scene_picker_uses_the_bottom_sheet_for_dali_and_doors(monkeypatch):
    """DALI (quan sát trên máy) và cửa (mô phỏng: refSelectDoor.show) chạm mở bottom sheet."""
    chosen = []
    monkeypatch.setattr(fixed, "choose_action", lambda device, state: chosen.append(state) or state)
    for root in ("GACHDaliMaster", "GACHSwDled6", "sdoor"):
        scene = PickerScene(root, ["Không chọn"])
        scene._state_sheet = lambda: True
        scene.mode = "auto_action"
        assert scene.set_item_state("Thiết bị A", "độ sáng 40%") == "độ sáng 40%"
        assert scene.taps == 1
    assert chosen == ["độ sáng 40%"] * 3


def test_scene_picker_fails_fast_for_types_with_their_own_screen():
    scene = PickerScene("fanac", ["Không chọn"])
    scene.mode = "auto_action"
    with pytest.raises(scene_auto.SceneError, match="màn riêng"):
        scene.set_item_state("Thiết bị A", "bật")
    assert scene.taps == 0


def test_dali_slider_actions_are_parsed():
    assert fixed.parse_action("bật") == ("bật", {})
    assert fixed.parse_action("Độ sáng 40%") == ("cài độ sáng", {"Độ sáng": 40})
    assert fixed.parse_action("độ sáng 56% - độ ấm: 28%") == ("cài độ ấm và độ sáng", {"Độ sáng": 56, "Độ ấm": 28})


def test_scene_picker_rejects_a_state_the_type_does_not_have():
    scene = PickerScene("GACHsms", ["Phát hiện khói", "Không phát hiện khói", "Không chọn"])
    scene.mode = "auto_condition"
    with pytest.raises(scene_auto.SceneError, match="không có trạng thái 'bật'"):
        scene.set_item_state("Thiết bị A", "bật")
