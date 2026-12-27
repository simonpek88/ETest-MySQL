#!/usr/bin/env python3
"""计算 ETest-MySQL 建议版本号，并可校验 CHANGELOG 首条格式。"""
import argparse
import json
import logging
import re
import subprocess
import sys
from pathlib import Path

logging.getLogger("streamlit").setLevel(logging.ERROR)

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

from app.config import APP_VERSION

try:
    from commModules import getVerInfo
except Exception as exc:  # 数据库或本地配置不可用时给出明确错误
    getVerInfo = None
    IMPORT_ERROR = str(exc)
else:
    IMPORT_ERROR = ""

for _name in list(logging.root.manager.loggerDict):
    if _name == "streamlit" or _name.startswith("streamlit."):
        logging.getLogger(_name).setLevel(logging.ERROR)

CHANGELOG = ROOT / "CHANGELOG.md"
VERSION_RE = re.compile(
    r"^### 版本\s+(\d+)\.(\d+)\.(\d+)\s+\((\d{4}-\d{2}-\d{2})\)", re.MULTILINE
)


def latest_version(skip_first=False):
    text = CHANGELOG.read_text(encoding="utf-8")
    versions = VERSION_RE.finditer(text)
    if skip_first:
        next(versions, None)
    found = next(versions, None)
    if not found:
        return None, None
    major, minor, patch, date = found.groups()
    return (int(major), int(minor), int(patch)), date


def pending_py_changes():
    try:
        result = subprocess.run(
            ["git", "status", "--porcelain", "--", "*.py"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return len([line for line in result.stdout.splitlines() if line.strip()])
    except Exception:
        return -1


def parse_first_entry():
    lines = CHANGELOG.read_text(encoding="utf-8").splitlines()[:30]
    version = date = update_type = content = None
    started = False
    for line in lines:
        match = VERSION_RE.match(line)
        if match and not started:
            major, minor, patch, date = match.groups()
            version = (int(major), int(minor), int(patch))
            started = True
            continue
        if not started:
            continue
        if line.startswith("- ") and not update_type:
            update_type = line[2:].strip()
        elif line.startswith("  - ") and not content:
            content = line[4:].strip()
            break
    return version, date, update_type, content


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check-entry", action="store_true", help="校验 CHANGELOG 首条格式")
    args = parser.parse_args()

    if getVerInfo is None:
        print(json.dumps({"error": "无法读取版本统计", "detail": IMPORT_ERROR}, ensure_ascii=False, indent=2))
        return 2

    building = int(getVerInfo()[0] or 0)
    base = tuple(int(part) for part in APP_VERSION.split("."))
    candidate = base + (building,)
    suggested = ".".join(str(part) for part in candidate)
    latest, latest_date = latest_version()
    baseline = latest_version(skip_first=True)[0] if args.check_entry else latest
    monotonic = baseline is None or candidate > baseline
    pending = pending_py_changes()

    warnings = []
    if not monotonic:
        warnings.append("SUM(pyMC) 未超过 CHANGELOG 最新版本，禁止写入；检查数据库是否从旧备份恢复或 verinfo 计数被删。")
    if pending > 0:
        warnings.append("存在未提交的 .py 改动；如文件计数尚未更新，请先运行应用或按授权同步计数。")
    elif pending < 0:
        warnings.append("无法检查 git 状态，需人工确认是否有未计数的 .py 改动。")

    result = {
        "app_version": APP_VERSION,
        "building": building,
        "suggested_version": suggested,
        "latest_changelog_version": ".".join(str(part) for part in latest) if latest else None,
        "latest_changelog_date": latest_date,
        "monotonic_ok": monotonic,
        "pending_py_file_changes": pending,
        "warnings": warnings,
    }

    if args.check_entry:
        entry_version, entry_date, update_type, content = parse_first_entry()
        result.update(
            {
                "entry_version": ".".join(str(part) for part in entry_version) if entry_version else None,
                "entry_date": entry_date,
                "parsed_type": update_type,
                "parsed_content": content,
                "entry_matches": entry_version == candidate,
            }
        )
        ok = monotonic and entry_version == candidate and bool(update_type) and bool(content)
    else:
        ok = monotonic

    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
