"""Sinh bảng định vị "testID ảo" từ source app Hunonic, cho APK **không** có testID.

Mỗi ``testID="..."`` trong source được đổi thành cách nhận ra cùng phần tử trên một APK
build không có testID: chữ hiển thị (``translate("key")`` → ``vi.json``, chữ cố định) hoặc
ký tự icon font (tên icon → bảng glyph của react-native-vector-icons). Khi chạy, bộ test gắn
lại ``resource-id`` ảo cho đúng nút đó (xem ``apps/test_console/virtual_ids.py``), nên mọi
flow viết theo testID chạy được trên cả hai loại APK, cùng tốc độ, 0 token.

    .venv/bin/python scripts/kb_extract_locators.py [--app-dir ../app-hunonic] [--ref HEAD]

``--ref``: commit/nhánh/tag của app khớp với APK cần test (mặc định: thư mục làm việc).
Đầu ra: ``kb/locators/hunonic-<versionName>.json`` + báo cáo độ phủ.
"""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess

REPO = Path(__file__).resolve().parents[1]
OUT_DIR = REPO / "kb" / "locators"

_LITERAL_ID = re.compile(r"""\b(?:testID|[A-Za-z]+TestID)\s*[=:]\s*(?:\{\s*)?(["'])([a-z][a-z0-9-]*)\1""")
_DYNAMIC_ID = re.compile(r"testID=\{[^`}]*`([a-z][a-z0-9-]*-)\$\{")
_TRANSLATE = re.compile(r"""\btranslate\(\s*(["'])([\w.]+)\1""")
_TEXT_PROP = re.compile(r"""\b(?:text|title|label|placeholder)\s*=\s*(?:\{\s*)?(["'])([^"'{}]{1,60})\1""")
_ICON_PROP = re.compile(r"""\b(?:icon|name|iconName|rightIcon|leftIcon)\s*=\s*(?:\{\s*)?(["'])([a-z0-9-]+)\1""")
_TAG_OPEN = re.compile(r"<([A-Z][\w.]*)\b")


class Source:
    """Đọc file của app ở thư mục làm việc hoặc ở một git ref."""

    def __init__(self, app_dir: Path, ref: str | None):
        self.app_dir, self.ref = app_dir, ref

    def files(self) -> list[str]:
        if self.ref:
            out = self._git("ls-tree", "-r", "--name-only", self.ref, "--", "src")
            return [f for f in out.splitlines() if f.endswith((".js", ".jsx", ".ts", ".tsx"))]
        return [str(p.relative_to(self.app_dir)) for p in (self.app_dir / "src").rglob("*")
                if p.suffix in {".js", ".jsx", ".ts", ".tsx"}]

    def read(self, path: str) -> str:
        if self.ref:
            return self._git("show", f"{self.ref}:{path}")
        return (self.app_dir / path).read_text(encoding="utf-8", errors="replace")

    def _git(self, *args: str) -> str:
        return subprocess.check_output(["git", "-C", str(self.app_dir), *args], text=True, errors="replace")


def nested(table: dict, key: str):
    value = table
    for part in key.split("."):
        if not isinstance(value, dict) or part not in value:
            return table.get(key) if isinstance(table.get(key), str) else None
        value = value[part]
    return value if isinstance(value, str) else None


def element_extent(text: str, position: int) -> tuple[int, int, str, str]:
    """Phần tử JSX chứa vị trí ``position``: (đầu, cuối, tên tag, phần props)."""
    start = None
    for match in _TAG_OPEN.finditer(text, max(0, position - 3000), position):
        start = match
    if start is None:
        return position, position, "", ""
    tag = start.group(1)
    # Hết thẻ mở: dấu ">" đầu tiên không nằm trong {...}.
    depth, index = 0, start.end()
    while index < len(text):
        char = text[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        elif char == ">" and depth == 0:
            break
        index += 1
    props = text[start.start():index + 1]
    if props.endswith("/>"):
        return start.start(), index + 1, tag, props
    # Thẻ có con: tìm thẻ đóng cùng tên (đếm lồng nhau), giới hạn 6000 ký tự.
    level, cursor = 1, index + 1
    pattern = re.compile(rf"<(/?){re.escape(tag)}\b[^>]*?(/?)>", re.S)
    for match in pattern.finditer(text, cursor, min(len(text), cursor + 6000)):
        if match.group(1):
            level -= 1
        elif not match.group(2):
            level += 1
        if level == 0:
            return start.start(), match.end(), tag, props
    return start.start(), min(len(text), cursor + 1500), tag, props


def enclosing_object(text: str, position: int) -> str:
    """Object literal ``{...}`` bao quanh ``position``."""
    depth, start = 0, position
    while start > 0:
        start -= 1
        if text[start] == "}":
            depth += 1
        elif text[start] == "{":
            if depth == 0:
                break
            depth -= 1
    depth, end = 0, start
    while end < len(text):
        if text[end] == "{":
            depth += 1
        elif text[end] == "}":
            depth -= 1
            if depth == 0:
                break
        end += 1
    return text[start:end + 1]


def add_texts(entry: dict, chunk: str, vi: dict) -> bool:
    added = False
    for key_match in _TRANSLATE.finditer(chunk):
        key = key_match.group(2)
        value = nested(vi, key)
        if value and value.strip() and value.strip() not in entry["texts"]:
            entry["texts"].append(value.strip())
            entry.setdefault("keys", {})[value.strip()] = key
            added = True
    for literal in _TEXT_PROP.finditer(chunk):
        value = literal.group(2).strip()
        if value and value not in entry["texts"] and not value.startswith(("http", "#")):
            entry["texts"].append(value)
            added = True
    return added


def glyph_tables(app_dir: Path) -> dict[str, dict[str, int]]:
    tables = {}
    root = app_dir / "node_modules" / "react-native-vector-icons" / "glyphmaps"
    for name in ("MaterialCommunityIcons", "Ionicons", "MaterialIcons", "FontAwesome", "AntDesign", "Feather"):
        try:
            tables[name] = json.loads((root / f"{name}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return tables


def glyph(icon: str, context: str, tables: dict) -> str | None:
    """Ký tự icon font. Chọn bộ font theo tên component/thuộc tính quanh icon."""
    order = ["MaterialCommunityIcons", "Ionicons", "MaterialIcons", "FontAwesome", "AntDesign", "Feather"]
    if re.search(r"\bionIcon\b|\bisIonIcon\b|Ionicons", context):
        order.insert(0, "Ionicons")
    for name in order:
        code = tables.get(name, {}).get(icon)
        if isinstance(code, int):
            return chr(code)
    return None


def tab_icons(source: Source, tables: dict) -> dict[str, str]:
    """``tabBarTestID`` → glyph của tab, theo ``getIconTab`` trong HomeTabBar."""
    try:
        tabs = source.read("src/Components/HomeTab/HomeTabs.js")
        bar = source.read("src/Components/HomeTab/TabbarCustom/HomeTabBar.js")
    except (OSError, KeyError, subprocess.CalledProcessError):
        return {}
    route_to_id = {m.group(1): m.group(2) for m in re.finditer(
        r"name=\{(KEY_NAME_\w+)\}[^>]*?tabBarTestID:\s*'([a-z0-9-]+)'", tabs)}
    result = {}
    for match in re.finditer(r"case (KEY_NAME_\w+):\s*return createTab\(focused,\s*([^,]+),\s*(true|false)", bar):
        route, icon, ion = match.groups()
        name = re.findall(r"'([a-z0-9-]+)'", icon)
        if route in route_to_id and name:
            # Biểu thức điều kiện (motel ? a : b): nhánh thường là nhánh sau dấu ':'.
            chosen = name[-1] if "?" in icon else name[0]
            char = glyph(chosen, "Ionicons" if ion == "true" else "", tables)
            if char:
                result[route_to_id[route]] = char
    return result


def analyse(source: Source, vi: dict, tables: dict) -> dict:
    entries: dict[str, dict] = {}
    dynamic: dict[str, dict] = {}
    tabs = tab_icons(source, tables)
    for path in source.files():
        text = source.read(path)
        if "TestID" not in text and "testID" not in text:
            continue
        for match in _DYNAMIC_ID.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            dynamic.setdefault(match.group(1), {"prefix": match.group(1), "file": path, "line": line})
        for match in _LITERAL_ID.finditer(text):
            test_id = match.group(2)
            line = text.count("\n", 0, match.start()) + 1
            entry = entries.setdefault(test_id, {"id": test_id, "sources": [], "texts": [], "glyphs": [],
                                                 "pressable": False})
            entry["sources"].append(f"{path}:{line}")
            if test_id in tabs:
                entry["glyphs"].append(tabs[test_id])
                entry["pressable"] = True
                continue
            if re.match(r"\s*testID\s*:", match.group(0)):
                # Object literal ({text: translate(...), testID: '...'}): mô tả nằm trong chính object.
                obj = enclosing_object(text, match.start())
                entry["pressable"] = True
                entry["exact"] = True
                add_texts(entry, obj, vi)
                continue
            start, end, tag, props = element_extent(text, match.start())
            via_prop = not match.group(0).lstrip().startswith("testID")
            entry["pressable"] |= bool(re.search(r"\bon(?:Press|LongPress)\b", props)) or via_prop
            entry["tag"] = tag
            if via_prop:
                # testID chuyển xuống một nút con của component (vd deleteTestID của header):
                # chữ của component là tiêu đề, không phải nút đó. Chỉ tin icon khai báo ngay
                # ở props, và để lớp học-từ-LLM lo phần còn lại.
                entry["via_prop"] = match.group(0).split("=")[0].split(":")[0].strip()
                for icon in _ICON_PROP.finditer(props):
                    char = glyph(icon.group(2), props, tables)
                    if char and char not in entry["glyphs"]:
                        entry["glyphs"].append(char)
                continue
            # Chữ khai báo ngay trên props của phần tử là chính xác nhất; không có thì lấy
            # trong nội dung (≤1.500 ký tự — khối lớn hơn là container của phần tử khác).
            body = text[start:min(end, start + 1500)]
            if add_texts(entry, props, vi):
                entry["exact"] = True
            else:
                add_texts(entry, body, vi)
            for icon in _ICON_PROP.finditer(body):
                char = glyph(icon.group(2), body, tables)
                if char and char not in entry["glyphs"]:
                    entry["glyphs"].append(char)
    # Hai testID khai báo sát nhau trong cùng file mà chung chữ (vd hai lựa chọn của một
    # sheet) là khối dùng chung: chữ đó không phân biệt được chúng, bỏ đi.
    def place(entry):
        path, line = entry["sources"][0].rsplit(":", 1)
        return path, int(line)

    items = list(entries.values())
    for entry in [e for e in items if not e.get("exact")]:
        path, line = place(entry)
        for other in items:
            if other is entry:
                continue
            other_path, other_line = place(other)
            if other_path == path and abs(other_line - line) <= 60:
                shared = set(entry["texts"]) & set(other["texts"])
                if shared:
                    entry["texts"] = [t for t in entry["texts"] if t not in shared]
                    entry.setdefault("dropped_shared", sorted(shared))
    for entry in entries.values():
        entry["texts"] = entry["texts"][:4]
        # Icon chỉ nhận ra nút bấm; tiêu đề/ô nhập nhận ra bằng chữ.
        entry["glyphs"] = entry["glyphs"][:3] if entry["pressable"] else []
    return {"static": dict(sorted(entries.items())), "dynamic": dict(sorted(dynamic.items()))}


def commit_for_version(app_dir: Path, branch: str, version: str) -> str:
    """Commit cuối cùng trên ``branch`` mà ``versionName`` còn là ``version``.

    Đi từ mới tới cũ qua các commit sửa build.gradle: commit mới nhất mang ``version`` là
    điểm đầu; nếu có commit mới hơn đã nâng phiên bản thì APK được build trước commit đó.
    """
    def git(*args):
        return subprocess.check_output(["git", "-C", str(app_dir), *args], text=True, errors="replace")

    if not branch:
        # Mọi nhánh: commit mới nhất (theo thời gian commit) có build.gradle mang đúng phiên bản.
        for line in git("log", "--branches", "--remotes", "--date-order", "--format=%H",
                        "-G", "versionName[[:space:]]+\"" + version.replace(".", "[.]") + "\"", "--", "android/app/build.gradle").split():
            gradle = git("show", f"{line}:android/app/build.gradle")
            if re.search(rf'versionName\s+"{re.escape(version)}"', gradle):
                heads = git("branch", "-a", "--contains", line, "--format=%(refname:short)").split()
                print(f"Commit nâng lên {version}: {line[:9]} · có trong {len(heads)} nhánh "
                      f"(vd {', '.join(heads[:4])}). Chỉ rõ --branch nếu dev build từ nhánh khác.")
                return line
        raise SystemExit(f"Không có commit nào mang versionName {version}.")
    commits = git("log", "--format=%H", branch, "--", "android/app/build.gradle").split()
    newer = None
    for commit in commits:
        match = re.search(r'versionName\s+"([^"]+)"', git("show", f"{commit}:android/app/build.gradle"))
        if match and match.group(1) == version:
            return f"{newer}^" if newer else git("rev-parse", branch).strip()
        newer = commit
    raise SystemExit(f"Không có commit nào trên {branch} mang versionName {version}.")


def version_name(source: Source) -> str:
    try:
        gradle = source.read("android/app/build.gradle")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    match = re.search(r'versionName\s+"([^"]+)"', gradle)
    return match.group(1) if match else "unknown"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--app-dir", default=os.getenv("HUNONIC_APP_DIR") or str(REPO.parent / "app-hunonic"))
    parser.add_argument("--ref", default=None, help="git ref của app khớp APK (mặc định: thư mục làm việc)")
    parser.add_argument("--apk-version", default=None,
                        help="versionName của APK (vd 4.0.30): tự tìm commit cuối cùng mang phiên bản đó")
    parser.add_argument("--branch", default="",
                        help="nhánh dev đã build APK; trống = tìm trên mọi nhánh, lấy commit mới nhất")
    args = parser.parse_args()
    app_dir = Path(args.app_dir).expanduser()
    texts_ref = None
    if args.apk_version:
        current = version_name(Source(app_dir, args.ref))
        if current != args.apk_version:
            # testID chỉ có trên nhánh test; chữ hiển thị phải là của đúng phiên bản APK.
            texts_ref = commit_for_version(app_dir, args.branch, args.apk_version)
            print(f"testID từ {args.ref or 'thư mục làm việc'} ({current}); chữ từ vi.json của "
                  f"APK {args.apk_version} @ {texts_ref[:9]}")
    source = Source(app_dir, args.ref)
    vi = json.loads(source.read("src/Translations/Language/vi.json"))
    result = analyse(source, vi, glyph_tables(app_dir))
    version = version_name(source)
    if texts_ref:
        apk_vi = json.loads(Source(app_dir, texts_ref).read("src/Translations/Language/vi.json"))
        changed = 0
        for entry in result["static"].values():
            keys = entry.get("keys") or {}
            new_texts = []
            for text in entry["texts"]:
                key = keys.get(text)
                value = nested(apk_vi, key) if key else text
                if value and value.strip() != text:
                    changed += 1
                if value and value.strip():
                    new_texts.append(value.strip())
            entry["texts"] = new_texts
        version = args.apk_version
        print(f"Chữ khác giữa hai phiên bản: {changed}")
    commit = subprocess.check_output(["git", "-C", str(app_dir), "rev-parse", "--short", args.ref or "HEAD"],
                                     text=True).strip()
    static = result["static"]
    covered = [e for e in static.values() if e["texts"] or e["glyphs"]]
    payload = {"app": "com.iot.hunonic", "version": version, "commit": commit,
               "dirty": not args.ref, **result}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"hunonic-{version}.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{out.relative_to(REPO)} · app {version} @ {commit}")
    print(f"testID cố định: {len(static)} · suy ra được chữ/icon: {len(covered)} · "
          f"dạng mẫu (bản ghi động): {len(result['dynamic'])}")
    for entry in static.values():
        if not (entry["texts"] or entry["glyphs"]):
            print(f"  ✗ {entry['id']:32s} {entry['sources'][0]}")


if __name__ == "__main__":
    main()
