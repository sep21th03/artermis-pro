"""Liên kết nút NEO R6 (scenario_sw6, "Công tắc ngữ cảnh") với công tắc mesh — tất định, 0 token.

Luồng đo trên máy thật (03/12/2026, SM-A066B, nhà Mesh 1, NEO qua bộ trung tâm):
  Chi tiết NEO → "Nút mặt trời…" → (hướng dẫn: "Đã hiểu") → tab "Nhấn 1 lần|Nhấn 2 lần|Nhấn giữ"
  → "Chưa có hành động" (hoặc dòng "Thiết bị đã chọn +") → sheet "Điều khiển thiết bị"
  → màn "Chọn thiết bị": chạm công tắc đổi nhãn Đảo trạng thái → Bật → Tắt → Không chọn → "Lưu lại"
  → màn nút: mỗi dòng "tên, phòng, trạng thái" (chạm dòng đổi trạng thái, icon phải = xoá) → "Lưu lại".

App gửi qua bộ trung tâm (LanCmd.getCmdAddLinkNeoR6, đo bằng MQTT):
  {"gateway":520,"addr":<địa chỉ NEO>,"btn":<nút + 6·tab>,"acts":[{"addr":<địa chỉ công tắc>,"act":(kênh-1)*3+{1 bật,2 tắt,3 đảo}}]}
Server lưu trên từng công tắc: data_extra.neoLinks = {"<địa chỉ NEO>": {"<btn>": 1 bật | 2 tắt | 3 đảo}};
gỡ liên kết thì neoLinks không còn nút đó. Đây là nguồn kiểm chứng sau khi lưu.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re
import time
import unicodedata

BUTTONS = {  # vi.json neo.sun… (số = index trên app)
    "mặt trời": 1, "mặt trăng": 2, "ngôi sao": 3, "vuông": 4, "tam giác": 5, "lục giác": 6,
}
PRESSES = {"nhấn 1 lần": 0, "nhấn 2 lần": 1, "nhấn giữ": 2}
STATES = {"bật": 1, "tắt": 2, "đảo trạng thái": 3}
PRESS_ALIASES = {
    "1": "nhấn 1 lần", "1 lần": "nhấn 1 lần", "một lần": "nhấn 1 lần", "single": "nhấn 1 lần", "nhấn": "nhấn 1 lần",
    "2": "nhấn 2 lần", "2 lần": "nhấn 2 lần", "hai lần": "nhấn 2 lần", "double": "nhấn 2 lần", "nhấn đúp": "nhấn 2 lần",
    "giữ": "nhấn giữ", "nhấn giữ": "nhấn giữ", "hold": "nhấn giữ", "giữ lâu": "nhấn giữ",
}
STATE_ALIASES = {"đảo": "đảo trạng thái", "toggle": "đảo trạng thái", "đổi trạng thái": "đảo trạng thái",
                 "bật": "bật", "tắt": "tắt", "on": "bật", "off": "tắt"}


class NeoError(RuntimeError):
    pass


def _fold(text: str) -> str:
    value = unicodedata.normalize("NFD", str(text).casefold().replace("đ", "d"))
    return " ".join("".join(c for c in value if not unicodedata.combining(c)).split())


def _clean(text: str) -> str:
    return " ".join(str(text or "").split())


def _glyph(text: str) -> bool:
    """Chuỗi chỉ gồm ký tự icon (vùng Private Use), không phải chữ."""
    t = str(text).strip()
    return bool(t) and all(0xE000 <= ord(c) <= 0xF8FF or ord(c) >= 0xF0000 for c in t)


def _box(attrib: dict) -> tuple[int, int, int, int]:
    return tuple(map(int, re.findall(r"\d+", attrib.get("bounds", "[0,0][0,0]"))))  # type: ignore[return-value]


def button_index(button) -> int:
    text = _fold(str(button)).removeprefix("nut ").strip()
    if text.isdigit() and 1 <= int(text) <= 6:
        return int(text)
    for name, index in BUTTONS.items():
        if _fold(name) == text:
            return index
    raise NeoError(f"Không biết nút NEO '{button}' (có: {', '.join(BUTTONS)} hoặc 1–6).")


def press_name(press) -> str:
    text = " ".join(str(press or "nhấn 1 lần").casefold().split())
    text = PRESS_ALIASES.get(text, text)
    if text not in PRESSES:
        raise NeoError(f"Không biết kiểu nhấn '{press}' (có: {', '.join(PRESSES)}).")
    return text


def state_name(state) -> str:
    text = " ".join(str(state).casefold().split())
    text = STATE_ALIASES.get(text, text)
    if text not in STATES:
        raise NeoError(f"Trạng thái liên kết '{state}' không hợp lệ (có: {', '.join(STATES)}).")
    return text


def btn_code(button, press) -> int:
    """Số nút app gửi/ server lưu: nút (1–6) + 6 × tab (Nhấn 1 lần=0, 2 lần=1, giữ=2)."""
    return button_index(button) + 6 * PRESSES[press_name(press)]


def act_code(channel, state) -> int:
    """act trong lệnh 520 cho công tắc thường (getActValueHS): (kênh-1)*3 + 1|2|3."""
    return (int(channel or 1) - 1) * 3 + STATES[state_name(state)]


@dataclass
class Row:
    name: str
    state: str
    node: dict
    delete: dict | None


class NeoLink:
    def __init__(self, flows, device, say=print):
        self.flows, self.device, self.say = flows, device, say

    # ── Màn hình ────────────────────────────────────────────────────────
    def nodes(self):
        return [n for n in self.device.nodes()]

    def texts(self) -> list[str]:
        return [_clean(n.get("text", "")) for n in self.nodes() if _clean(n.get("text", ""))]

    def tap_desc(self, desc: str, timeout: float = 6.0):
        wanted = desc.casefold()
        node = self.device.wait(desc, lambda n: n.get("clickable") == "true"
                                and _clean(n.get("content-desc", "")).casefold().startswith(wanted), timeout=timeout)
        self.device.tap(node)
        time.sleep(0.7)

    def tap_text(self, text: str, timeout: float = 6.0):
        self.device.tap(self.device.wait(text, lambda n: _clean(n.get("text", "")) == text, timeout=timeout))
        time.sleep(0.7)

    def _dismiss_guide(self):
        for _ in range(3):
            if "Đã hiểu" in self.texts():
                self.tap_text("Đã hiểu")
                return
            if any(t in self.texts() for t in ("Thiết bị đã chọn", "Nhấn 1 lần")):
                return
            time.sleep(0.6)

    @staticmethod
    def button_label(button) -> str:
        return f"Nút {next(k for k, v in BUTTONS.items() if v == button_index(button))}"

    def _button_row(self, label: str):
        return lambda n: _clean(n.get("content-desc", "")).startswith(label + " ,") and n.get("clickable") == "true"

    def open_detail(self, neo_card: dict) -> None:
        """Giữ thẻ NEO → màn "Chi tiết thiết bị" (qua nút cài đặt vì giữ thẻ mở màn điều khiển)."""
        self.flows.detail_item(self.device, neo_card, "Nút mặt trời", self._button_row("Nút mặt trời"))
        self.device.wait("Chi tiết thiết bị", lambda n: _clean(n.get("text", "")) == "Chi tiết thiết bị")

    def goto_button(self, button) -> str:
        """Từ màn Chi tiết NEO → màn liên kết của nút (cuộn tới nếu nút ở cuối, đóng hướng dẫn)."""
        label = self.button_label(button)
        row = self.device.scroll_to(label, self._button_row(label))
        self.device.tap(row)
        time.sleep(1.2)
        self._dismiss_guide()
        self.device.wait("màn liên kết nút", lambda n: _clean(n.get("text", "")) == label)
        return label

    def back_to_detail(self) -> None:
        self.device.run("shell", "input", "keyevent", "4")
        self.device.wait("Chi tiết thiết bị", lambda n: _clean(n.get("text", "")) == "Chi tiết thiết bị")

    def button_subtext(self, button) -> str:
        """Phần giữa content-desc của hàng nút trên màn Chi tiết: các kiểu nhấn đang có liên kết,
        hoặc "Chưa chọn hành động" (app chỉ ghi kiểu nhấn, không ghi tên thiết bị ở màn này)."""
        label = self.button_label(button)
        node = self.device.scroll_to(label, self._button_row(label))
        parts = [p.strip() for p in _clean(node.get("content-desc", "")).split(",")]
        middle = [p for p in parts[1:] if p and not _glyph(p)]
        return ", ".join(middle)

    def read_presses(self) -> dict[str, list[tuple[str, str]]]:
        """{kiểu nhấn: [(tên, trạng thái)]} cho cả 3 tab của màn nút đang mở."""
        out: dict[str, list[tuple[str, str]]] = {}
        for press in PRESSES:
            self.select_press(press)
            time.sleep(0.4)
            out[press] = [(r.name, r.state) for r in self.rows()]
        return out

    def scene_rows(self) -> list[tuple[str, dict]]:
        """Các dòng dưới "Ngữ cảnh đã chọn" của tab đang mở: (tên ngữ cảnh, nút xoá)."""
        nodes = self.nodes()
        header = next((n for n in nodes if _clean(n.get("text", "")) == "Ngữ cảnh đã chọn"), None)
        save = next((n for n in nodes if _clean(n.get("content-desc", "")) == "Lưu lại"), None)
        if header is None:
            return []
        top = _box(header)[3]
        bottom = _box(save)[1] if save else 10 ** 9
        rows = []
        for node in nodes:
            text = _clean(node.get("text", ""))
            y = _box(node)[1]
            if not text or _glyph(text) or text == "Ngữ cảnh đã chọn" or not (top <= y < bottom):
                continue
            box = _box(node)
            delete = next((c for c in nodes if c.get("clickable") == "true"
                           and _box(c)[0] >= box[2] and abs(_box(c)[1] - box[1]) < 90), None)
            rows.append((text, dict(delete) if delete else {}))
        return rows

    def read_scenes(self) -> dict[str, list[str]]:
        """{kiểu nhấn: [tên ngữ cảnh]} cho cả 3 tab của màn nút đang mở."""
        out: dict[str, list[str]] = {}
        for press in PRESSES:
            self.select_press(press)
            time.sleep(0.4)
            out[press] = sorted(name for name, _ in self.scene_rows())
        return out

    def configure_scenes(self, scenes: list[str]) -> list[str]:
        """Đặt danh sách "Ngữ cảnh đã chọn" của tab đang mở = ``scenes`` (rỗng = gỡ hết).

        Màn "Chọn ngữ cảnh" tích sẵn các ngữ cảnh đang lưu; chỉ cần chạm vào phần khác nhau
        (cần thêm hoặc cần bỏ) đúng một lần rồi Lưu lại."""
        want = set(scenes)
        current = {name: delete for name, delete in self.scene_rows()}
        if set(current) == want:
            return sorted(current)
        # Bỏ ngữ cảnh thừa bằng icon xoá ở hàng (xoá ngay, cần "Lưu lại" của màn nút để lưu).
        removed = False
        for name in set(current) - want:
            delete = next((d for n, d in self.scene_rows() if n == name and d), None)
            if not delete:
                raise NeoError(f"Không thấy nút xoá của ngữ cảnh {name}.")
            self.device.tap(delete)
            time.sleep(0.6)
            removed = True
        # Thêm ngữ cảnh thiếu qua màn "Chọn ngữ cảnh" (tích rồi Lưu lại — lưu ngay qua API).
        to_add = want - set(current)
        if to_add:
            if "Chưa có hành động" in self.texts():
                self.tap_desc("Chưa có hành động")
            else:
                self.tap_desc("Thiết bị đã chọn")
            self.tap_text("Kích hoạt ngữ cảnh chạy khi ấn")
            self.device.wait("màn Chọn ngữ cảnh", lambda n: _clean(n.get("text", "")) == "Chọn ngữ cảnh")
            for name in to_add:
                card = self.device.wait(f"ngữ cảnh {name}", lambda n, nm=name: n.get("clickable") == "true"
                                        and _clean(n.get("content-desc", "")) == nm)
                self.device.tap(card)
                time.sleep(0.4)
            self.tap_desc("Lưu lại")
            self.device.wait("màn liên kết nút", lambda n: _clean(n.get("text", "")) in {f"Nút {k}" for k in BUTTONS})
        if removed:
            self.save()  # lưu phần đã xoá (nút Lưu lại mờ nếu đã lưu qua màn chọn thì bỏ qua)
        return sorted(name for name, _ in self.scene_rows())

    def open_button(self, neo_card: dict, button) -> None:
        """Từ thẻ NEO (đang thấy) → màn liên kết của nút."""
        label = self.button_label(button)
        row = self.flows.detail_item(self.device, neo_card, label, self._button_row(label))
        self.device.tap(row)
        time.sleep(1.2)
        self._dismiss_guide()
        self.device.wait("màn liên kết nút", lambda n: _clean(n.get("text", "")) == label)

    def select_press(self, press) -> None:
        title = press_name(press)
        self.tap_desc(title[0].upper() + title[1:])

    def rows(self) -> list[Row]:
        """Các dòng "Thiết bị đã chọn" của tab đang mở."""
        nodes = self.nodes()
        header = next((n for n in nodes if _clean(n.get("text", "")) == "Thiết bị đã chọn"), None)
        if header is None:
            return []
        top = _box(header)[3]
        rows = []
        for node in nodes:
            desc = _clean(node.get("content-desc", ""))
            if node.get("clickable") != "true" or _box(node)[1] < top or "," not in desc or desc.startswith("Lưu"):
                continue
            box = _box(node)
            texts = [_clean(c.get("text", "")) for c in self.nodes()
                     if _clean(c.get("text", "")) and box[0] <= _box(c)[0] and _box(c)[2] <= box[2]
                     and box[1] <= _box(c)[1] and _box(c)[3] <= box[3]]
            name = desc.split(",")[0].strip()
            state = next((t.casefold() for t in texts if t.casefold() in STATES), "")
            delete = next((c for c in nodes if c.get("clickable") == "true" and c is not node
                           and _box(c)[0] >= box[0] + (box[2] - box[0]) * 0.8 and box[1] <= _box(c)[1] <= box[3]), None)
            rows.append(Row(name, state, dict(node), dict(delete) if delete else None))
        return rows

    def _row(self, name: str) -> Row | None:
        return next((r for r in self.rows() if _fold(r.name) == _fold(name)), None)

    def _open_picker(self) -> None:
        if "Chưa có hành động" in self.texts():
            self.tap_desc("Chưa có hành động")
        else:
            self.tap_desc("Thiết bị đã chọn")
        self.tap_text("Điều khiển thiết bị")
        self.device.wait("màn Chọn thiết bị", lambda n: _clean(n.get("text", "")) == "Chọn thiết bị")

    def _picker_label(self, name: str) -> tuple[dict, str]:
        """(nút tên trong màn chọn, nhãn trạng thái ngay dưới tên)."""
        node = self.device.scroll_to(f"{name} trong màn chọn", lambda n: _fold(n.get("text", "")) == _fold(name))
        left, top, right, bottom = _box(node)
        below = [n for n in self.nodes() if _clean(n.get("text", "")) and abs(_box(n)[0] - left) < 8
                 and bottom - 2 <= _box(n)[1] <= bottom + 60]
        label = _clean(below[0].get("text", "")).casefold() if below else ""
        return node, label

    def _pick(self, wanted: dict[str, str]) -> None:
        """Trong màn chọn: đặt nhãn từng thiết bị (vòng Đảo → Bật → Tắt → Không chọn)."""
        for name, state in wanted.items():
            notices: list[str] = []
            for _ in range(5):
                node, label = self._picker_label(name)
                if label == state:
                    break
                self.device.tap(node)
                time.sleep(0.4)
                # Thông báo nổi của app (vd "Thiết bị mất kết nối") chỉ hiện ~2s: đọc ngay sau khi chạm.
                notices += [t for t in self.texts() if re.search(r"mất kết nối|offline|không hỗ trợ|không có quyền", t, re.I)
                            and _fold(t) != _fold(name) and t not in notices]
            else:
                reason = f"; app báo: {' / '.join(notices)}" if notices else ""
                raise NeoError(f"Không đặt được {name} = {state} trong màn chọn: chạm 5 lần nhãn vẫn '{label}'{reason}.")
        self.tap_desc("Lưu lại")
        self.device.wait("màn liên kết nút", lambda n: _clean(n.get("text", "")) == "Thiết bị đã chọn")

    # ── Thao tác chính ──────────────────────────────────────────────────
    def configure(self, links: dict[str, str], replace: bool = True) -> list[tuple[str, str]]:
        """Đặt liên kết của tab đang mở = ``links`` {tên: trạng thái}; ``replace`` xoá dòng khác."""
        links = {name: state_name(state) for name, state in links.items()}
        if replace:
            for _ in range(10):
                extra = [r for r in self.rows() if _fold(r.name) not in {_fold(n) for n in links}]
                if not extra:
                    break
                if not extra[0].delete:
                    raise NeoError(f"Không thấy nút xoá của dòng {extra[0].name}.")
                self.device.tap(extra[0].delete)
                time.sleep(0.6)
        missing = {n: s for n, s in links.items() if self._row(n) is None}
        if missing:
            self._open_picker()
            self._pick(missing)
        for name, state in links.items():
            for _ in range(4):
                row = self._row(name)
                if row is None:
                    raise NeoError(f"{name} không có trên danh sách đã chọn sau khi chọn.")
                if row.state == state:
                    break
                self.device.tap(row.node)  # chạm dòng: đổi trạng thái trên chính màn nút
                time.sleep(0.6)
            else:
                raise NeoError(f"Không đặt được trạng thái {state} cho {name} trên màn nút.")
        return [(r.name, r.state) for r in self.rows()]

    def save(self) -> bool:
        """Bấm "Lưu lại" của màn nút; False nếu nút đang mờ (không có thay đổi)."""
        save = next((n for n in self.nodes() if _clean(n.get("content-desc", "")) == "Lưu lại"), None)
        if save is None:
            raise NeoError("Không thấy nút Lưu lại.")
        if save.get("clickable") != "true":
            return False
        self.device.tap(save)
        time.sleep(1.5)
        return True

    def leave(self) -> None:
        for _ in range(4):
            if any(self.flows.identified("home-tab")(n) for n in self.nodes()):
                return
            self.device.run("shell", "input", "keyevent", "4")
            time.sleep(0.8)


# ── Kiểm chứng qua server ────────────────────────────────────────────────
def server_links(cloud, home: str, neo_addr: str) -> dict[str, dict[int, int]]:
    """{tên công tắc: {btn: 1|2|3}} theo data_extra.neoLinks[neo_addr] trên danh sách API."""
    result: dict[str, dict[int, int]] = {}
    if not cloud.token:
        cloud.login()
    for top in cloud._homes(""):
        homes = [top] if any(r.get("devices") for r in top.get("rooms") or []) else cloud._homes(str(top.get("id")))
        for h in homes:
            if str(h.get("id")) != str(top.get("id")) or _fold(h.get("name", "")) != _fold(home):
                continue
            for room in h.get("rooms") or []:
                for raw in room.get("devices") or []:
                    extra = raw.get("data_extra")
                    if isinstance(extra, str):
                        try:
                            extra = json.loads(extra)
                        except ValueError:
                            extra = {}
                    links = (extra or {}).get("neoLinks") if isinstance(extra, dict) else None
                    mine = links.get(str(neo_addr)) if isinstance(links, dict) else None
                    if isinstance(mine, dict) and mine:
                        result[_clean(raw.get("name", ""))] = {int(k): int(v) for k, v in mine.items()}
    return result


def wait_server(cloud, home: str, neo_addr: str, btn: int, expected: dict[str, str],
                timeout: float = 15.0) -> tuple[bool, dict[str, int]]:
    """Chờ server ghi đúng: nút ``btn`` → {tên: trạng thái}; công tắc khác không còn nút này."""
    wanted = {_fold(n): STATES[state_name(s)] for n, s in expected.items()}
    deadline = time.monotonic() + timeout
    seen: dict[str, int] = {}
    while True:
        links = server_links(cloud, home, neo_addr)
        seen = {name: buttons[btn] for name, buttons in links.items() if btn in buttons}
        if {_fold(n): v for n, v in seen.items()} == wanted:
            return True, seen
        if time.monotonic() >= deadline:
            return False, seen
        time.sleep(2)
