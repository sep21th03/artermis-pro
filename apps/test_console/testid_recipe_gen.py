"""Sinh bản nháp recipe Test ID từ workflow KB — **một** lượt LLM cho mỗi workflow.

Đầu vào chỉ là văn bản đã có sẵn: các bước + tiêu chí thành công của workflow KB và hợp
đồng Test ID (``SELECTORS``).  Không gửi ảnh, không gửi cây UI, prompt khoảng 2k ký tự.
Đầu ra phải qua schema của ``testid_recipe`` và hợp đồng Test ID; sai thì cho model sửa
đúng một lần.  Kết quả luôn là **bản nháp**: chỉ thành recipe dùng được sau khi chạy thử
ĐẠT trên máy và có người duyệt.
"""

from __future__ import annotations

import json
import re
import time
from typing import Callable

try:
    import testid_recipe as recipes
except ImportError:  # import theo package (test, server chạy từ repo root)
    from apps.test_console import testid_recipe as recipes

#: ``(messages, max_tokens, timeout) -> (text, usage)``
Chat = Callable[[list[dict], int, float], tuple[str, dict]]

#: Tab dưới luôn có trên mọi màn chính; workflow nào cũng được dùng để đi từ đầu.
BASE_IDS = ("home-tab", "rooms-tab", "scenes-tab", "home-menu-tab")

SYSTEM_PROMPT = """Bạn chuyển một workflow KB của app Android Hunonic thành recipe Test ID dạng JSON. Recipe chạy bằng interpreter tất định: không LLM, không ảnh, chỉ đọc cây UI (resource-id = Test ID).

DSL — mỗi bước là {"op": ..., <target>, ...}:
- target: {"id": "<Test ID>"} | {"label": "<chữ hiển thị chính xác>"} | {"id_prefix": "<tiền tố>", "label": "{slot}"} (Test ID dạng <id>/<index>: chọn bản ghi theo tên hiển thị).
- select_tab(target): chọn tab dưới và xác minh selected. tap(target, strict?, optional?). hold(target): nhấn giữ. wait(target). scroll_to(target, optional?): cuộn dọc tới khi thấy. input(target?, text, clear?). back. assert_exists(target). assert_text(target, text, contains?). assert_absent(target).
- optional: true = bỏ qua nếu không có (bước KB optional, popup).
- Tham số: "slots": {"device": {"required": true, "aliases": ["thiết bị"]}}; dùng "{device}" trong label/text. Không bịa giá trị cụ thể.
- "done_if": target — nếu đích đã hiển thị lúc bắt đầu thì ĐẠT luôn.

Luật:
1. Chỉ dùng Test ID trong hợp đồng. Không toạ độ, không giá trị số.
2. Bước cuối phải kiểm chứng tiêu chí thành công (assert_* hoặc select_tab).
3. Nếu một bước bắt buộc cần Test ID không có trong hợp đồng, cần kéo thả/vuốt ngang, hoặc cần dữ liệu không suy ra được, trả {"workflow": "<id>", "version": 1, "status": "unsupported", "unsupported_reason": "<lý do ngắn>"}.
4. Chỉ trả về một object JSON, không giải thích, không markdown."""

EXAMPLES = [
    {"workflow": "navigation.open_notifications", "version": 1, "status": "draft", "slots": {},
     "done_if": {"id": "notifications-header"},
     "steps": [{"op": "select_tab", "id": "home-menu-tab"},
               {"op": "scroll_to", "id": "menu-notifications"},
               {"op": "tap", "id": "menu-notifications", "strict": True},
               {"op": "assert_exists", "id": "notifications-header"}]},
    # Minh hoạ cú pháp slot + id_prefix; Test ID ở đây là giả định, không có trong app.
    {"workflow": "example.rename_record", "version": 1, "status": "draft",
     "slots": {"record": {"required": True, "aliases": ["bản ghi"]}, "name": {"required": True, "aliases": ["tên mới"]}},
     "steps": [{"op": "select_tab", "id": "rooms-tab"},
               {"op": "tap", "id": "popup-close", "optional": True},
               {"op": "scroll_to", "id_prefix": "record-card-", "label": "{record}"},
               {"op": "tap", "id_prefix": "record-card-", "label": "{record}"},
               {"op": "input", "id": "record-name", "text": "{name}", "clear": True},
               {"op": "tap", "id": "record-save", "strict": True},
               {"op": "assert_exists", "id_prefix": "record-card-", "label": "{name}"}]},
]


def workflow_brief(workflow) -> dict:
    """Phần của workflow KB đưa vào prompt (chấp nhận model pydantic hoặc dict)."""
    data = workflow.model_dump() if hasattr(workflow, "model_dump") else dict(workflow)
    steps = [
        {key: step.get(key) for key in ("action", "target", "expected_state", "value", "optional") if step.get(key)}
        for step in data.get("steps") or []
    ]
    return {
        "id": data["id"], "name": data.get("name", ""), "description": data.get("description", ""),
        "preconditions": data.get("preconditions") or [], "steps": steps,
        "success_criteria": data.get("success_criteria") or [],
    }


def build_messages(workflow, contract: str) -> list[dict]:
    brief = workflow_brief(workflow)
    user = (
        "Workflow KB:\n" + json.dumps(brief, ensure_ascii=False)
        + f"\n\nHợp đồng Test ID của workflow: {contract or '(trống)'}"
        + f"\nTab dưới luôn dùng được: {', '.join(BASE_IDS)}"
        + "\n\nVí dụ recipe:\n" + "\n".join(json.dumps(example, ensure_ascii=False) for example in EXAMPLES)
        + f"\n\nTrả recipe JSON cho workflow {brief['id']}."
    )
    return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": user}]


def _contract(contract: str) -> tuple[set[str], set[str]]:
    exact, prefixes = set(BASE_IDS), set()
    for part in (piece.strip() for piece in (contract or "").split(",")):
        if not part:
            continue
        if "<" in part:
            prefixes.add(part.split("<", 1)[0])
        else:
            exact.add(part)
    return exact, prefixes


def contract_errors(recipe: dict, contract: str) -> list[str]:
    """Test ID trong recipe phải nằm trong hợp đồng của workflow."""
    exact, prefixes = _contract(contract)
    errors = []
    targets = [("done_if", recipe["done_if"])] if isinstance(recipe.get("done_if"), dict) else []
    targets += [(f"bước {number}", step) for number, step in enumerate(recipe.get("steps") or [], 1)
                if isinstance(step, dict)]
    for where, target in targets:
        if "id" in target and target["id"] not in exact:
            if any(target["id"].startswith(prefix) for prefix in prefixes):
                errors.append(f"{where}: {target['id']!r} là id bản ghi cụ thể; dùng id_prefix + label")
            else:
                errors.append(f"{where}: Test ID {target['id']!r} không có trong hợp đồng")
        if "id_prefix" in target and target["id_prefix"] not in prefixes:
            errors.append(f"{where}: id_prefix {target['id_prefix']!r} không có trong hợp đồng")
    return errors


def parse_recipe(text: str, workflow_id: str) -> tuple[dict | None, list[str]]:
    """JSON từ câu trả lời của model -> (recipe đã chuẩn hoá, lỗi)."""
    cleaned = re.sub(r"^```(?:json)?|```$", "", (text or "").strip(), flags=re.MULTILINE).strip()
    start, end = cleaned.find("{"), cleaned.rfind("}")
    if start < 0 or end <= start:
        return None, ["câu trả lời không chứa object JSON"]
    try:
        data = json.loads(cleaned[start:end + 1])
    except ValueError as exc:
        return None, [f"JSON không hợp lệ: {exc}"]
    if not isinstance(data, dict):
        return None, ["JSON phải là object"]
    data["workflow"] = workflow_id
    data["version"] = recipes.SCHEMA_VERSION
    data["source"] = "llm"
    if data.get("status") != "unsupported":
        data["status"] = "draft"
        data.pop("unsupported_reason", None)
    else:
        data.pop("steps", None)
    data.setdefault("slots", {})
    for key in ("verification", "generated"):
        data.pop(key, None)
    return data, recipes.validation_errors(data)


def generate_recipe(workflow, contract: str, chat: Chat, *, max_tokens: int = 2048,
                    timeout: float = 60.0) -> dict:
    """Một lượt sinh (+ tối đa một lượt sửa). Không ghi file — người gọi quyết định.

    Trả ``{"ok", "recipe", "errors", "attempts", "usage", "raw"}``.
    """
    workflow_id = workflow_brief(workflow)["id"]
    messages = build_messages(workflow, contract)
    usage = {"prompt_tokens": 0, "completion_tokens": 0, "prompt_chars": sum(len(m["content"]) for m in messages)}
    started = time.monotonic()
    text, errors, recipe = "", [], None
    for attempt in (1, 2):
        text, call_usage = chat(messages, max_tokens, timeout)
        for key in ("prompt_tokens", "completion_tokens"):
            usage[key] += int((call_usage or {}).get(key) or 0)
        recipe, errors = parse_recipe(text, workflow_id)
        if recipe is not None and not errors and recipe["status"] != "unsupported":
            errors = contract_errors(recipe, contract)
        if not errors:
            break
        if attempt == 1:
            messages = messages + [
                {"role": "assistant", "content": text},
                {"role": "user", "content": "Recipe chưa hợp lệ:\n- " + "\n- ".join(errors)
                 + "\nSửa và trả lại đúng một object JSON đầy đủ."},
            ]
    usage["seconds"] = round(time.monotonic() - started, 2)
    ok = not errors and recipe is not None
    if ok:
        recipe["generated"] = {
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "attempts": attempt,
            "prompt_tokens": usage["prompt_tokens"], "completion_tokens": usage["completion_tokens"],
        }
    return {"ok": ok, "recipe": recipe if ok else None, "errors": errors, "attempts": attempt,
            "usage": usage, "raw": "" if ok else (text or "")[:2000]}
