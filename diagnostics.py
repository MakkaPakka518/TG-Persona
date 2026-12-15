#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""持久化诊断日志、会话快照与诊断包导出。

设计目标：
- 只用标准库，Base 模式不引入任何重依赖；
- 所有内容落在 data/logs 和 data/session-backups，随 Docker 数据卷保留；
- 日志按 5MB 轮转，避免低配 VPS 被日志撑满；
- 导出前统一脱敏，不把 API Key、密码、手机号、session 二进制带出去。
"""
from __future__ import annotations

import io
import json
import logging
import os
import platform
import re
import shutil
import sqlite3
import sys
import time
import zipfile
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional

DATA: Optional[Path] = None
LOG_DIR: Optional[Path] = None
_INITIALIZED = False
_SECRET_RE = re.compile(
    r"(?i)(api[_-]?key|token|password|passwd|secret|authorization|api_hash|panel_pw)"
    r"(\s*[:=]\s*)([^\s,;\"']+)")
_PHONE_RE = re.compile(r"(?<!\d)(?:\+?86)?1[3-9]\d{9}(?!\d)")
_SK_RE = re.compile(r"\bsk-[A-Za-z0-9_\-]{8,}\b")


def _now() -> float:
    return time.time()


def init(data_dir) -> None:
    global DATA, LOG_DIR, _INITIALIZED
    DATA = Path(data_dir)
    LOG_DIR = DATA / "logs"
    try:
        LOG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError:
        pass
    _INITIALIZED = True


def _ensure() -> bool:
    if not _INITIALIZED or DATA is None:
        return False
    try:
        LOG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        return True
    except OSError:
        return False


def redact(value) -> str:
    text = str(value if value is not None else "")
    text = _SK_RE.sub("[key]", text)
    text = _SECRET_RE.sub(lambda m: m.group(1) + m.group(2) + "[hidden]", text)
    text = _PHONE_RE.sub("[phone]", text)
    return text


def install_logging() -> None:
    """把 persona/uvicorn 日志同时写到 data/logs/runtime.log。"""
    if not _ensure():
        return
    path = LOG_DIR / "runtime.log"
    try:
        root = logging.getLogger()
        for handler in root.handlers:
            if isinstance(handler, RotatingFileHandler) and Path(getattr(handler, "baseFilename", "")) == path:
                return
        handler = RotatingFileHandler(str(path), maxBytes=5 * 1024 * 1024,
                                      backupCount=5, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        handler.setLevel(logging.INFO)
        root.addHandler(handler)
        logging.getLogger("persona").info("诊断日志已启用：%s", path)
    except Exception:
        # 日志能力不能影响主服务启动。
        logging.getLogger("persona").warning("诊断日志初始化失败", exc_info=True)


def event(name: str, **fields) -> None:
    """写一条结构化事件（JSONL），失败绝不抛出。"""
    if not _ensure():
        return
    record = {"ts": int(_now()), "time": time.strftime("%Y-%m-%d %H:%M:%S"),
              "event": str(name)}
    for key, value in fields.items():
        if isinstance(value, (str, int, float, bool)) or value is None:
            record[key] = redact(value) if isinstance(value, str) else value
        else:
            try:
                record[key] = json.loads(redact(json.dumps(value, ensure_ascii=False, default=str)))
            except Exception:
                record[key] = redact(value)
    try:
        line = json.dumps(record, ensure_ascii=False, default=str)
        with (LOG_DIR / "diagnostic.jsonl").open("a", encoding="utf-8") as out:
            out.write(line + "\n")
        # 单文件超过 8MB 时滚动一次，最多保留 3 份历史。
        path = LOG_DIR / "diagnostic.jsonl"
        if path.stat().st_size > 8 * 1024 * 1024:
            p1 = path.with_name(path.name + ".1")
            p2 = path.with_name(path.name + ".2")
            p3 = path.with_name(path.name + ".3")
            if p2.exists():
                os.replace(p2, p3)
            if p1.exists():
                os.replace(p1, p2)
            os.replace(path, p1)
    except Exception:
        pass


def tail_runtime(lines: int = 200) -> str:
    if not _ensure():
        return ""
    try:
        with (LOG_DIR / "runtime.log").open("r", encoding="utf-8", errors="replace") as fh:
            rows = fh.readlines()
        return "".join(rows[-max(1, min(int(lines or 200), 2000)):])
    except OSError:
        return ""


def tail_events(lines: int = 200) -> list:
    if not _ensure():
        return []
    out = []
    try:
        with (LOG_DIR / "diagnostic.jsonl").open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh.readlines()[-max(1, min(int(lines or 200), 2000)):]:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        pass
    return out


def _session_files(data_dir: Path) -> list:
    """Return (account label, session path) for root + isolated accounts."""
    out = []
    root = data_dir / "tg.session"
    out.append(("default", root))
    accounts = data_dir / "accounts"
    if accounts.is_dir():
        for child in sorted(accounts.iterdir()):
            if child.is_dir():
                out.append((child.name, child / "tg.session"))
    return out


def _sqlite_copy(src: Path, dst: Path) -> bool:
    """Use SQLite backup API so an open WAL session is snapshotted consistently."""
    dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    source = target = None
    try:
        source = sqlite3.connect(str(src), timeout=5)
        target = sqlite3.connect(str(dst), timeout=5)
        source.backup(target)
        target.commit()
        os.chmod(dst, 0o600)
        return True
    except Exception:
        # 不是 SQLite / 文件损坏时退回复制，至少保住原始字节。
        try:
            if dst.exists():
                dst.unlink()
            shutil.copy2(src, dst)
            os.chmod(dst, 0o600)
            return True
        except Exception:
            return False
    finally:
        for conn in (source, target):
            try:
                conn.close()
            except Exception:
                pass


# 会话快照保留份数：每次重启都会写一份完整 session（单账号约 8MB），
# 只留最近 SNAPSHOT_KEEP 份，够回滚又不至于把磁盘吃满。
SNAPSHOT_KEEP = 4


def _prune_snapshots(root, keep=SNAPSHOT_KEEP):
    """只保留最近 keep 份快照，返回被删掉的目录名。"""
    removed = []
    try:
        backups = sorted([p for p in Path(root).iterdir() if p.is_dir()],
                         key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return removed
    for old in backups[keep:]:
        shutil.rmtree(old, ignore_errors=True)
        removed.append(old.name)
    return removed


def snapshot_sessions(data_dir, reason="manual", keep=SNAPSHOT_KEEP) -> dict:
    """在更新/重启前给每个账号的 tg.session 做一致性快照。"""
    data_dir = Path(data_dir)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    root = data_dir / "session-backups"
    target = root / ("%s-%s" % (stamp, re.sub(r"[^A-Za-z0-9_.-]", "_", str(reason))[:40]))
    result = {"ok": True, "reason": reason, "dir": str(target), "accounts": []}
    try:
        target.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as error:
        return {"ok": False, "reason": reason, "error": str(error), "accounts": []}
    for label, src in _session_files(data_dir):
        item = {"account": label, "source": str(src), "exists": src.is_file()}
        if src.is_file():
            # 目录层级用账号名，避免不同账号同名文件互相覆盖。
            dst = target / label / "tg.session"
            item["ok"] = _sqlite_copy(src, dst)
            try:
                item["bytes"] = src.stat().st_size
            except OSError:
                item["bytes"] = 0
        else:
            item["ok"] = False
        result["accounts"].append(item)
    try:
        (target / "manifest.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass
    # 只保留最近 keep 份，避免快照本身吃满磁盘。
    result["pruned"] = _prune_snapshots(root, keep)
    event("session_snapshot", reason=reason, ok=result["ok"],
          accounts=[{"account": a["account"], "ok": a.get("ok"), "bytes": a.get("bytes")}
                    for a in result["accounts"]])
    return result


def _latest_snapshot(data_dir: Path, label: str) -> Optional[Path]:
    root = data_dir / "session-backups"
    if not root.is_dir():
        return None
    try:
        dirs = sorted([p for p in root.iterdir() if p.is_dir()],
                      key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return None
    for folder in dirs:
        candidate = folder / label / "tg.session"
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return None


def restore_missing_sessions(data_dir) -> list:
    """启动时只恢复“缺失”的 session，绝不覆盖仍然存在的文件。"""
    data_dir = Path(data_dir)
    restored = []
    for label, dst in _session_files(data_dir):
        if dst.exists() and dst.stat().st_size > 0:
            continue
        candidate = _latest_snapshot(data_dir, label)
        if not candidate:
            continue
        try:
            dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            shutil.copy2(candidate, dst)
            os.chmod(dst, 0o600)
            restored.append({"account": label, "from": str(candidate), "bytes": dst.stat().st_size})
            event("session_restore", account=label, ok=True,
                  source=str(candidate), bytes=dst.stat().st_size)
        except OSError as error:
            event("session_restore", account=label, ok=False, error=str(error))
    return restored


def system_snapshot(data_dir, base_dir=None) -> dict:
    """只读系统快照，不含凭据。"""
    data_dir = Path(data_dir)
    base = Path(base_dir or Path(__file__).resolve().parent)
    info = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "machine": platform.machine(),
        "pid": os.getpid(),
        "docker": os.path.exists("/.dockerenv") or str(os.environ.get("TG_DEPLOY_MODE", "")).lower() == "docker",
        "cwd": os.getcwd(),
        "base": str(base),
        "data": str(data_dir),
        "env": {k: os.environ.get(k) for k in
                ("TG_DEPLOY_MODE", "TG_PERSONA_HEALTH_TIMEOUT", "TZ", "HOSTNAME")},
    }
    try:
        info["loadavg"] = list(os.getloadavg())
    except OSError:
        pass
    try:
        mem = {}
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    mem[parts[0].rstrip(":")] = int(parts[1]) * 1024
        info["memory"] = {k: mem.get(k) for k in
                          ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree")}
    except OSError:
        pass
    try:
        usage = shutil.disk_usage(str(data_dir))
        info["disk"] = {"total": usage.total, "used": usage.used, "free": usage.free}
    except OSError:
        pass
    try:
        info["cpu_count"] = os.cpu_count()
    except Exception:
        pass
    # Docker 挂载类型（只读 /proc，不访问 Docker socket）。
    try:
        for line in Path("/proc/self/mountinfo").read_text(encoding="utf-8", errors="replace").splitlines():
            parts = line.split()
            if len(parts) >= 5 and parts[4] == "/app/data":
                tail = line.split(" - ", 1)[1].split() if " - " in line else []
                info["data_mount"] = {"root": parts[3], "fstype": tail[0] if tail else "",
                                      "source": tail[1] if len(tail) > 1 else ""}
                break
    except OSError:
        pass
    return info


def _json_file(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def docker_snapshot(data_dir) -> dict:
    data_dir = Path(data_dir)
    out = {"repair": _json_file(data_dir / "docker-repair.json"),
           "update": _json_file(data_dir / "update-state.json")}
    try:
        import subprocess
        if shutil.which("supervisorctl"):
            proc = subprocess.run(["supervisorctl", "status"], capture_output=True,
                                  text=True, timeout=10)
            out["supervisor_status"] = (proc.stdout or proc.stderr or "").strip()[:4000]
    except Exception as error:
        out["supervisor_status"] = "读取失败: %s" % error
    return out


def export_zip(data_dir, base_dir=None) -> bytes:
    """生成可下载的诊断包；所有文本再脱敏一次。"""
    data_dir = Path(data_dir)
    buf = io.BytesIO()
    files = {
        "system.json": json.dumps(system_snapshot(data_dir, base_dir), ensure_ascii=False, indent=2),
        "docker.json": json.dumps(docker_snapshot(data_dir), ensure_ascii=False, indent=2),
        "runtime.log": tail_runtime(1000),
        "diagnostic.jsonl": "\n".join(json.dumps(x, ensure_ascii=False) for x in tail_events(1000)),
        "sessions.json": json.dumps([
            {"account": label, "exists": path.is_file(),
             "bytes": path.stat().st_size if path.is_file() else 0,
             "mtime": int(path.stat().st_mtime) if path.is_file() else 0}
            for label, path in _session_files(data_dir)
        ], ensure_ascii=False, indent=2),
    }
    for name in ("update-state.json", "docker-repair.json"):
        raw = _json_file(data_dir / name)
        if raw is not None:
            files[name] = json.dumps(raw, ensure_ascii=False, indent=2)
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, text in files.items():
            zf.writestr(name, redact(text))
        zf.writestr("README.txt", redact(
            "TG Persona 诊断包\n"
            "包含系统信息、Docker/更新状态、运行日志、会话文件元数据和最近结构化事件。\n"
            "不包含 session 文件本身、数据库、API Key、面板密码或 Telegram 手机号。\n"))
    return buf.getvalue()
