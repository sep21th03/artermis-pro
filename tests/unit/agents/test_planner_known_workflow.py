"""Planner rút gọn (``known_workflow``) cho workflow KB đã xác nhận.

Hai cam kết: (1) không có workflow xác nhận thì prompt Planner **y hệt** trước đây;
(2) có workflow xác nhận thì bỏ các khối suy luận mở (thinking_process, examples_initial,
tạo scratchpad) — phần prompt đắt nhất mà workflow đã biết không cần.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

from jinja2 import Template
import pytest

from artemis.agents.planner.planner import build_planner_system_blocks, select_planner_mode
from artemis.knowledge import integration
from artemis.utils.plan_grammar import render_plan_grammar_spec

PLANNER_JSON = Path(__file__).resolve().parents[3] / "artemis/agents/planner/planner.json"


def _prompts() -> dict:
    return json.loads(PLANNER_JSON.read_text(encoding="utf-8"))


def _render(mode: str, checks: bool, knowledge: bool) -> str:
    data = _prompts()
    blocks = build_planner_system_blocks(data, mode, checks, include_knowledge=knowledge)
    return Template("\n\n".join(data["blocks"][block] for block in blocks)).render(
        plan_grammar=render_plan_grammar_spec(midway=False, final=checks), midway_checks=False, final_check=checks,
    )


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    monkeypatch.delenv("ARTEMIS_PLANNER_SLIM", raising=False)
    monkeypatch.delenv(integration.TRUSTED_IDS_ENV, raising=False)


def ctx_with(meta: dict | None):
    ctx = SimpleNamespace()
    if meta is not None:
        setattr(ctx, integration.KNOWLEDGE_META_ATTR, meta)
    return ctx


def test_without_a_confirmed_workflow_the_full_planner_is_used():
    assert select_planner_mode(ctx_with(None)) == "initial_plan"
    assert select_planner_mode(ctx_with({"workflow_ids": ["auth.logout"], "trusted_ids": []})) == "initial_plan"


def test_a_confirmed_workflow_selects_the_slim_planner(monkeypatch):
    ctx = ctx_with({"trusted_ids": ["auth.logout"]})
    assert select_planner_mode(ctx) == "known_workflow"
    monkeypatch.setenv("ARTEMIS_PLANNER_SLIM", "0")
    assert select_planner_mode(ctx) == "initial_plan"


# Băm của prompt initial_plan trước khi thêm chế độ rút gọn (đo trên planner.json ở HEAD 69a1973).
@pytest.mark.parametrize(
    ("checks", "knowledge", "digest"),
    [(False, False, "c508ee7a1e3759ae"), (False, True, "f40ba86bfa525cc7"),
     (True, False, "736cd8cefc83306a"), (True, True, "2e50b6ce85d85042")],
)
def test_full_planner_prompt_is_byte_identical_to_before(checks, knowledge, digest):
    assert hashlib.sha256(_render("initial_plan", checks, knowledge).encode()).hexdigest()[:16] == digest


def test_slim_mode_drops_the_open_ended_reasoning_blocks():
    blocks = build_planner_system_blocks(_prompts(), "known_workflow", True, include_knowledge=True)
    for heavy in ("thinking_process", "examples_initial", "output_protocol_initial", "knowledge_guidance"):
        assert heavy not in blocks
    assert "check_generation" in blocks and "check_audit" not in blocks
    assert blocks[0] == "role"


def test_slim_prompt_is_at_most_40_percent_of_the_full_one():
    full, slim = _render("initial_plan", True, True), _render("known_workflow", True, True)
    assert len(slim) <= 0.4 * len(full), (len(slim), len(full))
    assert "save_note(key='task_plan'" in slim
    assert "{{" not in slim and "- [ ]" in slim


def test_slim_mode_keeps_the_same_human_message():
    modes = _prompts()["modes"]
    assert modes["known_workflow"]["human"] == modes["initial_plan"]["human"]


def test_presupplied_prompt_carries_trusted_ids_from_the_console(monkeypatch):
    monkeypatch.setenv(integration.PRESUPPLIED_ENV, "1")
    monkeypatch.setenv(integration.TRUSTED_IDS_ENV, "auth.logout, home.switch_house")
    knowledge = integration.retrieve_for_run("goal + KB")
    assert knowledge.trusted_ids == ["auth.logout", "home.switch_house"]
    assert not knowledge.injected  # khối kiến thức đã nằm trong goal, không chèn thêm


def test_presupplied_without_ids_stays_empty(monkeypatch):
    monkeypatch.setenv(integration.PRESUPPLIED_ENV, "1")
    knowledge = integration.retrieve_for_run("goal")
    assert knowledge.trusted_ids == [] and knowledge.workflow_ids == []
