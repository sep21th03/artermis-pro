"""Liên kết nút NEO R6 ↔ công tắc mesh: mã nút/act khớp lệnh 520 đo trên máy, kiểm chứng neoLinks."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "apps" / "test_console"))
import hunonic_program as program  # noqa: E402
import neo_link  # noqa: E402


@pytest.mark.parametrize(("button", "press", "btn"), [
    ("mặt trời", "nhấn 1 lần", 1), ("Nút mặt trăng", "nhấn 2 lần", 8), ("lục giác", "nhấn giữ", 18),
    (3, None, 3), ("vuông", "giữ", 16),
])
def test_button_codes(button, press, btn):
    assert neo_link.btn_code(button, press) == btn


def test_act_codes_match_the_command_seen_on_mqtt():
    # Đo 03/12/2026: lux2_1 (kênh 1) bật → act 1; lux2_2 (kênh 2) tắt → act 5.
    assert neo_link.act_code(1, "bật") == 1
    assert neo_link.act_code(2, "tắt") == 5
    assert neo_link.act_code(2, "đảo") == 6


def test_bad_values_are_rejected_by_validation():
    errors = program.validation_errors({"steps": [
        {"op": "link_neo", "neo": "N", "button": "mặt đất", "links": [{"device": "A", "state": "mở"}]},
        {"op": "link_neo", "neo": "N", "button": 1, "links": []},
        {"op": "unlink_neo", "neo": "N", "button": 2, "press": "nhấn 3 lần"},
    ]})
    text = " | ".join(errors)
    assert "mặt đất" in text and "'mở'" in text and "links phải là danh sách" in text and "nhấn 3 lần" in text
    assert not program.validation_errors({"steps": [
        {"op": "link_neo", "neo": "N", "button": "mặt trời", "press": "nhấn giữ",
         "links": [{"device": "A", "state": "đảo trạng thái"}]}]})


class Cloud:
    token = "x"

    def __init__(self, devices):
        self.devices = devices

    def _homes(self, home_id):
        return [{"id": 1, "name": "Mesh 1", "rooms": [{"devices": self.devices}]}]


def test_server_links_reads_neolinks_of_the_right_neo():
    cloud = Cloud([
        {"name": "lux2_1", "data_extra": '{"neoLinks": {"65": {"1": 2, "8": 1}, "70": {"1": 1}}}'},
        {"name": "lux2_2", "data_extra": {"neoLinks": {"65": {"1": 3}}}},
        {"name": "Công tắc 8", "data_extra": {"neoLinks": []}},
    ])
    assert neo_link.server_links(cloud, "Mesh 1", "65") == {"lux2_1": {1: 2, 8: 1}, "lux2_2": {1: 3}}
    ok, seen = neo_link.wait_server(cloud, "Mesh 1", "65", 1, {"lux2_1": "tắt", "lux2_2": "đảo"}, timeout=0)
    assert ok and seen == {"lux2_1": 2, "lux2_2": 3}
    ok, _ = neo_link.wait_server(cloud, "Mesh 1", "65", 1, {"lux2_1": "bật"}, timeout=0)
    assert not ok  # lux2_2 vẫn còn liên kết nút này → chưa đúng


def test_battery_percent_is_not_taken_as_the_card_name():
    import xml.etree.ElementTree as ET
    card = ET.fromstring('<node resource-id="device-card-1" package="p"><node text="100%"/>'
                         '<node text="Công tắc ngữ cảnh"/></node>')
    assert program.card_info(card, "p")["name"] == "Công tắc ngữ cảnh"


def test_fake_mqtt_is_only_allowed_for_listed_test_houses(monkeypatch):
    import hunonic_oracle as oracle
    monkeypatch.setattr(oracle, "_dotenv", lambda: {})
    monkeypatch.delenv("HUNONIC_FAKE_MQTT_ALLOW", raising=False)
    assert not oracle.fake_allowed("0999", "Mesh 1")
    monkeypatch.setenv("HUNONIC_FAKE_MQTT_ALLOW", "0999:Mesh 1, 0972842548:Dled")
    assert oracle.fake_allowed("0999", "mesh 1") and oracle.fake_allowed("0972842548", "Dled")
    assert not oracle.fake_allowed("0999", "Mesh huy") and not oracle.fake_allowed("0123", "Mesh 1")
    device = oracle.CloudDevice("1", "N", "remote", "R", "1", "1", "u/1/x", "u/1/x/ok", home_name="Nhà khách")
    with pytest.raises(oracle.FakeNotAllowed):
        oracle.fake_publish(oracle.OracleConfig.from_env("0999"), device, "u/1/x/ok", {"gateway": 410})


@pytest.mark.parametrize(("channel", "addr", "state"), [("1", "57", "bật"), ("2", "57", "tắt"), ("1", "63", None)])
def test_mesh_state_report_after_a_real_neo_press_is_decoded(channel, addr, state):
    import hunonic_oracle as oracle
    report = {"gateway": 50, "u": 0, "device_addr": 57, "act_id": 33, "actions": [1, 0], "wswitch": 0}
    device = oracle.CloudDevice("1", "lux2", "switch", "R", channel, "2", "t", "t/ok",
                                root_type="GACHwswitch", device_addr=addr)
    assert oracle.payload_state(report, device) == state


def test_verify_neo_validation():
    import hunonic_program as program
    ok = {"op": "verify_neo", "neo": "N", "expect": [
        {"button": "mặt trời", "press": "nhấn giữ", "links": [{"device": "A", "state": "đảo trạng thái"}]}]}
    assert not program.validation_errors({"steps": [ok]})
    bad = program.validation_errors({"steps": [
        {"op": "verify_neo", "neo": "N", "expect": []},
        {"op": "verify_neo", "neo": "N", "expect": [{"button": "sao hoả", "links": [{"device": "A", "state": "bật"}]}]},
        {"op": "verify_neo", "neo": "N", "expect": [{"button": 1, "links": [{"device": "A", "state": "lưng chừng"}]}]},
    ]})
    text = " | ".join(bad)
    assert "expect phải là danh sách" in text and "sao hoả" in text and "'lưng chừng'" in text


def test_neo_scene_op_validation():
    import hunonic_program as program
    assert not program.validation_errors({"steps": [
        {"op": "link_neo_scene", "neo": "N", "button": "ngôi sao", "press": "nhấn 1 lần", "scenes": ["Yyy", "66"]}]})
    bad = program.validation_errors({"steps": [
        {"op": "link_neo_scene", "neo": "N", "button": "ngôi sao", "scenes": []},
        {"op": "link_neo_scene", "neo": "N", "button": "sao băng", "scenes": ["X"]},
        {"op": "verify_neo", "neo": "N", "expect": [{"button": "vuông", "scenes": [5]}]},
    ]})
    text = " | ".join(bad)
    assert "scenes phải là danh sách" in text and "sao băng" in text


def test_verify_neo_accepts_scenes_only_entry():
    import hunonic_program as program
    assert not program.validation_errors({"steps": [
        {"op": "verify_neo", "neo": "N", "expect": [{"button": "ngôi sao", "press": "nhấn 1 lần", "scenes": ["Yyy"]}]}]})
