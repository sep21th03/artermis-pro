"""Console: định tuyến Test ID qua recipe, chạy thử bản nháp, duyệt, sinh recipe, nhãn nguồn chạy."""

from __future__ import annotations

import importlib
import json
from pathlib import Path

from fastapi import HTTPException
import pytest

console_server = importlib.import_module("apps.test_console.server")
CONSOLE_DIR = Path(console_server.__file__).parent

DRAFT = {"workflow": "device.rename", "version": 1, "status": "draft",
         "slots": {"device": {"required": True, "aliases": ["thiết bị"]}},
         "steps": [{"op": "tap", "id_prefix": "device-card-", "label": "{device}"},
                   {"op": "assert_exists", "id": "device-settings"}]}


class FakeProcess:
    def __init__(self, cmd, **kwargs):
        self.cmd = cmd

    def poll(self):
        return None


@pytest.fixture
def runner_env(monkeypatch, tmp_path):
    # Console chạy thật từ thư mục của nó (run.sh) nên import `fixed_hunonic` trần.
    monkeypatch.syspath_prepend(str(CONSOLE_DIR))
    monkeypatch.setattr(console_server, "LOG_DIR", tmp_path)
    monkeypatch.setattr(console_server, "TASKS_FILE", tmp_path / "tasks.json")
    monkeypatch.setattr(console_server, "BUDGET_FILE", tmp_path / "budget.json")
    monkeypatch.setattr(console_server, "budget", console_server.Budget())
    monkeypatch.setattr(console_server, "artemis_launcher", lambda: ["artemis"])
    monkeypatch.setattr(console_server, "fixed_workflow_hint", lambda goal: "")
    monkeypatch.setattr(console_server, "compile_test_program", lambda goal: None)
    monkeypatch.setattr(console_server.Runner, "_pump", lambda self, proc, task: None)
    monkeypatch.setattr(console_server.Runner, "_watchdog", lambda self, proc, task: None)
    monkeypatch.setattr(console_server.Runner, "_tail_trace", lambda self, task: None)
    monkeypatch.delenv("ARTEMIS_RECIPE_DRAFT", raising=False)
    monkeypatch.delenv("ARTEMIS_KB_TRUSTED_IDS", raising=False)
    monkeypatch.delenv("ARTEMIS_PLANNER_SLIM", raising=False)
    captured: dict = {}

    def fake_popen(cmd, **kwargs):
        captured["cmd"], captured["env"] = cmd, dict(kwargs.get("env") or {})
        return FakeProcess(cmd)

    monkeypatch.setattr(console_server.subprocess, "Popen", fake_popen)
    runner = console_server.Runner()
    monkeypatch.setattr(console_server, "runner", runner)
    return runner, captured


@pytest.fixture
def recipe_dir(tmp_path, monkeypatch):
    directory = tmp_path / "recipes"
    monkeypatch.setenv("ARTEMIS_RECIPES_DIR", str(directory))
    for shipped in (CONSOLE_DIR.parents[1] / "kb" / "recipes").glob("*.json"):
        (directory).mkdir(exist_ok=True)
        (directory / shipped.name).write_text(shipped.read_text(encoding="utf-8"), encoding="utf-8")
    return directory


def fixed(goal: str, **extra):
    return console_server.RunRequest(goal=goal, profile="fixed", package="com.iot.hunonic", serial="S1", **extra)


def test_verified_recipe_is_the_executor_and_is_labelled(runner_env, recipe_dir):
    runner, captured = runner_env
    task = runner.start(fixed("navigation.open_notifications"))
    assert captured["cmd"][-1] == "navigation.open_notifications"
    assert task.source == "recipe" and task.recipe_workflow == "navigation.open_notifications"
    assert len(task.recipe_hash) == 16
    assert "ARTEMIS_RECIPE_DRAFT" not in captured["env"]


def test_workflow_without_recipe_still_uses_python_flow(runner_env, recipe_dir):
    runner, captured = runner_env
    task = runner.start(fixed("bật Đèn bếp"))
    assert captured["cmd"][-3:] == ["device.toggle_power", "bật", "Đèn bếp"]
    assert task.source == "python" and task.recipe_workflow == ""


def test_draft_verify_runs_only_the_draft_with_its_slots(runner_env, recipe_dir):
    runner, captured = runner_env
    store = console_server.recipe_store()
    store.save_draft(DRAFT)
    result = console_server.test_id_recipe_verify(
        "device.rename", console_server.RecipeVerifyRequest(serial="S1", slots="thiết bị=Đèn bếp"))
    task = result["task"]
    assert task["source"] == "recipe-draft" and task["recipe_hash"] == store.recipe_hash(store.draft_recipe("device.rename"))
    assert captured["env"]["ARTEMIS_RECIPE_DRAFT"] == "1"
    assert captured["cmd"][-2:] == ["device.rename", "device=Đèn bếp"]
    # Bản nháp không bao giờ được dùng cho lần chạy thường.
    runner._proc = None
    with pytest.raises(RuntimeError, match="chưa có bộ thực thi"):
        runner.start(fixed("device.rename; thiết bị=Đèn bếp"))


def test_draft_verify_reports_missing_slots(runner_env, recipe_dir):
    console_server.recipe_store().save_draft(DRAFT)
    with pytest.raises(HTTPException) as error:
        console_server.test_id_recipe_verify("device.rename", console_server.RecipeVerifyRequest(serial="S1"))
    assert error.value.status_code == 409 and "Thiếu tham số device" in error.value.detail


def _finish(task, status: str, log: str) -> None:
    Path(task.log_path).write_text(log, encoding="utf-8")
    task.status = status


def test_approve_needs_a_finished_passing_draft_run(runner_env, recipe_dir):
    runner, _ = runner_env
    store = console_server.recipe_store()
    store.save_draft(DRAFT)
    with pytest.raises(HTTPException, match="Chưa có lần chạy thử"):
        console_server.test_id_recipe_approve("device.rename")

    request = console_server.RecipeVerifyRequest(serial="S1", slots="device=Đèn")
    console_server.test_id_recipe_verify("device.rename", request)
    task = runner._tasks[-1]
    with pytest.raises(HTTPException, match="Chưa có lần chạy thử"):
        console_server.test_id_recipe_approve("device.rename")  # còn đang chạy

    _finish(task, "failed", "FAIL: Bước 1/2 (tap): Không tìm thấy\n")
    with pytest.raises(HTTPException, match="ĐẠT trước khi duyệt"):
        console_server.test_id_recipe_approve("device.rename")

    runner._proc = None
    console_server.test_id_recipe_verify("device.rename", request)
    _finish(runner._tasks[-1], "success", "PASS: recipe device.rename: 2 bước đã chạy và xác minh.\n")
    approved = console_server.test_id_recipe_approve("device.rename")["recipe"]
    assert approved["status"] == "verified"
    assert store.recipe_status("device.rename") == "verified"
    view = console_server.test_id_recipe("device.rename")
    assert view["status"] == "verified" and view["draft"] is None


def test_approve_rejects_a_draft_edited_after_the_passing_run(runner_env, recipe_dir):
    runner, _ = runner_env
    store = console_server.recipe_store()
    store.save_draft(DRAFT)
    console_server.test_id_recipe_verify("device.rename", console_server.RecipeVerifyRequest(serial="S1", slots="device=Đèn"))
    _finish(runner._tasks[-1], "success", "PASS: ok\n")
    edited = json.loads(json.dumps(DRAFT))
    edited["steps"].insert(1, {"op": "back"})
    store.save_draft(edited)
    with pytest.raises(HTTPException, match="đã đổi"):
        console_server.test_id_recipe_approve("device.rename")


def test_generate_saves_a_draft_and_reports_tokens(runner_env, recipe_dir, monkeypatch):
    workflow = {"id": "device.rename", "name": "Đổi tên thiết bị", "steps": [], "success_criteria": []}
    monkeypatch.setattr(console_server, "_hunonic_workflow", lambda workflow_id: workflow)
    seen = {}

    def fake_chat(messages, *, max_tokens, timeout, low_thinking=False):
        seen["low_thinking"], seen["messages"] = low_thinking, messages
        answer = dict(DRAFT, steps=[{"op": "tap", "id_prefix": "device-card-", "label": "{device}"},
                                    {"op": "assert_exists", "id": "device-settings"}])
        return json.dumps(answer), {"prompt_tokens": 900, "completion_tokens": 150}

    monkeypatch.setattr(console_server, "console_llm_chat_usage", fake_chat)
    result = console_server.test_id_recipe_generate("device.rename")
    assert result["ok"] and result["status"] == "draft"
    assert result["usage"]["prompt_tokens"] == 900 and seen["low_thinking"] is True
    assert console_server.recipe_store().recipe_status("device.rename") == "draft"


def test_generate_refuses_to_overwrite_a_verified_recipe(runner_env, recipe_dir):
    with pytest.raises(HTTPException) as error:
        console_server.test_id_recipe_generate("navigation.open_notifications")
    assert error.value.status_code == 409


def test_prepared_prompt_with_trusted_workflow_selects_the_slim_planner(runner_env, monkeypatch):
    runner, captured = runner_env
    prepared = console_server.PreparedPrompt("Goal + KB block", ["auth.logout"])
    monkeypatch.setattr(console_server, "prepare_prompt_for_run", lambda *a, **kw: prepared)
    task = runner.start(console_server.RunRequest(goal="Test đăng xuất", profile="pro", package="com.iot.hunonic"))
    assert task.source == "pro-slim"
    assert captured["env"]["ARTEMIS_KB_TRUSTED_IDS"] == "auth.logout"
    assert json.loads(console_server.TASKS_FILE.read_text())[-1]["goal_sent"] == "Goal + KB block"


def test_slim_planner_can_be_switched_off(runner_env, monkeypatch):
    runner, _ = runner_env
    monkeypatch.setenv("ARTEMIS_PLANNER_SLIM", "0")
    monkeypatch.setattr(console_server, "prepare_prompt_for_run",
                        lambda *a, **kw: console_server.PreparedPrompt("Goal + KB", ["auth.logout"]))
    task = runner.start(console_server.RunRequest(goal="Test đăng xuất", profile="pro", package="com.iot.hunonic"))
    assert task.source == "pro"


def test_old_tasks_without_source_still_load(runner_env):
    runner, _ = runner_env
    console_server.TASKS_FILE.write_text(json.dumps([{
        "id": "abc", "goal": "x", "profile": "fixed", "package": "p", "serial": "s", "test_name": "t",
    }]))
    assert console_server.Runner()._tasks[0].source == ""
    assert console_server.SOURCE_LABELS["fixed"].endswith("0 token")


def test_free_text_is_compiled_into_a_program(runner_env, recipe_dir, monkeypatch, tmp_path):
    runner, captured = runner_env
    compiled = {"ok": True, "errors": [], "usage": {"calls": 1, "prompt_tokens": 1600, "completion_tokens": 300},
                "program": {"steps": [{"op": "switch_house", "house": "dled"}]}}
    monkeypatch.setattr(console_server, "compile_test_program", lambda goal: compiled)
    task = runner.start(fixed("chuyển sang nhà dled rồi tạo ngữ cảnh auto cho công tắc wifi"))
    assert task.source == "program" and captured["cmd"][-2] == "program"
    assert json.loads(Path(captured["cmd"][-1]).read_text())["steps"][0]["house"] == "dled"
    assert json.loads(captured["env"]["ARTEMIS_LAUNCHER_JSON"]) == ["artemis"]
    assert task.max_seconds >= 900


def test_failed_compilation_falls_back_to_the_lexical_router(runner_env, recipe_dir, monkeypatch):
    runner, captured = runner_env
    monkeypatch.setattr(console_server, "compile_test_program",
                        lambda goal: {"ok": False, "errors": ["x"], "usage": {}, "program": None})
    task = runner.start(fixed("bật Đèn bếp"))
    assert task.source == "python" and captured["cmd"][-3:] == ["device.toggle_power", "bật", "Đèn bếp"]


# ── Lịch sử chạy: token, kết luận, thống kê ──────────────────────────────
def _perf(root: Path, session: str, *calls) -> None:
    folder = root / "traces" / session
    folder.mkdir(parents=True)
    lines = [json.dumps({"event_name": "llm_call", "agent_role": role, "input_tokens": i, "output_tokens": o,
                         "cached_tokens": c}) for role, i, o, c in calls]
    lines.append(json.dumps({"event_name": "tool_call"}))
    (folder / console_server.PERF_FILENAME).write_text("\n".join(lines), encoding="utf-8")


def test_program_task_counts_compile_and_every_llm_step(runner_env, monkeypatch, tmp_path):
    runner, _ = runner_env
    monkeypatch.setattr(console_server, "ARTEMIS_DIR", tmp_path)
    s1, s2 = "11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"
    _perf(tmp_path, s1, ("planner", 4000, 300, 1000), ("operator", 9000, 200, 0))
    _perf(tmp_path, s2, ("operator", 8000, 100, 0))
    log = tmp_path / "t.log"
    log.write_text(f"🧭 Biên dịch câu lệnh: 1 lượt LLM, 1700 token vào / 50 token ra → 3 bước\n"
                   f"  │ Session started: {s1}\n  │ Session started: {s2}\n"
                   "PASS: 2 kiểm chứng ĐẠT (x) · 2 bước Test ID, 2 bước LLM.\n", encoding="utf-8")
    task = console_server.Task(id="t1", goal="g", profile="fixed", package="p", serial="s", test_name="n",
                               status="success", source="program", log_path=str(log), ended_at=1.0)
    console_server.finish_tracking(task, {"prompt_tokens": 0, "completion_tokens": 0}, quick=True)
    assert task.sessions == [s1, s2]
    assert (task.prompt_tokens, task.completion_tokens, task.llm_calls) == (22700, 650, 4)
    assert task.cached_tokens == 1000 and task.tokens_by_role["operator"]["calls"] == 2
    assert task.tokens_by_role["compile"]["prompt"] == 1700
    assert task.verdict == "pass" and task.cost_estimated and task.cost_vnd > 0


def test_proxy_counts_are_used_when_there_is_no_perf(runner_env, monkeypatch, tmp_path):
    monkeypatch.setattr(console_server, "ARTEMIS_DIR", tmp_path)
    log = tmp_path / "t.log"
    log.write_text("", encoding="utf-8")
    task = console_server.Task(id="t2", goal="g", profile="flash", package="p", serial="s", test_name="n",
                               status="stopped", log_path=str(log), cost_vnd=12.0, ended_at=1.0)
    console_server.finish_tracking(task, {"prompt_tokens": 5000, "completion_tokens": 400, "requests": 3}, quick=True)
    assert (task.prompt_tokens, task.completion_tokens, task.llm_calls) == (5000, 400, 3)
    assert task.verdict == "stopped" and not task.cost_estimated and task.cost_vnd == 12.0


def test_history_api_backfills_and_aggregates(runner_env, monkeypatch, tmp_path):
    runner, _ = runner_env
    monkeypatch.setattr(console_server, "ARTEMIS_DIR", tmp_path)
    log = tmp_path / "x.log"
    log.write_text("PASS: recipe a: 2 bước\n", encoding="utf-8")
    import time as _time
    runner._tasks = [console_server.Task(id="a", goal="g", profile="fixed", package="p", serial="s", test_name="n",
                                         status="success", source="recipe", log_path=str(log),
                                         started_at=_time.time() - 60, ended_at=_time.time())]
    items = console_server.tasks(limit=10)
    assert items[0]["verdict"] == "pass" and items[0]["metrics_done"]
    assert items[0]["source_label"].startswith("Recipe Test ID")
    day = console_server.task_stats(days=1)["days"][0]
    assert day["tasks"] == 1 and day["pass"] == 1 and day["zero_token_tasks"] == 1
