"""Nhập danh mục loại thiết bị Hunonic từ database tài liệu của repo app.

Nguồn: ``scripts/device-docs-data/device-function-db.js`` của app-hunonic (sinh bởi
``scripts/generate-device-function-docs.js`` từ source React Native). Đầu ra là file gọn
``kb/hunonic-device-catalog.json`` được commit, để máy chỉ clone repo test (không có repo
app) vẫn tra được loại thiết bị.

    .venv/bin/python scripts/kb_import_device_catalog.py [--app-dir ../app-hunonic]

Thư mục app mặc định: ``$HUNONIC_APP_DIR`` hoặc ``app-hunonic`` cạnh repo này.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUTPUT = REPO / "kb" / "hunonic-device-catalog.json"
DB = Path("scripts/device-docs-data/device-function-db.js")


def load_db(app_dir: Path) -> dict:
    text = (app_dir / DB).read_text(encoding="utf-8")
    return json.loads(text[text.index("=") + 1:].strip().rstrip(";"))


def connectivity(groups: set[str], protocols: list[str]) -> str:
    """Cùng ý nghĩa với nhãn ``content-desc`` của nút ``device-type-*`` trên thẻ."""
    joined = " ".join(protocols).casefold()
    if "isDeviceLan" in groups or "isDeviceSwitchLan" in groups or "lan /" in joined:
        return "lan"
    if "isTypeSim" in groups:
        return "sim"
    if "isChildRfCenter" in groups or "rf 433" in joined:
        return "rf"
    if "bluetooth" in joined and "wi-fi" not in joined:
        return "ble"
    if "hồng ngoại" in joined and "wi-fi" not in joined:
        return "ir"
    return "wifi"


def roles(automation: dict) -> dict:
    """Thiết bị đóng vai trò gì trong hẹn giờ / ngữ cảnh, lưu ở đâu."""
    result: dict = {"timer": [], "manual": [], "auto_condition": [], "auto_action": [], "scheduled": []}
    for action in automation.get("timerActions") or []:
        result["timer"].append(action.get("name", ""))
    for action in automation.get("contextActions") or []:
        name, kinds, parts = action.get("name", ""), action.get("contextKinds") or [], action.get("roles") or []
        if "manual" in kinds:
            result["manual"].append(name)
        if "auto" in kinds and "condition" in parts:
            result["auto_condition"].append(name)
        if "auto" in kinds and "action" in parts:
            result["auto_action"].append(name)
        if "timer" in kinds:
            result["scheduled"].append(name)
    result = {key: sorted(set(filter(None, value))) for key, value in result.items()}
    result["storage"] = automation.get("storage") or {}
    if automation.get("notSupportedReason"):
        result["not_supported"] = automation["notSupportedReason"]
    return result


def compact(devices: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    for device in devices:
        root = device.get("rootType")
        if not root:
            continue
        groups = set(device.get("groupIds") or [])
        protocols = sorted({p.get("type", "") for p in device.get("protocols") or []} - {""})
        # Nhiều hằng ROOT_TYPE_* có thể cùng một root_type (vd `wswitch3v` = "Công tắc cảm ứng
        # wifi v3" và "SW Stair Switch"): gộp hết, tên chính lấy từ bản ghi đầy đủ nhất (có nhóm +
        # giao thức), mọi tên còn lại thành alias để tra theo từ chỉ loại.
        richness = len(groups) + len(protocols)
        entry = merged.setdefault(root, {
            "root_type": root, "const": device.get("id", ""), "name": device.get("name", ""),
            "aliases": [], "groups": [], "group_names": [], "protocols": [], "features": [],
            "automation": None, "_richness": -1,
        })
        names = {device.get("name", "")} | set(device.get("aliases") or [])
        if richness > entry["_richness"]:
            names.add(entry["name"])
            entry.update(name=device.get("name", ""), const=device.get("id", ""), _richness=richness)
        entry["aliases"] = sorted((set(entry["aliases"]) | names) - {root, entry["name"], ""})
        entry["groups"] = sorted(set(entry["groups"]) | groups)
        entry["group_names"] = sorted(set(entry["group_names"]) | set(device.get("groupNames") or []))
        entry["protocols"] = sorted(set(entry["protocols"]) | set(protocols))
        entry["features"] = sorted(set(entry["features"])
                                   | {f.get("name", "") for f in (device.get("features") or [])} - {""})[:20]
        current = roles(device.get("automation") or {})
        if entry["automation"] is None:
            entry["automation"] = current
        else:
            for key, value in current.items():
                if isinstance(value, list):
                    entry["automation"][key] = sorted(set(entry["automation"].get(key) or []) | set(value))
                elif key == "storage":
                    for scope, options in value.items():
                        merged_options = set(entry["automation"]["storage"].get(scope) or []) | set(options)
                        entry["automation"]["storage"][scope] = sorted(merged_options)
    for entry in merged.values():
        entry.pop("_richness", None)
        entry["connectivity"] = connectivity(set(entry["groups"]), entry["protocols"])
    return sorted(merged.values(), key=lambda item: item["root_type"])


def main() -> None:
    parser = argparse.ArgumentParser()
    default = os.getenv("HUNONIC_APP_DIR") or str(REPO.parent / "app-hunonic")
    parser.add_argument("--app-dir", default=default)
    args = parser.parse_args()
    data = load_db(Path(args.app_dir).expanduser())
    catalog = {
        "source": f"app-hunonic/{DB.as_posix()}",
        "generated_at": data.get("generatedAt"),
        "groups": [{"id": g["id"], "name": g.get("name", "")} for g in data.get("groups") or []],
        "devices": compact(data.get("devices") or []),
    }
    OUTPUT.write_text(json.dumps(catalog, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{OUTPUT.relative_to(REPO)}: {len(catalog['devices'])} root_type, {len(catalog['groups'])} nhóm")


if __name__ == "__main__":
    main()
