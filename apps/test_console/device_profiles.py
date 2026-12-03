"""Hồ sơ từng root_type, dựng bằng cách chạy mã JS của app (tools/hunonic_sim/profiles.js).

    node tools/hunonic_sim/profiles.js > kb/hunonic-device-profiles.json   # tạo lại khi app đổi
    .venv/bin/python apps/test_console/device_profiles.py                   # in bảng hỗ trợ

Dùng để biết *trước khi chạm máy*:
  - form hẹn giờ của loại này có ô Hành động dạng action sheet không, có những lựa chọn nào,
    lựa chọn nào có testID (alarm-action-on/off) và lựa chọn nào phải chọn theo nhãn;
  - app gửi lệnh bật/tắt dạng gì (họ định dạng MQTT/LAN) → bộ giải mã oracle;
  - trong màn chọn thiết bị của ngữ cảnh, chạm bao nhiêu lần để ra trạng thái mong muốn, hay
    loại đó mở màn/sheet riêng.
"""
from __future__ import annotations

from collections import defaultdict
from functools import lru_cache
import json
from pathlib import Path

PATH = Path(__file__).resolve().parents[2] / "kb" / "hunonic-device-profiles.json"
#: Quan sát trên máy thật, ghi đè mô phỏng (vd DALI mở bottom sheet mà mô phỏng không thấy).
OBSERVED = PATH.with_name("hunonic-device-observed.json")
CANCEL = {"huỷ", "hủy"}


@lru_cache(maxsize=1)
def load() -> dict[str, dict]:
    try:
        profiles = json.loads(PATH.read_text(encoding="utf-8"))["profiles"]
    except (OSError, ValueError, KeyError):
        return {}
    try:
        observed = json.loads(OBSERVED.read_text(encoding="utf-8"))["profiles"]
    except (OSError, ValueError, KeyError):
        observed = {}
    for root, extra in observed.items():
        profiles.setdefault(root, {}).setdefault("observed", {}).update(extra)
    return profiles


def profile(root_type: str) -> dict:
    return load().get(root_type or "", {})


def timer_options(root_type: str) -> list[str]:
    timer = profile(root_type).get("timer") or {}
    return [o["text"] for o in timer.get("options") or [] if o["text"].casefold() not in CANCEL]


def timer_support(root_type: str, action: str) -> tuple[str, str]:
    """("testid"|"label"|"llm"|"none", lý do) cho việc tạo hẹn giờ ``action`` bằng bộ thực thi.

    testid: lựa chọn có testID của app (alarm-action-on/off); label: chọn trong action sheet theo
    nhãn (APK không testID vẫn chạy); llm: form khác (thanh trượt, remote, chọn đầu ra…);
    none: không biết loại này.
    """
    timer = profile(root_type).get("timer")
    if not timer:
        return "none", "chưa có hồ sơ cho root_type này"
    if timer.get("outputs"):
        return "llm", "form có mục Chọn đầu ra (bộ đa năng) chưa có bộ thực thi"
    if timer["form"] != "action_sheet":
        return "llm", f"form hẹn giờ dạng {timer['form']}"
    wanted = action.casefold()
    for option in timer.get("options") or []:
        if option["text"].casefold() == wanted:
            return ("testid", "") if option.get("testID") else ("label", "")
    choices = ", ".join(timer_options(root_type)) or "app dựng theo cấu hình từng thiết bị"
    return "llm", f"không có hành động '{action}' (có: {choices})"


def control_family(row: dict, root_type: str) -> str:
    payload = next((p for key in ("on", "off") for p in row.get(key) or [] if isinstance(p, dict)), None)
    if payload is None:
        return ""
    if row.get("transport") == "lan":
        return f"lan-{payload.get('gateway')}"
    if "actions" in payload:
        return "mqtt-actions"
    return "mqtt-action" if root_type in payload else "mqtt-khác"


def control_families() -> dict[str, list[str]]:
    families: dict[str, list[str]] = defaultdict(list)
    for root, data in sorted(load().items()):
        names = {control_family(row, root) for row in data.get("control") or []} - {""}
        for name in names:
            families[name].append(root)
    return dict(families)


def scene_cycle(root_type: str, mode: str) -> dict:
    """{"labels": [nhãn sau mỗi lần chạm…]} hoặc {"opens": tên sheet/màn} theo mô phỏng."""
    data = (profile(root_type).get("scene") or {}).get(mode) or {}
    if "error" in data or not data.get("steps"):
        return {"error": data.get("error", "chưa mô phỏng")}
    labels = []
    for step in data["steps"]:
        if step.get("opened"):
            return {"opens": step["opened"][0], "labels": labels}
        if step["label"] in labels:
            break
        labels.append(step["label"])
    return {"labels": labels, **({"warning": data["warning"]} if data.get("warning") else {})}


def scene_plan(root_type: str, mode: str, state: str) -> dict:
    """Số lần chạm thiết bị trong màn chọn để có nhãn ``state`` (bắt đầu từ Không chọn)."""
    sheet = (profile(root_type).get("observed") or {}).get("scene_sheet")
    if sheet:
        return {"taps": 1, "kind": "sheet", "options": sheet.get("options", []),
                "reason": f"chạm mở sheet '{sheet.get('title', '')}' (quan sát trên máy)"}
    cycle = scene_cycle(root_type, mode)
    if "opens" in cycle:
        screen = str(cycle["opens"]).startswith("màn ")
        return {"taps": 0 if screen else 1, "kind": "screen" if screen else "sheet",
                "reason": f"chạm mở {'màn' if screen else 'sheet'} riêng ({cycle['opens']})"}
    labels = cycle.get("labels") or []
    wanted = state.casefold()
    for index, label in enumerate(labels):
        if label.casefold() == wanted:
            return {"taps": index + 1, "kind": "cycle", "labels": labels}
    if labels == ["Không chọn"]:
        # Chạm mà nhãn không đổi: app mở sheet/hộp thoại mà mô phỏng không bắt được (như DALI).
        return {"taps": 1, "kind": "sheet", "reason": "nhãn không đổi khi chạm: có thể mở sheet riêng"}
    return {"taps": 0, "kind": "missing", "reason": cycle.get("error") or cycle.get("warning")
            or f"vòng nhãn không có '{state}' ({' → '.join(labels) or 'không đổi'})"}


def coverage() -> list[dict]:
    rows = []
    for root, data in sorted(load().items()):
        on_mode, on_reason = timer_support(root, "bật")
        rows.append({
            "root_type": root, "const": data.get("const", ""),
            "timer": on_mode, "timer_reason": on_reason, "timer_options": timer_options(root),
            "control": sorted({control_family(r, root) for r in data.get("control") or []} - {""}),
            **{mode: scene_plan(root, mode, "bật") for mode in ("auto_condition", "auto_action", "manual_action")},
        })
    return rows


def markdown() -> str:
    rows = coverage()
    labels = {"testid": "Test ID", "label": "theo nhãn", "llm": "LLM", "none": "—"}

    def scene(plan):
        if plan.get("kind") == "cycle":
            return f"{plan['taps']} chạm"
        return f"{plan.get('kind', '')}: {plan.get('reason', '')[:60]}"

    lines = ["# Hỗ trợ theo root_type (mô phỏng từ mã app)", "",
             "Tạo bằng `node tools/hunonic_sim/profiles.js > kb/hunonic-device-profiles.json` rồi "
             "`.venv/bin/python apps/test_console/device_profiles.py --markdown > kb/hunonic-device-coverage.md`.",
             "Không chạy trên máy: mỗi dòng là kết quả chạy chính hàm JS của app và kiểm bằng "
             "`tests/unit/test_device_profiles_sim.py`.", "",
             "| root_type | Hẹn giờ bật | Lựa chọn hẹn giờ | Lệnh bật/tắt | ĐK tự động: bật | HĐ tự động: bật |",
             "|---|---|---|---|---|---|"]
    for row in rows:
        timer = labels[row["timer"]] + (f" ({row['timer_reason'][:50]})" if row["timer_reason"] else "")
        lines.append(f"| `{row['root_type']}` | {timer} | {', '.join(row['timer_options'][:5])} | "
                     f"{', '.join(row['control']) or '—'} | {scene(row['auto_condition'])} | {scene(row['auto_action'])} |")
    return "\n".join(lines) + "\n"


def main() -> None:
    import sys

    if "--markdown" in sys.argv:
        print(markdown(), end="")
        return
    rows = coverage()
    print(f"{'root_type':18s} {'hẹn giờ bật':12s} {'lệnh bật/tắt':14s} {'ĐK tự động':10s} {'HĐ tự động':10s} {'HĐ khi ấn':10s}  ghi chú")
    for row in rows:
        def scene(mode):
            plan = row[mode]
            return {"cycle": f"{plan['taps']} chạm", "sheet": "sheet"}.get(plan.get("kind"), "riêng")
        note = row["timer_reason"] or ", ".join(row["timer_options"][:4])
        print(f"{row['root_type']:18s} {row['timer']:12s} {','.join(row['control']) or '-':14s} "
              f"{scene('auto_condition'):10s} {scene('auto_action'):10s} {scene('manual_action'):10s}  {note[:70]}")
    count = lambda key, value: sum(1 for r in rows if r[key] == value)  # noqa: E731
    print(f"\n{len(rows)} root_type · hẹn giờ: testid {count('timer', 'testid')}, nhãn {count('timer', 'label')}, "
          f"LLM {count('timer', 'llm')} · có lệnh bật/tắt giải mã được: {sum(1 for r in rows if r['control'])}")


if __name__ == "__main__":
    main()
