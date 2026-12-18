#!/usr/bin/env python3
"""同步 README 中的 E-Test 版本徽章。用法: python sync_readme_badge.py 1.15.NNNN"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
README = ROOT / "README.md"
BADGE_RE = re.compile(
    r"(?m)^(\s*!\[E-Test ver\]\(https://img\.shields\.io/badge/ver-)[^)]*(\).*)$"
)


def main():
    if len(sys.argv) != 2:
        print("用法: python sync_readme_badge.py <版本号，如 1.15.5134>")
        return 2

    version = sys.argv[1]
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        print(f"版本号格式不正确: {version}")
        return 2

    text = README.read_text(encoding="utf-8")
    updated, count = BADGE_RE.subn(lambda match: f"{match.group(1)}{version}{match.group(2)}", text)
    if count != 1:
        print(f"README 中匹配到 {count} 处版本徽章，预期 1 处，未修改文件")
        return 1

    README.write_text(updated, encoding="utf-8")
    print(f"README 版本徽章已同步为 {version}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
