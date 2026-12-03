"""版号策略机械检查：中位/首位变更必须由用户明确同意。

对比工作区 `VERSION` 与上一提交 `HEAD:VERSION`。只要 major 或 minor 变了，
当前 CHANGELOG 条目就必须带 `<!-- minor-approved -->`；这个标记只能在该次
升级得到用户明确同意后添加。普通末位修复不允许带标记。
"""
import re
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKER = "<!-- minor-approved -->"


def parse(version):
    parts = version.strip().split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise ValueError(f"VERSION 不是 x.y.z：{version!r}")
    return tuple(int(part) for part in parts)


class VersionPolicyTests(unittest.TestCase):
    def test_minor_or_major_bump_requires_approval_marker(self):
        if not (ROOT / ".git").exists():
            self.skipTest("不在 git 工作区，无法对照上一提交的 VERSION")

        current = (ROOT / "VERSION").read_text().strip()
        proc = subprocess.run(
            ["git", "show", "HEAD:VERSION"],
            cwd=ROOT,
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            self.fail(
                "无法读取上一提交的 VERSION，不能跳过版号校验："
                + (proc.stderr.strip() or proc.stdout.strip())
            )
        previous = proc.stdout.strip()
        cur, prev = parse(current), parse(previous)
        self.assertGreaterEqual(cur, prev, f"VERSION 不能倒退：{previous} -> {current}")

        changelog = (ROOT / "CHANGELOG.md").read_text()
        match = re.search(
            rf"^## {re.escape(current)} · \d{{4}}-\d{{2}}-\d{{2}}$(.*?)(?=^## |\Z)",
            changelog,
            re.MULTILINE | re.DOTALL,
        )
        self.assertIsNotNone(match, f"CHANGELOG 缺少 {current} 的条目")
        section = match.group(1)
        grade_changed = cur[0] != prev[0] or cur[1] != prev[1]
        has_marker = MARKER in section

        if grade_changed:
            self.assertTrue(
                has_marker,
                f"{previous} -> {current} 改了中位或首位，"
                f"CHANGELOG 当前条目必须带 {MARKER}；"
                "该标记只能在用户明确同意后添加",
            )
        elif cur != prev:
            self.assertFalse(
                has_marker,
                f"{previous} -> {current} 只升末位，不应保留 {MARKER}",
            )


if __name__ == "__main__":
    unittest.main()
