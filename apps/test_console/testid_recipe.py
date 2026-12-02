"""Recipe Test ID: kịch bản khai báo (JSON) chạy bằng một interpreter chung, 0 token LLM.

Một recipe mô tả một workflow KB bằng các thao tác trên Test ID (resource-id của
React Native ``testID``), không bao giờ bằng toạ độ.  LLM chỉ được dùng **một lần**
để viết bản nháp (xem ``testid_recipe_gen``); bản nháp chỉ thành ``verified`` sau khi
chạy ĐẠT trên máy thật và có người duyệt.  Mọi lần chạy sau đi qua interpreter này.

Module chỉ dùng thư viện chuẩn: ``fixed_hunonic.py`` chạy nó trong một tiến trình con
không cần nạp ``artemis``.

Ví dụ::

    {"workflow": "navigation.open_notifications", "version": 1, "status": "verified",
     "slots": {}, "done_if": {"id": "notifications-header"},
     "steps": [{"op": "select_tab", "id": "home-menu-tab"},
               {"op": "scroll_to", "id": "menu-notifications"},
               {"op": "tap", "id": "menu-notifications", "strict": true},
               {"op": "assert_exists", "id": "notifications-header"}]}
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import time
from typing import Any

PACKAGE = "com.iot.hunonic"
SCHEMA_VERSION = 1

STATUSES = {"draft", "verified", "unsupported"}
TARGET_KEYS = ("id", "id_prefix", "label")

#: op -> (cần target?, trường bắt buộc khác, trường tuỳ chọn khác)
OPS: dict[str, tuple[bool, frozenset[str], frozenset[str]]] = {
    "select_tab": (True, frozenset(), frozenset({"optional"})),
    "tap": (True, frozenset(), frozenset({"strict", "optional"})),
    "hold": (True, frozenset(), frozenset({"strict"})),
    "wait": (True, frozenset(), frozenset()),
    "scroll_to": (True, frozenset(), frozenset({"optional"})),
    "input": (False, frozenset({"text"}), frozenset({"clear"})),
    "back": (False, frozenset(), frozenset()),
    "assert_exists": (True, frozenset(), frozenset()),
    "assert_text": (True, frozenset({"text"}), frozenset({"contains"})),
    "assert_absent": (True, frozenset(), frozenset()),
}
#: Thao tác có kiểm chứng trạng thái UI. Recipe phải có ít nhất một thao tác loại này:
#: một kịch bản chỉ chạm mà không kiểm tra gì thì không thể báo ĐẠT.
VERIFYING_OPS = {"select_tab", "wait", "assert_exists", "assert_text", "assert_absent"}
BOOL_FIELDS = {"strict", "optional", "clear", "contains"}
TOP_LEVEL_KEYS = {
    "workflow", "version", "status", "description", "slots", "goal_pattern", "done_if",
    "steps", "source", "unsupported_reason", "generated", "verification",
}
SLOT_KEYS = {"required", "description", "aliases"}

_WORKFLOW_RE = re.compile(r"^[a-z0-9][a-z0-9._-]*$")
_SLOT_NAME_RE = re.compile(r"^[a-z_][a-z0-9_]*$")
_PLACEHOLDER_RE = re.compile(r"\{([^{}]*)\}")
#: Dấu vết toạ độ trong chuỗi: "[12,34]", "540,1200", "x=540".
_COORDINATE_RE = re.compile(r"\[\s*\d+\s*,\s*\d+\s*\]|^\s*\d+\s*,\s*\d+\s*$|\b[xy]\s*[=:]\s*\d+")
_COORDINATE_KEYS = {"x", "y", "x1", "y1", "x2", "y2", "bounds", "coords", "coordinates", "point", "position"}


class RecipeError(RuntimeError):
    """Recipe sai cấu trúc hoặc một bước không thực hiện được."""


# ── Schema ───────────────────────────────────────────────────────────────
def _check_target(where: str, target: Any, slots: set[str], errors: list[str]) -> None:
    if not isinstance(target, dict):
        errors.append(f"{where}: target phải là object")
        return
    keys = [key for key in TARGET_KEYS if key in target]
    if not keys:
        errors.append(f"{where}: cần một trong {', '.join(TARGET_KEYS)}")
    if "id" in target and "id_prefix" in target:
        errors.append(f"{where}: không dùng đồng thời id và id_prefix")
    if "id_prefix" in target and "label" not in target:
        errors.append(f"{where}: id_prefix cần đi cùng label để chọn đúng bản ghi")
    for key in keys:
        value = target[key]
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{where}: {key} phải là chuỗi khác rỗng")
            continue
        if key in {"id", "id_prefix"} and ("<" in value or ">" in value):
            errors.append(f"{where}: {key} còn mẫu <...>; dùng id_prefix + label")
        _check_string(f"{where}.{key}", value, slots, errors)


def _check_string(where: str, value: str, slots: set[str], errors: list[str]) -> None:
    if _COORDINATE_RE.search(value):
        errors.append(f"{where}: không được chứa toạ độ ({value!r})")
    for name in _PLACEHOLDER_RE.findall(value):
        if name not in slots:
            errors.append(f"{where}: tham số {{{name}}} chưa khai báo trong slots")


def validation_errors(recipe: Any) -> list[str]:
    """Mọi lỗi cấu trúc của recipe; rỗng nghĩa là hợp lệ."""
    if not isinstance(recipe, dict):
        return ["recipe phải là object JSON"]
    errors: list[str] = []
    unknown = set(recipe) - TOP_LEVEL_KEYS
    if unknown & _COORDINATE_KEYS:
        errors.append("recipe không được chứa toạ độ")
    if unknown:
        errors.append(f"trường không hỗ trợ: {', '.join(sorted(unknown))}")
    workflow = recipe.get("workflow")
    if not isinstance(workflow, str) or not _WORKFLOW_RE.match(workflow):
        errors.append("workflow phải là id KB (chữ thường, số, . _ -)")
    if recipe.get("version", SCHEMA_VERSION) != SCHEMA_VERSION:
        errors.append(f"version phải là {SCHEMA_VERSION}")
    status = recipe.get("status")
    if status not in STATUSES:
        errors.append(f"status phải là một trong {sorted(STATUSES)}")

    slots = recipe.get("slots", {})
    slot_names: set[str] = set()
    if not isinstance(slots, dict):
        errors.append("slots phải là object")
    else:
        for name, spec in slots.items():
            if not isinstance(name, str) or not _SLOT_NAME_RE.match(name):
                errors.append(f"tên slot không hợp lệ: {name!r}")
                continue
            slot_names.add(name)
            if not isinstance(spec, dict) or set(spec) - SLOT_KEYS:
                errors.append(f"slot {name}: chỉ nhận {sorted(SLOT_KEYS)}")
                continue
            if not isinstance(spec.get("required", False), bool):
                errors.append(f"slot {name}: required phải là true/false")
            aliases = spec.get("aliases", [])
            if not isinstance(aliases, list) or not all(isinstance(a, str) and a.strip() for a in aliases):
                errors.append(f"slot {name}: aliases phải là danh sách chuỗi")

    pattern = recipe.get("goal_pattern")
    if pattern is not None:
        try:
            groups = set(re.compile(pattern).groupindex) if isinstance(pattern, str) else None
        except re.error as exc:
            errors.append(f"goal_pattern không phải regex hợp lệ: {exc}")
        else:
            if groups is None:
                errors.append("goal_pattern phải là chuỗi")
            elif groups - slot_names:
                errors.append(f"goal_pattern có nhóm chưa khai báo: {sorted(groups - slot_names)}")

    if "done_if" in recipe:
        _check_target("done_if", recipe["done_if"], slot_names, errors)

    if status == "unsupported":
        if not str(recipe.get("unsupported_reason") or "").strip():
            errors.append("recipe unsupported cần unsupported_reason")
        return errors

    steps = recipe.get("steps")
    if not isinstance(steps, list) or not steps:
        return errors + ["steps phải là danh sách khác rỗng"]
    for number, step in enumerate(steps, 1):
        where = f"bước {number}"
        if not isinstance(step, dict):
            errors.append(f"{where}: phải là object")
            continue
        op = step.get("op")
        if op not in OPS:
            errors.append(f"{where}: op không hỗ trợ {op!r}")
            continue
        needs_target, required, optional = OPS[op]
        allowed = {"op", "note", *required, *optional, *(TARGET_KEYS if op != "back" else ())}
        extra = set(step) - allowed
        if extra & _COORDINATE_KEYS:
            errors.append(f"{where}: không được dùng toạ độ")
        elif extra:
            errors.append(f"{where}: trường không hỗ trợ cho {op}: {', '.join(sorted(extra))}")
        has_target = any(key in step for key in TARGET_KEYS)
        if needs_target or has_target:
            _check_target(where, {k: step[k] for k in TARGET_KEYS if k in step}, slot_names, errors)
        for key in required:
            if not isinstance(step.get(key), str) or not step[key]:
                errors.append(f"{where}: {op} cần {key}")
        for key, value in step.items():
            if key in BOOL_FIELDS and not isinstance(value, bool):
                errors.append(f"{where}: {key} phải là true/false")
            elif isinstance(value, (int, float)) and not isinstance(value, bool):
                errors.append(f"{where}: không nhận giá trị số ({key}); recipe không dùng toạ độ")
            elif key in {"text", "note"} and isinstance(value, str):
                _check_string(f"{where}.{key}", value, slot_names, errors)
    if not any(isinstance(step, dict) and step.get("op") in VERIFYING_OPS for step in steps):
        errors.append("recipe cần ít nhất một bước kiểm chứng (assert_*, wait hoặc select_tab)")
    return errors


def validate_recipe(recipe: Any) -> dict:
    errors = validation_errors(recipe)
    if errors:
        raise RecipeError("Recipe không hợp lệ: " + "; ".join(errors))
    return recipe


def recipe_hash(recipe: dict) -> str:
    """Dấu vân tay phần *thực thi* của recipe; đổi một bước là phải kiểm chứng lại."""
    core = {key: recipe.get(key) for key in ("workflow", "slots", "goal_pattern", "done_if", "steps")}
    return hashlib.sha256(json.dumps(core, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


# ── Tham số (slots) ──────────────────────────────────────────────────────
def extract_slots(recipe: dict, goal: str) -> dict[str, str]:
    """Lấy giá trị slot từ yêu cầu của tester.

    Hai nguồn, theo thứ tự: ``tên=giá trị`` sau dấu ``;`` (tên slot hoặc alias), rồi
    ``goal_pattern`` của recipe (nhóm có tên).  Thiếu slot bắt buộc thì raise.
    """
    slots = recipe.get("slots") or {}
    if not slots:
        return {}
    names: dict[str, str] = {}
    for name, spec in slots.items():
        names[name.casefold()] = name
        for alias in spec.get("aliases", []):
            names[alias.strip().casefold()] = name
    values: dict[str, str] = {}
    for part in goal.split(";")[1:]:
        key, equal, value = part.partition("=")
        name = names.get(key.strip().casefold())
        if equal and name and value.strip():
            values[name] = value.strip()
    pattern = recipe.get("goal_pattern")
    if pattern:
        match = re.search(pattern, goal.partition(";")[0].strip(), re.IGNORECASE)
        if match:
            for name, value in match.groupdict().items():
                if value and value.strip() and name not in values:
                    values[name] = value.strip()
    missing = [name for name, spec in slots.items() if spec.get("required") and name not in values]
    if missing:
        hint = "; ".join(f"{name}=<giá trị>" for name in missing)
        raise RecipeError(f"Thiếu tham số {', '.join(missing)}. Thêm vào cuối yêu cầu: ; {hint}")
    return {name: values.get(name, "") for name in slots}


def slot_arguments(values: dict[str, str]) -> tuple[str, ...]:
    """Slot -> đối số dòng lệnh ``tên=giá trị`` cho ``fixed_hunonic.py``."""
    return tuple(f"{name}={value}" for name, value in values.items())


def parse_slot_arguments(arguments: list[str]) -> dict[str, str]:
    values = {}
    for argument in arguments:
        name, equal, value = argument.partition("=")
        if not equal or not _SLOT_NAME_RE.match(name):
            raise RecipeError(f"Đối số recipe phải có dạng tên=giá trị: {argument!r}")
        values[name] = value
    return values


def _fill(text: str, values: dict[str, str]) -> str:
    def replace(match: re.Match) -> str:
        name = match.group(1)
        if name not in values:
            raise RecipeError(f"Thiếu giá trị cho tham số {{{name}}}")
        return values[name]

    return _PLACEHOLDER_RE.sub(replace, text)


# ── Interpreter ──────────────────────────────────────────────────────────
def _resource(element) -> str:
    return element.get("resource-id", "").rsplit("/", 1)[-1]


def _describe(target: dict) -> str:
    return " + ".join(f"{key}={target[key]!r}" for key in TARGET_KEYS if key in target)


class RecipeRunner:
    """Chạy một recipe trên ``fixed_hunonic.Device`` (hoặc thiết bị giả trong test).

    Thiết bị chỉ cần ``tree()``, ``tap(attrib)``, ``hold(attrib)`` và ``run(*adb_args)``.
    Mỗi lần đọc UI là một ``uiautomator dump``; nút tìm được ở bước ``scroll_to`` /
    ``wait`` được dùng lại cho bước chạm ngay sau đó để không dump thêm lần nữa.
    """

    def __init__(self, device, package: str = PACKAGE, attempts: int = 4, scroll_attempts: int = 6):
        self.device = device
        self.package = package
        self.attempts = attempts
        self.scroll_attempts = scroll_attempts
        self._cached: tuple[str, dict] | None = None

    # Tìm phần tử -----------------------------------------------------------
    def find(self, target: dict, tree=None) -> list[dict]:
        """Các nút khớp target trong một lần dump (theo thứ tự cây UI)."""
        found = []
        for element in (tree if tree is not None else self.device.tree()).iter("node"):
            if element.get("package") != self.package:
                continue
            resource = _resource(element)
            virtual = element.get("artemis-ids", "").split()
            if "id" in target and resource != target["id"] and target["id"] not in virtual:
                continue
            if "id_prefix" in target and not (resource.startswith(target["id_prefix"])
                                              or any(i.startswith(target["id_prefix"]) for i in virtual)):
                continue
            if "label" in target:
                label = target["label"].strip()
                if "id" in target or "id_prefix" in target:
                    texts = {child.get("text", "").strip().casefold() for child in element.iter("node")}
                    if label.casefold() not in texts:
                        continue
                elif element.get("text", "").strip() != label:
                    continue
            found.append(dict(element.attrib))
        return found

    def _pick(self, target: dict, matches: list[dict]) -> dict:
        if "id_prefix" in target and len(matches) > 1:
            raise RecipeError(f"Có {len(matches)} bản ghi khớp {_describe(target)}; cần đúng một.")
        return matches[0]

    def wait(self, target: dict) -> dict:
        for _ in range(self.attempts):
            matches = self.find(target)
            if matches:
                return self._pick(target, matches)
        raise RecipeError(f"Không tìm thấy {_describe(target)}")

    def scroll_to(self, target: dict) -> dict:
        size = self.device.run("shell", "wm", "size").splitlines()[-1]
        width, height = map(int, re.search(r"(\d+)x(\d+)", size).groups())
        x = str(width // 2)
        downward = (x, str(height * 4 // 5), x, str(height // 3))
        upward = (x, str(height // 3), x, str(height * 4 // 5))
        # Cùng thuật toán với ``fixed_hunonic.Device.scroll_to``: xuống tới hết, rồi lên.
        for direction in (downward, upward):
            previous = None
            for _ in range(self.scroll_attempts):
                tree = self.device.tree()
                matches = self.find(target, tree)
                if matches:
                    return self._pick(target, matches)
                signature = tuple(el.get("text", "") for el in tree.iter("node") if el.get("package") == self.package)
                if signature == previous:
                    break
                previous = signature
                self.device.run("shell", "input", "swipe", *direction, "350")
        raise RecipeError(f"Không tìm thấy {_describe(target)} sau khi cuộn")

    def _node(self, target: dict, key: str) -> dict:
        if self._cached and self._cached[0] == key:
            return self._cached[1]
        return self.wait(target)

    # Chạy ------------------------------------------------------------------
    def run(self, recipe: dict, values: dict[str, str] | None = None) -> dict:
        validate_recipe(recipe)
        if recipe["status"] == "unsupported":
            raise RecipeError(f"Workflow chưa hỗ trợ Test ID: {recipe.get('unsupported_reason')}")
        values = dict(values or {})
        for name, spec in (recipe.get("slots") or {}).items():
            if spec.get("required") and not values.get(name):
                raise RecipeError(f"Thiếu giá trị cho tham số {{{name}}}")
            values.setdefault(name, "")
        started = time.monotonic()
        if "done_if" in recipe and self.find(self._target(recipe["done_if"], values)):
            return {"skipped": True, "steps": 0, "seconds": time.monotonic() - started}
        steps = recipe["steps"]
        for number, step in enumerate(steps, 1):
            try:
                self._step(step, values)
            except RecipeError as exc:
                raise RecipeError(f"Bước {number}/{len(steps)} ({step['op']}): {exc}") from exc
        return {"skipped": False, "steps": len(steps), "seconds": time.monotonic() - started}

    @staticmethod
    def _target(source: dict, values: dict[str, str]) -> dict:
        return {key: _fill(source[key], values) for key in TARGET_KEYS if key in source}

    def _step(self, step: dict, values: dict[str, str]) -> None:
        op = step["op"]
        target = self._target(step, values)
        key = json.dumps(target, sort_keys=True)
        device = self.device

        if op in {"wait", "assert_exists"}:
            self._cached = (key, self.wait(target))
            return
        if op == "scroll_to":
            if step.get("optional") and not self.find(target):
                self._cached = None
                return
            self._cached = (key, self.scroll_to(target))
            return
        if op == "assert_absent":
            self._cached = None
            for _ in range(self.attempts):
                if not self.find(target):
                    return
            raise RecipeError(f"{_describe(target)} vẫn còn trên màn hình")
        if op == "assert_text":
            expected = _fill(step["text"], values).strip()
            self._cached = None
            seen = ""
            for _ in range(self.attempts):
                for node in self.find(target):
                    seen = node.get("text", "").strip()
                    if (expected.casefold() in seen.casefold()) if step.get("contains") else seen == expected:
                        return
            raise RecipeError(f"{_describe(target)} không có nội dung {expected!r} (thấy {seen!r})")

        # Các thao tác làm đổi màn hình: nút đã nhớ không còn giá trị sau bước này.
        try:
            if op == "back":
                device.run("shell", "input", "keyevent", "4")
            elif op == "select_tab":
                self._select_tab(target, step)
            elif op in {"tap", "hold"}:
                if step.get("optional"):
                    matches = self.find(target)
                    if not matches:
                        return
                    node = self._pick(target, matches)
                else:
                    node = self._node(target, key)
                self._check_operable(node, strict=step.get("strict", False))
                (device.tap if op == "tap" else device.hold)(node)
            elif op == "input":
                self._input(target, step, values, key)
        finally:
            self._cached = None

    @staticmethod
    def _check_operable(node: dict, strict: bool) -> None:
        if node.get("enabled") == "false" or (
            strict and (node.get("enabled") != "true" or node.get("clickable") != "true")
        ):
            raise RecipeError("Phần tử hiện không thao tác được.")

    def _select_tab(self, target: dict, step: dict) -> None:
        if step.get("optional") and not self.find(target):
            return
        node = self.wait(target)
        if node.get("selected") == "true":
            return
        self._check_operable(node, strict=True)
        self.device.tap(node)
        for _ in range(self.attempts):
            if any(item.get("selected") == "true" for item in self.find(target)):
                return
        raise RecipeError(f"Tab {_describe(target)} chưa được chọn sau khi chạm")

    def _input(self, target: dict, step: dict, values: dict[str, str], key: str) -> None:
        text = _fill(step["text"], values)
        current = ""
        if target:
            node = self._node(target, key)
            self._check_operable(node, strict=False)
            current = node.get("text", "")
            self.device.tap(node)
        if step.get("clear") and current:
            self.device.run("shell", "input", "keyevent", "123", *["67"] * len(current))
        self.device.run("shell", "input", "text", text.replace(" ", "%s"))


# ── Kho recipe ───────────────────────────────────────────────────────────
def recipes_dir() -> Path:
    configured = os.getenv("ARTEMIS_RECIPES_DIR")
    return Path(configured) if configured else Path(__file__).resolve().parents[2] / "kb" / "recipes"


def drafts_dir() -> Path:
    return recipes_dir() / "drafts"


def _path(directory: Path, workflow: str) -> Path:
    if not _WORKFLOW_RE.match(workflow or ""):
        raise RecipeError(f"id workflow không hợp lệ: {workflow!r}")
    return directory / f"{workflow}.json"


def load_recipe(path: Path) -> dict:
    try:
        recipe = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RecipeError(f"Không đọc được recipe {path}: {exc}") from exc
    return validate_recipe(recipe)


def _load_optional(path: Path) -> dict | None:
    return load_recipe(path) if path.exists() else None


def verified_recipe(workflow: str) -> dict | None:
    """Recipe đã duyệt cho workflow, hoặc None. Recipe hỏng thì coi như không có."""
    try:
        recipe = _load_optional(_path(recipes_dir(), workflow))
    except RecipeError:
        return None
    return recipe if recipe and recipe["status"] == "verified" and recipe["workflow"] == workflow else None


def draft_recipe(workflow: str) -> dict | None:
    try:
        return _load_optional(_path(drafts_dir(), workflow))
    except RecipeError:
        return None


def verified_ids() -> set[str]:
    directory = recipes_dir()
    if not directory.is_dir():
        return set()
    return {path.stem for path in directory.glob("*.json") if verified_recipe(path.stem)}


def recipe_status(workflow: str) -> str:
    if verified_recipe(workflow):
        return "verified"
    draft = draft_recipe(workflow)
    return draft["status"] if draft else "none"


def _write(path: Path, recipe: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(recipe, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def save_draft(recipe: dict) -> Path:
    """Ghi bản nháp. Không bao giờ ghi đè recipe đã duyệt."""
    recipe = dict(recipe)
    if recipe.get("status") != "unsupported":
        recipe["status"] = "draft"
    recipe.pop("verification", None)
    validate_recipe(recipe)
    path = _path(drafts_dir(), recipe["workflow"])
    _write(path, recipe)
    return path


def record_verification(workflow: str, *, task_id: str, passed: bool, digest: str) -> dict:
    draft = draft_recipe(workflow)
    if not draft:
        raise RecipeError("Không có bản nháp để ghi kết quả chạy thử.")
    draft["verification"] = {
        "task_id": task_id, "result": "pass" if passed else "fail",
        "hash": digest, "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    _write(_path(drafts_dir(), workflow), draft)
    return draft


def approve(workflow: str) -> dict:
    """Chuyển bản nháp thành recipe đã duyệt — chỉ khi lần chạy thử gần nhất ĐẠT
    với đúng nội dung đang duyệt."""
    draft = draft_recipe(workflow)
    if not draft:
        raise RecipeError("Không có bản nháp để duyệt.")
    if draft["status"] != "draft":
        raise RecipeError("Bản nháp này đánh dấu chưa hỗ trợ, không duyệt được.")
    verification = draft.get("verification") or {}
    if verification.get("result") != "pass":
        raise RecipeError("Cần chạy thử bản nháp trên máy và ĐẠT trước khi duyệt.")
    if verification.get("hash") != recipe_hash(draft):
        raise RecipeError("Bản nháp đã đổi sau lần chạy thử. Hãy chạy thử lại.")
    approved = dict(draft, status="verified")
    _write(_path(recipes_dir(), workflow), validate_recipe(approved))
    _path(drafts_dir(), workflow).unlink()
    return approved
