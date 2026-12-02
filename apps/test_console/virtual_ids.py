"""Gắn testID "ảo" vào cây UI của APK build không có testID.

Bảng định vị (``kb/locators/hunonic-<version>.json``, sinh bởi
``scripts/kb_extract_locators.py`` từ source app) cho biết mỗi testID hiển thị chữ gì hoặc
icon nào. Sau mỗi lần ``uiautomator dump``, mỗi testID chưa có trên màn hình được gắn vào
đúng **một** nút khớp (nút bấm được gần nhất chứa chữ/icon đó). Mọi flow viết theo testID
chạy nguyên vẹn trên cả APK có và không có testID, cùng một lần dump, 0 token.

Không đoán: chữ khớp nhiều nút khác nhau thì bỏ qua testID đó trên màn hình này (bước dùng
nó sẽ báo không tìm thấy và chuyển cho LLM).

``ARTEMIS_TESTID_MODE``: ``auto`` (mặc định — chỉ bù testID còn thiếu), ``virtual`` (bỏ
testID gốc rồi chỉ dùng testID ảo, để kiểm tra bộ test trên APK release), ``native`` (tắt).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import unicodedata

HERE = Path(__file__).resolve().parent
LOCATOR_DIR = HERE.parents[1] / "kb" / "locators"
ATTR = "artemis-ids"

_STATUS = re.compile(r"^(?:đang (?:bật|tắt)|mất kết nối|offline|thiết bị con: \d+)$", re.IGNORECASE)


def mode() -> str:
    value = (os.getenv("ARTEMIS_TESTID_MODE") or "auto").strip().lower()
    return value if value in {"auto", "virtual", "native"} else "auto"


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text or "").split()).casefold()


def _version_key(name: str) -> tuple:
    return tuple(int(part) if part.isdigit() else 0 for part in re.split(r"[.\-]", name))


def load(version: str = "", package: str = "com.iot.hunonic") -> tuple[dict, str]:
    """Bảng định vị cho phiên bản APK; không có đúng bản thì lấy bản gần nhất (kèm cảnh báo)."""
    configured = os.getenv("ARTEMIS_LOCATORS")
    if configured:
        path = Path(configured)
        return json.loads(path.read_text(encoding="utf-8")), f"{path.name} (ARTEMIS_LOCATORS)"
    files = sorted(LOCATOR_DIR.glob("hunonic-*.json"), key=lambda p: _version_key(p.stem.removeprefix("hunonic-")))
    if not files:
        return {}, "không có bảng định vị"
    exact = LOCATOR_DIR / f"hunonic-{version}.json"
    if version and exact.exists():
        return json.loads(exact.read_text(encoding="utf-8")), exact.name
    older = [p for p in files if _version_key(p.stem.removeprefix("hunonic-")) <= _version_key(version)] if version else []
    chosen = (older or files)[-1]
    return json.loads(chosen.read_text(encoding="utf-8")), f"{chosen.name} (APK {version or '?'} không có bảng riêng)"


_SEEN = HERE / "data" / "apk-testids.json"


def _seen() -> dict:
    try:
        return json.loads(_SEEN.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def apk_has_testids(serial: str, version: str) -> bool:
    """Lần chạy trước đã thấy testID thật trên APK này (theo máy + phiên bản)?"""
    return bool(_seen().get(f"{serial}:{version}"))


def remember_testids(serial: str, version: str) -> None:
    if not serial or not version:
        return
    data = _seen()
    data[f"{serial}:{version}"] = True
    try:
        _SEEN.parent.mkdir(parents=True, exist_ok=True)
        _SEEN.write_text(json.dumps(data, indent=1), encoding="utf-8")
    except OSError:
        pass


def _rid(element) -> str:
    return element.get("resource-id", "").rsplit("/", 1)[-1]


def _ids(element) -> set[str]:
    return set(element.get(ATTR, "").split())


def _add(element, test_id: str, package: str = "") -> None:
    element.set(ATTR, " ".join(sorted(_ids(element) | {test_id})))
    if package and not element.get("resource-id"):
        # Nút chưa có id: dùng luôn id ảo, mọi code đang so resource-id chạy không cần sửa.
        element.set("resource-id", f"{package}:id/{test_id}")


class Annotator:
    def __init__(self, locators: dict, package: str):
        self.package = package
        self.native_apk = False
        self.static = locators.get("static") or {}
        self.dynamic = locators.get("dynamic") or {}
        # Chữ dùng cho nhiều testID, hoặc là nút hành động phổ biến: không tự đủ để định vị.
        # (đếm trên nút bấm: tiêu đề "Thông báo" và mục Menu "Thông báo" đã phân biệt được nhờ
        # nút bấm / không bấm.)
        uses: dict[str, int] = {}
        for entry in self.static.values():
            if not entry.get("pressable"):
                continue
            for text in {_norm(t) for t in [*(entry.get("texts") or []), *(entry.get("glyphs") or [])]}:
                uses[text] = uses.get(text, 0) + 1
        self.generic = {text for text, n in uses.items() if n > 1} | {
            _norm(t) for t in ("Huỷ", "Hủy", "Xác nhận", "Lưu lại", "Lưu", "Xong", "Đồng ý", "OK", "Đóng",
                               "Tiếp tục", "Quay lại", "Bật", "Tắt")}

    def apply(self, root) -> int:
        """Gắn testID ảo vào ``root`` (ElementTree). Trả số testID đã gắn."""
        parents = {child: parent for parent in root.iter() for child in parent}
        elements = [el for el in root.iter("node") if el.get("package") == self.package]
        if mode() == "virtual":
            # testID của RN là chuỗi gạch-nối, có/không tiền tố package (thanh tab không có).
            for element in elements:
                if re.fullmatch(r"[a-z0-9]+(?:-[a-zA-Z0-9_]+)+", _rid(element)):
                    element.set("native-id", _rid(element))
                    element.set("resource-id", "")
        present = {_rid(el) for el in elements if _rid(el)}
        if mode() == "auto":
            # APK đã có testID thật (thấy ít nhất một testID của bảng): không đoán bằng chữ nữa —
            # một màn thiếu testID trên APK này là màn không có testID, không phải APK release.
            if present & set(self.static) or any(rid.startswith(("device-card-", "scene-open-")) for rid in present):
                self.native_apk = True
            if self.native_apk:
                return 0
        by_text: dict[str, list] = {}
        for element in elements:
            for key in (element.get("text", ""), element.get("content-desc", "")):
                if key.strip():
                    by_text.setdefault(_norm(key), []).append(element)

        def clickable_ancestor(element):
            node = element
            while node is not None:
                if node.get("clickable") == "true":
                    return node
                node = parents.get(node)
            return None

        def inside_clickable(element):
            node = parents.get(element)
            while node is not None:
                if node.get("clickable") == "true":
                    return True
                node = parents.get(node)
            return False

        count = 0
        # Chữ chung chung ("Huỷ", "Xác nhận", "Lưu lại") có ở rất nhiều màn: chỉ tin khi màn hình
        # có một testID khác khai báo cùng file (màn đó đúng là màn của testID này).
        anchored_files = {self._file(tid) for tid in present if tid in self.static}
        pending = []
        for test_id, entry in self.static.items():
            if test_id in present:
                continue
            # Cùng quy tắc với _place: có chữ thì chỉ xét chữ, không có chữ mới xét icon.
            keys = [_norm(t) for t in entry.get("texts") or []] or [_norm(g) for g in entry.get("glyphs") or []]
            if keys and all(key in self.generic for key in keys):
                pending.append((test_id, entry, keys))
                continue
            if self._place(test_id, entry, keys, by_text, clickable_ancestor, inside_clickable):
                anchored_files.add(self._file(test_id))
                count += 1
        for test_id, entry, keys in pending:
            if self._file(test_id) in anchored_files and \
                    self._place(test_id, entry, keys, by_text, clickable_ancestor, inside_clickable):
                count += 1
        count += self._device_cards(elements, parents, present)
        return count

    def _file(self, test_id: str) -> str:
        sources = (self.static.get(test_id) or {}).get("sources") or [""]
        return sources[0].rsplit(":", 1)[0]

    def _place(self, test_id, entry, keys, by_text, clickable_ancestor, inside_clickable) -> bool:
        if entry.get("texts"):
            # Có chữ thì chỉ nhận theo chữ: icon đi kèm (vd dấu "+" cạnh tiêu đề) có ở rất nhiều màn.
            keys = [_norm(t) for t in entry["texts"]]
        if True:
            targets = []
            for key in keys:
                for element in by_text.get(key, []):
                    if entry.get("pressable"):
                        target = clickable_ancestor(element)
                    elif element.get("class", "").endswith("EditText") or not inside_clickable(element):
                        target = element
                    else:
                        target = None
                    if target is not None and target not in targets:
                        targets.append(target)
                if targets:
                    break  # chữ/icon đầu tiên khớp là mô tả chính xác nhất
            if len(targets) > 1:
                # Khung bấm được bao trùm một ứng viên khác (vd cả màn hình đăng nhập là một nút
                # để ẩn bàn phím) không phải là nút cần tìm.
                boxes = [tuple(map(int, re.findall(r"\d+", t.get("bounds", "")))) for t in targets]

                def contains(a, b):
                    return a != b and a[0] <= b[0] and a[1] <= b[1] and a[2] >= b[2] and a[3] >= b[3]

                targets = [t for t, box in zip(targets, boxes)
                           if not any(contains(box, other) for other in boxes if len(other) == 4)]
            if len(targets) == 1:
                _add(targets[0], test_id, self.package)
                return True
        return False

    def _device_cards(self, elements, parents, present) -> int:
        """``device-card-<id>`` ảo: ô bấm được có tên + dòng trạng thái thiết bị."""
        if any(rid.startswith("device-card-") for rid in present):
            return 0
        count = 0
        for element in elements:
            text = element.get("text", "").strip()
            if not _STATUS.match(text):
                continue
            card = parents.get(element)
            while card is not None and card.get("clickable") != "true":
                card = parents.get(card)
            if card is None or any(i.startswith("device-card-") for i in _ids(card)):
                continue
            names = [c.get("text", "").strip() for c in card.iter("node")
                     if c.get("text", "").strip() and not _STATUS.match(c.get("text", "").strip())
                     and ord(c.get("text", "").strip()[0]) < 0xE000]
            if names:
                slug = re.sub(r"[^a-z0-9]+", "-", unicodedata.normalize("NFKD", _norm(names[0]))
                              .encode("ascii", "ignore").decode()).strip("-")
                _add(card, f"device-card-v{slug or count}", self.package)
                count += 1
        return count


def matches(attrib: dict, test_id: str) -> bool:
    """``attrib`` mang testID ``test_id`` (gốc hoặc ảo)."""
    return attrib.get("resource-id", "").rsplit("/", 1)[-1] == test_id or test_id in attrib.get(ATTR, "").split()


def starts_with(attrib: dict, prefix: str) -> str:
    """testID (gốc hoặc ảo) bắt đầu bằng ``prefix``, hoặc ``""``."""
    rid = attrib.get("resource-id", "").rsplit("/", 1)[-1]
    if rid.startswith(prefix):
        return rid
    return next((i for i in attrib.get(ATTR, "").split() if i.startswith(prefix)), "")
