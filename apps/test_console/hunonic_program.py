"""Chương trình test Hunonic: câu lệnh tự do → các bước → Test ID khi có, LLM khi không.

Luồng:

1. **Biên dịch** (console, một lượt LLM, không ảnh): câu tester gõ tự do được dịch thành
   chương trình JSON gồm các bước trong bộ từ vựng ``OPS``. Thiết bị nói chung chung ("công
   tắc wifi") thành **biến** có điều kiện (``pick_device``), không gắn tên cố định.
2. **Kho thiết bị** (Test ID, 0 token): quét thẻ thiết bị của nhà đang mở. Mỗi thẻ lộ
   ``device-type-<root_type>`` + kênh kết nối (``content-desc``), nối với danh mục
   ``kb/hunonic-device-catalog.json`` (sinh từ database tài liệu thiết bị của repo app).
3. **Thực thi**: bước có bộ thực thi Test ID chạy tất định; bước ``agent`` (mọi thứ chưa
   có bộ thực thi) giao cho Operator LLM của ARTEMIS với mục tiêu đã thay tên thiết bị thật.
4. **Kiểm chứng**: các bước ``verify_*`` đo bằng Lịch sử thiết bị hoặc MQTT
   (``hunonic_scenarios``). Không có bước kiểm chứng tất định nào thì kết quả là
   "chưa xác minh", không phải ĐẠT.

Không có tài khoản, nhà hay tên thiết bị nào nằm trong code: tất cả đến từ câu lệnh, từ
app trên điện thoại và từ danh mục thiết bị.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import time
from typing import Any

HERE = Path(__file__).resolve().parent
CATALOG_PATH = HERE.parents[1] / "kb" / "hunonic-device-catalog.json"

CONNECTIVITY = ("wifi", "lan", "rf", "sim", "ble", "ir")
CAPABILITIES = ("timer", "manual", "auto_condition", "auto_action", "scheduled")
STATES = ("bật", "tắt")
_VAR = re.compile(r"\$([a-z_][a-z0-9_]*)")

#: op -> (trường bắt buộc, trường tuỳ chọn). Trường chứa thiết bị nhận tên thật hoặc "$biến".
OPS: dict[str, tuple[set[str], set[str]]] = {
    "login": ({"account"}, set()),
    "switch_house": ({"house"}, set()),
    "pick_device": ({"as", "where"}, {"not", "prefer_online", "all"}),
    "find_devices": ({"as", "where"}, set()),
    "link_neo": ({"neo", "button", "links"}, {"press", "keep_others"}),
    "unlink_neo": ({"neo", "button"}, {"press"}),
    "link_neo_scene": ({"neo", "button", "scenes"}, {"press"}),
    "unlink_neo_scene": ({"neo", "button"}, {"press"}),
    "verify_neo": ({"neo", "expect"}, set()),
    "set_power": ({"device", "state"}, set()),
    "expect_state": ({"device", "state"}, set()),
    "open": ({"workflow"}, {"args"}),
    "create_timer": ({"device", "action", "time"}, {"storage"}),
    "delete_timer": ({"device", "time"}, set()),
    "verify_timer_fire": ({"device", "action"}, {"storage"}),
    "verify_scene_press": ({"scene", "device", "state"}, set()),
    "verify_reaction": ({"trigger", "trigger_state", "device", "state"}, {"within_s"}),
    "agent": ({"goal"}, {"uses", "workflow"}),
    "create_scene_auto": ({"conditions", "actions"}, {"name"}),
    "delete_scene_auto": ({"name"}, set()),
}
DEVICE_FIELDS = {"device", "trigger", "neo"}
WHERE_KEYS = {"kind", "type", "connectivity", "name", "name_contains", "root_type", "capability", "online"}
#: Bước tự đo kết quả bằng nguồn tất định (Lịch sử / MQTT / cây UI).
VERIFYING_OPS = {"expect_state", "verify_timer_fire", "verify_scene_press", "verify_reaction", "create_scene_auto",
                 "delete_scene_auto", "link_neo", "unlink_neo", "verify_neo",
                 "link_neo_scene", "unlink_neo_scene"}
#: Phần tử của conditions/actions trong create_scene_auto.
SCENE_PART_KEYS = {"as", "device", "where", "state", "not", "outputs"}


class ProgramError(RuntimeError):
    pass


# ── Danh mục thiết bị ────────────────────────────────────────────────────
class Catalog:
    def __init__(self, data: dict):
        self.groups = {g["id"]: g["name"] for g in data.get("groups") or []}
        self.devices = {d["root_type"]: d for d in data.get("devices") or []}

    @classmethod
    def load(cls, path: Path | None = None) -> Catalog:
        path = Path(os.getenv("HUNONIC_DEVICE_CATALOG") or path or CATALOG_PATH)
        try:
            return cls(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError) as exc:
            raise ProgramError(f"Không đọc được danh mục thiết bị {path}: {exc}") from exc

    def entry(self, root_type: str) -> dict | None:
        return self.devices.get(root_type)

    def matches(self, root_type: str, where: dict) -> bool:
        entry = self.entry(root_type)
        if where.get("root_type") and where["root_type"] != root_type:
            return False
        if where.get("kind") and (not entry or where["kind"] not in entry["groups"]):
            return False
        if where.get("type") and (not entry or not any(
                _fold(where["type"]) in _fold(text) for text in [entry["name"], *entry["aliases"]])):
            return False
        capability = where.get("capability")
        if capability and (not entry or not entry["automation"].get(capability)):
            return False
        return True

    def prompt_summary(self) -> str:
        """Phần danh mục đưa vào prompt biên dịch: nhóm + kênh kết nối (không liệt kê 157 loại)."""
        examples: dict[str, list[str]] = {}
        for device in self.devices.values():
            for group in device["groups"]:
                bucket = examples.setdefault(group, [])
                if len(bucket) < 3:
                    bucket.append(device["name"])
        lines = [f"- {gid}: {name} (vd: {', '.join(examples.get(gid, []))})" for gid, name in self.groups.items()]
        return "\n".join(lines)


# ── Kho thiết bị của nhà đang mở ─────────────────────────────────────────
_LOST = {"mất kết nối", "offline"}


def card_info(element, package: str) -> dict:
    """Một thẻ ``device-card-<id>``: tên, trạng thái, online, root_type, kênh kết nối."""
    texts, root_type, connectivity = [], "", ""
    for child in element.iter("node"):
        resource = child.get("resource-id", "").rsplit("/", 1)[-1]
        if resource.startswith("device-type-"):
            root_type = resource.removeprefix("device-type-")
            connectivity = child.get("content-desc", "").strip()
        text = child.get("text", "").strip()
        # Icon font (vùng Private Use) không phải chữ.
        if text and not all(0xE000 <= ord(c) <= 0xF8FF or ord(c) >= 0xF0000 for c in text):
            texts.append(text)
    lowered = [t.casefold() for t in texts]
    status = next((t for t, low in zip(texts, lowered) if low in _LOST or low.startswith("đang ")), "")
    # Thẻ thiết bị pin (NEO R6…) hiện "100%" trước tên: bỏ qua số % khi lấy tên.
    name = next((t for t in texts if t != status and not re.fullmatch(r"\d{1,3}\s*%", t)), "")
    state = status.casefold().removeprefix("đang ") if status.casefold().startswith("đang ") else ""
    return {
        "id": element.get("resource-id", "").rsplit("/", 1)[-1].removeprefix("device-card-"),
        "bounds": element.get("bounds", ""),
        "name": name, "status": status, "state": state if state in STATES else "",
        "online": bool(name) and status.casefold() not in _LOST,
        "root_type": root_type, "connectivity": connectivity,
    }


def _cards_on_screen(flows, device) -> list[dict]:
    return [card_info(el, flows.PACKAGE) for el in device.tree().iter("node")
            if el.get("package") == flows.PACKAGE
            and el.get("resource-id", "").rsplit("/", 1)[-1].startswith("device-card-")]


def _scroll_collect(flows, device, found: dict, room: str, swipes: int) -> None:
    size = device.run("shell", "wm", "size").splitlines()[-1]
    width, height = map(int, re.search(r"(\d+)x(\d+)", size).groups())
    previous: tuple = ()
    for _ in range(swipes):
        cards = _cards_on_screen(flows, device)
        for card in cards:
            if card["name"] and card["id"] not in found:
                found[card["id"]] = dict(card, room=room)
        ids = tuple(card["id"] for card in cards)
        if ids == previous or (cards and _list_ends_on_screen(cards, height)):
            return  # hết danh sách: không vuốt thêm chỉ để xác nhận
        previous = ids
        x = str(width // 2)
        device.run("shell", "input", "swipe", x, str(height * 3 // 4), x, str(height // 3), "350")


def _list_ends_on_screen(cards: list[dict], height: int) -> bool:
    """Thẻ cuối nằm gọn và còn chỗ trống phía dưới ít nhất nửa thẻ ⇒ không còn thẻ nào."""
    boxes = [tuple(map(int, re.findall(r"\d+", card.get("bounds", "")))) for card in cards]
    boxes = [box for box in boxes if len(box) == 4]
    if not boxes:
        return False
    card_height = max(bottom - top for _, top, _, bottom in boxes)
    lowest = max(bottom for _, _, _, bottom in boxes)
    return lowest + card_height // 2 < height * 0.9


def scan_inventory(flows, device, swipes: int = 8) -> list[dict]:
    """Mọi thẻ thiết bị của nhà đang mở: lần lượt từng phòng có thiết bị, cuộn tới hết."""
    try:
        import hunonic_scenarios as scenarios
    except ImportError:
        from apps.test_console import hunonic_scenarios as scenarios
    found: dict[str, dict] = {}
    for room in scenarios.list_rooms(flows, device):
        scenarios.open_room(flows, device, room)
        _scroll_collect(flows, device, found, room, swipes)
        device.run("shell", "input", "keyevent", "4")
    if not found:  # nhà không chia phòng: thẻ trên Trang chủ là tất cả những gì thấy được
        flows.select_tab(device, "home-tab")
        _scroll_collect(flows, device, found, "", swipes)
    flows.select_tab(device, "home-tab")
    return list(found.values())


SESSIONS_FILE = HERE / "data" / "device-sessions.json"


def _load_sessions() -> dict:
    try:
        return json.loads(SESSIONS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _remember_session(serial: str, account: str, house: str) -> None:
    """Tài khoản + nhà đã xác minh gần nhất trên từng điện thoại (chỉ để bỏ bước mở Menu)."""
    if not serial or not account:
        return
    sessions = _load_sessions()
    sessions[serial] = {"account": account, "house": house, "at": int(time.time())}
    try:
        SESSIONS_FILE.write_text(json.dumps(sessions, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def _fold(text: str) -> str:
    import unicodedata

    value = unicodedata.normalize("NFD", text.casefold().replace("đ", "d"))
    return " ".join("".join(c for c in value if not unicodedata.combining(c)).split())


def pick(inventory: list[dict], catalog: Catalog, where: dict, exclude: set[str],
         prefer_online: bool = True, every: bool = False) -> tuple[dict | list[dict], str]:
    """Chọn một thiết bị khớp điều kiện; trả (thẻ, lý do). Không có thì raise kèm danh sách."""
    def ok(card: dict) -> bool:
        if card["id"] in exclude:
            return False
        if where.get("online") is not None and bool(card.get("online")) != bool(where["online"]):
            return False
        if where.get("name") and _fold(card["name"]) != _fold(where["name"]):
            return False
        if where.get("name_contains") and _fold(where["name_contains"]) not in _fold(card["name"]):
            return False
        if where.get("connectivity") and card["connectivity"] and card["connectivity"] != where["connectivity"]:
            return False
        if where.get("connectivity") and not card["connectivity"]:
            entry = catalog.entry(card["root_type"])
            if not entry or entry["connectivity"] != where["connectivity"]:
                return False
        if (where.get("kind") or where.get("type") or where.get("capability") or where.get("root_type")) \
                and not card["root_type"]:
            return False
        return catalog.matches(card["root_type"], where) if card["root_type"] else True

    candidates = [card for card in inventory if ok(card)]

    def roles(card):
        entry = catalog.entry(card["root_type"]) or {}
        return sum(1 for role in CAPABILITIES if (entry.get("automation") or {}).get(role))

    # Đúng loại trước (thiết bị đóng được nhiều vai trò hẹn giờ/ngữ cảnh nhất — công tắc thật
    # hơn bộ đa năng), online sau: thiết bị mất kết nối vẫn tạo/lưu server được, chỉ bước đo
    # kết quả thật mới cần online.
    def extra_groups(card):
        # Nhóm ngoài thứ được hỏi (vd Driver LED/Dali của "Nhóm mặc định" khi hỏi "công tắc mesh").
        entry = catalog.entry(card["root_type"]) or {}
        plain = {where.get("kind"), "isTypeSwitch", "isDeviceLan", "isDeviceSwitchLan"}
        return len(set(entry.get("groups") or []) - plain)

    candidates.sort(key=lambda card: (-roles(card), extra_groups(card), not card["online"]))
    online = [card for card in candidates if card["online"]]
    pool = online if prefer_online and online else candidates
    if not pool:
        seen = "; ".join(f"{c['name']} ({c['root_type'] or '?'}, {c['connectivity'] or '?'}, "
                         f"{'online' if c['online'] else 'mất kết nối'})" for c in inventory) or "không có thẻ nào"
        raise ProgramError(f"Không có thiết bị khớp {json.dumps(where, ensure_ascii=False)}. Nhà đang có: {seen}.")
    if every:
        names = ", ".join(c["name"] + ("" if c["online"] else " (mất kết nối)") for c in pool)
        return pool, f"{len(pool)} thiết bị: {names}" + ("" if len(pool) == len(candidates) else
                                                            f" (bỏ {len(candidates) - len(pool)} thẻ mất kết nối)")
    chosen = pool[0]
    entry = catalog.entry(chosen["root_type"]) or {}
    reason = (f"{chosen['name']} · {entry.get('name') or chosen['root_type'] or 'không rõ loại'} · "
              f"{chosen['connectivity'] or entry.get('connectivity') or '?'} · "
              f"{'online' if chosen['online'] else 'MẤT KẾT NỐI'} · {len(candidates)} ứng viên")
    if not chosen["online"]:
        reason += " · không ứng viên nào online: tạo/lưu server vẫn chạy, bước đo kết quả thật sẽ cần online"
    return chosen, reason


# ── Nơi lưu hẹn giờ / ngữ cảnh ───────────────────────────────────────────
_STORAGE_SCOPES = (
    ("contextAuto", r"tự động|auto"),
    ("contextManual", r"chạy khi ấn|khi ấn|bấm chạy"),
    ("contextTimer", r"ngữ cảnh hẹn giờ|ngữ cảnh theo lịch|lịch trình"),
    ("timer", r"hẹn giờ"),
)


def storage_scope(goal: str) -> str | None:
    text = goal.casefold()
    if "ngữ cảnh" not in text and "hẹn giờ" not in text and "kịch bản" not in text:
        return None
    for scope, pattern in _STORAGE_SCOPES:
        if re.search(pattern, text):
            return scope
    return "contextManual" if "ngữ cảnh" in text else None


def allowed_storage(cards: list[dict], catalog: Catalog, scope: str) -> tuple[set[str], str]:
    """Nơi lưu (``server``/``device``) mà mọi thiết bị cùng hỗ trợ cho ``scope``, kèm lý do."""
    allowed = {"server", "device"}
    reasons = []
    for card in cards:
        entry = catalog.entry(card.get("root_type", ""))
        options = (entry or {}).get("automation", {}).get("storage", {}).get(scope) if entry else None
        if not options:
            continue
        own = set()
        for option in options:
            low = option.casefold()
            if "server" in low:
                own.add("server")
            if "thiết bị" in low or "bộ trung tâm" in low:
                own.add("device")
        if own:
            allowed &= own
            if own != {"server", "device"}:
                reasons.append(f"{card['name']} chỉ lưu {'/'.join(sorted(own))}")
    kinds = {card.get("connectivity") or (catalog.entry(card.get("root_type", "")) or {}).get("connectivity")
             for card in cards} - {None, ""}
    if len(kinds) > 1:
        allowed &= {"server"}
        reasons.append(f"thiết bị khác loại kết nối ({', '.join(sorted(kinds))})")
    return allowed, "; ".join(reasons)


# ── Schema ───────────────────────────────────────────────────────────────
def validation_errors(program: Any) -> list[str]:
    if not isinstance(program, dict) or not isinstance(program.get("steps"), list) or not program["steps"]:
        return ["chương trình phải là {\"steps\": [...]} khác rỗng"]
    errors, declared = [], set()
    for number, step in enumerate(program["steps"], 1):
        where = f"bước {number}"
        if not isinstance(step, dict) or step.get("op") not in OPS:
            errors.append(f"{where}: op không hỗ trợ {step.get('op') if isinstance(step, dict) else step!r}")
            continue
        required, optional = OPS[step["op"]]
        extra = set(step) - required - optional - {"op", "note", "if"}
        condition = step.get("if")
        if condition is not None:
            if not isinstance(condition, dict) or len(condition) != 1 or next(iter(condition)) not in {"empty", "exists"}:
                errors.append(f"{where}: if phải là {{\"empty\": \"$biến\"}} hoặc {{\"exists\": \"$biến\"}}")
            elif str(next(iter(condition.values()))).lstrip("$") not in declared:
                errors.append(f"{where}: if dùng biến chưa khai báo")
        if extra:
            errors.append(f"{where}: trường thừa {sorted(extra)}")
        for key in required:
            if step.get(key) in (None, "", [], {}):
                errors.append(f"{where}: {step['op']} cần {key}")
        for key in ("state", "action", "trigger_state"):
            if key in step and step[key] not in STATES:
                errors.append(f"{where}: {key} phải là bật/tắt")
        if "time" in step and not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", str(step["time"])):
            errors.append(f"{where}: time phải là HH:mm")
        if step["op"] in {"pick_device", "find_devices"}:
            name, cond = step.get("as", ""), step.get("where") or {}
            if not re.fullmatch(r"[a-z_][a-z0-9_]*", str(name)):
                errors.append(f"{where}: as phải là tên biến chữ thường")
            if not isinstance(cond, dict) or set(cond) - WHERE_KEYS or not cond:
                errors.append(f"{where}: where chỉ nhận {sorted(WHERE_KEYS)}")
            elif "online" in cond and not isinstance(cond["online"], bool):
                errors.append(f"{where}: online phải là true/false")
            elif cond.get("connectivity") and cond["connectivity"] not in CONNECTIVITY:
                errors.append(f"{where}: connectivity phải là một trong {CONNECTIVITY}")
            elif cond.get("capability") and cond["capability"] not in CAPABILITIES:
                errors.append(f"{where}: capability phải là một trong {CAPABILITIES}")
            for other in step.get("not") or []:
                if other.lstrip("$") not in declared:
                    errors.append(f"{where}: not dùng biến chưa khai báo {other}")
            declared.add(name)
        if step["op"] == "create_scene_auto":
            for part in ("conditions", "actions"):
                items = step.get(part)
                if not isinstance(items, list) or not items:
                    errors.append(f"{where}: {part} phải là danh sách khác rỗng")
                    continue
                for index, item in enumerate(items, 1):
                    label = f"{where}.{part}[{index}]"
                    if not isinstance(item, dict) or set(item) - SCENE_PART_KEYS:
                        errors.append(f"{label}: chỉ nhận {sorted(SCENE_PART_KEYS)}")
                        continue
                    if item.get("state") not in STATES:
                        errors.append(f"{label}: state phải là bật/tắt")
                    if bool(item.get("device")) == bool(item.get("where")):
                        errors.append(f"{label}: cần đúng một trong device hoặc where")
                    cond = item.get("where") or {}
                    if cond and (not isinstance(cond, dict) or set(cond) - WHERE_KEYS):
                        errors.append(f"{label}: where chỉ nhận {sorted(WHERE_KEYS)}")
                    for var in _VAR.findall(str(item.get("device", ""))):
                        if var not in declared:
                            errors.append(f"{label}: biến ${var} dùng trước khi khai báo")
                    outputs = item.get("outputs")
                    if outputs is not None and outputs != "all" and not (
                            isinstance(outputs, list) and outputs and all(isinstance(o, int) and o > 0 for o in outputs)):
                        errors.append(f"{label}: outputs là danh sách số thứ tự đầu ra (vd [1,2]) hoặc \"all\"")
                    if item.get("as"):
                        declared.add(str(item["as"]).lstrip("$"))
        if step["op"] in {"link_neo", "unlink_neo"}:
            errors += _neo_errors(step, where, declared)
        if step["op"] in {"link_neo_scene", "unlink_neo_scene"}:
            errors += _neo_scene_errors(step, where)
        if step["op"] == "verify_neo":
            errors += _neo_verify_errors(step, where, declared)
        for key, value in step.items():
            for var in _VAR.findall(value if isinstance(value, str) else ""):
                if var not in declared:
                    errors.append(f"{where}: biến ${var} dùng trước khi pick_device")
    return errors


def _neo_module():
    try:
        import neo_link
    except ImportError:
        from apps.test_console import neo_link
    return neo_link


def _neo_errors(step: dict, where: str, declared: set[str]) -> list[str]:
    neo, errors = _neo_module(), []
    try:
        neo.button_index(step.get("button"))
        neo.press_name(step.get("press"))
    except neo.NeoError as error:
        errors.append(f"{where}: {error}")
    if step["op"] == "link_neo":
        links = step.get("links")
        if not isinstance(links, list) or not links:
            return errors + [f"{where}: links phải là danh sách {{device, state}} khác rỗng"]
        for number, item in enumerate(links, 1):
            label = f"{where}.links[{number}]"
            if not isinstance(item, dict) or set(item) - {"device", "state"} or not item.get("device"):
                errors.append(f"{label}: cần {{device, state}}")
                continue
            try:
                neo.state_name(item.get("state", "bật"))
            except neo.NeoError as error:
                errors.append(f"{label}: {error}")
            for var in _VAR.findall(str(item["device"])):
                if var not in declared:
                    errors.append(f"{label}: biến ${var} dùng trước khi khai báo")
    return errors


def _neo_scene_errors(step: dict, where: str) -> list[str]:
    neo, errors = _neo_module(), []
    try:
        neo.button_index(step.get("button"))
        neo.press_name(step.get("press"))
    except neo.NeoError as error:
        errors.append(f"{where}: {error}")
    if step["op"] == "link_neo_scene":
        scenes = step.get("scenes")
        if not isinstance(scenes, list) or not scenes or not all(isinstance(s, str) and s.strip() for s in scenes):
            errors.append(f"{where}: scenes phải là danh sách tên ngữ cảnh (chuỗi) khác rỗng")
    return errors


def _neo_verify_errors(step: dict, where: str, declared: set[str]) -> list[str]:
    neo, errors = _neo_module(), []
    expect = step.get("expect")
    if not isinstance(expect, list) or not expect:
        return [f"{where}: expect phải là danh sách {{button, press?, links}} khác rỗng"]
    for number, item in enumerate(expect, 1):
        label = f"{where}.expect[{number}]"
        if not isinstance(item, dict) or set(item) - {"button", "press", "links", "scenes"}:
            errors.append(f"{label}: chỉ nhận button, press, links, scenes")
            continue
        try:
            neo.button_index(item.get("button"))
            neo.press_name(item.get("press"))
        except neo.NeoError as error:
            errors.append(f"{label}: {error}")
        scenes = item.get("scenes")
        if scenes is not None and (not isinstance(scenes, list) or not all(isinstance(s, str) and s.strip() for s in scenes)):
            errors.append(f"{label}: scenes phải là danh sách tên ngữ cảnh (chuỗi)")
        links = item.get("links")
        if not links and not scenes:
            errors.append(f"{label}: cần ít nhất links hoặc scenes")
            continue
        if links is not None and not isinstance(links, list):
            errors.append(f"{label}: links phải là danh sách {{device, state}}")
            continue
        for link in links or []:
            if not isinstance(link, dict) or set(link) - {"device", "state"} or not link.get("device"):
                errors.append(f"{label}: mỗi link cần {{device, state}}")
                continue
            try:
                neo.state_name(link.get("state", "bật"))
            except neo.NeoError as error:
                errors.append(f"{label}: {error}")
            for var in _VAR.findall(str(link["device"])):
                if var not in declared:
                    errors.append(f"{label}: biến ${var} dùng trước khi khai báo")
    return errors


def parse_program(text: str) -> tuple[dict | None, list[str]]:
    cleaned = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.MULTILINE).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        return None, ["không có object JSON"]
    try:
        program = json.loads(cleaned[start:end + 1])
    except ValueError as exc:
        return None, [f"JSON không hợp lệ: {exc}"]
    return normalize(program), validation_errors(program)


_STATE_WORDS = {"on": "bật", "off": "tắt", "bat": "bật", "tat": "tắt", "true": "bật", "false": "tắt",
                "1": "bật", "0": "tắt", "bật": "bật", "tắt": "tắt"}


def _flatten(steps: list, inherited: dict | None = None) -> list:
    """Khối ``{"if": …, "steps": [...]}`` (model hay viết vậy) → các bước phẳng mang ``if``."""
    flat = []
    for step in steps:
        if isinstance(step, dict) and "op" not in step and isinstance(step.get("steps"), list):
            flat += _flatten(step["steps"], step.get("if") or inherited)
            continue
        if isinstance(step, dict) and inherited and "if" not in step:
            step = dict(step, **{"if": inherited})
        flat.append(step)
    return flat


def normalize(program: Any) -> Any:
    """Sửa các lệch vặt của model: on/off → bật/tắt, tên biến thiếu ``$``, khối if lồng."""
    if not isinstance(program, dict) or not isinstance(program.get("steps"), list):
        return program
    program["steps"] = _flatten(program["steps"])
    declared: set[str] = set()
    for step in program["steps"]:
        if not isinstance(step, dict):
            continue
        for key in ("state", "action", "trigger_state"):
            if isinstance(step.get(key), str):
                step[key] = _STATE_WORDS.get(step[key].strip().casefold(), step[key])
        for key in DEVICE_FIELDS:
            value = step.get(key)
            if isinstance(value, str) and value.strip() in declared:
                step[key] = "$" + value.strip()
        if step.get("op") == "create_scene_auto":
            for part in ("conditions", "actions"):
                for item in step.get(part) or []:
                    if isinstance(item, dict):
                        if isinstance(item.get("state"), str):
                            item["state"] = _STATE_WORDS.get(item["state"].strip().casefold(), item["state"])
                        if isinstance(item.get("device"), str) and item["device"].strip() in declared:
                            item["device"] = "$" + item["device"].strip()
                        if isinstance(item.get("as"), str):
                            item["as"] = item["as"].lstrip("$")
                            declared.add(item["as"])
        if isinstance(step.get("if"), dict):
            step["if"] = {k: "$" + str(v).lstrip("$") for k, v in step["if"].items()}
        if step.get("op") in {"pick_device", "find_devices"} and isinstance(step.get("as"), str):
            step["as"] = step["as"].lstrip("$")
            step["not"] = [str(v).lstrip("$") for v in step.get("not") or []] or step.pop("not", None) or []
            if not step["not"]:
                step.pop("not")
            declared.add(step["as"])
    return program


# ── Biên dịch (prompt; lượt LLM do console gọi) ──────────────────────────
SYSTEM_PROMPT = """Bạn dịch yêu cầu test app nhà thông minh Hunonic (Android) thành chương trình test JSON. Chương trình chạy trên điện thoại thật: bước có bộ thực thi Test ID chạy tất định (0 token), bước "agent" giao cho một agent LLM thao tác UI.

Các op (giá trị "device"/"trigger" là tên thiết bị đúng như tester viết, hoặc "$biến"):
- login {account}: đăng nhập tài khoản đã lưu trong app.
- switch_house {house}: chuyển sang nhà.
- find_devices {as, where}: XEM/TRẢ LỜI thiết bị nào trong nhà đang mở khớp where (danh sách thiết bị của nhà + trạng thái trên thẻ Trang chủ), gán danh sách (có thể rỗng) vào $as và báo chi tiết từng thiết bị. Dùng khi tester HỎI "xem có … không", "có bao nhiêu …", "… nào đang online". Câu hỏi thì chỉ cần find_devices, không thêm bước thao tác.
- Mọi bước nhận thêm if: {"empty": "$biến"} (chỉ chạy khi danh sách rỗng) hoặc {"exists": "$biến"}. Dùng cho "nếu không có thì …"/"nếu có thì …".
- pick_device {as, where, not?, all?}: chọn thiết bị thật trong nhà đang mở và gán vào biến $as. Dùng khi tester mô tả loại thiết bị thay vì tên. all: true khi tester nói "tất cả/hết các" (biến là danh sách; set_power/expect_state/verify_* lặp qua từng thiết bị). where: kind (id nhóm bên dưới), type (từ chỉ loại thiết bị như tên trong danh mục: "ổ cắm", "aptomat", "cảm biến cửa", "rèm", "công tắc cầu thang"), connectivity (wifi|lan|rf|sim|ble|ir; "mesh"/"LAN"/"qua bộ trung tâm" = lan), capability (timer|manual|auto_condition|auto_action|scheduled — vai trò thiết bị phải đảm nhận), name, name_contains, root_type, online (true khi hỏi thiết bị đang online/đang kết nối, false khi hỏi thiết bị mất kết nối; không nói thì bỏ qua). not: các biến không được trùng.
- link_neo {neo, button, press?, links, keep_others?}: liên kết nút của công tắc ngữ cảnh NEO R6 (root_type scenario_sw6, "Công tắc ngữ cảnh") với công tắc mesh, rồi xác minh trên server. button: mặt trời|mặt trăng|ngôi sao|vuông|tam giác|lục giác (hoặc 1–6); press: nhấn 1 lần (mặc định)|nhấn 2 lần|nhấn giữ; links: [{device, state: bật|tắt|đảo trạng thái}]. Mặc định thay toàn bộ liên kết của nút đó; keep_others: true để giữ liên kết cũ.
- unlink_neo {neo, button, press?}: gỡ mọi liên kết của nút đó, xác minh trên server.
- link_neo_scene {neo, button, press?, scenes}: gán nút NEO "Kích hoạt ngữ cảnh chạy khi ấn" với các ngữ cảnh chạy khi ấn (scenes = danh sách TÊN ngữ cảnh, chuỗi), xác minh lại trên UI. Dùng khi tester nói "nút … kích hoạt ngữ cảnh chạy khi ấn <tên>".
- unlink_neo_scene {neo, button, press?}: gỡ hết ngữ cảnh chạy khi ấn của nút đó.
- verify_neo {neo, expect}: thoát hẳn rồi vào lại Chi tiết NEO, đọc lại từng nút trên UI + đối chiếu server để chắc liên kết không mất, không nhảy nút, đúng thiết bị đúng trạng thái. expect: [{button, press?, links:[{device, state}], scenes:[tên]}] liệt kê mọi liên kết mong đợi của mỗi nút (thiết bị và/hoặc ngữ cảnh). Dùng khi tester nói "thoát ra vào lại / mở lại xem còn đúng không / không bị mất hay nhảy nút". Thường đặt sau các link_neo / link_neo_scene.
  NEO và công tắc mesh không có tên thì pick_device: NEO = {"root_type": "scenario_sw6"}; công tắc mesh LUÔN = {"kind": "isDeviceSwitchLan"} với not: ["neo"] (cần nhiều công tắc thì pick nhiều biến, mỗi cái thêm not các biến trước). Test liên kết thường gồm: liên kết → (tuỳ prompt) kiểm tra → gỡ liên kết để dọn.
- set_power {device, state}: bật/tắt thiết bị qua thẻ.
- expect_state {device, state}: kiểm tra trạng thái hiện tại.
- open {workflow}: mở màn hình theo id workflow KB (vd navigation.open_notifications).
- create_timer {device, action, time HH:mm, storage?: server|thiết bị}; delete_timer {device, time}.
- verify_timer_fire {device, action, storage?}: tự tạo hẹn giờ ở phút tới, chờ, đo thiết bị đổi trạng thái đúng giờ (±10s), rồi xoá hẹn giờ.
- verify_scene_press {scene, device, state}: chạy ngữ cảnh chạy-khi-ấn có tên scene, đo device chuyển state trong 5s.
- verify_reaction {trigger, trigger_state, device, state, within_s?}: đổi trigger sang trigger_state, đo device chuyển state trong within_s giây (mặc định 5). Dùng để kiểm ngữ cảnh tự động.
- create_scene_auto {name?, conditions:[part], actions:[part]}: TẠO ngữ cảnh **Chạy tự động** (ngữ cảnh điều kiện) bằng Test ID, 0 token. part = {state: bật|tắt, device: "<tên tester viết>"|"$biến"} hoặc {state, where: {...như pick_device}, as?: "<tên biến>", not?: [biến]}; thiết bị nhiều đầu ra (bộ đa năng, aptomat nhiều kênh…) thêm outputs: [số đầu ra] hoặc "all" nếu tester nêu, không nêu thì bỏ (= đầu ra 1) — thiết bị mô tả theo loại thì dùng where (hệ thống tự chọn trong màn chọn thiết bị của ngữ cảnh, đã lọc đúng vai trò); as để bước sau dùng lại. name: tên ASCII nếu tester nêu, không thì bỏ trống. Không dùng pick_device hay agent cho việc này: thiết bị tester nêu tên thì ghi thẳng device: "<tên>" (kèm as nếu bước sau cần), thiết bị nêu theo loại thì dùng where.
- delete_scene_auto {name}: xoá ngữ cảnh chạy tự động theo tên.
- agent {goal, uses?, workflow?}: mọi thao tác chưa có op riêng (tạo/sửa/xoá ngữ cảnh, cài đặt thiết bị, chia sẻ, phòng...). goal là chỉ dẫn tiếng Việt ngắn, cụ thể, dùng $biến cho thiết bị; uses liệt kê biến dùng trong goal; workflow là id workflow KB khớp nhất (danh sách bên dưới) để agent nhận các bước chuẩn.

Thuật ngữ của app:
- "ngữ cảnh điều kiện" / "ngữ cảnh tự động" / "auto" / "tự động hoá" = ngữ cảnh **Chạy tự động** (tab Ngữ cảnh → Chạy tự động) → op create_scene_auto.
- "ngữ cảnh chạy khi ấn" / "kịch bản bấm" = ngữ cảnh **Chạy khi ấn**.
- "vào ngữ cảnh ... với điều kiện A và hành động B", "làm ngữ cảnh ...", "thêm ngữ cảnh ..." = TẠO ngữ cảnh mới với A, B (không phải tìm ngữ cảnh có sẵn).
- "mesh" / "LAN" = connectivity lan. Tester gọi thiết bị bằng từ chỉ loại ("công tắc", "bộ đa năng", "ổ cắm", "aptomat", "cảm biến cửa"…) thì LUÔN ghi từ đó vào where.type, để không chọn nhầm thiết bị khác cùng nhóm.
- Rẽ nhánh viết phẳng: mỗi bước của nhánh mang if riêng, không lồng "steps".

Workflow KB:
{workflows}

Nhóm thiết bị (kind):
{groups}

Luật:
1. Giữ nguyên giá trị tester viết (tài khoản, nhà, tên, giờ). Không bịa tên thiết bị: thiết bị mô tả theo loại thì dùng pick_device.
2. Thiết bị làm điều kiện ngữ cảnh tự động: capability auto_condition; làm hành động: auto_action; trong hẹn giờ: timer.
3. Không tự thêm nơi lưu vào goal của agent trừ khi tester nói rõ: hệ thống tự tính nơi lưu hợp lệ (vd ngữ cảnh có thiết bị wifi và mesh chỉ lưu được trên server). Thiết bị mất kết nối vẫn tạo/lưu server được.
3b. verify_timer_fire tự tạo và tự xoá hẹn giờ: không thêm create_timer trước nó. Chỉ dùng create_timer khi tester nêu giờ cụ thể.
4. Tạo xong cái gì có thể kiểm chứng (ngữ cảnh tự động, chạy khi ấn, hẹn giờ) thì thêm bước verify_* tương ứng, trừ khi tester chỉ yêu cầu tạo.
5. Chỉ trả về một object JSON {"steps": [...]}, không giải thích."""

EXAMPLE = {
    "goal": "đăng nhập 0999, sang nhà Test, tạo ngữ cảnh tự động khi công tắc mesh bật thì bật công tắc wifi",
    "program": {"steps": [
        {"op": "login", "account": "0999"},
        {"op": "switch_house", "house": "Test"},
        {"op": "create_scene_auto",
         "conditions": [{"as": "trigger", "state": "bật",
                         "where": {"type": "công tắc", "connectivity": "lan", "capability": "auto_condition"}}],
         "actions": [{"as": "light", "state": "bật", "not": ["trigger"],
                      "where": {"type": "công tắc", "connectivity": "wifi", "capability": "auto_action"}}]},
        {"op": "verify_reaction", "trigger": "$trigger", "trigger_state": "bật", "device": "$light", "state": "bật"},
    ]},
}


KB_PATHS = (HERE.parents[1] / "kb" / "workflows.json", HERE.parents[1] / "kb" / "device-action-workflows.json")


def kb_workflows() -> dict[str, dict]:
    """Workflow KB trong repo (bản versioned, không cần database)."""
    found: dict[str, dict] = {}
    for path in KB_PATHS:
        try:
            for item in json.loads(path.read_text(encoding="utf-8")):
                found.setdefault(item["id"], item)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return found


def workflow_summary() -> str:
    lines = [f"- {wid}: {item.get('name', '')}" for wid, item in sorted(kb_workflows().items())
             if not wid.startswith(("navigation.", "device_action."))]
    return "\n".join(lines)


def workflow_guide(workflow_id: str) -> str:
    """Các bước chuẩn của workflow KB, viết gọn cho agent."""
    item = kb_workflows().get(workflow_id)
    if not item:
        return ""
    steps = []
    for number, step in enumerate(item.get("steps") or [], 1):
        text = f"{number}. {step.get('action', '')} {step.get('target', '')}".strip()
        if step.get("expected_state"):
            text += f" → {step['expected_state']}"
        if step.get("optional"):
            text += " (nếu có)"
        steps.append(text)
    criteria = "; ".join(item.get("success_criteria") or [])
    return (f" Các bước chuẩn ({workflow_id}): " + " ".join(steps)
            + (f" Thành công khi: {criteria}." if criteria else ""))


EXAMPLE_BRANCH = {
    "goal": "vào nhà A xem có cảm biến cửa không, nếu không có thì tạo ngữ cảnh tự động khi công tắc wifi tắt "
            "thì bật bộ đa năng đầu ra 2",
    "program": {"steps": [
        {"op": "switch_house", "house": "A"},
        {"op": "find_devices", "as": "doors", "where": {"type": "cảm biến cửa"}},
        {"op": "create_scene_auto", "if": {"empty": "$doors"},
         "conditions": [{"state": "tắt", "where": {"type": "công tắc", "connectivity": "wifi"}}],
         "actions": [{"state": "bật", "outputs": [2], "where": {"type": "bộ đa năng"}}]},
    ]},
}


def build_messages(goal: str, catalog: Catalog) -> list[dict]:
    system = SYSTEM_PROMPT.replace("{groups}", catalog.prompt_summary()).replace("{workflows}", workflow_summary())
    user = ("Ví dụ:\n" + "\n".join(
        "Yêu cầu: " + example["goal"] + "\n" + json.dumps(example["program"], ensure_ascii=False)
        for example in (EXAMPLE, EXAMPLE_BRANCH))
        + "\n\nYêu cầu: " + goal.strip())
    return [{"role": "system", "content": system}, {"role": "user", "content": user}]


def compile_goal(goal: str, chat, catalog: Catalog | None = None, max_tokens: int = 1500) -> dict:
    """Một lượt LLM (+ tối đa một lượt sửa). ``chat(messages, max_tokens) -> (text, usage)``."""
    catalog = catalog or Catalog.load()
    messages = build_messages(goal, catalog)
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}
    program, errors, text = None, [], ""
    for attempt in (1, 2):
        text, call_usage = chat(messages, max_tokens)
        usage["calls"] += 1
        for key in ("prompt_tokens", "completion_tokens"):
            usage[key] += int((call_usage or {}).get(key) or 0)
        program, errors = parse_program(text)
        if not errors:
            break
        messages = messages + [{"role": "assistant", "content": text},
                               {"role": "user", "content": "Chưa hợp lệ:\n- " + "\n- ".join(errors)
                                + "\nTrả lại đúng một object JSON đầy đủ."}]
    return {"ok": not errors, "program": program if not errors else None, "errors": errors,
            "usage": usage, "raw": "" if not errors else text[:1500]}


# ── Thực thi ─────────────────────────────────────────────────────────────
def say(message: str) -> None:
    print(message, flush=True)


class Runner:
    def __init__(self, flows, device, serial: str, catalog: Catalog | None = None):
        self.flows, self.device, self.serial = flows, device, serial
        self.catalog = catalog or Catalog.load()
        self.vars: dict[str, dict] = {}
        self.inventory: list[dict] | None = None
        self.verified: list[str] = []
        self.agent_steps = 0
        #: Bước LLM chưa có bằng chứng: không có Checker xác nhận và chưa có bước verify_* sau nó.
        self.unverified_agent: list[str] = []

    def names(self, value: str) -> list[str]:
        """Tên thiết bị thật cho một trường "device": tên tester viết, $biến hoặc $danh_sách."""
        value = str(value).strip()
        if value.startswith("$"):
            card = self.vars.get(value[1:])
            if not card:
                raise ProgramError(f"Biến {value} chưa được gán thiết bị.")
            return [c["name"] for c in card] if isinstance(card, list) else [card["name"]]
        return [value]

    def name(self, value: str) -> str:
        names = self.names(value)
        if len(names) != 1:
            raise ProgramError(f"{value} là danh sách {len(names)} thiết bị; bước này cần đúng một.")
        return names[0]

    def text(self, value: str) -> str:
        return _VAR.sub(lambda m: ", ".join(f'"{n}"' for n in self.names("$" + m.group(1))), value)

    def each(self, step: dict, call) -> None:
        """Lặp ``call(step_một_thiết_bị)`` qua mọi thiết bị của trường device."""
        for name in self.names(step["device"]):
            call(dict(step, device=name))

    def run(self, program: dict) -> None:
        steps = program["steps"]
        # Nhà sẽ chuyển sang: bước đăng nhập dùng để trả lời hộp thoại "Nhà ... ở gần, chuyển?".
        self.target_house = next((str(s.get("house", "")) for s in steps if s["op"] == "switch_house"), "")
        # Biến được bước đo kết quả thật dùng tới thì phải ưu tiên thiết bị online.
        self.needs_online = {
            var for step in steps if step["op"] in VERIFYING_OPS | {"set_power"}
            for key in DEVICE_FIELDS if isinstance(step.get(key), str)
            for var in _VAR.findall(step[key])
        } | {  # công tắc được liên kết với nút NEO: bộ trung tâm phải ghi được xuống công tắc
            var for step in steps if step["op"] == "link_neo"
            for item in step.get("links") or [] if isinstance(item, dict)
            for var in _VAR.findall(str(item.get("device", "")))
        }
        for number, step in enumerate(steps, 1):
            label = f"Bước {number}/{len(steps)} ({step['op']})"
            if step.get("if") and not self._condition(step["if"]):
                say(f"⏭ {label}: bỏ qua vì điều kiện {json.dumps(step['if'], ensure_ascii=False)} không đúng.")
                continue
            say(f"▶ {label}" + (f": {step['note']}" if step.get("note") else ""))
            try:
                getattr(self, "op_" + step["op"])(step)
            except (RuntimeError, ProgramError) as error:
                raise RuntimeError(f"{label}: {error}") from error
            if step["op"] in VERIFYING_OPS:
                self.unverified_agent.clear()  # kết quả của các bước LLM trước đó đã được đo
        source = f"{len(steps) - self.agent_steps} bước Test ID, {self.agent_steps} bước LLM"
        answers = getattr(self, "answers", [])
        # Câu hỏi của tester: câu trả lời đứng ĐẦU kết luận (console lấy dòng PASS làm kết luận, cắt 300 ký tự).
        lead = ("Trả lời: " + " | ".join(answers) + " · ") if answers else ""
        if self.unverified_agent:
            done = f" ({'; '.join(self.verified)} ĐẠT)" if self.verified else ""
            print(f"CHƯA XÁC MINH: {lead}bước LLM chưa được kiểm chứng: {' | '.join(self.unverified_agent)}{done} · {source}.")
        elif self.verified:
            print(f"PASS: {lead}{len(self.verified)} kiểm chứng ĐẠT ({'; '.join(self.verified)}) · {source}.")
        elif answers:
            print(f"PASS: {lead}{source}.")
        else:
            print(f"CHƯA XÁC MINH: chương trình chạy hết ({source}) nhưng không có bước kiểm chứng tất định.")

    def _condition(self, condition: dict) -> bool:
        kind, value = next(iter(condition.items()))
        found = self.vars.get(str(value).lstrip("$"))
        count = len(found) if isinstance(found, list) else (1 if found else 0)
        return count == 0 if kind == "empty" else count > 0

    # Phiên ---------------------------------------------------------------
    # Các bước dưới đây tự xác minh kết quả trên UI (tài khoản trên Menu, tên nhà trên Home,
    # trạng thái trên thẻ, màn hình đích) nên được tính là kiểm chứng tất định.
    def op_login(self, step):
        account = str(step["account"]).strip()
        self.flows.login_account(self.device, account, getattr(self, "target_house", ""))
        self.account, self._cloud = account, None
        self.verified.append(f"đang đăng nhập {account}")
        self.inventory = None

    def op_switch_house(self, step):
        house = self.flows.switch_house(self.device, str(step["house"]).strip())
        say(f"Đang ở nhà {house}.")
        self.house, self._cloud = house, None
        self.verified.append(f"đang ở nhà {house}")
        self.inventory = None

    # Thiết bị ------------------------------------------------------------
    def _api_inventory(self) -> list[dict] | None:
        """Kho thiết bị từ danh sách API của nhà đang mở (không cần đi qua các phòng)."""
        index = self._cloud_index()
        if not index:
            return None
        cards = []
        for devices in index.values():
            for device in devices:
                entry = self.catalog.entry(device.root_type) or {}
                cards.append({"id": device.id, "name": device.name, "root_type": device.root_type,
                              "connectivity": entry.get("connectivity") or ("lan" if device.mode == "mesh" else device.mode),
                              "online": device.online is not False, "status": "", "state": "",
                              "room": device.room_name})
        return cards

    def op_find_devices(self, step):
        """Trả lời "nhà có … không": thiết bị khớp ``where`` trong nhà đang mở.

        Nguồn: danh sách API của nhà (đủ mọi phòng, có root_type) + trạng thái online/bật-tắt trên
        thẻ "Thiết bị hay dùng" (app thấy qua MQTT, mới hơn API). Không có API thì chỉ thẻ Trang chủ.
        Kết quả là danh sách (có thể rỗng) gán vào biến; bước sau dùng ``if`` để rẽ nhánh. Câu trả
        lời kèm chi tiết từng thiết bị được đưa vào kết luận của task.
        """
        where = dict(step["where"])
        found: dict = {}
        self.flows.select_tab(self.device, "home-tab")
        _scroll_collect(self.flows, self.device, found, "", 8)
        cards_ui = {_fold(c["name"]): c for c in found.values() if c["name"]}
        inventory = self._api_inventory()
        source = "danh sách thiết bị của nhà (API) + thẻ Trang chủ"
        if inventory is None:
            inventory, source = [], "thẻ Thiết bị hay dùng ở Trang chủ"
            for card in found.values():
                if not card["root_type"]:
                    known = self._classify(card["name"])
                    card = dict(card, root_type=known["root_type"], connectivity=card["connectivity"] or known["connectivity"])
                inventory.append(card)
        cards = []
        for card in inventory:
            ui = cards_ui.get(_fold(card["name"]))
            if ui:  # trạng thái app đang hiển thị mới hơn API
                card = dict(card, online=ui["online"], state=ui.get("state", ""), status=ui.get("status", ""), on_home=True)
            cards.append(card)
        if self.inventory is None:
            self.inventory = cards
        online_wanted = where.pop("online", None)
        try:
            same_kind, _ = pick(cards, self.catalog, where, set(), False, True)
        except ProgramError:
            same_kind = []
        matched = [c for c in same_kind if online_wanted is None or bool(c["online"]) == online_wanted]
        self.vars[step["as"]] = matched

        what = self._describe_where(step["where"])
        if matched:
            answer = f"CÓ {len(matched)} {what}: " + ", ".join(c["name"] for c in matched)
        else:
            answer = f"KHÔNG có {what}"
            others = [c for c in same_kind if c not in matched]
            if others:
                answer += f" (cùng loại nhưng {'mất kết nối' if online_wanted else 'đang online'}: " \
                          + ", ".join(c["name"] for c in others) + ")"
            elif online_wanted is not None:
                answer += " (nhà không có thiết bị loại này)"
        say(f"Trả lời: {answer}.")
        say(f"Nguồn: {source}; {len(cards)} thiết bị trong nhà, {len(same_kind)} cùng loại.")
        for card in same_kind:
            entry = self.catalog.entry(card.get("root_type", "")) or {}
            state = card.get("status") or ("online" if card["online"] else "mất kết nối")
            mark = "✔" if card in matched else "·"
            say(f"  {mark} {card['name']} · {entry.get('name') or card.get('root_type') or '?'} · "
                f"{card.get('connectivity') or '?'} · {'online' if card['online'] else 'mất kết nối'}"
                + (f" · {state}" if card.get("status") else "")
                + (f" · phòng {card['room']}" if card.get("room") else "")
                + ("" if card.get("on_home") else " · không có trên Trang chủ (trạng thái theo API)"))
        self.observations = getattr(self, "observations", []) + [f"{step['as']}: {', '.join(c['name'] for c in matched) or 'không có'}"]
        self.answers = getattr(self, "answers", []) + [answer]

    def _describe_where(self, where: dict) -> str:
        parts = [where.get("type") or where.get("kind") or where.get("root_type") or "thiết bị"]
        if where.get("connectivity"):
            parts.append({"lan": "mesh"}.get(where["connectivity"], where["connectivity"]))
        if where.get("name_contains"):
            parts.append(f"tên có '{where['name_contains']}'")
        if where.get("online") is True:
            parts.append("đang online")
        elif where.get("online") is False:
            parts.append("mất kết nối")
        return " ".join(parts)

    def _refresh_online(self) -> None:
        """Trạng thái online của API có thể trễ (server ghi lần online cuối); thẻ trong
        "Thiết bị hay dùng" là trạng thái app đang thấy qua MQTT. Thẻ nào có thì lấy theo thẻ."""
        self._online_from_ui = True
        if not self.inventory:
            return
        found: dict = {}
        try:
            self.flows.select_tab(self.device, "home-tab")
            _scroll_collect(self.flows, self.device, found, "", 8)
        except (RuntimeError, IndexError, AttributeError) as error:
            say(f"⚠ Không đọc được thẻ Trang chủ để cập nhật online ({error}); dùng trạng thái API.")
            return
        live = {_fold(card["name"]): card["online"] for card in found.values() if card["name"]}
        changed = []
        for card in self.inventory:
            state = live.get(_fold(card["name"]))
            if state is not None and state != card["online"]:
                card["online"] = state
                changed.append(f"{card['name']} → {'online' if state else 'mất kết nối'}")
        if changed:
            say("Cập nhật online theo thẻ Trang chủ: " + ", ".join(changed))

    def op_pick_device(self, step):
        if self.inventory is None:
            self.inventory = self._api_inventory()
            if self.inventory is not None:
                say(f"Kho thiết bị (API): {len(self.inventory)} thiết bị.")
            else:
                self.inventory = scan_inventory(self.flows, self.device)
                with_meta = sum(1 for card in self.inventory if card["root_type"])
                say(f"Kho thiết bị (quét thẻ): {len(self.inventory)} thẻ ({with_meta} có loại thiết bị).")
        exclude = {self.vars[v.lstrip("$")]["id"] for v in step.get("not") or [] if v.lstrip("$") in self.vars}
        prefer_online = step.get("prefer_online", step["as"] in getattr(self, "needs_online", set()))
        if prefer_online and not getattr(self, "_online_from_ui", False):
            self._refresh_online()
        card, reason = pick(self.inventory, self.catalog, step["where"], exclude,
                            prefer_online, bool(step.get("all")))
        self.vars[step["as"]] = card
        say(f"Gán ${step['as']} = {reason}")

    # Ngữ cảnh chạy tự động -------------------------------------------------
    def _scene_auto(self):
        try:
            import scene_auto
        except ImportError:
            from apps.test_console import scene_auto
        return scene_auto

    def _cloud_index(self) -> dict[str, list]:
        """Tên (đã gấp dấu) → thiết bị cloud của **nhà đang mở**; {} nếu không có API."""
        if getattr(self, "_cloud", None) is not None:
            return self._cloud
        self._cloud = {}
        try:
            try:
                import hunonic_oracle as oracle
            except ImportError:
                from apps.test_console import hunonic_oracle as oracle
            house = getattr(self, "house", "") or self.flows.current_house(self.device)
            account = getattr(self, "account", "")
            devices = None
            if not account:
                # Prompt không nói tài khoản: thử tài khoản đã xác minh lần trước trên máy này,
                # chấp nhận nếu thẻ đang thấy trên Trang chủ đều thuộc nhà đó (khỏi mở Menu).
                account, devices = self._remembered_account(oracle, house)
            if not account:
                account = self.flows.current_account(self.device)
                self.flows.home_top(self.device)
            if devices is None:
                cloud = oracle.HunonicCloud(oracle.OracleConfig.from_env(account))
                devices = [d for d in cloud.devices() if _fold(d.home_name) == _fold(house)]
            self.account, self.house = account, house
            _remember_session(self.serial, account, house)
            hints = self._scenario().ROOM_HINTS
            hints.clear()
            roots = self._scenario().ROOT_TYPES
            roots.clear()
            for device in devices:
                roots[" ".join(device.name.split()).casefold()] = device.root_type
                self._cloud.setdefault(_fold(device.name), []).append(device)
                if device.room_name:
                    hints[" ".join(device.name.split()).casefold()] = device.room_name
            say(f"Danh sách thiết bị (API) của {account} · nhà {house}: {len(devices)} thiết bị.")
        except Exception as error:  # noqa: BLE001 - thiếu API thì chỉ chọn được theo tên
            say(f"⚠ Không lấy được danh sách thiết bị qua API ({str(error)[:160]}): chỉ chọn được theo tên.")
        return self._cloud

    def _remembered_account(self, oracle, house: str):
        """(tài khoản, thiết bị của nhà) nếu tài khoản đã nhớ khớp màn hình hiện tại, ngược lại ("", None)."""
        remembered = _load_sessions().get(self.serial) or {}
        account = remembered.get("account", "")
        if not account or _fold(remembered.get("house", "")) != _fold(house):
            return "", None
        try:
            cloud = oracle.HunonicCloud(oracle.OracleConfig.from_env(account))
            devices = [d for d in cloud.devices() if _fold(d.home_name) == _fold(house)]
        except Exception:  # noqa: BLE001 - không tra được thì đọc Menu như cũ
            return "", None
        known = {_fold(d.name) for d in devices}
        cards = [_fold(c["name"]) for c in _cards_on_screen(self.flows, self.device) if c["name"]]
        if cards:
            ok = all(name in known for name in cards)
        else:  # APK không có testID thẻ: đối chiếu chữ trên màn hình
            texts = {_fold(n.get("text", "")) for n in self.device.nodes() if n.get("text", "").strip()}
            ok = len(texts & known) >= 3
        if not ok or not devices:
            return "", None
        say(f"Tài khoản {account}: nhớ từ lần chạy trước trên máy này, khớp nhà {house} và thẻ trên Trang chủ.")
        return account, devices

    def _classify(self, name: str) -> dict:
        matches = self._cloud_index().get(_fold(name), [])
        kinds = {(d.root_type, d.mode) for d in matches}
        if len(kinds) != 1:
            return {"id": "", "name": name, "root_type": "", "connectivity": "", "online": True,
                    "ambiguous": len(kinds) > 1}
        device = matches[0]
        entry = self.catalog.entry(device.root_type) or {}
        connectivity = entry.get("connectivity") or ("lan" if device.mode == "mesh" else device.mode)
        return {"id": device.id, "name": name, "root_type": device.root_type, "connectivity": connectivity,
                "online": device.online is not False, "ambiguous": False}

    def _choose(self, items, parts, taken: set[str]):
        """Chọn thiết bị cho từng part trong danh sách của màn chọn (đã lọc đúng vai trò)."""
        chosen = []
        names = [item.name for item in items]
        for part in parts:
            if part.get("device"):
                wanted = self.name(part["device"])
                match = next((n for n in names if _fold(n) == _fold(wanted)), None)
                if match is None:
                    raise ProgramError(f"{wanted} không có trong màn chọn của ngữ cảnh (app không cho chọn "
                                       f"thiết bị này ở vai trò này). Màn chọn có: {', '.join(names)}.")
                card = self._classify(match)
            else:
                exclude = taken | {self.vars[v.lstrip("$")]["name"] for v in part.get("not") or []
                                   if v.lstrip("$") in self.vars and isinstance(self.vars[v.lstrip("$")], dict)}
                cards = []
                for item in items:
                    if item.name in exclude:
                        continue
                    card = dict(self._classify(item.name), status="", state="")
                    if getattr(item, "root_type", ""):
                        # Bản build có nút meta: loại thiết bị đọc thẳng từ dòng chọn.
                        entry = self.catalog.entry(item.root_type) or {}
                        card.update(root_type=item.root_type,
                                    connectivity=item.connectivity or entry.get("connectivity", ""))
                    cards.append(card)
                for card in cards:
                    card["id"] = card["id"] or card["name"]
                wanted_live = part.get("as") in getattr(self, "needs_online", set())
                # Màn chọn đã lọc đúng vai trò (điều kiện/hành động) bằng chính code của app: không lọc
                # lại theo danh mục — danh mục có thể thiếu vai trò (vd Bộ đa năng làm hành động).
                where = {k: v for k, v in part["where"].items() if k != "capability"}
                card, reason = pick(cards, self.catalog, where, set(), wanted_live)
                say(f"Chọn {card['name']} cho {json.dumps(part['where'], ensure_ascii=False)}: {reason} "
                    f"(trong {len(names)} thiết bị app cho chọn)")
            taken.add(card["name"])
            if part.get("as"):
                self.vars[part["as"]] = card
            chosen.append((card["name"], part["state"], part.get("outputs")))
        return chosen

    def op_create_scene_auto(self, step):
        module = self._scene_auto()
        roots = {name: devices[0].root_type for name, devices in self._cloud_index().items()
                 if len({d.root_type for d in devices}) == 1}
        scene = module.SceneAuto(self.flows, self.device, say, roots)
        name = step.get("name") or f"ARTEMIS {time.strftime('%H%M%S')}"
        taken: set[str] = set()
        result = scene.create(
            name,
            lambda items: self._choose(items, step["conditions"], taken),
            lambda items: self._choose(items, step["actions"], taken),
        )
        self.created_scene = name
        cond = ", ".join(f"{n} {s}" for n, s in result["conditions"])
        act = ", ".join(f"{n} {s}" for n, s in result["actions"])
        say(f"Đã lưu ngữ cảnh {name}: khi {cond} thì {act}; nơi lưu {result['storage']}.")
        self.verified.append(f"ngữ cảnh tự động '{name}' có trong danh sách (khi {cond} thì {act})")

    def op_delete_scene_auto(self, step):
        self._scene_auto().SceneAuto(self.flows, self.device, say).delete(str(step["name"]))
        self.verified.append(f"đã xoá ngữ cảnh {step['name']}")

    def _scenario(self):
        try:
            import hunonic_scenarios as scenarios
        except ImportError:
            from apps.test_console import hunonic_scenarios as scenarios
        return scenarios

    # Liên kết NEO R6 ↔ công tắc mesh --------------------------------------
    def _neo_context(self, step):
        neo = _neo_module()
        neo_name = self.name(step["neo"])
        cloud_neo = next(iter(self._cloud_index().get(_fold(neo_name), [])), None)
        if cloud_neo is None or not cloud_neo.device_addr:
            raise ProgramError(f"Không tra được địa chỉ mesh của {neo_name} qua API (cần để kiểm chứng trên server).")
        btn = neo.btn_code(step["button"], step.get("press")) if step.get("button") else 0
        scenario = self._scenario().Scenario(self.flows, self.device)
        self.flows.home_top(self.device)
        found: dict = {}
        _scroll_collect(self.flows, self.device, found, "", 8)  # online theo thẻ (API có thể trễ)
        self._home_online = {_fold(c["name"]): c["online"] for c in found.values() if c["name"]}
        self.flows.home_top(self.device)
        card = self.flows.switch_card(self.device.tree(), neo_name) or scenario._scan_for(neo_name)
        if not card:
            raise ProgramError(f"Không thấy thẻ {neo_name} ở Trang chủ (NEO cần có trong Thiết bị hay dùng).")
        try:
            import hunonic_oracle as oracle
        except ImportError:
            from apps.test_console import hunonic_oracle as oracle
        cloud = oracle.HunonicCloud(oracle.OracleConfig.from_env(getattr(self, "account", "")))
        return neo, neo_name, cloud_neo, btn, card, cloud

    def _neo_run(self, step, links: dict[str, str]) -> None:
        neo, neo_name, cloud_neo, btn, card, cloud = self._neo_context(step)
        house = getattr(self, "house", "") or cloud_neo.home_name
        press = neo.press_name(step.get("press"))
        label = f"nút {step['button']} · {press}"
        before = {n: b[btn] for n, b in neo.server_links(cloud, house, cloud_neo.device_addr).items() if btn in b}
        if not links and step.get("keep_others"):
            raise ProgramError("unlink_neo không nhận keep_others.")
        expected = dict(links)
        if step.get("keep_others"):
            reverse = {v: k for k, v in neo.STATES.items()}
            expected = {**{n: reverse[v] for n, v in before.items()}, **links}
        say(f"NEO {neo_name} (địa chỉ {cloud_neo.device_addr}) {label} = btn {btn}; trên server trước: "
            f"{before or 'chưa liên kết'}; muốn: {expected or 'không liên kết'}.")
        ui = neo.NeoLink(self.flows, self.device, say)
        try:
            ui.open_button(card[0], step["button"])
            ui.select_press(press)
            try:
                shown = ui.configure(expected, replace=True)
            except neo.NeoError as error:
                home = getattr(self, "_home_online", {})
                offline = [n for n in expected if home.get(_fold(n)) is False or (_fold(n) not in home and self._offline(n))]
                hint = (f" Nguyên nhân: {', '.join(offline)} đang mất kết nối — app chỉ cho chọn công tắc online "
                        "khi liên kết nút NEO (bộ trung tâm phải ghi liên kết xuống công tắc).") if offline else ""
                raise RuntimeError(f"{error}{hint} Chưa lưu gì, liên kết trên server giữ nguyên: "
                                   f"{before or 'chưa liên kết'}.") from error
            say(f"Màn nút hiển thị: {shown or 'chưa có hành động'}.")
            saved = ui.save()
            if not saved:
                say("Nút Lưu lại mờ: màn nút đã đúng như yêu cầu, không có thay đổi để gửi.")
        finally:
            ui.leave()
        ok, seen = neo.wait_server(cloud, house, cloud_neo.device_addr, btn, expected)
        reverse = {v: k for k, v in neo.STATES.items()}
        shown_server = ", ".join(f"{n}={reverse.get(v, v)}" for n, v in seen.items()) or "không có liên kết"
        if not ok:
            raise RuntimeError(f"Server chưa ghi đúng liên kết {label}: đang {shown_server}, "
                               f"muốn {', '.join(f'{n}={s}' for n, s in expected.items()) or 'không liên kết'} "
                               "(bộ trung tâm hoặc công tắc có thể đang mất kết nối).")
        acts = ", ".join(f"{n}: act {neo.act_code(self._channel(n), s)}" for n, s in expected.items())
        self.verified.append(f"{neo_name} {label} → {shown_server} (server neoLinks" + (f"; lệnh 520 {acts}" if acts else "") + ")")

    def _channel(self, name: str) -> str:
        device = next(iter(self._cloud_index().get(_fold(name), [])), None)
        return device.index_in_root if device else "1"

    def op_link_neo(self, step):
        neo = _neo_module()
        links = {self.name(item["device"]): neo.state_name(item.get("state", "bật")) for item in step["links"]}
        for name in links:  # màn chọn của nút NEO qua bộ trung tâm chỉ có công tắc mesh
            device = next(iter(self._cloud_index().get(_fold(name), [])), None)
            entry = self.catalog.entry(device.root_type) if device else None
            if entry and "isDeviceSwitchLan" not in (entry.get("groups") or []):
                raise ProgramError(f"{name} ({device.root_type}, {entry.get('connectivity')}) không phải công tắc mesh: "
                                   "nút NEO qua bộ trung tâm chỉ liên kết được công tắc mesh.")
        self._neo_run(step, links)
        self.neo_linked = getattr(self, "neo_linked", []) + [step]

    def op_unlink_neo(self, step):
        self._neo_run(step, {})

    def _neo_run_scene(self, step, scenes: list[str]) -> None:
        neo, neo_name, cloud_neo, _btn, card, cloud = self._neo_context(step)
        press = neo.press_name(step.get("press"))
        label = f"nút {step['button']} · {press}"
        ui = neo.NeoLink(self.flows, self.device, say)
        self.flows.home_top(self.device)
        try:
            ui.open_button(card[0], step["button"])
            ui.select_press(press)
            shown = ui.configure_scenes(scenes)
            if ui.save() is False:
                pass  # màn chọn ngữ cảnh đã lưu qua API; nút Lưu lại của màn nút có thể mờ
        finally:
            ui.leave()
        want = sorted(scenes)
        if shown != want:
            raise RuntimeError(f"NEO {neo_name} {label}: ngữ cảnh sau khi lưu là {shown or 'không có'}, "
                               f"cần {want or 'không có'}.")
        done = ", ".join(want) or "không có ngữ cảnh"
        self.verified.append(f"{neo_name} {label} → ngữ cảnh: {done}")
        say(f"✔ {neo_name} {label}: ngữ cảnh chạy khi ấn = {done}.")

    def op_link_neo_scene(self, step):
        self._neo_run_scene(step, [str(s).strip() for s in step["scenes"]])

    def op_unlink_neo_scene(self, step):
        self._neo_run_scene(step, [])

    def op_verify_neo(self, step):
        """Thoát hẳn rồi vào lại: đọc lại từng nút trên UI và đối chiếu neoLinks trên server,
        để chắc liên kết không mất, không nhảy nút, đúng thiết bị · đúng trạng thái."""
        neo, neo_name, cloud_neo, _btn, card, cloud = self._neo_context(step)
        house = getattr(self, "house", "") or cloud_neo.home_name

        # Gom kỳ vọng theo nút → kiểu nhấn: thiết bị {tên: trạng thái} và ngữ cảnh [tên]; map server theo thiết bị.
        by_button: dict[int, dict[str, dict[str, str]]] = {}
        scene_expect: dict[int, dict[str, list[str]]] = {}
        server_expect: dict[str, dict[int, int]] = {}
        for item in step["expect"]:
            bi = neo.button_index(item["button"])
            press = neo.press_name(item.get("press"))
            want = {name: neo.state_name(link.get("state", "bật"))
                    for link in item.get("links") or [] for name in [self.name(link["device"])]}
            by_button.setdefault(bi, {})[press] = {_fold(n): s for n, s in want.items()}
            scene_expect.setdefault(bi, {})[press] = sorted(str(s).strip() for s in item.get("scenes") or [])
            for name, state in want.items():
                server_expect.setdefault(_fold(name), {})[neo.btn_code(bi, press)] = neo.STATES[state]
        name_of = {_fold(self.name(link["device"])): self.name(link["device"])
                   for item in step["expect"] for link in item.get("links") or []}

        ui = neo.NeoLink(self.flows, self.device, say)
        self.flows.home_top(self.device)
        problems: list[str] = []
        try:
            ui.open_detail(card[0])
            for bi in sorted(set(by_button) | set(scene_expect)):
                presses = by_button.get(bi, {})
                ui.goto_button(bi)
                got = ui.read_presses()  # {kiểu nhấn: [(tên, trạng thái)]}
                got_scenes = ui.read_scenes()  # {kiểu nhấn: [tên ngữ cảnh]}
                for press in neo.PRESSES:
                    want = presses.get(press, {})
                    actual = {_fold(n): s for n, s in got.get(press, [])}
                    if actual != want:
                        problems.append(f"UI {neo.NeoLink.button_label(bi)} · {press} thiết bị: thấy "
                                        f"{actual or 'trống'}, cần {want or 'trống'}")
                    want_scenes = scene_expect.get(bi, {}).get(press, [])
                    if sorted(got_scenes.get(press, [])) != want_scenes:
                        problems.append(f"UI {neo.NeoLink.button_label(bi)} · {press} ngữ cảnh: thấy "
                                        f"{got_scenes.get(press) or 'trống'}, cần {want_scenes or 'trống'}")
                ui.back_to_detail()
        finally:
            ui.leave()

        server = neo.server_links(cloud, house, cloud_neo.device_addr)
        reverse = {v: k for k, v in neo.STATES.items()}
        for folded, buttons in server_expect.items():
            actual = {int(b): int(v) for b, v in server.get(name_of[folded], {}).items()}
            if actual != buttons:
                show = lambda m: ", ".join(f"nút/btn {b}={reverse.get(v, v)}" for b, v in sorted(m.items())) or "không có"  # noqa: E731
                problems.append(f"server {name_of[folded]}: thấy {show(actual)}; cần {show(buttons)}")
        extra = {name: bs for name, bs in server.items()
                 if _fold(name) not in server_expect and any(b in {neo.btn_code(bi, p) for bi, ps in by_button.items() for p in ps}
                                                             for b in map(int, bs))}
        for name, bs in extra.items():
            problems.append(f"server: {name} còn liên kết lạ ở nút đang kiểm tra ({sorted(map(int, bs))})")

        if problems:
            raise RuntimeError("Liên kết NEO sai sau khi vào lại: " + " | ".join(problems))
        parts = []
        for item in step["expect"]:
            bi, press = neo.button_index(item["button"]), neo.press_name(item.get("press"))
            bits = [f"{self.name(link['device'])}={neo.state_name(link.get('state', 'bật'))}"
                    for link in item.get("links") or []]
            bits += [f"ngữ cảnh {s}" for s in item.get("scenes") or []]
            parts.append(f"{neo.NeoLink.button_label(bi)} · {press} → " + ", ".join(bits))
        summary = "; ".join(parts)
        self.verified.append(f"{neo_name}: vào lại vẫn đúng ({summary})")
        say(f"✔ Vào lại NEO {neo_name}: UI và server khớp — {summary}.")

    def op_set_power(self, step):
        scenarios = self._scenario()
        def one_device(one):
            scenarios.Scenario(self.flows, self.device).prepare(one["device"], one["state"])
            self.verified.append(f"{one['device']} đang {one['state']}")

        self.each(step, one_device)

    def op_expect_state(self, step):
        self.each(step, self._expect_one)

    def _expect_one(self, step):
        scenarios = self._scenario()
        name = step["device"]
        _, _, current = scenarios.Scenario(self.flows, self.device).card(name)
        if current != f"đang {step['state']}":
            raise ProgramError(f"{name} đang ở '{current}', mong đợi {step['state']}.")
        self.verified.append(f"{name} đang {step['state']}")

    def op_open(self, step):
        workflow = step["workflow"]
        self._open(workflow, step)
        if workflow in self.flows.TAB_WORKFLOWS or workflow in self.flows.MENU_WORKFLOWS \
                or self.flows.recipes().verified_recipe(workflow):
            self.verified.append(f"đã mở {workflow}")

    def _open(self, workflow, step):
        recipes = self.flows.recipes()
        recipe = recipes.verified_recipe(workflow)
        if recipe:
            recipes.RecipeRunner(self.device).run(recipe, step.get("args") or {})
        elif workflow in self.flows.TAB_WORKFLOWS:
            self.flows.select_tab(self.device, self.flows.TAB_WORKFLOWS[workflow])
        elif workflow in self.flows.MENU_WORKFLOWS:
            self.flows.open_menu_screen(self.device, *self.flows.MENU_WORKFLOWS[workflow])
        elif workflow in self.flows.DIRECT_WORKFLOWS:
            self.flows.open_direct_screen(self.device, *self.flows.DIRECT_WORKFLOWS[workflow])
        else:
            self.op_agent({"goal": f"Mở màn hình của chức năng {workflow}"})

    def op_create_timer(self, step):
        name = self.name(step["device"])
        self._scenario().Scenario(self.flows, self.device).card(name)
        self.flows.run_timer(self.device, "timer.create_device_timer", name, "", step["time"],
                             step["action"], step.get("storage", ""))
        self._home()

    def op_delete_timer(self, step):
        name = self.name(step["device"])
        self._scenario().Scenario(self.flows, self.device).card(name)
        self.flows.run_timer(self.device, "timer.delete_device_timer", name, step["time"], "", "", "")
        self._home()

    def _home(self):
        for _ in range(3):
            if any(map(self.flows.identified("home-tab"), self.device.nodes())):
                break
            self.device.run("shell", "input", "keyevent", "4")
        self.flows.select_tab(self.device, "home-tab")

    # Kiểm chứng theo thời gian -------------------------------------------
    def _oracle(self, names):
        if not getattr(self, "account", ""):
            self._cloud_index()  # đọc tài khoản + nhà đang mở (một lần mỗi lượt chạy)
        return self._scenario().start_oracle(names, getattr(self, "account", ""), getattr(self, "house", ""))

    def _with_oracle(self, names, call):
        oracle = self._oracle(names)
        try:
            call(oracle)
        finally:
            if oracle is not None:
                oracle.stop()

    def _capture_pass(self, call):
        """Chạy một kiểm chứng, giữ dòng PASS của nó làm bằng chứng của chương trình."""
        import contextlib
        import io

        class Tee(io.TextIOBase):
            """In ngay (watchdog cần log sống) nhưng đổi PASS của bước thành ✔."""

            def __init__(self, target):
                self.target, self.passes = target, []

            def write(self, text):
                for line in text.splitlines(keepends=True):
                    if line.startswith("PASS: "):
                        self.passes.append(line.removeprefix("PASS: ").strip())
                        line = "✔ " + line.removeprefix("PASS: ")
                    self.target.write(line)
                self.target.flush()
                return len(text)

        tee = Tee(sys.stdout)
        with contextlib.redirect_stdout(tee):
            call()
        self.verified += tee.passes

    def op_verify_timer_fire(self, step):
        self.each(step, self._verify_timer_one)

    def _verify_timer_one(self, step):
        scenarios, name = self._scenario(), step["device"]
        agent = lambda goal: self.op_agent({"goal": goal})  # noqa: E731
        self._capture_pass(lambda: self._with_oracle([name], lambda oracle: scenarios.verify_timer_fire(
            self.flows, self.device, step["action"], name, step.get("storage", ""), oracle, agent)))

    def op_verify_scene_press(self, step):
        scenarios, name = self._scenario(), self.name(step["device"])
        self._capture_pass(lambda: self._with_oracle([name], lambda oracle: scenarios.verify_scene_press(
            self.flows, self.device, step["scene"], step["state"], name, oracle)))

    def _offline(self, value: str) -> str:
        """Tên thiết bị mất kết nối (theo danh sách API / thẻ), hoặc ""."""
        value = str(value).strip()
        card = self.vars.get(value[1:]) if value.startswith("$") else self._classify(value)
        if isinstance(card, dict) and card.get("online") is False:
            return card.get("name", value)
        return ""

    def op_verify_reaction(self, step):
        scenarios = self._scenario()
        trigger, target = self.name(step["trigger"]), self.name(step["device"])
        offline = [n for n in (self._offline(step["trigger"]), self._offline(step["device"])) if n]
        if offline:
            # Không đo được thì không phải KHÔNG ĐẠT: kết luận là CHƯA XÁC MINH kèm lý do.
            reason = f"không đo được phản ứng {trigger} → {target}: {', '.join(offline)} mất kết nối"
            say(f"⚠ Bỏ qua bước đo: {reason}.")
            self.unverified_agent.append(reason)
            return
        if step.get("within_s"):
            scenarios.SCENE_TOLERANCE_S = float(step["within_s"])
        self._capture_pass(lambda: self._with_oracle([trigger, target], lambda oracle:
                           scenarios.verify_scene_automation(self.flows, self.device, trigger,
                                                             step["trigger_state"], target, step["state"], oracle)))

    # LLM -----------------------------------------------------------------
    def op_agent(self, step):
        """Giao một bước cho Operator LLM của ARTEMIS; thiết bị đã được thay bằng tên thật."""
        goal = self.text(step["goal"])
        if step.get("workflow"):
            goal += workflow_guide(step["workflow"])
        used = [self.vars[name.lstrip("$")] for name in step.get("uses") or _VAR.findall(step["goal"])
                if name.lstrip("$") in self.vars]
        cards = [c for item in used for c in (item if isinstance(item, list) else [item])]
        scope = storage_scope(goal)
        explicit = re.search(r"lưu\s+(?:lên\s+|trên\s+|dưới\s+|vào\s+)?(?:server|thiết bị|bộ trung tâm)", goal,
                             re.IGNORECASE)
        if scope and cards and not explicit:
            allowed, why = allowed_storage(cards, self.catalog, scope)
            if allowed == {"server"}:
                goal += f" Chọn nơi lưu: Lưu lên server ({why or 'chỉ hỗ trợ server'})."
            elif allowed == {"device"}:
                goal += f" Chọn nơi lưu: lưu dưới thiết bị ({why})."
            elif not allowed:
                raise ProgramError(f"Các thiết bị không có nơi lưu chung cho {scope}: {why}.")
        launcher = json.loads(os.getenv("ARTEMIS_LAUNCHER_JSON") or "[]")
        if not launcher:
            raise ProgramError("Bước cần LLM nhưng console không truyền ARTEMIS_LAUNCHER_JSON.")
        profile = os.getenv("ARTEMIS_AGENT_PROFILE", "pro")
        cmd = [*launcher, "run", goal, "--profile", profile, "--locked-app", self.flows.PACKAGE,
               "--device-serial", self.serial, "--test-name", f"step_{int(time.time())}"]
        if profile == "flash":
            cmd.append("--disable-outputter")
        say(f"🧠 Giao cho LLM ({profile}): {goal}")
        say("$ " + " ".join(shlex.quote(part) for part in cmd))
        env = dict(os.environ)
        for key in ("ARTEMIS_FIXED_STEPS_DIR", "ARTEMIS_RECIPE_DRAFT"):
            env.pop(key, None)
        process = subprocess.Popen(cmd, cwd=os.getenv("ARTEMIS_DIR") or None, env=env, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=1)
        tail: list[str] = []
        for line in process.stdout:
            line = line.rstrip()
            tail = (tail + [line])[-40:]
            say("  │ " + line)
        code = process.wait()
        self.agent_steps += 1
        failed = code != 0 or any(re.search(r"Task failed|FlashRunner failed|task_status=(?:failed|partial)"
                                            r"|tests\(passed=\d+, failed=[1-9]", l) for l in tail)
        if failed:
            raise ProgramError(f"agent LLM không hoàn thành bước (mã thoát {code}).")
        checked = next((m for line in tail for m in [re.search(
            r"tests\(passed=(\d+), failed=0, inconclusive=0", line)] if m), None)
        if checked and int(checked.group(1)) > 0:
            self.verified.append(f"Checker xác minh {checked.group(1)} tiêu chí của bước LLM")
        else:
            self.unverified_agent.append(goal[:120])
        self._home()

