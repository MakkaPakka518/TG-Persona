#!/usr/bin/env python3
"""把 README 顶部的版本徽章同步为 VERSION。

唯一版本来源仍是 VERSION；README 只写展示用徽章，不再依赖 Shields 的 tag 缓存。
用法：
  python3 release_tools/sync_readme_version.py          # 写入
  python3 release_tools/sync_readme_version.py --check  # 只检查，不一致返回 1
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = ROOT / "VERSION"
README_FILE = ROOT / "README.md"
PATTERN = re.compile(
    r"!\[version\]\(https://img\.shields\.io/"
    r"(?:github/v/tag/[^)\s]+|badge/version-v?\d+\.\d+\.\d+-blue)\)"
)


def target_badge(version: str) -> str:
    return f"![version](https://img.shields.io/badge/version-v{version}-blue)"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="只检查，不写文件")
    args = parser.parse_args()

    version = VERSION_FILE.read_text(encoding="utf-8").strip()
    text = README_FILE.read_text(encoding="utf-8")
    expected = target_badge(version)
    match = PATTERN.search(text)
    if not match:
        print("README 顶部找不到版本徽章，请保留 ![version](...) 占位", file=sys.stderr)
        return 1
    if args.check:
        if match.group(0) != expected:
            print(f"README 版本徽章不是 {version}：{match.group(0)}", file=sys.stderr)
            return 1
        print(f"README 版本徽章已同步：v{version}")
        return 0
    if match.group(0) != expected:
        README_FILE.write_text(text[: match.start()] + expected + text[match.end() :], encoding="utf-8")
        print(f"README 版本徽章已更新：v{version}")
    else:
        print(f"README 版本徽章无需更新：v{version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
