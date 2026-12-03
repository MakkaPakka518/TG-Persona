#!/usr/bin/env python3
"""Build a release body from CHANGELOG.md since the previous version tag.

The project does not tag every internal version. The release notes therefore
include every changelog section newer than the last published tag, not just the
current VERSION entry.
"""
import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

HEAD = re.compile(
    r"^##\s+v?(\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?)\s*(?:·\s*([0-9]{4}-[0-9]{2}-[0-9]{2}))?\s*$",
    re.MULTILINE,
)
VERSION = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


def version_tuple(value):
    match = VERSION.fullmatch(str(value or "").strip())
    if not match:
        raise ValueError("版本号格式应为 x.y.z 或 vx.y.z")
    return tuple(int(part) for part in match.groups())


def parse_sections(text):
    text = str(text or "")
    matches = list(HEAD.finditer(text))
    sections = []
    for index, match in enumerate(matches):
        start = match.end()
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[start:end].split("\n<details", 1)[0]
        body = re.sub(r"<!--.*?-->", "", body, flags=re.DOTALL).strip()
        if not body:
            continue
        sections.append({
            "version": match.group(1),
            "date": match.group(2) or "",
            "body": body,
            "markdown": "## %s%s\n\n%s" % (
                match.group(1),
                (" · " + match.group(2)) if match.group(2) else "",
                body,
            ),
        })
    return sections


def list_tags():
    """Local tags plus origin tags, because a manual clone may lag releases."""
    tags = set()
    try:
        tags.update(subprocess.check_output(["git", "tag", "--list"], text=True).splitlines())
    except (OSError, subprocess.CalledProcessError):
        pass
    try:
        remote = subprocess.check_output(
            ["git", "ls-remote", "--tags", "--refs", "origin"],
            text=True,
            stderr=subprocess.DEVNULL,
            timeout=10,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
        )
        for line in remote.splitlines():
            ref = line.split("\t", 1)[-1]
            if ref.startswith("refs/tags/"):
                tags.add(ref[len("refs/tags/"):])
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        pass
    return sorted(tags)


def previous_tag(current, tags):
    """Highest vX.Y.Z tag strictly below current; empty when this is the first."""
    current_v = version_tuple(current)
    below = []
    for tag in tags:
        try:
            parsed = version_tuple(tag)
        except ValueError:
            continue
        if parsed < current_v:
            below.append((parsed, tag))
    return max(below)[1] if below else ""


def render_notes(changelog, current, previous=""):
    current = current.lstrip("v")
    current_v = version_tuple(current)
    previous_v = version_tuple(previous) if previous else None
    sections = parse_sections(changelog)
    if previous_v is None:
        # First public release: show only the current entry, not years of history.
        picked = [item for item in sections if version_tuple(item["version"]) == current_v]
        if not picked:
            picked = [item for item in sections if version_tuple(item["version"]) <= current_v]
    else:
        picked = [item for item in sections
                  if previous_v < version_tuple(item["version"]) <= current_v]
    if not picked:
        return ""
    title = "# TG Persona v%s\n\n" % current
    if previous_v is not None:
        title += "自 %s 以来的更新。\n\n" % previous.lstrip("v")
    return (title + "\n\n".join(item["markdown"] for item in picked)).strip() + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--current", required=True, help="current VERSION/tag, e.g. v2.8.4")
    parser.add_argument("--output", default="dist/CHANGELOG.md")
    parser.add_argument("--changelog", default="CHANGELOG.md")
    args = parser.parse_args()
    changelog = Path(args.changelog).read_text(encoding="utf-8")
    previous = previous_tag(args.current, list_tags())
    notes = render_notes(changelog, args.current, previous)
    if not notes:
        raise SystemExit("CHANGELOG 中没有 %s 对应的条目，拒绝发布空日志" % args.current)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(notes, encoding="utf-8")
    print("发布日志：%s（%s）" % (output, "自 " + previous if previous else "首个版本"))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as error:
        print("生成发布日志失败：%s" % error, file=sys.stderr)
        raise SystemExit(1)
