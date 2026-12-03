#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TG Persona 宿主 Agent。

只监听 Unix socket，供面板进程转发文件管理和命令执行请求。它不对外开
TCP 端口；Docker 部署时由宿主 systemd 运行，面板容器只挂 socket。
"""
from __future__ import annotations

import asyncio
import fcntl
import hmac
import io
import json
import logging
import mimetypes
import os
import pty
import secrets
import shutil
import signal
import stat
import struct
import tarfile
import tempfile
import termios
import time
import uuid
import zipfile
from pathlib import Path
from typing import Iterable, List, Optional
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

VERSION = "1.2.0"
ROOT = Path(os.environ.get("TG_AGENT_ROOT", "/")).resolve()
SOCKET_PATH = os.environ.get("TG_AGENT_SOCKET", "/run/tg-persona-agent/agent.sock")
TOKEN_FILE = os.environ.get("TG_AGENT_TOKEN_FILE", "/run/tg-persona-agent/token")
TRASH_DIR = Path(os.environ.get("TG_AGENT_TRASH", "/var/lib/tg-persona-agent/trash")).resolve()
UPLOAD_DIR = Path(os.environ.get("TG_AGENT_UPLOADS", str(TRASH_DIR.parent / "uploads"))).resolve()
MAX_READ = int(os.environ.get("TG_AGENT_MAX_READ", str(2 * 1024 * 1024)))
MAX_UPLOAD = int(os.environ.get("TG_AGENT_MAX_UPLOAD", str(512 * 1024 * 1024)))
MAX_EXEC_OUTPUT = int(os.environ.get("TG_AGENT_MAX_EXEC_OUTPUT", str(512 * 1024)))
MAX_ARCHIVE = int(os.environ.get("TG_AGENT_MAX_ARCHIVE", str(2 * 1024 * 1024 * 1024)))
MAX_ARCHIVE_ENTRIES = int(os.environ.get("TG_AGENT_MAX_ARCHIVE_ENTRIES", "20000"))
DEFAULT_TIMEOUT = 30.0
MAX_TIMEOUT = 300.0
PTY_MAX_SESSIONS = int(os.environ.get("TG_AGENT_PTY_MAX", "4"))
PTY_IDLE_SECONDS = float(os.environ.get("TG_AGENT_PTY_IDLE", "1800"))
_pty_sessions = 0

log = logging.getLogger("tg-persona-agent")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

_DEFAULT_PROTECTED = (
    "/opt/tg-persona-agent",
    "/run/tg-persona-agent",
    "/var/lib/tg-persona-agent",
    "/opt/tg-persona/data/tg",
    "/opt/tg-persona/data/config.db",
    "/opt/tg-persona/data/panel_password.txt",
    "/opt/tg-persona/data/backups",
    "/var/lib/docker/volumes/tg-persona-data/_data/tg",
    "/var/lib/docker/volumes/tg-persona-data/_data/config.db",
    "/var/lib/docker/volumes/tg-persona-data/_data/panel_password.txt",
    "/var/lib/docker/volumes/tg-persona-data/_data/backups",
)
_DEFAULT_READONLY = ("/proc", "/sys", "/dev")


def _path_list(value: Optional[str], defaults: Iterable[str] = ()) -> List[Path]:
    raw = list(defaults) if value is None else [p for p in value.split(":") if p.strip()]
    out: List[Path] = []
    for item in raw:
        try:
            path = Path(item).expanduser().resolve()
        except OSError:
            continue
        if path not in out:
            out.append(path)
    return out


PROTECTED = _path_list(os.environ.get("TG_AGENT_PROTECTED"), _DEFAULT_PROTECTED)
READONLY = _path_list(os.environ.get("TG_AGENT_READONLY"), _DEFAULT_READONLY)


def _under(path: Path, base: Path) -> bool:
    try:
        path.relative_to(base)
        return True
    except ValueError:
        return False


def _is_protected(path: Path) -> bool:
    try:
        target = Path(os.path.realpath(str(path)))
    except OSError:
        target = path
    return any(_under(target, base) for base in PROTECTED)


def _is_readonly(path: Path) -> bool:
    try:
        target = Path(os.path.realpath(str(path)))
    except OSError:
        target = path
    return any(_under(target, base) for base in READONLY)


def _reject_symlink_components(path: Path) -> None:
    """Refuse a path if any existing component is a symlink.

    This mirrors the file manager's symlink policy: a symlink is shown as an
    entry, but it is never followed for read/write/download/delete.
    """
    try:
        relative = path.relative_to(ROOT)
    except ValueError:
        raise HTTPException(403, "路径不在允许的根目录内")
    current = ROOT
    for part in relative.parts:
        current = current / part
        try:
            st = os.lstat(str(current))
        except FileNotFoundError:
            break
        except OSError as exc:
            raise HTTPException(403, "无法读取路径: %s" % exc)
        if stat.S_ISLNK(st.st_mode):
            raise HTTPException(403, "路径包含符号链接，已拒绝")


def _resolve(raw: str, *, must_exist: bool = False) -> Path:
    text = str(raw or "/").strip()
    if not text:
        text = "/"
    if "\x00" in text:
        raise HTTPException(400, "路径包含非法字符")
    path = Path(text)
    if not path.is_absolute():
        path = ROOT / path
    path = Path(os.path.abspath(str(path)))
    if not _under(path, ROOT):
        raise HTTPException(403, "路径不在允许的根目录内")
    _reject_symlink_components(path)
    target = Path(os.path.realpath(str(path)))
    if not _under(target, ROOT):
        raise HTTPException(403, "路径解析后越出根目录")
    if _is_protected(target):
        raise HTTPException(403, "该路径受保护，不能在文件管理中访问")
    if must_exist and not target.exists():
        raise HTTPException(404, "路径不存在")
    return target


def _assert_writable(path: Path) -> None:
    if _is_readonly(path):
        raise HTTPException(403, "该目录为只读")


def _ensure_token() -> str:
    """Create a per-boot token in the runtime directory when possible."""
    if not TOKEN_FILE:
        return ""
    path = Path(TOKEN_FILE)
    try:
        if path.exists():
            return path.read_text(encoding="utf-8").strip()
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
        token = secrets.token_hex(32)
        path.write_text(token, encoding="utf-8")
        os.chmod(str(path), 0o600)
        return token
    except OSError as exc:
        log.warning("无法创建 Agent token: %s", exc)
        return ""


def _read_token() -> str:
    if not TOKEN_FILE:
        return ""
    try:
        return Path(TOKEN_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


async def require_token(request: Request = None, websocket: WebSocket = None) -> None:
    expected = _read_token()
    if not expected:
        return
    connection = request or websocket
    if connection is None:
        raise HTTPException(401, "Agent 鉴权失败")
    supplied = connection.headers.get("x-agent-token", "")
    if not hmac.compare_digest(supplied, expected):
        raise HTTPException(401, "Agent 鉴权失败")


app = FastAPI(title="TG Persona Host Agent", docs_url=None, redoc_url=None,
              openapi_url=None, dependencies=[Depends(require_token)])


class PathBody(BaseModel):
    path: str


class RenameBody(BaseModel):
    source: str
    target: str
    overwrite: bool = False


class DeleteBody(BaseModel):
    paths: List[str]
    permanent: bool = False


class RestoreBody(BaseModel):
    name: str
    target: Optional[str] = None
    overwrite: bool = False


class TrashDeleteBody(BaseModel):
    names: List[str] = []
    all: bool = False


class ArchiveBody(BaseModel):
    paths: List[str]
    format: str = "zip"
    name: str = ""


class ExtractBody(BaseModel):
    path: str
    dest: str
    overwrite: bool = False


class ChmodBody(BaseModel):
    path: str
    mode: str


class UploadInitBody(BaseModel):
    path: str
    size: int
    overwrite: bool = False


class UploadCompleteBody(BaseModel):
    upload_id: str


class ExecBody(BaseModel):
    command: str
    timeout: float = DEFAULT_TIMEOUT
    cwd: str = "/"


async def _to_thread(func, *args):
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, func, *args)


def _entry(path: Path, name: str, st: os.stat_result) -> dict:
    if stat.S_ISLNK(st.st_mode):
        kind = "link"
    elif stat.S_ISDIR(st.st_mode):
        kind = "dir"
    elif stat.S_ISREG(st.st_mode):
        kind = "file"
    else:
        kind = "other"
    return {
        "name": name,
        "path": str(path),
        "type": kind,
        "size": int(st.st_size),
        "mtime": int(st.st_mtime),
        "mode": oct(stat.S_IMODE(st.st_mode) & 0o777),
        "protected": _is_protected(path),
        "readonly": _is_readonly(path),
    }


def _trash_meta_path(name: str) -> Path:
    return TRASH_DIR / ".meta" / (name + ".json")


def _read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default if default is not None else {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.chmod(str(tmp), 0o600)
    os.replace(str(tmp), str(path))


def _trash_meta(name: str) -> dict:
    return _read_json(_trash_meta_path(name), {})


def _upload_meta_path(upload_id: str) -> Path:
    return UPLOAD_DIR / (upload_id + ".json")


def _upload_part_path(upload_id: str) -> Path:
    return UPLOAD_DIR / (upload_id + ".part")


def _upload_meta(upload_id: str) -> dict:
    if not upload_id or Path(upload_id).name != upload_id:
        raise HTTPException(400, "上传任务无效")
    data = _read_json(_upload_meta_path(upload_id), {})
    if not data or data.get("id") != upload_id:
        raise HTTPException(404, "上传任务不存在或已过期")
    return data


def _safe_member_name(name: str) -> str:
    raw = str(name or "").replace("\\", "/")
    if "\x00" in raw or raw.startswith("/"):
        raise HTTPException(400, "压缩包包含非法路径")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise HTTPException(400, "压缩包包含路径穿越")
    return "/".join(parts)


def _archive_filename(raw: str, fmt: str) -> str:
    suffix = "tar.gz" if fmt == "tar.gz" else "zip"
    name = Path(str(raw or "").strip()).name
    if not name:
        name = "archive-" + time.strftime("%Y%m%d-%H%M%S") + "." + suffix
    elif not name.endswith("." + suffix):
        name += "." + suffix
    return name


def _collect_archive_entries(paths: List[str]):
    entries = []
    used = set()
    total = 0
    for raw in paths:
        source = _resolve(raw, must_exist=True)
        if source == ROOT:
            raise HTTPException(400, "不能直接打包根目录")
        top = source.name or "root"
        if not source.is_dir():
            if source.is_symlink() or not source.is_file():
                raise HTTPException(400, "只能打包普通文件或目录")
            arc = top
            if arc in used:
                arc = "%s-%s" % (top, uuid.uuid4().hex[:6])
            used.add(arc)
            entries.append((source, arc, False))
            total += source.stat().st_size
            continue
        # 目录：手工遍历，跳过符号链接，保留空目录。
        for current, dirnames, filenames in os.walk(str(source)):
            dirnames[:] = [d for d in dirnames if not (Path(current) / d).is_symlink()]
            current_path = Path(current)
            if _is_protected(current_path):
                raise HTTPException(403, "压缩目录包含受保护路径")
            rel = current_path.relative_to(source)
            arc_dir = top if str(rel) == "." else top + "/" + rel.as_posix()
            if arc_dir in used:
                arc_dir = "%s-%s" % (arc_dir, uuid.uuid4().hex[:6])
            used.add(arc_dir)
            entries.append((current_path, arc_dir, True))
            for filename in filenames:
                child = current_path / filename
                if _is_protected(child):
                    raise HTTPException(403, "压缩目录包含受保护路径")
                if child.is_symlink() or not child.is_file():
                    continue
                arc = arc_dir + "/" + filename
                if arc in used:
                    arc = arc_dir + "/" + filename + "-" + uuid.uuid4().hex[:6]
                used.add(arc)
                entries.append((child, arc, False))
                total += child.stat().st_size
                if len(entries) > MAX_ARCHIVE_ENTRIES:
                    raise HTTPException(413, "压缩文件数量超过上限")
                if total > MAX_ARCHIVE:
                    raise HTTPException(413, "压缩内容超过上限")
    if len(entries) > MAX_ARCHIVE_ENTRIES:
        raise HTTPException(413, "压缩文件数量超过上限")
    if total > MAX_ARCHIVE:
        raise HTTPException(413, "压缩内容超过上限")
    return entries


def _spool_iter(handle):
    try:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            yield chunk
    finally:
        try:
            handle.close()
        except Exception:
            pass


def _file_download_headers(target: Path) -> dict:
    return {
        "X-Content-Type-Options": "nosniff",
        "Accept-Ranges": "bytes",
        "Content-Disposition": "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (
            quote(target.name, safe=""), quote(target.name, safe="")),
    }


def _ws_token_ok(websocket: WebSocket) -> bool:
    expected = _read_token()
    if not expected:
        return True
    supplied = websocket.headers.get("x-agent-token", "")
    return hmac.compare_digest(supplied, expected)


def _set_winsize(fd: int, rows: int, cols: int) -> None:
    rows = max(8, min(int(rows or 24), 200))
    cols = max(20, min(int(cols or 100), 500))
    try:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    except OSError:
        pass


def _pty_env() -> dict:
    env = dict(os.environ)
    env["TERM"] = "xterm-256color"
    env["COLORTERM"] = "truecolor"
    env.setdefault("LANG", "C.UTF-8")
    return env


def _pty_preexec() -> None:
    # 让子进程成为会话首进程，并把当前 stdin 变成控制终端；
    # 这样 bash 才有作业控制、方向键和 Ctrl+C 行为。
    os.setsid()
    try:
        fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    except OSError:
        pass


async def _stop_process(proc: asyncio.subprocess.Process) -> None:
    # 交互式 bash 会忽略 SIGTERM，直接 SIGKILL 才能保证关闭页签后
    # 不留下 root shell，也不会让 WebSocket 清理一直等下去。
    if proc.returncode is not None:
        return
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    try:
        await asyncio.wait_for(proc.wait(), timeout=1)
    except (asyncio.TimeoutError, asyncio.CancelledError):
        pass


@app.websocket("/v1/pty")
async def pty_socket(websocket: WebSocket):
    global _pty_sessions
    if not _ws_token_ok(websocket):
        await websocket.close(code=4401, reason="Agent 鉴权失败")
        return
    if _pty_sessions >= PTY_MAX_SESSIONS:
        await websocket.close(code=1013, reason="终端会话过多，请稍后再试")
        return
    await websocket.accept()
    try:
        cwd = _resolve(websocket.query_params.get("cwd", "/"), must_exist=True)
        if not cwd.is_dir():
            raise HTTPException(400, "工作目录不是目录")
    except HTTPException as exc:
        await websocket.send_text(json.dumps(
            {"type": "error", "message": str(exc.detail)}, ensure_ascii=False))
        await websocket.close(code=1008)
        return

    shell = os.environ.get("TG_AGENT_SHELL", "/bin/bash")
    if not os.path.exists(shell):
        shell = "/bin/sh"
    master, slave = pty.openpty()
    _set_winsize(master, 24, 100)
    proc = None
    _pty_sessions += 1
    log.info("pty open cwd=%s shell=%s", cwd, shell)
    try:
        # 不使用 pty.fork()，避免从 uvicorn 线程进程里直接 fork Python；
        # 子进程仍是独立会话，并把 slave 作为控制终端。
        proc = await asyncio.create_subprocess_exec(
            shell, "-l", cwd=str(cwd), stdin=slave, stdout=slave, stderr=slave,
            env=_pty_env(), preexec_fn=_pty_preexec, close_fds=True,
        )
        os.close(slave)
        loop = asyncio.get_running_loop()
        last_activity = loop.time()

        async def read_output() -> None:
            nonlocal last_activity
            while True:
                try:
                    chunk = await loop.run_in_executor(None, os.read, master, 65536)
                except OSError:
                    return
                if not chunk:
                    return
                last_activity = loop.time()
                try:
                    await websocket.send_bytes(chunk)
                except Exception:
                    return

        async def read_input() -> None:
            nonlocal last_activity
            while True:
                message = await websocket.receive()
                if message.get("type") == "websocket.disconnect":
                    return
                data = message.get("bytes")
                text = message.get("text")
                if text is not None:
                    try:
                        control = json.loads(text)
                    except ValueError:
                        control = None
                    if isinstance(control, dict) and control.get("type") == "resize":
                        _set_winsize(master, control.get("rows", 24), control.get("cols", 100))
                        last_activity = loop.time()
                        continue
                    if isinstance(control, dict) and control.get("type") == "ping":
                        last_activity = loop.time()
                        continue
                    data = text.encode("utf-8")
                if not data:
                    continue
                last_activity = loop.time()
                try:
                    await loop.run_in_executor(None, os.write, master, data)
                except OSError:
                    return

        tasks = {asyncio.create_task(read_output()), asyncio.create_task(read_input())}
        idle_timeout = False
        while tasks:
            done, pending = await asyncio.wait(
                tasks, timeout=5, return_when=asyncio.FIRST_COMPLETED)
            if done:
                break
            if loop.time() - last_activity >= PTY_IDLE_SECONDS:
                idle_timeout = True
                break
        for task in tasks:
            task.cancel()
        if idle_timeout:
            try:
                await websocket.send_text(json.dumps(
                    {"type": "error", "message": "终端空闲超时，请重新连接"}, ensure_ascii=False))
            except Exception:
                pass
    except Exception as exc:
        log.warning("pty failed cwd=%s: %s", cwd, exc)
        try:
            await websocket.send_text(json.dumps(
                {"type": "error", "message": diagnostics_message(exc)}, ensure_ascii=False))
        except Exception:
            pass
    finally:
        if proc is not None:
            await _stop_process(proc)
        try:
            os.close(master)
        except OSError:
            pass
        _pty_sessions = max(0, _pty_sessions - 1)
        try:
            await websocket.close()
        except Exception:
            pass
        log.info("pty close cwd=%s", cwd)


def diagnostics_message(exc: Exception) -> str:
    text = str(exc or "").strip()
    return text[:500] or "终端启动失败"


@app.get("/v1/health")
async def health():
    token = _read_token()
    return {
        "ok": True,
        "version": VERSION,
        "root": str(ROOT),
        "trash": str(TRASH_DIR),
        "protected": [str(p) for p in PROTECTED],
        "readonly": [str(p) for p in READONLY],
        "token_required": bool(token),
    }


@app.get("/v1/fs/list")
async def fs_list(path: str = "/"):
    target = _resolve(path, must_exist=True)
    if not target.is_dir():
        raise HTTPException(400, "不是目录")
    entries = []
    try:
        with os.scandir(str(target)) as it:
            for item in it:
                try:
                    st = item.stat(follow_symlinks=False)
                except OSError:
                    continue
                entries.append(_entry(Path(item.path), item.name, st))
    except PermissionError:
        raise HTTPException(403, "没有权限读取该目录")
    entries.sort(key=lambda e: (0 if e["type"] == "dir" else 1, e["name"].lower()))
    parent = None if target == ROOT else str(target.parent)
    return {"path": str(target), "parent": parent, "entries": entries}


@app.get("/v1/fs/stat")
async def fs_stat(path: str):
    target = _resolve(path, must_exist=True)
    st = target.lstat()
    data = _entry(target, target.name or str(target), st)
    data["is_dir"] = target.is_dir()
    data["is_file"] = target.is_file()
    return data


@app.get("/v1/fs/read")
async def fs_read(path: str):
    target = _resolve(path, must_exist=True)
    if not target.is_file():
        raise HTTPException(400, "不是普通文件")
    if target.stat().st_size > MAX_READ:
        raise HTTPException(413, "文件超过预览上限（%d MB）" % (MAX_READ // 1024 // 1024))
    data = await _to_thread(target.read_bytes)
    if b"\x00" in data:
        raise HTTPException(415, "二进制文件请直接下载")
    try:
        content = data.decode("utf-8")
    except UnicodeDecodeError:
        content = data.decode("utf-8", errors="replace")
    return {"path": str(target), "content": content, "size": len(data),
            "mtime": int(target.stat().st_mtime)}


@app.put("/v1/fs/write")
async def fs_write(request: Request, path: str):
    target = _resolve(path)
    _assert_writable(target)
    if target.exists() and target.is_dir():
        raise HTTPException(400, "目标是目录")
    data = await request.body()
    if len(data) > MAX_READ:
        raise HTTPException(413, "文本文件超过保存上限（%d MB）" % (MAX_READ // 1024 // 1024))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / (".tgp-write-" + uuid.uuid4().hex)
    try:
        await _to_thread(tmp.write_bytes, data)
        os.replace(str(tmp), str(target))
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    log.info("write %s (%d bytes)", target, len(data))
    return {"ok": True, "path": str(target), "size": len(data)}


@app.put("/v1/fs/upload")
async def fs_upload(request: Request, path: str, overwrite: bool = False):
    target = _resolve(path)
    _assert_writable(target)
    if target.exists() and target.is_dir():
        raise HTTPException(400, "目标是目录")
    if target.exists() and not overwrite:
        raise HTTPException(409, "目标已存在")
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.parent / (".tgp-upload-" + uuid.uuid4().hex)
    total = 0
    try:
        with open(str(tmp), "wb") as fh:
            async for chunk in request.stream():
                if not chunk:
                    continue
                total += len(chunk)
                if total > MAX_UPLOAD:
                    raise HTTPException(413, "文件超过上传上限（%d MB）" % (MAX_UPLOAD // 1024 // 1024))
                await _to_thread(fh.write, chunk)
        os.replace(str(tmp), str(target))
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
    log.info("upload %s (%d bytes)", target, total)
    return {"ok": True, "path": str(target), "size": total}


@app.get("/v1/fs/download")
async def fs_download(request: Request, path: str):
    target = _resolve(path, must_exist=True)
    if not target.is_file():
        raise HTTPException(400, "不是普通文件")
    media_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
    size = target.stat().st_size
    range_header = (request.headers.get("range") or "").strip()
    base_headers = _file_download_headers(target)
    if range_header:
        if not range_header.lower().startswith("bytes="):
            raise HTTPException(416, "Range 请求无效", headers={"Content-Range": "bytes */%d" % size})
        spec = range_header[6:].split(",", 1)[0].strip()
        try:
            start_text, end_text = spec.split("-", 1)
            if start_text == "":
                suffix = int(end_text)
                if suffix <= 0:
                    raise ValueError
                start = max(0, size - suffix)
                end = size - 1
            else:
                start = int(start_text)
                end = int(end_text) if end_text else size - 1
            if start < 0 or end < start or start >= size:
                raise ValueError
            end = min(end, size - 1)
        except (ValueError, TypeError):
            raise HTTPException(416, "Range 超出文件范围", headers={"Content-Range": "bytes */%d" % size})

        def ranged():
            remaining = end - start + 1
            with open(str(target), "rb") as handle:
                handle.seek(start)
                while remaining > 0:
                    chunk = handle.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        headers = dict(base_headers)
        headers["Content-Range"] = "bytes %d-%d/%d" % (start, end, size)
        headers["Content-Length"] = str(end - start + 1)
        return StreamingResponse(ranged(), status_code=206, media_type=media_type, headers=headers)

    return FileResponse(str(target), media_type=media_type, filename=target.name,
                        headers=base_headers)


@app.post("/v1/fs/mkdir")
async def fs_mkdir(body: PathBody):
    target = _resolve(body.path)
    _assert_writable(target)
    if target.exists():
        raise HTTPException(409, "目标已存在")
    target.mkdir(parents=False, exist_ok=False)
    log.info("mkdir %s", target)
    return {"ok": True, "path": str(target)}


@app.post("/v1/fs/rename")
async def fs_rename(body: RenameBody):
    source = _resolve(body.source, must_exist=True)
    target = _resolve(body.target)
    if source == ROOT:
        raise HTTPException(400, "不能重命名根目录")
    _assert_writable(source)
    _assert_writable(target)
    if target.exists() and not body.overwrite:
        raise HTTPException(409, "目标已存在")
    os.replace(str(source), str(target))
    log.info("rename %s -> %s", source, target)
    return {"ok": True, "source": str(source), "target": str(target)}


@app.post("/v1/fs/delete")
async def fs_delete(body: DeleteBody):
    if not body.paths:
        raise HTTPException(400, "没有要删除的路径")
    if len(body.paths) > 100:
        raise HTTPException(400, "一次最多删除 100 项")
    moved = []
    for raw in body.paths:
        target = _resolve(raw, must_exist=True)
        if target == ROOT:
            raise HTTPException(400, "不能删除根目录")
        _assert_writable(target)
        if body.permanent:
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(str(target))
            else:
                target.unlink()
        else:
            TRASH_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
            dest = TRASH_DIR / (time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8] + "-" + target.name)
            shutil.move(str(target), str(dest))
            try:
                _write_json(_trash_meta_path(dest.name), {
                    "name": dest.name,
                    "original": str(target),
                    "deleted_at": int(time.time()),
                    "type": "dir" if dest.is_dir() else "file",
                })
            except OSError as exc:
                log.warning("trash metadata failed for %s: %s", dest, exc)
            moved.append(str(dest))
        log.info("delete %s permanent=%s", target, body.permanent)
    return {"ok": True, "trash": moved}


@app.get("/v1/fs/trash")
async def fs_trash_list():
    items = []
    if TRASH_DIR.exists():
        try:
            children = sorted(TRASH_DIR.iterdir(), key=lambda p: p.lstat().st_mtime, reverse=True)
        except OSError:
            children = []
        for entry in children:
            if entry.name == ".meta" or entry.is_symlink():
                continue
            meta = _trash_meta(entry.name)
            try:
                st = entry.lstat()
            except OSError:
                continue
            items.append({
                "name": entry.name,
                "original": meta.get("original"),
                "deleted_at": meta.get("deleted_at") or int(st.st_mtime),
                "type": "dir" if entry.is_dir() else "file",
                "size": int(st.st_size),
            })
    return {"items": items, "trash": str(TRASH_DIR)}


@app.post("/v1/fs/trash/restore")
async def fs_trash_restore(body: RestoreBody):
    name = str(body.name or "")
    if not name or Path(name).name != name or name.startswith("."):
        raise HTTPException(400, "回收站条目无效")
    source = TRASH_DIR / name
    if source.is_symlink() or not source.exists():
        raise HTTPException(404, "回收站条目不存在")
    meta = _trash_meta(name)
    raw_target = body.target or meta.get("original")
    if not raw_target:
        raise HTTPException(400, "该条目缺少原始路径，请指定恢复位置")
    target = _resolve(str(raw_target))
    if target == ROOT:
        raise HTTPException(400, "不能恢复到根目录")
    _assert_writable(target)
    if target.exists() and not body.overwrite:
        raise HTTPException(409, "恢复位置已存在")
    if target.exists() and body.overwrite:
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(str(target))
        else:
            target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(target))
    try:
        _trash_meta_path(name).unlink()
    except OSError:
        pass
    log.info("restore %s -> %s", name, target)
    return {"ok": True, "name": name, "path": str(target)}


@app.post("/v1/fs/trash/delete")
async def fs_trash_delete(body: TrashDeleteBody):
    names = list(body.names or [])
    if body.all:
        names = []
        if TRASH_DIR.exists():
            names = [p.name for p in TRASH_DIR.iterdir() if p.name != ".meta" and not p.is_symlink()]
    if not names:
        raise HTTPException(400, "没有要清理的条目")
    if len(names) > 500:
        raise HTTPException(400, "一次最多清理 500 项")
    removed = 0
    for name in names:
        if not name or Path(name).name != name or name.startswith("."):
            continue
        entry = TRASH_DIR / name
        if entry.is_symlink():
            entry.unlink()
        elif entry.is_dir():
            shutil.rmtree(str(entry))
        elif entry.exists():
            entry.unlink()
        try:
            _trash_meta_path(name).unlink()
        except OSError:
            pass
        removed += 1
    if body.all:
        meta_dir = TRASH_DIR / ".meta"
        if meta_dir.exists():
            for item in meta_dir.iterdir():
                try:
                    item.unlink()
                except OSError:
                    pass
    return {"ok": True, "removed": removed}


@app.post("/v1/fs/archive")
async def fs_archive(body: ArchiveBody):
    if not body.paths:
        raise HTTPException(400, "没有要压缩的路径")
    if len(body.paths) > 200:
        raise HTTPException(400, "一次最多压缩 200 项")
    fmt = "tar.gz" if str(body.format).lower() in ("tar.gz", "tgz", "tar") else "zip"
    entries = await _to_thread(_collect_archive_entries, body.paths)
    spool = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    try:
        if fmt == "zip":
            with zipfile.ZipFile(spool, "w", compression=zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
                for path, arcname, is_dir in entries:
                    if is_dir:
                        archive.writestr(arcname.rstrip("/") + "/", b"")
                    else:
                        archive.write(str(path), arcname)
            media_type = "application/zip"
        else:
            with tarfile.open(fileobj=spool, mode="w:gz") as archive:
                for path, arcname, is_dir in entries:
                    archive.add(str(path), arcname=arcname, recursive=False)
            media_type = "application/gzip"
        size = spool.tell()
        spool.seek(0)
        filename = _archive_filename(body.name, fmt)
        disposition = "attachment; filename=\"archive.%s\"; filename*=UTF-8''%s" % (
            "tar.gz" if fmt == "tar.gz" else "zip", quote(filename, safe=""))
        headers = {
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": disposition,
            "Content-Length": str(size),
        }
        log.info("archive %d entries -> %s (%d bytes)", len(entries), filename, size)
        return StreamingResponse(_spool_iter(spool), media_type=media_type, headers=headers)
    except Exception:
        try:
            spool.close()
        except Exception:
            pass
        raise


@app.post("/v1/fs/extract")
async def fs_extract(body: ExtractBody):
    archive_path = _resolve(body.path, must_exist=True)
    if not archive_path.is_file():
        raise HTTPException(400, "不是普通文件")
    lower = archive_path.name.lower()
    if lower.endswith(".zip"):
        kind = "zip"
    elif lower.endswith(".tar.gz") or lower.endswith(".tgz") or lower.endswith(".tar"):
        kind = "tar"
    else:
        raise HTTPException(400, "只支持 zip / tar.gz")
    dest = _resolve(body.dest)
    _assert_writable(dest)
    if dest.exists() and not dest.is_dir():
        raise HTTPException(400, "解压目标不是目录")
    dest.mkdir(parents=True, exist_ok=True, mode=0o755)
    extracted = 0
    total = 0

    def write_member(name: str, source, size_hint: int = 0, is_dir: bool = False):
        nonlocal extracted, total
        safe_name = _safe_member_name(name)
        if not safe_name:
            return
        target = _resolve(str(dest / safe_name))
        _assert_writable(target)
        if is_dir:
            if target.exists() and not target.is_dir():
                raise HTTPException(409, "解压路径冲突：%s" % safe_name)
            target.mkdir(parents=True, exist_ok=True)
            return
        if target.exists() and not body.overwrite:
            raise HTTPException(409, "目标已存在：%s" % safe_name)
        if size_hint and total + size_hint > MAX_ARCHIVE:
            raise HTTPException(413, "解压内容超过上限")
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.parent / (".tgp-extract-" + uuid.uuid4().hex)
        try:
            with open(str(tmp), "wb") as out:
                while True:
                    chunk = source.read(1024 * 1024)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > MAX_ARCHIVE:
                        raise HTTPException(413, "解压内容超过上限")
                    out.write(chunk)
            os.replace(str(tmp), str(target))
        finally:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
        extracted += 1

    try:
        if kind == "zip":
            with zipfile.ZipFile(str(archive_path)) as archive:
                for info in archive.infolist():
                    if len(info.filename) > 4096:
                        raise HTTPException(400, "压缩包文件名过长")
                    mode = (info.external_attr >> 16) & 0o170000
                    if mode == 0o120000:
                        raise HTTPException(400, "压缩包包含符号链接")
                    if info.is_dir():
                        write_member(info.filename, None, is_dir=True)
                    else:
                        with archive.open(info) as source:
                            write_member(info.filename, source, info.file_size)
        else:
            with tarfile.open(str(archive_path), "r:*") as archive:
                for member in archive:
                    if member.issym() or member.islnk():
                        raise HTTPException(400, "压缩包包含链接文件")
                    if member.isdir():
                        write_member(member.name, None, is_dir=True)
                    elif member.isfile():
                        source = archive.extractfile(member)
                        if source is None:
                            continue
                        with source:
                            write_member(member.name, source, member.size)
    except HTTPException:
        raise
    except (zipfile.BadZipFile, tarfile.TarError) as exc:
        raise HTTPException(400, "压缩包无法读取：%s" % exc)
    log.info("extract %s -> %s (%d files)", archive_path, dest, extracted)
    return {"ok": True, "path": str(archive_path), "dest": str(dest), "files": extracted}


@app.post("/v1/fs/chmod")
async def fs_chmod(body: ChmodBody):
    target = _resolve(body.path, must_exist=True)
    _assert_writable(target)
    text = str(body.mode or "").strip().lower()
    if text.startswith("0o"):
        text = text[2:]
    if not text or len(text) > 4:
        raise HTTPException(400, "权限格式应为 644 / 755 这类八进制")
    try:
        mode = int(text, 8)
    except ValueError:
        raise HTTPException(400, "权限格式应为八进制")
    if mode < 0 or mode > 0o7777:
        raise HTTPException(400, "权限超出范围")
    os.chmod(str(target), mode)
    log.info("chmod %s %s", target, oct(mode))
    return {"ok": True, "path": str(target), "mode": oct(mode)}


@app.post("/v1/fs/upload/init")
async def fs_upload_init(body: UploadInitBody):
    target = _resolve(body.path)
    _assert_writable(target)
    if target.exists() and target.is_dir():
        raise HTTPException(400, "目标是目录")
    if target.exists() and not body.overwrite:
        raise HTTPException(409, "目标已存在")
    size = int(body.size)
    if size < 0 or size > MAX_UPLOAD:
        raise HTTPException(413, "文件超过上传上限（%d MB）" % (MAX_UPLOAD // 1024 // 1024))
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    # 同一目标、同一大小可以续传；页面刷新后也能接着传。
    for meta_file in UPLOAD_DIR.glob("*.json"):
        data = _read_json(meta_file, {})
        if (data.get("target") == str(target) and int(data.get("size", -1)) == size
                and bool(data.get("overwrite")) == bool(body.overwrite)):
            part = _upload_part_path(str(data.get("id", "")))
            if part.exists():
                offset = part.stat().st_size
                return {"ok": True, "upload_id": data["id"], "offset": offset, "resumed": True}
    upload_id = uuid.uuid4().hex
    part = _upload_part_path(upload_id)
    part.touch(mode=0o600)
    _write_json(_upload_meta_path(upload_id), {
        "id": upload_id,
        "target": str(target),
        "size": size,
        "overwrite": bool(body.overwrite),
        "created": int(time.time()),
    })
    log.info("upload init %s (%d bytes)", target, size)
    return {"ok": True, "upload_id": upload_id, "offset": 0, "resumed": False}


@app.get("/v1/fs/upload/status")
async def fs_upload_status(upload_id: str):
    data = _upload_meta(upload_id)
    part = _upload_part_path(upload_id)
    offset = part.stat().st_size if part.exists() else 0
    return {"ok": True, "upload_id": upload_id, "offset": offset, "size": data.get("size"),
            "target": data.get("target")}


@app.put("/v1/fs/upload/chunk")
async def fs_upload_chunk(request: Request, upload_id: str, offset: int):
    data = _upload_meta(upload_id)
    part = _upload_part_path(upload_id)
    part.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    current = part.stat().st_size if part.exists() else 0
    if offset != current:
        return JSONResponse(status_code=409, content={
            "detail": "上传偏移不一致", "offset": current, "expected": offset})
    chunk = await request.body()
    if not chunk:
        return {"ok": True, "offset": current}
    if current + len(chunk) > int(data.get("size", 0)):
        raise HTTPException(413, "分片超过声明的文件大小")
    with open(str(part), "ab") as handle:
        await _to_thread(handle.write, chunk)
    new_offset = current + len(chunk)
    return {"ok": True, "offset": new_offset}


@app.post("/v1/fs/upload/complete")
async def fs_upload_complete(body: UploadCompleteBody):
    data = _upload_meta(body.upload_id)
    part = _upload_part_path(body.upload_id)
    if not part.exists():
        raise HTTPException(404, "上传分片不存在")
    actual = part.stat().st_size
    if actual != int(data.get("size", -1)):
        raise HTTPException(409, "文件未传完", headers={"X-Upload-Offset": str(actual)})
    target = _resolve(str(data.get("target", "")))
    _assert_writable(target)
    if target.exists() and not data.get("overwrite"):
        raise HTTPException(409, "目标已存在")
    if target.exists():
        if target.is_dir() and not target.is_symlink():
            shutil.rmtree(str(target))
        else:
            target.unlink()
    target.parent.mkdir(parents=True, exist_ok=True)
    os.replace(str(part), str(target))
    try:
        _upload_meta_path(body.upload_id).unlink()
    except OSError:
        pass
    log.info("upload complete %s (%d bytes)", target, actual)
    return {"ok": True, "path": str(target), "size": actual}


@app.delete("/v1/fs/upload/{upload_id}")
async def fs_upload_cancel(upload_id: str):
    _upload_meta(upload_id)
    part = _upload_part_path(upload_id)
    try:
        if part.exists():
            part.unlink()
        _upload_meta_path(upload_id).unlink()
    except OSError:
        pass
    return {"ok": True}


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + "\n...[输出已截断]"


@app.post("/v1/exec")
async def exec_command(body: ExecBody):
    command = str(body.command or "").strip()
    if not command:
        raise HTTPException(400, "命令不能为空")
    timeout = min(max(float(body.timeout or DEFAULT_TIMEOUT), 0.1), MAX_TIMEOUT)
    cwd = _resolve(body.cwd or "/", must_exist=True)
    if not cwd.is_dir():
        raise HTTPException(400, "工作目录不是目录")
    started = time.monotonic()
    proc = await asyncio.create_subprocess_shell(
        command, cwd=str(cwd), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        start_new_session=True,
    )
    timed_out = False
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        stdout, stderr = await proc.communicate()
    except asyncio.CancelledError:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        raise
    out = _truncate(stdout.decode("utf-8", errors="replace"), MAX_EXEC_OUTPUT)
    err = _truncate(stderr.decode("utf-8", errors="replace"), MAX_EXEC_OUTPUT)
    duration = round(time.monotonic() - started, 3)
    log.info("exec cwd=%s timeout=%s code=%s cmd=%s", cwd, timed_out, proc.returncode, command[:200])
    return {"code": proc.returncode, "stdout": out, "stderr": err,
            "timed_out": timed_out, "duration": duration}


@app.on_event("startup")
async def startup_event():
    _ensure_token()
    try:
        TRASH_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    except OSError as exc:
        log.warning("无法创建回收站目录: %s", exc)
    log.info("host agent ready root=%s socket=%s", ROOT, SOCKET_PATH)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, uds=SOCKET_PATH, log_level="info", access_log=False)
