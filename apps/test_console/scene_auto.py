"""Tạo / xoá ngữ cảnh **Chạy tự động** (ngữ cảnh điều kiện) không cần testID, 0 token.

Mọi nút được nhận theo chữ hiển thị, icon font và vị trí (APK release không có testID); có
testID thì dùng testID trước. Thiết bị được chọn **trong chính màn "Chọn điều kiện" / "Chọn
hành động"**: danh sách ở đó đã qua bộ lọc của app (`ListRoomSelect.handleDeviceTypeCollection`)
nên chỉ chứa thiết bị đóng được vai trò đó. Loại thiết bị (root_type → wifi/mesh/công tắc…)
lấy từ danh sách thiết bị của nhà qua API app-support (``hunonic_oracle``) và danh mục
``kb/hunonic-device-catalog.json``.

Luồng đo trên APK 4.0.30 (02/12/2026): tab Ngữ cảnh → "Chạy tự động (n)" → "+" → "Ngữ cảnh
điều kiện" → ô tên → "+" của Điều kiện → "Chọn thiết bị" → chạm thiết bị (mỗi chạm: chưa chọn →
Bật → Tắt → chưa chọn) → "Xong" → "+" của Hành động → "Chọn thiết bị" → … → "Lưu ngữ cảnh" →
(thiết bị khác loại: cảnh báo "chỉ chạy khi có Internet" = lưu server) → "Chạy tự động (n+1)".
"""

from __future__ import annotations

from dataclasses import dataclass
import re
import time
import unicodedata

PLUS = "\U000f0415"
STATES = ("bật", "tắt")
try:
    import device_profiles as _profiles
except ImportError:  # chạy dạng package
    from apps.test_console import device_profiles as _profiles


def _known_states() -> set[str]:
    """Mọi nhãn trạng thái mà màn chọn thiết bị có thể hiện (mô phỏng từ app): Bật, Tắt, Mở cửa,
    Phát hiện khói… — để đọc đúng trạng thái của cả thiết bị không phải công tắc."""
    labels = set(STATES)
    for root in _profiles.load():
        for mode in ("auto_condition", "auto_action", "manual_action"):
            labels.update(label.casefold() for label in _profiles.scene_cycle(root, mode).get("labels") or [])
    return labels - {"không chọn"}


PICKER_STATES = _known_states()


def _clean(text: str) -> str:
    return " ".join((text or "").split())


def _fold(text: str) -> str:
    value = unicodedata.normalize("NFD", _clean(text).casefold().replace("đ", "d"))
    return "".join(c for c in value if not unicodedata.combining(c))


def _glyph(text: str) -> bool:
    text = (text or "").strip()
    return bool(text) and all(0xE000 <= ord(c) <= 0xF8FF or ord(c) >= 0xF0000 for c in text)


def _box(attrib: dict) -> tuple[int, int, int, int]:
    return tuple(map(int, re.findall(r"\d+", attrib.get("bounds", "")))) or (0, 0, 0, 0)


def _center_y(attrib: dict) -> float:
    _, top, _, bottom = _box(attrib)
    return (top + bottom) / 2


def _state_key(text: str) -> str:
    """"Độ sáng: 56% - Độ ấm: 28%" (màn chọn), "độ sáng 56%, độ ấm 28%" (màn sửa) → cùng một khoá."""
    return " ".join(re.sub(r"[:,\-]", " ", str(text)).casefold().split())


class SceneError(RuntimeError):
    pass


@dataclass
class PickerItem:
    name: str
    state: str  # "" | "bật" | "tắt"
    node: dict
    root_type: str = ""  # chỉ có trên bản build có nút meta device-type-*
    connectivity: str = ""


_CONNECTIVITY = {"lan", "wifi", "rf", "sim", "ble", "ir"}


class SceneAuto:
    def __init__(self, flows, device, say=print, root_types=None):
        self.flows, self.device, self.say = flows, device, say
        #: tên (đã gấp dấu) → root_type, từ danh sách API; để tra hồ sơ màn chọn thiết bị.
        self.root_types = {_fold(k): v for k, v in (root_types or {}).items()}
        self.mode = "auto_condition"

    # Tiện ích tìm nút -------------------------------------------------------
    def nodes(self):
        return self.device.nodes()

    def tap_text(self, text: str, description: str = "", timeout: float = 8.0, prefix: bool = False):
        wanted = _clean(text)

        def match(node):
            value = _clean(node.get("text", "")) or _clean(node.get("content-desc", ""))
            return value.startswith(wanted) if prefix else value == wanted

        node = self.device.wait(description or f"'{text}'", match, timeout=timeout)
        self.device.tap(node)
        return node

    def wait_text(self, text: str, timeout: float = 8.0, prefix: bool = False):
        wanted = _clean(text)
        return self.device.wait(f"'{text}'", lambda n: (_clean(n.get("text", "")).startswith(wanted) if prefix
                                                       else _clean(n.get("text", "")) == wanted), timeout=timeout)

    def plus_beside(self, label: str) -> dict:
        """Nút "+" (icon plus, bấm được) cùng hàng với nhãn ``label``."""
        nodes = self.nodes()
        heading = next((n for n in nodes if _clean(n.get("text", "")) == label), None)
        if heading is None:
            raise SceneError(f"Không thấy mục '{label}' trên màn sửa ngữ cảnh.")
        row = _center_y(heading)
        buttons = [n for n in nodes if n.get("clickable") == "true"
                   and _clean(n.get("content-desc", "")) == PLUS and abs(_center_y(n) - row) < 60]
        if len(buttons) != 1:
            raise SceneError(f"Cần đúng một nút '+' cạnh '{label}' (thấy {len(buttons)}).")
        return buttons[0]

    # Danh sách ngữ cảnh -----------------------------------------------------
    def open_auto_list(self) -> int:
        self.flows.select_tab(self.device, "scenes-tab")
        tab = self.tap_text("Chạy tự động (", "tab Chạy tự động", prefix=True)
        time.sleep(0.6)
        return self.auto_count() if tab else 0

    def auto_count(self) -> int:
        for node in self.nodes():
            match = re.match(r"Chạy tự động \((\d+)\)", _clean(node.get("text", "")))
            if match:
                return int(match.group(1))
        raise SceneError("Không đọc được số ngữ cảnh Chạy tự động.")

    def scene_rows(self) -> list[str]:
        """Tên các ngữ cảnh trên danh sách đang mở (dòng bấm được có tên, kèm công tắc bật/tắt)."""
        names = []
        nodes = self.nodes()
        top = max((_box(n)[3] for n in nodes if _clean(n.get("text", "")).startswith("Chạy tự động (")), default=0)
        for node in nodes:
            text = _clean(node.get("text", ""))
            if text and not _glyph(text) and _box(node)[1] > top and node.get("class", "").endswith("TextView") \
                    and not text.startswith(("Chạy ", "Gợi ý")):
                names.append(text)
        return names

    def create_button(self) -> dict:
        native = next(filter(self.flows.identified("scene-create"), self.nodes()), None)
        if native:
            return native
        nodes = self.nodes()
        tab = next((n for n in nodes if _clean(n.get("text", "")).startswith("Chạy tự động (")), None)
        row = _center_y(tab) if tab else 180
        buttons = [n for n in nodes if n.get("clickable") == "true" and _clean(n.get("content-desc", "")) == PLUS
                   and abs(_center_y(n) - row) < 60]
        if len(buttons) != 1:
            raise SceneError("Không thấy nút '+' tạo ngữ cảnh.")
        return buttons[0]

    # Màn chọn thiết bị ------------------------------------------------------
    def picker_items(self) -> list[PickerItem]:
        items = []
        for element in self.device.tree().iter("node"):
            if element.get("package") != self.flows.PACKAGE or element.get("clickable") != "true":
                continue
            texts = [_clean(c.get("text", "")) for c in element.iter("node") if _clean(c.get("text", ""))]
            texts = [t for t in texts if not _glyph(t)]
            parts = [p.strip() for p in element.get("content-desc", "").split(",") if p.strip()]
            while parts and parts[0].casefold() in _CONNECTIVITY:
                parts.pop(0)  # nhãn của nút meta (bản build có testID)
            if not texts or not parts or not _glyph(parts[0]):
                continue  # dòng thiết bị: desc bắt đầu bằng icon, rồi tên
            state = next((t.casefold() for t in texts[1:] if t.casefold() in PICKER_STATES), "")
            meta = next((c for c in element.iter("node")
                         if c.get("resource-id", "").rsplit("/", 1)[-1].startswith("device-type-")), None)
            items.append(PickerItem(
                texts[0], state, dict(element.attrib),
                meta.get("resource-id", "").rsplit("/", 1)[-1].removeprefix("device-type-") if meta is not None else "",
                (meta.get("content-desc", "") or "").strip() if meta is not None else "",
            ))
        return items

    def collect_picker(self, swipes: int = 8) -> list[PickerItem]:
        """Mọi thiết bị trên màn chọn (cuộn tới hết, rồi về đầu)."""
        size = self.device.run("shell", "wm", "size").splitlines()[-1]
        width, height = map(int, re.search(r"(\d+)x(\d+)", size).groups())
        seen: dict[str, PickerItem] = {}
        previous: tuple = ()
        moved = 0
        for _ in range(swipes):
            items = self.picker_items()
            for item in items:
                if item.root_type:
                    self.root_types.setdefault(_fold(item.name), item.root_type)
                seen.setdefault(item.name, item)
            names = tuple(item.name for item in items)
            if names == previous or not items:
                break
            lowest = max(_box(item.node)[3] for item in items)
            if lowest < height * 0.85 - 80:
                break  # danh sách đã hết trên màn hình
            previous = names
            x = str(width // 2)
            self.device.run("shell", "input", "swipe", x, str(height * 3 // 4), x, str(height // 3), "350")
            moved += 1
        for _ in range(moved):
            x = str(width // 2)
            self.device.run("shell", "input", "swipe", x, str(height // 3), x, str(height * 3 // 4), "300")
        return list(seen.values())

    def set_item_state(self, name: str, state: str, outputs=None) -> str:
        """Chạm dòng ``name`` tới khi nhãn trạng thái đúng ``state``. Trả nhãn hiển thị trên màn sửa.

        Thiết bị nhiều đầu ra (vd Bộ đa năng) mở màn con "Đầu ra 1..N", mỗi đầu ra chạm đổi
        Không chọn → Bật → Tắt, rồi "Lưu lại"; dòng trên màn sửa hiện "Đã chọn N đầu ra".
        ``outputs``: danh sách số thứ tự đầu ra, "all", hoặc None (= đầu ra 1).
        """
        root = self.root_types.get(_fold(name)) or ""
        taps = 4
        if root and not outputs:
            plan = _profiles.scene_plan(root, self.mode, state)
            kind = plan.get("kind")
            if kind == "screen" and "IO_GATEWAY" not in plan["reason"]:
                raise SceneError(f"{name} ({root}): {plan['reason']}; bộ thực thi chưa hỗ trợ, giao LLM.")
            if kind == "missing":
                raise SceneError(f"{name} ({root}) không có trạng thái '{state}': {plan['reason']}.")
            if kind == "cycle":
                taps = plan["taps"] + 1  # đủ một vòng, không chạm thừa
        for _ in range(taps):
            item = self._find_item(name)
            if item.state == state and outputs is None:
                return state
            self.device.tap(item.node)
            time.sleep(0.5)
            if self._outputs_screen():
                return self._set_outputs(name, state, outputs)
            if self._state_sheet():
                # DALI, cửa…: chạm mở bottom sheet "Chọn trạng thái" thay vì đổi nhãn.
                return self.flows.choose_action(self.device, state)
        raise SceneError(f"Không đặt được {name} = {state} trên màn chọn thiết bị.")

    def _state_sheet(self) -> bool:
        return any(_clean(n.get("text", "")).casefold() in self.flows.SHEET_TITLES for n in self.nodes())

    def _outputs_screen(self) -> bool:
        return any(_clean(n.get("text", "")) == "Đầu ra" for n in self.nodes())

    def _output_rows(self) -> dict[int, tuple[str, dict]]:
        rows = {}
        for element in self.device.tree().iter("node"):
            if element.get("clickable") != "true":
                continue
            texts = [_clean(c.get("text", "")) for c in element.iter("node") if _clean(c.get("text", ""))]
            label = next((t for t in texts if re.fullmatch(r"Đầu ra \d+", t)), "")
            if label:
                state = next((t.casefold() for t in texts if t.casefold() in {"bật", "tắt", "không chọn"}), "")
                rows[int(label.split()[-1])] = (state, dict(element.attrib))
        return rows

    def _set_outputs(self, name: str, state: str, outputs) -> str:
        rows = self._output_rows()
        if not rows:
            raise SceneError(f"Màn đầu ra của {name} không có đầu ra nào.")
        wanted = sorted(rows) if outputs == "all" else [int(o) for o in (outputs or [1])]
        missing = [o for o in wanted if o not in rows]
        if missing:
            raise SceneError(f"{name} không có đầu ra {missing} (có {sorted(rows)}).")
        for number in wanted:
            for _ in range(4):
                current, node = self._output_rows()[number]
                if current == state:
                    break
                self.device.tap(node)
                time.sleep(0.4)
            else:
                raise SceneError(f"Không đặt được {name} đầu ra {number} = {state}.")
        self.tap_text("Lưu lại", "nút Lưu lại của màn đầu ra")
        self.device.wait("màn chọn thiết bị", lambda n: _clean(n.get("text", "")) == "Xong", timeout=8)
        return f"đã chọn {len(wanted)} đầu ra"

    def _find_item(self, name: str, swipes: int = 8) -> PickerItem:
        size = self.device.run("shell", "wm", "size").splitlines()[-1]
        width, height = map(int, re.search(r"(\d+)x(\d+)", size).groups())
        for attempt in range(swipes):
            for item in self.picker_items():
                if _fold(item.name) == _fold(name):
                    return item
            x = str(width // 2)
            self.device.run("shell", "input", "swipe", x, str(height * 3 // 4), x, str(height // 3), "350")
        raise SceneError(f"Không thấy {name} trên màn chọn thiết bị.")

    # Tạo -------------------------------------------------------------------
    def add_part(self, section: str, title: str, choose) -> list[tuple[str, str]]:
        """Thêm điều kiện/hành động thiết bị. ``choose(items)`` → [(tên, trạng thái)]."""
        self.mode = "auto_condition" if section == "Điều kiện" else "auto_action"
        self.device.tap(self.plus_beside(section))
        self.tap_text("Chọn thiết bị", "mục Chọn thiết bị")
        self.wait_text(title)
        items = self.collect_picker()
        if not items:
            raise SceneError(f"Màn '{title}' không có thiết bị nào.")
        chosen = choose(items)
        shown = []
        for choice in chosen:
            name, state = choice[0], choice[1]
            outputs = choice[2] if len(choice) > 2 else None
            shown.append((name, self.set_item_state(name, state, outputs)))
        self.tap_text("Xong", "nút Xong")
        self.wait_text("Lưu ngữ cảnh")
        return shown

    def editor_rows(self, section: str, until: str) -> list[tuple[str, str]]:
        """Các dòng "tên : trạng thái" giữa nhãn ``section`` và nhãn ``until``."""
        nodes = self.nodes()
        start = next((_center_y(n) for n in nodes if _clean(n.get("text", "")) == section), None)
        end = next((_center_y(n) for n in nodes if _clean(n.get("text", "")) == until), 1e9)
        if start is None:
            return []
        texts = [n for n in nodes if start < _center_y(n) < end and _clean(n.get("text", ""))]
        rows = []
        for colon in (n for n in texts if _clean(n.get("text", "")) == ":"):
            left, _, right, _ = _box(colon)
            row = _center_y(colon)
            same = [n for n in texts if abs(_center_y(n) - row) < 20 and n is not colon]
            before = [n for n in same if _box(n)[2] <= left + 2]
            after = [n for n in same if _box(n)[0] >= right - 2]
            if before and after:
                name = max(before, key=lambda n: _box(n)[2])
                state = min(after, key=lambda n: _box(n)[0])
                rows.append((_clean(name.get("text", "")), _clean(state.get("text", "")).casefold()))
        return rows

    def leave_editor(self) -> None:
        """Thoát trình sửa ngữ cảnh mà không lưu (dùng khi một bước lỗi)."""
        for _ in range(5):
            nodes = self.nodes()
            if any(self.flows.identified("scenes-tab")(n) or self.flows.identified("home-tab")(n) for n in nodes):
                return
            discard = next((n for n in nodes if _clean(n.get("text", "")).casefold() in
                            {"thoát", "không lưu", "đồng ý", "huỷ bỏ", "bỏ"}), None)
            if discard is not None and any("lưu" in _clean(n.get("text", "")).casefold() and "?" in n.get("text", "")
                                           for n in nodes):
                self.device.tap(discard)
            else:
                self.device.run("shell", "input", "keyevent", "4")
            time.sleep(0.6)

    def create(self, name: str, conditions, actions) -> dict:
        """Tạo ngữ cảnh; ``conditions``/``actions`` là hàm chọn như ``add_part``. Trả thông tin kiểm chứng."""
        if not re.fullmatch(r"[A-Za-z0-9 _-]{1,40}", name):
            raise SceneError("Tên ngữ cảnh cần 1–40 ký tự ASCII (adb không gõ được dấu tiếng Việt).")
        before = self.open_auto_list()
        if any(_fold(row) == _fold(name) for row in self.scene_rows()):
            raise SceneError(f"Đã có ngữ cảnh tên {name}; đặt tên khác.")
        self.device.tap(self.create_button())
        self.tap_text("Ngữ cảnh điều kiện", "mục Ngữ cảnh điều kiện")
        self.wait_text("Thêm ngữ cảnh chạy tự động")
        try:
            return self._fill_and_save(name, conditions, actions, before)
        except Exception:
            self.leave_editor()
            raise

    def _fill_and_save(self, name, conditions, actions, before) -> dict:
        field = self.device.wait("ô tên ngữ cảnh", lambda n: n.get("class", "").endswith("EditText"))
        self.device.tap(field)
        self.device.run("shell", "input", "text", name.replace(" ", "%s"))
        self.device.run("shell", "input", "keyevent", "4")  # ẩn bàn phím
        self.wait_text("Lưu ngữ cảnh")
        chosen_conditions = self.add_part("Điều kiện", "Chọn điều kiện", conditions)
        chosen_actions = self.add_part("Hành động", "Chọn hành động", actions)
        shown_conditions = self.editor_rows("Điều kiện", "Hành động")
        shown_actions = self.editor_rows("Hành động", "Thư mục lưu")
        for label, wanted, shown in (("điều kiện", chosen_conditions, shown_conditions),
                                     ("hành động", chosen_actions, shown_actions)):
            seen = {(_fold(a), _state_key(b)) for a, b in shown}
            missing = [f"{n}={s}" for n, s in wanted if (_fold(n), _state_key(s)) not in seen]
            if missing:
                raise SceneError(f"Màn sửa không hiện {label} {missing} (thấy {shown}).")
        self.tap_text("Lưu ngữ cảnh", "nút Lưu ngữ cảnh")
        storage = "theo app"
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            nodes = self.nodes()
            message = next((_clean(n.get("text", "")) for n in nodes if "chỉ chạy khi" in n.get("text", "")), "")
            if message:
                storage = f"server ({message})"
                ok = next((n for n in nodes if _clean(n.get("text", "")).casefold() in {"đồng ý", "ok"}), None)
                if ok is None:
                    raise SceneError(f"Hộp thoại '{message}' không có nút Đồng ý.")
                self.device.tap(ok)
                break
            if any(_clean(n.get("text", "")).startswith("Chạy tự động (") for n in nodes):
                break
        deadline = time.monotonic() + 15
        while True:
            try:
                count = self.auto_count()
            except SceneError:
                count = -1
            if count == before + 1 and any(_fold(row) == _fold(name) for row in self.scene_rows()):
                break
            if time.monotonic() >= deadline:
                raise SceneError(f"Sau khi lưu chưa thấy {name} trong 'Chạy tự động' (trước {before}, giờ {count}).")
            time.sleep(1)
        return {"name": name, "conditions": chosen_conditions, "actions": chosen_actions,
                "storage": storage, "count": before + 1}

    def delete(self, name: str) -> None:
        self.open_auto_list()
        self.tap_text(name, f"ngữ cảnh {name}")
        self.wait_text("Sửa ngữ cảnh chạy tự động")
        nodes = self.nodes()
        title = next(n for n in nodes if _clean(n.get("text", "")) == "Sửa ngữ cảnh chạy tự động")
        row = _center_y(title)
        trash = [n for n in nodes if n.get("clickable") == "true" and abs(_center_y(n) - row) < 60
                 and _box(n)[0] > _box(title)[2]]
        if not trash:
            raise SceneError("Không thấy nút xoá ngữ cảnh.")
        self.device.tap(trash[-1])
        self.wait_text("Bạn có chắc chắn xoá ngữ cảnh này?")
        self.tap_text("Xoá", "nút Xoá")
        deadline = time.monotonic() + 15
        while any(_fold(row) == _fold(name) for row in self.scene_rows()):
            if time.monotonic() >= deadline:
                raise SceneError(f"Đã bấm xoá nhưng {name} vẫn còn trên danh sách.")
            time.sleep(1)
