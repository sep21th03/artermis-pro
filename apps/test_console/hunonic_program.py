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
    "set_power": ({"device", "state"}, set()),
    "expect_state": ({"device", "state"}, set()),
    "open": ({"workflow"}, {"args"}),
    "create_timer": ({"device", "action", "time"}, {"storage"}),
    "delete_timer": ({"device", "time"}, set()),
    "verify_timer_fire": ({"device", "action"}, {"storage"}),
    "verify_scene_press": ({"scene", "device", "state"}, set()),
    "verify_reaction": ({"trigger", "trigger_state", "device", "state"}, {"within_s"}),
    "agent": ({"goal"}, {"uses", "workflow"}),
}
DEVICE_FIELDS = {"device", "trigger"}
WHERE_KEYS = {"kind", "type", "connectivity", "name", "name_contains", "root_type", "capability"}
#: Bước tự đo kết quả bằng nguồn tất định (Lịch sử / MQTT / cây UI).
VERIFYING_OPS = {"expect_state", "verify_timer_fire", "verify_scene_press", "verify_reaction"}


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
    name = next((t for t in texts if t != status), "")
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
    candidates.sort(key=lambda card: (-roles(card), not card["online"]))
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
        extra = set(step) - required - optional - {"op", "note"}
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
        if step["op"] == "pick_device":
            name, cond = step.get("as", ""), step.get("where") or {}
            if not re.fullmatch(r"[a-z_][a-z0-9_]*", str(name)):
                errors.append(f"{where}: as phải là tên biến chữ thường")
            if not isinstance(cond, dict) or set(cond) - WHERE_KEYS or not cond:
                errors.append(f"{where}: where chỉ nhận {sorted(WHERE_KEYS)}")
            elif cond.get("connectivity") and cond["connectivity"] not in CONNECTIVITY:
                errors.append(f"{where}: connectivity phải là một trong {CONNECTIVITY}")
            elif cond.get("capability") and cond["capability"] not in CAPABILITIES:
                errors.append(f"{where}: capability phải là một trong {CAPABILITIES}")
            for other in step.get("not") or []:
                if other.lstrip("$") not in declared:
                    errors.append(f"{where}: not dùng biến chưa khai báo {other}")
            declared.add(name)
        for key, value in step.items():
            for var in _VAR.findall(value if isinstance(value, str) else ""):
                if var not in declared:
                    errors.append(f"{where}: biến ${var} dùng trước khi pick_device")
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


def normalize(program: Any) -> Any:
    """Sửa các lệch vặt của model: on/off → bật/tắt, tên biến thiếu ``$``."""
    if not isinstance(program, dict) or not isinstance(program.get("steps"), list):
        return program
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
        if step.get("op") == "pick_device" and isinstance(step.get("as"), str):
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
- pick_device {as, where, not?, all?}: chọn thiết bị thật trong nhà đang mở và gán vào biến $as. Dùng khi tester mô tả loại thiết bị thay vì tên. all: true khi tester nói "tất cả/hết các" (biến là danh sách; set_power/expect_state/verify_* lặp qua từng thiết bị). where: kind (id nhóm bên dưới), type (từ chỉ loại thiết bị như tên trong danh mục: "ổ cắm", "aptomat", "cảm biến cửa", "rèm", "công tắc cầu thang"), connectivity (wifi|lan|rf|sim|ble|ir; "mesh"/"LAN"/"qua bộ trung tâm" = lan), capability (timer|manual|auto_condition|auto_action|scheduled — vai trò thiết bị phải đảm nhận), name, name_contains, root_type. not: các biến không được trùng.
- set_power {device, state}: bật/tắt thiết bị qua thẻ.
- expect_state {device, state}: kiểm tra trạng thái hiện tại.
- open {workflow}: mở màn hình theo id workflow KB (vd navigation.open_notifications).
- create_timer {device, action, time HH:mm, storage?: server|thiết bị}; delete_timer {device, time}.
- verify_timer_fire {device, action, storage?}: tự tạo hẹn giờ ở phút tới, chờ, đo thiết bị đổi trạng thái đúng giờ (±10s), rồi xoá hẹn giờ.
- verify_scene_press {scene, device, state}: chạy ngữ cảnh chạy-khi-ấn có tên scene, đo device chuyển state trong 5s.
- verify_reaction {trigger, trigger_state, device, state, within_s?}: đổi trigger sang trigger_state, đo device chuyển state trong within_s giây (mặc định 5). Dùng để kiểm ngữ cảnh tự động.
- agent {goal, uses?, workflow?}: mọi thao tác chưa có op riêng (tạo/sửa/xoá ngữ cảnh, cài đặt thiết bị, chia sẻ, phòng...). goal là chỉ dẫn tiếng Việt ngắn, cụ thể, dùng $biến cho thiết bị; uses liệt kê biến dùng trong goal; workflow là id workflow KB khớp nhất (danh sách bên dưới) để agent nhận các bước chuẩn.

Thuật ngữ của app:
- "ngữ cảnh điều kiện" / "ngữ cảnh tự động" / "auto" / "tự động hoá" = ngữ cảnh **Chạy tự động** (tab Ngữ cảnh → Chạy tự động), workflow scene.create_automation.
- "ngữ cảnh chạy khi ấn" / "kịch bản bấm" = ngữ cảnh **Chạy khi ấn**.
- "vào ngữ cảnh ... với điều kiện A và hành động B", "làm ngữ cảnh ...", "thêm ngữ cảnh ..." = TẠO ngữ cảnh mới với A, B (không phải tìm ngữ cảnh có sẵn).
- "mesh" / "LAN" = connectivity lan. "công tắc ..." = thêm where.type "công tắc" để không chọn nhầm thiết bị khác cùng nhóm (bộ đa năng, aptomat).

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
    "goal": "đăng nhập 0999, sang nhà Test, tạo ngữ cảnh tự động khi cảm biến cửa mở thì bật đèn wifi",
    "program": {"steps": [
        {"op": "login", "account": "0999"},
        {"op": "switch_house", "house": "Test"},
        {"op": "pick_device", "as": "door", "where": {"kind": "isTypeDSensor", "capability": "auto_condition"}},
        {"op": "pick_device", "as": "light", "where": {"kind": "isTypeSwitch", "connectivity": "wifi",
                                                        "capability": "auto_action"}, "not": ["door"]},
        {"op": "agent", "goal": "Tạo ngữ cảnh tự động: điều kiện $door mở, hành động bật $light, lưu lại.",
         "uses": ["door", "light"], "workflow": "scene.create_automation"},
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


def build_messages(goal: str, catalog: Catalog) -> list[dict]:
    system = SYSTEM_PROMPT.replace("{groups}", catalog.prompt_summary()).replace("{workflows}", workflow_summary())
    user = ("Ví dụ:\nYêu cầu: " + EXAMPLE["goal"] + "\n" + json.dumps(EXAMPLE["program"], ensure_ascii=False)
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
        }
        for number, step in enumerate(steps, 1):
            label = f"Bước {number}/{len(steps)} ({step['op']})"
            say(f"▶ {label}" + (f": {step['note']}" if step.get("note") else ""))
            try:
                getattr(self, "op_" + step["op"])(step)
            except (RuntimeError, ProgramError) as error:
                raise RuntimeError(f"{label}: {error}") from error
            if step["op"] in VERIFYING_OPS:
                self.unverified_agent.clear()  # kết quả của các bước LLM trước đó đã được đo
        source = f"{len(steps) - self.agent_steps} bước Test ID, {self.agent_steps} bước LLM"
        if self.unverified_agent:
            done = f" ({'; '.join(self.verified)} ĐẠT)" if self.verified else ""
            print(f"CHƯA XÁC MINH: bước LLM chưa được kiểm chứng: {' | '.join(self.unverified_agent)}{done} · {source}.")
        elif self.verified:
            print(f"PASS: {len(self.verified)} kiểm chứng ĐẠT ({'; '.join(self.verified)}) · {source}.")
        else:
            print(f"CHƯA XÁC MINH: chương trình chạy hết ({source}) nhưng không có bước kiểm chứng tất định.")

    # Phiên ---------------------------------------------------------------
    # Các bước dưới đây tự xác minh kết quả trên UI (tài khoản trên Menu, tên nhà trên Home,
    # trạng thái trên thẻ, màn hình đích) nên được tính là kiểm chứng tất định.
    def op_login(self, step):
        account = str(step["account"]).strip()
        self.flows.login_account(self.device, account, getattr(self, "target_house", ""))
        self.verified.append(f"đang đăng nhập {account}")
        self.inventory = None

    def op_switch_house(self, step):
        house = self.flows.switch_house(self.device, str(step["house"]).strip())
        say(f"Đang ở nhà {house}.")
        self.verified.append(f"đang ở nhà {house}")
        self.inventory = None

    # Thiết bị ------------------------------------------------------------
    def op_pick_device(self, step):
        if self.inventory is None:
            self.inventory = scan_inventory(self.flows, self.device)
            with_meta = sum(1 for card in self.inventory if card["root_type"])
            say(f"Kho thiết bị: {len(self.inventory)} thẻ ({with_meta} có loại thiết bị).")
            if self.inventory and not with_meta:
                say("⚠ APK chưa có nút device-type-*: chỉ chọn được theo tên.")
        exclude = {self.vars[v.lstrip("$")]["id"] for v in step.get("not") or [] if v.lstrip("$") in self.vars}
        prefer_online = step.get("prefer_online", step["as"] in getattr(self, "needs_online", set()))
        card, reason = pick(self.inventory, self.catalog, step["where"], exclude,
                            prefer_online, bool(step.get("all")))
        self.vars[step["as"]] = card
        say(f"Gán ${step['as']} = {reason}")

    def _scenario(self):
        try:
            import hunonic_scenarios as scenarios
        except ImportError:
            from apps.test_console import hunonic_scenarios as scenarios
        return scenarios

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
        return self._scenario().start_oracle(names)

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

    def op_verify_reaction(self, step):
        scenarios = self._scenario()
        trigger, target = self.name(step["trigger"]), self.name(step["device"])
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
        failed = code != 0 or any(re.search(r"Task failed|FlashRunner failed|task_status=(?:failed|partial)", l)
                                  for l in tail)
        if failed:
            raise ProgramError(f"agent LLM không hoàn thành bước (mã thoát {code}).")
        checked = next((m for line in tail for m in [re.search(
            r"tests\(passed=(\d+), failed=0, inconclusive=0", line)] if m), None)
        if checked and int(checked.group(1)) > 0:
            self.verified.append(f"Checker xác minh {checked.group(1)} tiêu chí của bước LLM")
        else:
            self.unverified_agent.append(goal[:120])
        self._home()

