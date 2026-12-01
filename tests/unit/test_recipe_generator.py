"""Sinh recipe bằng một lượt LLM: prompt gọn, đầu ra qua schema + hợp đồng Test ID, sửa tối đa một lần."""

from __future__ import annotations

import importlib
import json

gen = importlib.import_module("apps.test_console.testid_recipe_gen")
recipes = importlib.import_module("apps.test_console.testid_recipe")

WORKFLOW = {
    "id": "room.sort_rooms", "name": "Sắp xếp thứ tự phòng", "description": "Mở màn Sắp xếp phòng.",
    "preconditions": ["Đã đăng nhập"],
    "steps": [{"action": "tap", "target": "Tab Phòng", "expected_state": "Danh sách phòng", "optional": False},
              {"action": "tap", "target": "Bánh răng", "expected_state": "Màn Sắp xếp phòng", "optional": False}],
    "success_criteria": ["Màn hình Sắp xếp phòng xuất hiện"],
}
CONTRACT = "rooms-sort, room-sort-header, room-open-<id>"
GOOD = {"workflow": "room.sort_rooms", "version": 1, "status": "verified", "slots": {},
        "steps": [{"op": "select_tab", "id": "rooms-tab"}, {"op": "tap", "id": "rooms-sort"},
                  {"op": "assert_exists", "id": "room-sort-header"}]}


class Scripted:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls: list[list[dict]] = []

    def __call__(self, messages, max_tokens, timeout):
        self.calls.append(messages)
        return self.answers.pop(0), {"prompt_tokens": 700, "completion_tokens": 120}


def test_prompt_is_compact_text_only_and_examples_are_valid():
    messages = gen.build_messages(WORKFLOW, CONTRACT)
    total = sum(len(message["content"]) for message in messages)
    assert total < 4500
    assert all(isinstance(message["content"], str) for message in messages)  # không ảnh
    assert "rooms-sort" in messages[1]["content"] and "Bánh răng" in messages[1]["content"]
    for example in gen.EXAMPLES:
        assert recipes.validation_errors(example) == [], example["workflow"]


def test_valid_answer_becomes_a_draft_in_one_call():
    chat = Scripted("```json\n" + json.dumps(GOOD) + "\n```")
    result = gen.generate_recipe(WORKFLOW, CONTRACT, chat)
    assert result["ok"] and result["attempts"] == 1 and len(chat.calls) == 1
    recipe = result["recipe"]
    assert recipe["status"] == "draft" and recipe["source"] == "llm"  # model không tự "verified" được
    assert recipe["generated"]["prompt_tokens"] == 700
    assert result["usage"]["completion_tokens"] == 120


def test_invalid_answer_is_repaired_once_with_the_errors():
    bad = dict(GOOD, steps=[{"op": "tap", "id": "rooms-sort", "x": 540}, {"op": "wait", "id": "rooms-sort"}])
    chat = Scripted(json.dumps(bad), json.dumps(GOOD))
    result = gen.generate_recipe(WORKFLOW, CONTRACT, chat)
    assert result["ok"] and result["attempts"] == 2
    assert "toạ độ" in chat.calls[1][-1]["content"]
    assert result["usage"]["prompt_tokens"] == 1400


def test_coordinates_twice_means_no_recipe():
    bad = dict(GOOD, steps=[{"op": "tap", "label": "540,1200"}, {"op": "wait", "id": "rooms-sort"}])
    result = gen.generate_recipe(WORKFLOW, CONTRACT, Scripted(json.dumps(bad), json.dumps(bad)))
    assert not result["ok"] and result["recipe"] is None
    assert any("toạ độ" in error for error in result["errors"])
    assert result["raw"]


def test_ids_outside_the_contract_are_rejected():
    invented = dict(GOOD, steps=[{"op": "tap", "id": "room-gear"}, {"op": "assert_exists", "id": "room-sort-header"}])
    concrete = dict(GOOD, steps=[{"op": "tap", "id": "room-open-42"}, {"op": "assert_exists", "id": "room-sort-header"}])
    result = gen.generate_recipe(WORKFLOW, CONTRACT, Scripted(json.dumps(invented), json.dumps(concrete)))
    assert not result["ok"]
    assert any("id bản ghi cụ thể" in error for error in result["errors"])
    first = gen.contract_errors(invented, CONTRACT)
    assert first and "không có trong hợp đồng" in first[0]


def test_unsupported_is_a_valid_answer_without_steps():
    answer = {"workflow": "room.sort_rooms", "status": "unsupported", "unsupported_reason": "Cần kéo thả",
              "steps": [{"op": "tap", "id": "x"}]}
    result = gen.generate_recipe(WORKFLOW, CONTRACT, Scripted(json.dumps(answer)))
    assert result["ok"] and result["recipe"]["status"] == "unsupported"
    assert "steps" not in result["recipe"]


def test_workflow_id_is_forced_to_the_requested_one():
    chat = Scripted(json.dumps(dict(GOOD, workflow="auth.logout")))
    assert gen.generate_recipe(WORKFLOW, CONTRACT, chat)["recipe"]["workflow"] == "room.sort_rooms"
