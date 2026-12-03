"""Xuất lịch sử chạy của console thành một site tĩnh để đưa lên VPS.

    .venv/bin/python apps/test_console/publish_report.py            # → apps/test_console/data/report/
    .venv/bin/python apps/test_console/publish_report.py --limit 200 --out /tmp/report

Site gồm:
  index.html          bảng tổng hợp theo ngày + bảng mọi task (lọc theo kết quả/nguồn, tìm theo chữ)
  t/<id>.html         chi tiết một task: prompt, chương trình đã biên dịch, token theo vai trò,
                      các kiểm chứng PASS/FAIL, log rút gọn, ảnh trước/sau từng bước (đã thu nhỏ)
  data.json           số liệu thô (đã che bí mật) cho ai muốn tự vẽ biểu đồ

Bí mật bị che trước khi ghi: giá trị trong ``.env`` của các khoá có tên KEY/PASS/SECRET/TOKEN/DSN,
mật khẩu viết sau chữ "mật khẩu" trong prompt, và đường dẫn tuyệt đối trên máy này.
Không file nào ngoài thư mục ``--out`` bị ghi; site không gọi về console.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import html
import json
from pathlib import Path
import re
import shutil

HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
DATA = HERE / "data"
LOGS = DATA / "logs"

VERDICTS = {
    "pass": ("ĐẠT", "ok"), "fail": ("KHÔNG ĐẠT", "bad"), "unverified": ("CHƯA XÁC MINH", "warn"),
    "stopped": ("ĐÃ DỪNG", "muted"), "": ("—", "muted"),
}
SOURCES = {
    "program": "Test ID + LLM", "recipe": "Recipe Test ID", "recipe-draft": "Recipe nháp",
    "python": "Test ID Python", "scenario": "Kịch bản thời gian", "fixed": "Test ID",
    "pro-slim": "Pro rút gọn", "pro": "Pro", "flash": "Flash",
}
# Dòng log không giúp đọc kết quả (khởi tạo agent, cảnh báo thư viện, đếm ngược chờ mốc).
NOISE = re.compile(
    r"^\s*(│|ℹ|⚠ Could not inspect|Warning: Activity|.*UserWarning|.*request = self\._build|"
    r"\[\d\d/\d\d/\d\d .*INFO|\s+(INFO|calls:|models\.py)|Chờ mốc|Chờ gần mốc|Chờ mốc)"
)


# ── Che bí mật ───────────────────────────────────────────────────────────
def _secrets() -> list[str]:
    values = []
    for path in (REPO / ".env", HERE / ".env"):
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            key, sep, value = line.partition("=")
            value = value.strip().strip("'\"")
            secret_name = re.search(r"KEY|PASS|SECRET|TOKEN|DSN|CREDENTIAL", key.upper())
            if sep and secret_name and not key.lstrip().startswith("#") and len(value) >= 6:
                values.append(value)
                if "://" in value and "@" in value:  # DSN: che cả riêng mật khẩu trong URL
                    values.append(value.split("://", 1)[1].split("@", 1)[0])
    return sorted(set(values), key=len, reverse=True)


class Redactor:
    def __init__(self):
        self.secrets = _secrets()
        self.home = str(Path.home())

    def __call__(self, text) -> str:
        text = str(text or "")
        for secret in self.secrets:
            text = text.replace(secret, "•••")
        text = re.sub(r"(mật khẩu|password|pass)\s*[:=]?\s*\S+", r"\1 •••", text, flags=re.I)
        return text.replace(str(REPO), "…").replace(self.home, "~")


# ── Đọc dữ liệu ──────────────────────────────────────────────────────────
def _num(value, kind=float):
    try:
        return kind(float(value))
    except (TypeError, ValueError):
        return kind(0)


def load_tasks(limit: int) -> list[dict]:
    tasks = json.loads((DATA / "tasks.json").read_text(encoding="utf-8"))
    tasks = tasks if isinstance(tasks, list) else tasks.get("tasks", [])
    return list(reversed(tasks[-limit:]))


def _roles(task: dict) -> dict:
    raw = task.get("tokens_by_role") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw.replace("'", '"'))
        except ValueError:
            raw = {}
    return raw if isinstance(raw, dict) else {}


def _log_lines(task: dict, redact: Redactor) -> list[str]:
    path = Path(task.get("log_path") or "")
    if not path.is_absolute():
        path = LOGS / path.name
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    kept = []
    for line in lines:
        body = re.sub(r"^\[\d\d:\d\d:\d\d\] ", "", line)
        if line.startswith("#") or NOISE.match(body) or not body.strip():
            continue
        kept.append(redact(line))
    return kept


def _program(task: dict, redact: Redactor) -> list[dict]:
    try:
        program = json.loads((LOGS / f"{task['id']}_program.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    return json.loads(redact(json.dumps(program.get("steps", []), ensure_ascii=False)))


def _steps(task: dict) -> list[dict]:
    path = LOGS / f"{task['id']}_steps" / "steps.jsonl"
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except (OSError, ValueError):
        return []


def _thumb(source: Path, target: Path, width: int = 240) -> bool:
    """Ảnh màn hình 720x1600 PNG (~100KB) → JPEG rộng 240px (~10KB)."""
    try:
        from PIL import Image

        with Image.open(source) as image:
            image = image.convert("RGB")
            image.thumbnail((width, width * 3))
            target.parent.mkdir(parents=True, exist_ok=True)
            image.save(target, "JPEG", quality=70, optimize=True)
        return True
    except Exception:  # noqa: BLE001 - ảnh hỏng thì bỏ ảnh đó
        return False


# ── HTML ─────────────────────────────────────────────────────────────────
CSS = """
*{box-sizing:border-box}body{margin:0;font:14px/1.5 -apple-system,Segoe UI,Roboto,sans-serif;background:#f4f6fa;color:#1d2433}
header{background:#1f2a44;color:#fff;padding:14px 24px}header h1{margin:0;font-size:18px}header .sub{opacity:.75;font-size:12.5px}
main{max-width:1400px;margin:0 auto;padding:18px 24px}a{color:#2f6fe4;text-decoration:none}a:hover{text-decoration:underline}
.card{background:#fff;border:1px solid #e3e7ef;border-radius:12px;padding:16px 18px;margin-bottom:16px}
.card h2{font-size:15px;margin:0 0 12px}.kpis{display:flex;flex-wrap:wrap;gap:10px}
.kpi{background:#f6f8fc;border:1px solid #e3e7ef;border-radius:10px;padding:8px 14px;min-width:120px}
.kpi b{display:block;font-size:20px}.kpi span{font-size:12px;color:#6b7385}
table{width:100%;border-collapse:collapse;font-size:13px}th,td{padding:7px 8px;border-bottom:1px solid #eef1f6;text-align:left;vertical-align:top}
th{font-size:11.5px;text-transform:uppercase;color:#6b7385;background:#fafbfd;position:sticky;top:0}
td.r,th.r{text-align:right;white-space:nowrap}.goal{max-width:520px}.muted{color:#8a91a3}.small{font-size:12px}
.tag{display:inline-block;padding:1px 8px;border-radius:999px;font-size:11.5px;font-weight:600;white-space:nowrap}
.tag.ok{background:#e3f6ea;color:#18794e}.tag.bad{background:#fde8e8;color:#c0392b}.tag.warn{background:#fff3dc;color:#a8650b}.tag.muted{background:#eef0f4;color:#6b7385}
.filters{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:10px}.filters input,.filters select{padding:6px 10px;border:1px solid #d6dbe5;border-radius:8px;font:inherit}
pre{background:#0f1626;color:#d7dde8;padding:12px;border-radius:10px;overflow:auto;font-size:12px;line-height:1.45;max-height:560px}
.log .pass{color:#6fe3a1}.log .fail{color:#ff8a80}.log .llm{color:#ffd479}.log .step{color:#8ab4ff}
.shots{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:10px}
.shot{border:1px solid #e3e7ef;border-radius:10px;padding:8px;background:#fafbfd}.shot .pair{display:flex;gap:6px}.shot img{width:50%;border-radius:6px;border:1px solid #e3e7ef}
.bar{height:8px;background:#eef0f4;border-radius:99px;overflow:hidden;min-width:80px}.bar i{display:block;height:100%;background:#2fb170}
"""

JS = """
const rows=[...document.querySelectorAll('#tasks tbody tr')];
function apply(){const q=document.getElementById('q').value.toLowerCase(),v=document.getElementById('v').value,s=document.getElementById('s').value;
let n=0;rows.forEach(r=>{const ok=(!q||r.dataset.text.includes(q))&&(!v||r.dataset.verdict===v)&&(!s||r.dataset.source===s);r.hidden=!ok;n+=ok});
document.getElementById('count').textContent=n+' task';}
['q','v','s'].forEach(id=>document.getElementById(id).addEventListener('input',apply));apply();
"""


def e(value) -> str:
    return html.escape(str(value if value is not None else ""))


def page(title: str, body: str, generated: str, depth: int = 0, script: str = "") -> str:
    up = "../" * depth
    return (f"<!doctype html><html lang=vi><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<meta name=robots content=noindex><title>{e(title)}</title><style>{CSS}</style>"
            f"<header><h1><a href='{up}index.html' style='color:#fff'>HunonicTest · Báo cáo chạy test</a></h1>"
            f"<div class=sub>{e(title)} · xuất lúc {e(generated)}</div></header><main>{body}</main>"
            + (f"<script>{script}</script>" if script else "") + "</html>")


def _fmt_s(seconds: float) -> str:
    seconds = int(seconds)
    return f"{seconds // 60:02d}:{seconds % 60:02d}" if seconds < 3600 else f"{seconds // 3600}h{seconds % 3600 // 60:02d}"


def _fmt_tok(value: int) -> str:
    return f"{value / 1e6:.2f}M" if value >= 1e6 else f"{value / 1e3:.1f}k" if value >= 1e3 else str(value)


def summarize(task: dict) -> dict:
    started, ended = _num(task.get("started_at")), _num(task.get("ended_at"))
    return {
        "id": task["id"], "name": task.get("test_name") or task["id"],
        "goal": task.get("goal") or "", "verdict": task.get("verdict") or "",
        "verdict_text": task.get("verdict_text") or "",
        "source": task.get("source") or task.get("profile") or "", "profile": task.get("profile") or "",
        "started": started, "seconds": max(0.0, ended - started) if ended else 0.0,
        "prompt_tokens": _num(task.get("prompt_tokens"), int), "completion_tokens": _num(task.get("completion_tokens"), int),
        "cached_tokens": _num(task.get("cached_tokens"), int), "llm_calls": _num(task.get("llm_calls"), int),
        "cost_vnd": _num(task.get("cost_vnd")), "estimated": str(task.get("cost_estimated")) == "True",
        "program_steps": _num(task.get("program_steps"), int), "roles": _roles(task), "serial": task.get("serial") or "",
    }


def daily(rows: list[dict]) -> list[dict]:
    days: dict[str, dict] = {}
    for row in rows:
        if not row["started"]:
            continue
        day = datetime.fromtimestamp(row["started"]).strftime("%Y-%m-%d")
        d = days.setdefault(day, {"day": day, "tasks": 0, "pass": 0, "fail": 0, "unverified": 0, "stopped": 0,
                                  "tokens": 0, "calls": 0, "cost": 0.0, "seconds": 0.0, "zero": 0})
        d["tasks"] += 1
        d[row["verdict"]] = d.get(row["verdict"], 0) + 1
        d["tokens"] += row["prompt_tokens"] + row["completion_tokens"]
        d["calls"] += row["llm_calls"]
        d["cost"] += row["cost_vnd"]
        d["seconds"] += row["seconds"]
        d["zero"] += row["llm_calls"] <= 1 and row["source"] == "program" and not any(
            k != "compile" for k in row["roles"])
    return sorted(days.values(), key=lambda d: d["day"], reverse=True)


def _tag(verdict: str) -> str:
    label, kind = VERDICTS.get(verdict, (verdict, "muted"))
    return f"<span class='tag {kind}'>{e(label)}</span>"


def index_html(rows: list[dict], generated: str) -> str:
    done = [r for r in rows if r["verdict"]]
    passed = sum(r["verdict"] == "pass" for r in rows)
    tokens_in = sum(r["prompt_tokens"] for r in rows)
    tokens_out = sum(r["completion_tokens"] for r in rows)
    timed = [r["seconds"] for r in done if r["seconds"]]
    kpis = [
        (len(rows), f"task ({len(done)} đã xong)"),
        (f"{passed * 100 // max(1, len(done))}%", f"ĐẠT · {passed}/{len(done)}"),
        (f"{_fmt_tok(tokens_in)} / {_fmt_tok(tokens_out)}", "token vào / ra"),
        (sum(r["llm_calls"] for r in rows), "lượt LLM"),
        (f"{sum(r['cost_vnd'] for r in rows):,.0f}đ", "chi phí (ước tính)"),
        (_fmt_s(sum(timed) / len(timed)) if timed else "—", "thời lượng TB"),
    ]
    body = "<div class=card><h2>Tổng quan</h2><div class=kpis>" + "".join(
        f"<div class=kpi><b>{e(v)}</b><span>{e(t)}</span></div>" for v, t in kpis) + "</div></div>"

    body += ("<div class=card><h2>Theo ngày</h2><table><tr><th>Ngày</th><th class=r>Task</th><th>Tỉ lệ đạt</th>"
             "<th class=r>Đạt</th><th class=r>Không đạt</th><th class=r>Chưa xác minh</th><th class=r>Dừng</th>"
             "<th class=r>Token</th><th class=r>Lượt LLM</th><th class=r>Chi phí</th><th class=r>Thời lượng TB</th></tr>")
    for d in daily(rows):
        finished = d["pass"] + d["fail"] + d["unverified"]
        rate = d["pass"] * 100 // max(1, finished)
        body += (f"<tr><td>{d['day']}</td><td class=r>{d['tasks']}</td>"
                 f"<td><div class=bar><i style='width:{rate}%'></i></div><span class=small>{rate}%</span></td>"
                 f"<td class=r>{d['pass']}</td><td class=r>{d['fail']}</td><td class=r>{d['unverified']}</td>"
                 f"<td class=r>{d['stopped']}</td><td class=r>{_fmt_tok(d['tokens'])}</td><td class=r>{d['calls']}</td>"
                 f"<td class=r>{d['cost']:,.0f}đ</td><td class=r>{_fmt_s(d['seconds'] / max(1, d['tasks']))}</td></tr>")
    body += "</table></div>"

    sources = sorted({r["source"] for r in rows})
    body += ("<div class=card><h2>Lịch sử chạy</h2><div class=filters>"
             "<input id=q placeholder='Tìm theo prompt, tên task, kết luận…' size=40>"
             "<select id=v><option value=''>Mọi kết quả</option>" + "".join(
                 f"<option value='{k}'>{e(v[0])}</option>" for k, v in VERDICTS.items() if k) + "</select>"
             "<select id=s><option value=''>Mọi nguồn chạy</option>" + "".join(
                 f"<option value='{e(s)}'>{e(SOURCES.get(s, s))}</option>" for s in sources) + "</select>"
             "<span id=count class=muted style='align-self:center'></span></div>"
             "<table id=tasks><thead><tr><th>Thời gian</th><th>Test / mục tiêu</th><th>Nguồn</th><th>Kết quả</th>"
             "<th class=r>Thời lượng</th><th class=r>Token vào/ra</th><th class=r>LLM</th><th class=r>Chi phí</th></tr></thead><tbody>")
    for r in rows:
        when = datetime.fromtimestamp(r["started"]).strftime("%H:%M:%S<br><span class=muted>%d/%m/%Y</span>") if r["started"] else ""
        text = f"{r['name']} {r['goal']} {r['verdict_text']}".lower()
        body += (f"<tr data-verdict='{e(r['verdict'])}' data-source='{e(r['source'])}' data-text='{e(text)}'>"
                 f"<td class=small>{when}</td><td class=goal><a href='t/{e(r['id'])}.html'><b>{e(r['name'])}</b></a>"
                 f"<div class=small>{e(r['goal'][:220])}</div>"
                 + (f"<div class='small muted'>{e(r['verdict_text'][:200])}</div>" if r["verdict"] != "pass" and r["verdict_text"] else "")
                 + f"</td><td class=small>{e(SOURCES.get(r['source'], r['source']))}"
                 + (f"<div class=muted>{r['program_steps']} bước</div>" if r["program_steps"] else "")
                 + f"</td><td>{_tag(r['verdict'])}</td><td class=r>{_fmt_s(r['seconds'])}</td>"
                 f"<td class=r>{_fmt_tok(r['prompt_tokens'])} / {_fmt_tok(r['completion_tokens'])}</td>"
                 f"<td class=r>{r['llm_calls']}</td><td class=r>{r['cost_vnd']:,.1f}đ{'*' if r['estimated'] else ''}</td></tr>")
    body += "</tbody></table><div class='small muted' style='margin-top:8px'>* chi phí ước tính theo bảng giá model.</div></div>"
    return page("Tổng hợp", body, generated, 0, JS)


def _color(line: str) -> str:
    text = e(line)
    if "FAIL" in line or "KHÔNG ĐẠT" in line:
        return f"<span class=fail>{text}</span>"
    if "PASS" in line or "✔" in line:
        return f"<span class=pass>{text}</span>"
    if "🧠" in line or "LLM" in line:
        return f"<span class=llm>{text}</span>"
    if "▶ Bước" in line:
        return f"<span class=step>{text}</span>"
    return text


def task_html(task: dict, row: dict, out: Path, redact: Redactor, generated: str) -> str:
    when = datetime.fromtimestamp(row["started"]).strftime("%d/%m/%Y %H:%M:%S") if row["started"] else "—"
    facts = [
        ("Kết quả", _tag(row["verdict"])), ("Bắt đầu", e(when)), ("Thời lượng", _fmt_s(row["seconds"])),
        ("Nguồn chạy", e(SOURCES.get(row["source"], row["source"]))), ("Thiết bị", e(row["serial"])),
        ("Token vào / ra / cache", f"{row['prompt_tokens']:,} / {row['completion_tokens']:,} / {row['cached_tokens']:,}"),
        ("Lượt LLM", row["llm_calls"]), ("Chi phí", f"{row['cost_vnd']:,.1f}đ{' (ước tính)' if row['estimated'] else ''}"),
    ]
    body = (f"<div class=card><h2>{e(row['name'])}</h2><p>{e(row['goal'])}</p>"
            + (f"<p class=small><b>Kết luận:</b> {e(row['verdict_text'])}</p>" if row["verdict_text"] else "")
            + "<table>" + "".join(f"<tr><th style='width:200px'>{k}</th><td>{v}</td></tr>" for k, v in facts) + "</table></div>")

    if row["roles"]:
        body += ("<div class=card><h2>Token theo vai trò</h2><table><tr><th>Vai trò</th><th class=r>Vào</th>"
                 "<th class=r>Ra</th><th class=r>Lượt</th></tr>" + "".join(
                     f"<tr><td>{e(role)}</td><td class=r>{_num(v.get('prompt'), int):,}</td><td class=r>"
                     f"{_num(v.get('completion'), int):,}</td><td class=r>{_num(v.get('calls'), int)}</td></tr>"
                     for role, v in row["roles"].items() if isinstance(v, dict)) + "</table></div>")

    program = _program(task, redact)
    if program:
        body += "<div class=card><h2>Chương trình đã biên dịch</h2><table><tr><th>#</th><th>Bước</th><th>Tham số</th></tr>"
        for number, step in enumerate(program, 1):
            args = {k: v for k, v in step.items() if k != "op"}
            body += (f"<tr><td>{number}</td><td><b>{e(step.get('op'))}</b></td>"
                     f"<td class=small><code>{e(json.dumps(args, ensure_ascii=False))}</code></td></tr>")
        body += "</table></div>"

    lines = _log_lines(task, redact)
    checks = [line for line in lines if re.search(r"✔|PASS:|FAIL:|CHƯA XÁC MINH", line)]
    if checks:
        body += "<div class=card><h2>Kiểm chứng</h2><pre class=log>" + "\n".join(map(_color, checks)) + "</pre></div>"

    steps = _steps(task)
    if steps:
        body += f"<div class=card><h2>Ảnh từng bước ({len(steps)})</h2><div class=shots>"
        for step in steps:
            pics = []
            for key in ("before", "after"):
                name = step.get(key) or ""
                source = LOGS / f"{task['id']}_steps" / name
                target = out / "img" / task["id"] / (Path(name).stem + ".jpg")
                if name and (target.exists() or _thumb(source, target)):
                    pics.append(f"<img loading=lazy src='../img/{e(task['id'])}/{e(target.name)}' alt='{key}'>")
            body += (f"<div class=shot><div class=small><b>Bước {e(step.get('number'))}</b> · {e(step.get('label') or step.get('action'))}"
                     f" <span class=muted>{e(step.get('result', ''))}</span></div><div class=pair>{''.join(pics)}</div></div>")
        body += "</div><div class='small muted' style='margin-top:6px'>Mỗi ô: ảnh trước (trái) và sau (phải).</div></div>"
    else:
        final = LOGS / f"{task['id']}_final.png"
        target = out / "img" / task["id"] / "final.jpg"
        if final.exists() and (target.exists() or _thumb(final, target, 320)):
            body += f"<div class=card><h2>Màn hình cuối</h2><img src='../img/{e(task['id'])}/final.jpg' style='border-radius:8px'></div>"

    if lines:
        body += (f"<div class=card><h2>Log rút gọn ({len(lines)} dòng)</h2><pre class=log>"
                 + "\n".join(map(_color, lines[-600:])) + "</pre></div>")
    return page(row["name"], body, generated, 1)


def build(out: Path, limit: int) -> int:
    redact = Redactor()
    tasks = load_tasks(limit)
    generated = datetime.now().strftime("%d/%m/%Y %H:%M")
    if out.exists():
        for child in ("t", "index.html", "data.json"):  # giữ img/ để không thu nhỏ lại ảnh cũ
            path = out / child
            shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
    (out / "t").mkdir(parents=True, exist_ok=True)
    rows = []
    for task in tasks:
        row = summarize(task)
        row["goal"], row["verdict_text"] = redact(row["goal"]), redact(row["verdict_text"])
        rows.append(row)
        (out / "t" / f"{task['id']}.html").write_text(task_html(task, row, out, redact, generated), encoding="utf-8")
    (out / "index.html").write_text(index_html(rows, generated), encoding="utf-8")
    (out / "data.json").write_text(json.dumps({"generated": generated, "days": daily(rows), "tasks": rows},
                                              ensure_ascii=False, indent=1), encoding="utf-8")
    leaked = [s for s in redact.secrets if any(s in p.read_text(encoding="utf-8")
                                               for p in out.rglob("*") if p.suffix in {".html", ".json"})]
    if leaked:
        raise SystemExit(f"Dừng: còn {len(leaked)} bí mật trong site, không được đưa lên.")
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=DATA / "report")
    parser.add_argument("--limit", type=int, default=500)
    args = parser.parse_args()
    count = build(args.out, args.limit)
    size = sum(p.stat().st_size for p in args.out.rglob("*") if p.is_file())
    print(f"Đã xuất {count} task → {args.out} ({size / 1e6:.1f} MB). Mở {args.out / 'index.html'} để xem.")


if __name__ == "__main__":
    main()
