#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""面板侧「服务器管理」路由。

浏览器只和 FastAPI 面板通信；面板通过 Unix socket 把文件/命令请求转发给
宿主 root Agent。服务器页需要面板登录后再做一次密码解锁。
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
from pathlib import Path
from typing import Optional
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

log = logging.getLogger("persona.server")

AGENT_SOCKET = os.environ.get("TG_AGENT_SOCKET", "/run/tg-persona-agent/agent.sock")
AGENT_TOKEN_FILE = os.environ.get("TG_AGENT_TOKEN_FILE", "/run/tg-persona-agent/token")
UNLOCK_TTL = int(os.environ.get("TG_SERVER_UNLOCK_TTL", "1800"))
UNLOCK_MAX_FAILS = 5
UNLOCK_WINDOW = 600
UNLOCK_BLOCK = 600
COOKIE_NAME = "tg_server_token"
INSTALL_HINT = os.environ.get(
    "TG_SERVER_INSTALL_HINT",
    "curl -fsSL https://raw.githubusercontent.com/MakkaPakka518/TG-Persona/main/agent/install.sh | bash",
)

router = APIRouter(prefix="/api/server")

_unlock: dict = {}
_fails: dict = {}


class UnlockBody(BaseModel):
    password: str


class ExecBody(BaseModel):
    command: str
    timeout: float = 30
    cwd: str = "/"


class InstallBody(BaseModel):
    password: str


def _hash(value: str) -> str:
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()


def _panel(request: Request):
    import main
    return main


def _request_secure(request: Request) -> bool:
    try:
        return bool(_panel(request).request_https(request))
    except Exception:
        return False


def _read_agent_token() -> str:
    if not AGENT_TOKEN_FILE:
        return ""
    try:
        return Path(AGENT_TOKEN_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _agent_headers() -> dict:
    headers = {}
    token = _read_agent_token()
    if token:
        headers["x-agent-token"] = token
    return headers


def _client(timeout: Optional[float] = 60.0) -> httpx.AsyncClient:
    # timeout=None 表示流式上传/下载不设读写超时；0 会被 httpx 当成立即超时。
    limit = httpx.Timeout(None, connect=5.0) if timeout is None else httpx.Timeout(timeout, connect=5.0)
    return httpx.AsyncClient(
        transport=httpx.AsyncHTTPTransport(uds=AGENT_SOCKET),
        timeout=limit,
    )


def _agent_detail(response: httpx.Response) -> str:
    try:
        data = response.json()
        detail = data.get("detail") or data.get("error") or data.get("message")
        if detail:
            return str(detail)[:500]
    except Exception:
        pass
    text = (response.text or "").strip()
    return text[:500] or ("宿主 Agent 返回 %s" % response.status_code)


async def _agent_json(method: str, path: str, **kwargs) -> dict:
    try:
        async with _client() as client:
            response = await client.request(method, "http://agent" + path,
                                            headers=_agent_headers(), **kwargs)
    except (httpx.ConnectError, FileNotFoundError, OSError) as exc:
        raise HTTPException(503, "宿主 Agent 未安装或未启动：%s" % exc)
    if response.status_code >= 400:
        raise HTTPException(response.status_code, _agent_detail(response))
    try:
        return response.json()
    except Exception:
        raise HTTPException(502, "宿主 Agent 返回了无法解析的数据")


def _check_origin(request: Request) -> None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    origin = request.headers.get("origin")
    if origin:
        host = request.headers.get("host", "")
        if urlparse(origin).netloc != host:
            raise HTTPException(403, "跨站请求已拒绝")
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise HTTPException(403, "跨站请求已拒绝")


def _cleanup(now: Optional[float] = None) -> None:
    now = time.time() if now is None else now
    for token, rec in list(_unlock.items()):
        if rec.get("exp", 0) <= now:
            _unlock.pop(token, None)
    for key, rec in list(_fails.items()):
        if rec.get("until", 0) and rec["until"] <= now:
            _fails.pop(key, None)
        elif not rec.get("until") and now - rec.get("first", now) > UNLOCK_WINDOW:
            _fails.pop(key, None)


def _check_unlock_rate(panel_token: str) -> None:
    _cleanup()
    rec = _fails.get(_hash(panel_token))
    if rec and rec.get("until", 0) > time.time():
        raise HTTPException(429, "密码错误次数过多，请稍后再试")
    if rec and rec.get("until"):
        _fails.pop(_hash(panel_token), None)


def _record_fail(panel_token: str) -> None:
    key = _hash(panel_token)
    now = time.time()
    rec = _fails.get(key)
    if not rec or now - rec.get("first", now) > UNLOCK_WINDOW:
        rec = {"count": 0, "first": now, "until": 0}
    rec["count"] = int(rec.get("count", 0)) + 1
    if rec["count"] >= UNLOCK_MAX_FAILS:
        rec["until"] = now + UNLOCK_BLOCK
    _fails[key] = rec


def _unlocked(request: Request) -> bool:
    panel_token = request.cookies.get("panel_token", "")
    server_token = request.cookies.get(COOKIE_NAME, "")
    if not panel_token or not server_token:
        return False
    _cleanup()
    rec = _unlock.get(server_token)
    if not rec:
        return False
    if rec.get("exp", 0) <= time.time():
        _unlock.pop(server_token, None)
        return False
    return hmac.compare_digest(rec.get("panel", ""), _hash(panel_token))


def require_server_access(request: Request) -> None:
    _check_origin(request)
    panel_token = request.cookies.get("panel_token", "")
    if not panel_token:
        raise HTTPException(401, "未登录面板")
    if not _unlocked(request):
        raise HTTPException(403, "需要解锁服务器管理")


def _audit(request: Request, action: str, detail: dict) -> None:
    try:
        main = _panel(request)
        folder = main.DATA / "logs"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "server-audit.jsonl"
        if path.exists() and path.stat().st_size > 5 * 1024 * 1024:
            backup = path.with_suffix(".jsonl.1")
            os.replace(str(path), str(backup))
        record = {
            "ts": int(time.time()),
            "ip": (request.client.host if request.client else "")[:64],
            "action": action,
        }
        record.update(detail)
        with open(str(path), "a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False)[:4000] + "\n")
    except Exception as exc:
        log.warning("server audit write failed: %s", exc)


@router.get("/status")
async def server_status(request: Request):
    _check_origin(request)
    agent_installed = Path(AGENT_SOCKET).exists()
    agent = None
    error = ""
    if agent_installed:
        try:
            agent = await _agent_json("GET", "/v1/health")
        except HTTPException as exc:
            error = str(exc.detail)
        except Exception as exc:
            error = str(exc)
    return {
        "enabled": True,
        "agent_installed": agent_installed,
        "agent": agent,
        "agent_error": error,
        "unlocked": _unlocked(request),
        "install_hint": INSTALL_HINT,
        "unlock_ttl": UNLOCK_TTL,
    }


@router.post("/unlock")
async def server_unlock(body: UnlockBody, request: Request, response: Response):
    _check_origin(request)
    panel_token = request.cookies.get("panel_token", "")
    if not panel_token:
        raise HTTPException(401, "未登录面板")
    _check_unlock_rate(panel_token)
    main = _panel(request)
    valid = await asyncio.get_running_loop().run_in_executor(
        None, main.verify_password, str(body.password or ""))
    if not valid:
        _record_fail(panel_token)
        raise HTTPException(403, "面板密码错误")
    token = secrets.token_urlsafe(32)
    _unlock[token] = {"panel": _hash(panel_token), "exp": time.time() + UNLOCK_TTL}
    response.set_cookie(
        COOKIE_NAME, token, max_age=UNLOCK_TTL, httponly=True,
        samesite="lax", secure=_request_secure(request), path="/api/server",
    )
    _audit(request, "unlock", {})
    return {"ok": True, "expires_in": UNLOCK_TTL}


@router.post("/lock")
async def server_lock(request: Request, response: Response):
    _check_origin(request)
    token = request.cookies.get(COOKIE_NAME, "")
    if token:
        _unlock.pop(token, None)
    response.delete_cookie(COOKIE_NAME, path="/api/server")
    _audit(request, "lock", {})
    return {"ok": True}


@router.post("/agent/install")
async def install_agent(body: InstallBody, request: Request, response: Response):
    """从面板内安装/修复宿主 Agent（仅限 root + systemd 的宿主机部署）。"""
    _check_origin(request)
    panel_token = request.cookies.get("panel_token", "")
    if not panel_token:
        raise HTTPException(401, "未登录面板")
    _check_unlock_rate(panel_token)
    main = _panel(request)

    valid = await asyncio.get_running_loop().run_in_executor(
        None, main.verify_password, str(body.password or ""))
    if not valid:
        _record_fail(panel_token)
        raise HTTPException(403, "面板密码错误")

    if Path("/.dockerenv").exists():
        raise HTTPException(
            409,
            "当前面板运行在 Docker 容器里，容器内无法安装宿主 Agent；"
            "请在宿主机执行下方安装命令。",
        )
    if os.geteuid() != 0:
        raise HTTPException(409, "当前面板不是 root 运行，无法安装宿主 Agent；请用 root 或 systemd 部署。")

    script = Path(main.BASE) / "agent" / "install.sh"
    if not script.is_file():
        raise HTTPException(500, "项目里缺少 agent/install.sh，无法安装")

    env = os.environ.copy()
    env["TG_PANEL_DATA_DIR"] = str(main.DATA)
    env.setdefault("TG_AGENT_DIR", "/opt/tg-persona-agent")
    env.setdefault("TG_AGENT_DATA_DIR", "/var/lib/tg-persona-agent")
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            "bash", str(script), cwd=str(main.BASE), env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )
        output, _ = await asyncio.wait_for(proc.communicate(), timeout=180)
    except asyncio.TimeoutError:
        if proc is not None:
            try:
                os.killpg(proc.pid, 9)
            except ProcessLookupError:
                pass
        _audit(request, "agent_install", {"ok": False, "timeout": True})
        raise HTTPException(504, "安装超时（180 秒），请查看 systemctl status tg-persona-agent")
    except OSError as exc:
        raise HTTPException(500, "启动安装脚本失败：%s" % exc)
    text = (output or b"").decode("utf-8", "replace")
    if proc.returncode != 0:
        _audit(request, "agent_install", {"ok": False, "code": proc.returncode})
        raise HTTPException(500, "安装失败（退出码 {}）：\n{}".format(
            proc.returncode, text[-2000:] or "安装脚本没有输出"))

    token = secrets.token_urlsafe(32)
    _unlock[token] = {"panel": _hash(panel_token), "exp": time.time() + UNLOCK_TTL}
    response.set_cookie(
        COOKIE_NAME, token, max_age=UNLOCK_TTL, httponly=True,
        samesite="lax", secure=_request_secure(request), path="/api/server",
    )
    _audit(request, "agent_install", {"ok": True, "code": proc.returncode})
    return {"ok": True, "output": text[-4000:], "unlocked": True}


@router.get("/files", dependencies=[Depends(require_server_access)])
async def server_files(path: str = "/"):
    return await _agent_json("GET", "/v1/fs/list", params={"path": path})


@router.get("/files/read", dependencies=[Depends(require_server_access)])
async def server_read(path: str):
    return await _agent_json("GET", "/v1/fs/read", params={"path": path})


@router.get("/files/download", dependencies=[Depends(require_server_access)])
async def server_download(request: Request, path: str):
    client = _client(timeout=None)
    try:
        agent_request = client.build_request(
            "GET", "http://agent/v1/fs/download", params={"path": path},
            headers=_agent_headers(),
        )
        response = await client.send(agent_request, stream=True)
    except (httpx.ConnectError, FileNotFoundError, OSError) as exc:
        await client.aclose()
        raise HTTPException(503, "宿主 Agent 未安装或未启动：%s" % exc)
    if response.status_code >= 400:
        await response.aread()
        detail = _agent_detail(response)
        await response.aclose()
        await client.aclose()
        raise HTTPException(response.status_code, detail)

    headers = {"X-Content-Type-Options": "nosniff"}
    for name in ("content-disposition", "content-length"):
        value = response.headers.get(name)
        if value:
            headers[name] = value

    async def cleanup():
        await response.aclose()
        await client.aclose()

    _audit(request, "download", {"path": path})
    return StreamingResponse(
        response.aiter_raw(), status_code=response.status_code,
        media_type=response.headers.get("content-type") or "application/octet-stream",
        headers=headers, background=BackgroundTask(cleanup),
    )


@router.put("/files/upload", dependencies=[Depends(require_server_access)])
async def server_upload(request: Request, path: str, overwrite: bool = False):
    async def body_stream():
        async for chunk in request.stream():
            yield chunk

    try:
        async with _client(timeout=None) as client:
            response = await client.put(
                "http://agent/v1/fs/upload", params={"path": path, "overwrite": str(overwrite).lower()},
                headers=_agent_headers(), content=body_stream(),
            )
    except (httpx.ConnectError, FileNotFoundError, OSError) as exc:
        raise HTTPException(503, "宿主 Agent 未安装或未启动：%s" % exc)
    if response.status_code >= 400:
        raise HTTPException(response.status_code, _agent_detail(response))
    _audit(request, "upload", {"path": path, "size": response.json().get("size")})
    return response.json()


@router.put("/files/write", dependencies=[Depends(require_server_access)])
async def server_write(request: Request, path: str):
    data = await request.body()
    try:
        async with _client(timeout=None) as client:
            response = await client.put(
                "http://agent/v1/fs/write", params={"path": path},
                headers=_agent_headers(), content=data,
            )
    except (httpx.ConnectError, FileNotFoundError, OSError) as exc:
        raise HTTPException(503, "宿主 Agent 未安装或未启动：%s" % exc)
    if response.status_code >= 400:
        raise HTTPException(response.status_code, _agent_detail(response))
    _audit(request, "write", {"path": path, "size": len(data)})
    return response.json()


@router.post("/files/mkdir", dependencies=[Depends(require_server_access)])
async def server_mkdir(request: Request, body: dict):
    result = await _agent_json("POST", "/v1/fs/mkdir", json=body)
    _audit(request, "mkdir", {"path": body.get("path", "")})
    return result


@router.post("/files/rename", dependencies=[Depends(require_server_access)])
async def server_rename(request: Request, body: dict):
    result = await _agent_json("POST", "/v1/fs/rename", json=body)
    _audit(request, "rename", {"source": body.get("source", ""), "target": body.get("target", "")})
    return result


@router.post("/files/delete", dependencies=[Depends(require_server_access)])
async def server_delete(request: Request, body: dict):
    result = await _agent_json("POST", "/v1/fs/delete", json=body)
    _audit(request, "delete", {"paths": body.get("paths", [])[:20],
                               "permanent": bool(body.get("permanent"))})
    return result


@router.post("/exec", dependencies=[Depends(require_server_access)])
async def server_exec(request: Request, body: ExecBody):
    result = await _agent_json("POST", "/v1/exec", json=body.model_dump())
    _audit(request, "exec", {"command": body.command[:200], "code": result.get("code"),
                             "timed_out": result.get("timed_out")})
    return result
