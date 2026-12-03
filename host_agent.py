#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TG Persona 宿主 Agent。

只监听 Unix socket，供面板进程转发文件管理和命令执行请求。它不对外开
TCP 端口；Docker 部署时由宿主 systemd 运行，面板容器只挂 socket。
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import mimetypes
import os
import secrets
import shutil
import signal
import stat
import time
import uuid
from pathlib import Path
from typing import Iterable, List, Optional

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel

VERSION = "1.0.0"
ROOT = Path(os.environ.get("TG_AGENT_ROOT", "/")).resolve()
SOCKET_PATH = os.environ.get("TG_AGENT_SOCKET", "/run/tg-persona-agent/agent.sock")
TOKEN_FILE = os.environ.get("TG_AGENT_TOKEN_FILE", "/run/tg-persona-agent/token")
TRASH_DIR = Path(os.environ.get("TG_AGENT_TRASH", "/var/lib/tg-persona-agent/trash")).resolve()
MAX_READ = int(os.environ.get("TG_AGENT_MAX_READ", str(2 * 1024 * 1024)))
MAX_UPLOAD = int(os.environ.get("TG_AGENT_MAX_UPLOAD", str(512 * 1024 * 1024)))
MAX_EXEC_OUTPUT = int(os.environ.get("TG_AGENT_MAX_EXEC_OUTPUT", str(512 * 1024)))
DEFAULT_TIMEOUT = 30.0
MAX_TIMEOUT = 300.0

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


async def require_token(request: Request) -> None:
    expected = _read_token()
    if not expected:
        return
    supplied = request.headers.get("x-agent-token", "")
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
async def fs_download(path: str):
    target = _resolve(path, must_exist=True)
    if not target.is_file():
        raise HTTPException(400, "不是普通文件")
    media_type = mimetypes.guess_type(str(target))[0] or "application/octet-stream"
    return FileResponse(str(target), media_type=media_type, filename=target.name,
                        headers={"X-Content-Type-Options": "nosniff"})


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
            moved.append(str(dest))
        log.info("delete %s permanent=%s", target, body.permanent)
    return {"ok": True, "trash": moved}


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
