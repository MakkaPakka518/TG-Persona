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
import ipaddress
import json
import logging
import os
import re
import secrets
import time
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urlsplit

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, WebSocket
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
_install_jobs: dict = {}
_install_current: dict = {}
INSTALL_TIMEOUT = 300.0
AGENT_MIN_VERSION = "1.2.0"
INSTALL_JOB_KEEP = 20
INSTALL_STEPS = (
    ("precheck", "检查环境"),
    ("prepare", "创建目录"),
    ("source", "写入 Agent"),
    ("deps", "安装依赖"),
    ("service", "配置服务"),
    ("start", "启动 Agent"),
    ("done", "完成"),
)
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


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


def _ws_headers_kwarg(module) -> str:
    """websockets 14 起把 extra_headers 改名为 additional_headers。"""
    try:
        major = int(str(getattr(module, "__version__", "0")).split(".", 1)[0])
    except (TypeError, ValueError):
        major = 0
    return "additional_headers" if major >= 14 else "extra_headers"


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


def _is_loopback_peer(host: str) -> bool:
    """识别回环地址；双栈监听下 IPv4 回环可能是 ::ffff:127.0.0.1。"""
    try:
        addr = ipaddress.ip_address(str(host or "").strip())
        mapped = getattr(addr, "ipv4_mapped", None)
        if mapped is not None:
            addr = mapped
        return addr.is_loopback
    except ValueError:
        return False


def _request_host(request: Request) -> str:
    """取浏览器实际访问的 Host；反代会话优先用可信代理带来的 X-Forwarded-Host。"""
    host = request.headers.get("host", "")
    peer = request.client.host if request.client else ""
    try:
        trusted = _panel(request)._trusted_ip(peer) or _is_loopback_peer(peer)
    except Exception:
        trusted = _is_loopback_peer(peer)
    if trusted:
        forwarded = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
        if forwarded:
            host = forwarded
    return host


def _host_matches_origin(origin: str, host: str) -> bool:
    """比较 Origin 与 Host，忽略 80/443 默认端口；Host 可以带端口。"""
    try:
        target = urlsplit(str(origin or "").strip())
        if target.scheme not in ("http", "https") or not target.hostname:
            return False
        origin_name = target.hostname.rstrip(".").lower()
        origin_port = target.port or (443 if target.scheme == "https" else 80)
    except ValueError:
        return False
    raw = str(host or "").split(",")[0].strip().lower()
    if not raw:
        return False
    if raw.startswith("["):
        end = raw.find("]")
        if end < 0:
            return False
        name = raw[1:end]
        tail = raw[end + 1:]
        if tail and not tail.startswith(":"):
            return False
        port = tail[1:] if tail else ""
    else:
        if raw.count(":") > 1:
            return False
        name, _, port = raw.rpartition(":") if ":" in raw else (raw, "", "")
    name = name.rstrip(".").lower()
    if not name or name != origin_name:
        return False
    if not port:
        return True
    if not port.isdigit() or not 1 <= int(port) <= 65535:
        return False
    return int(port) == origin_port


def _check_origin(request: Request) -> None:
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    # 浏览器明确标记 same-origin 时直接放行：Cloudflare Worker / 多层反代
    # 可能改写回源的 Host，但浏览器看到的页面与接口仍是同一个 Origin。
    site = request.headers.get("sec-fetch-site", "").strip().lower()
    if site == "same-origin":
        return
    if site == "cross-site":
        raise HTTPException(403, "跨站请求已拒绝")
    origin = request.headers.get("origin")
    if origin and not _host_matches_origin(origin, _request_host(request)):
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


def _version_tuple(value: str) -> tuple:
    parts = []
    for item in str(value or "").strip().split("."):
        try:
            parts.append(int(item))
        except ValueError:
            parts.append(0)
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts[:3])


def _agent_outdated(agent: Optional[dict]) -> bool:
    if not isinstance(agent, dict):
        return False
    return _version_tuple(str(agent.get("version") or "")) < _version_tuple(AGENT_MIN_VERSION)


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
        "agent_version": str((agent or {}).get("version") or ""),
        "agent_min_version": AGENT_MIN_VERSION,
        "agent_outdated": bool(agent_installed and not error and _agent_outdated(agent)),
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


def _install_view(job: dict) -> dict:
    output = "".join(job.get("output") or [])
    if len(output) > 8000:
        output = output[-8000:]
    end = job.get("finished_at") or time.time()
    return {
        "job_id": job["id"],
        "status": job["status"],
        "step": job.get("step", ""),
        "step_label": job.get("step_label", ""),
        "progress": int(job.get("progress", 0)),
        "output": output,
        "error": job.get("error", ""),
        "returncode": job.get("returncode"),
        "elapsed": max(0, round(end - job.get("started_at", end), 1)),
        "started_at": job.get("started_at", 0),
        "finished_at": job.get("finished_at", 0),
    }


def _install_line(job: dict, raw: bytes) -> None:
    line = _ANSI_RE.sub("", raw.decode("utf-8", "replace").rstrip("\r\n"))
    if line.startswith("##TGP_STEP|"):
        parts = line.split("|", 3)
        if len(parts) == 4:
            try:
                job["progress"] = max(0, min(100, int(parts[2])))
            except ValueError:
                pass
            job["step"] = parts[1].strip()[:40]
            job["step_label"] = parts[3].strip()[:120]
            job["updated_at"] = time.time()
        return
    if not line:
        return
    lines = job.setdefault("output", [])
    lines.append(line + "\n")
    if len(lines) > 600:
        del lines[:200]
    job["updated_at"] = time.time()


def _install_cleanup() -> None:
    done = [job for job in _install_jobs.values()
            if job.get("status") in ("ok", "error", "timeout")]
    done.sort(key=lambda item: item.get("finished_at") or 0)
    for job in done[:-INSTALL_JOB_KEEP]:
        _install_jobs.pop(job["id"], None)


async def _run_install_job(job: dict, script: Path, env: dict, request: Request) -> None:
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec(
            "bash", str(script), cwd=str(script.resolve().parents[1]), env=env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
            start_new_session=True,
        )

        async def pump() -> None:
            assert proc is not None and proc.stdout is not None
            while True:
                raw = await proc.stdout.readline()
                if not raw:
                    return
                _install_line(job, raw)

        try:
            await asyncio.wait_for(pump(), timeout=INSTALL_TIMEOUT)
            code = await proc.wait()
        except asyncio.TimeoutError:
            try:
                os.killpg(proc.pid, 9)
            except ProcessLookupError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=3)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                pass
            job["status"] = "timeout"
            job["error"] = "安装超时（%d 秒），请查看 systemctl status tg-persona-agent" % int(INSTALL_TIMEOUT)
            job["returncode"] = -9
            return
        job["returncode"] = code
        if code == 0:
            job["status"] = "ok"
            job["step"] = "done"
            job["step_label"] = "宿主 Agent 已安装并启动"
            job["progress"] = 100
        else:
            job["status"] = "error"
            tail = "".join(job.get("output") or [])[-1200:].strip()
            job["error"] = "安装失败（退出码 %s）%s" % (code, ("：" + tail) if tail else "")
    except asyncio.CancelledError:
        if proc is not None and proc.returncode is None:
            try:
                os.killpg(proc.pid, 9)
            except ProcessLookupError:
                pass
        job["status"] = "error"
        job["error"] = "安装任务被中断（面板进程可能正在重启），请重新安装"
        raise
    except Exception as exc:
        if proc is not None and proc.returncode is None:
            try:
                os.killpg(proc.pid, 9)
            except ProcessLookupError:
                pass
        job["status"] = "error"
        job["error"] = "启动安装脚本失败：%s" % exc
        log.warning("agent install job failed: %s", exc)
    finally:
        job["finished_at"] = time.time()
        job["updated_at"] = job["finished_at"]
        try:
            _audit(request, "agent_install", {
                "ok": job.get("status") == "ok",
                "job": job.get("id", ""),
                "code": job.get("returncode"),
                "timeout": job.get("status") == "timeout",
            })
        except Exception:
            pass


@router.post("/agent/install", status_code=202)
async def install_agent(body: InstallBody, request: Request, response: Response):
    """从面板内安装/修复宿主 Agent，后台执行并可通过状态接口跟踪。"""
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

    # 密码验证通过就解锁服务器管理；即使安装失败，用户也能看到日志和修复入口。
    token = secrets.token_urlsafe(32)
    _unlock[token] = {"panel": _hash(panel_token), "exp": time.time() + UNLOCK_TTL}
    response.set_cookie(
        COOKIE_NAME, token, max_age=UNLOCK_TTL, httponly=True,
        samesite="lax", secure=_request_secure(request), path="/api/server",
    )

    panel_key = _hash(panel_token)
    current_id = _install_current.get(panel_key, "")
    current = _install_jobs.get(current_id)
    if current and current.get("status") == "running":
        return {"ok": True, "job": _install_view(current), "resumed": True}

    job = {
        "id": secrets.token_hex(8),
        "panel": panel_key,
        "status": "running",
        "step": "precheck",
        "step_label": "检查安装环境",
        "progress": 2,
        "output": [],
        "error": "",
        "returncode": None,
        "started_at": time.time(),
        "finished_at": 0,
        "updated_at": time.time(),
    }
    _install_jobs[job["id"]] = job
    _install_current[panel_key] = job["id"]
    _install_cleanup()

    env = os.environ.copy()
    env["TG_PANEL_DATA_DIR"] = str(main.DATA)
    env.setdefault("TG_AGENT_DIR", "/opt/tg-persona-agent")
    env.setdefault("TG_AGENT_DATA_DIR", "/var/lib/tg-persona-agent")
    _audit(request, "agent_install_start", {"job": job["id"]})
    job["task"] = asyncio.create_task(_run_install_job(job, script, env, request))
    return {"ok": True, "job": _install_view(job), "resumed": False}


@router.get("/agent/install/status")
async def install_status(request: Request, response: Response, job_id: str = ""):
    """返回当前面板最近一次安装任务；不要求解锁，便于安装中刷新页面后续上。"""
    response.headers["Cache-Control"] = "no-store"
    panel_token = request.cookies.get("panel_token", "")
    if not panel_token:
        raise HTTPException(401, "未登录面板")
    panel_key = _hash(panel_token)
    if not job_id:
        job_id = _install_current.get(panel_key, "")
    job = _install_jobs.get(job_id)
    if not job or job.get("panel") != panel_key:
        return {"ok": True, "job": None}
    return {"ok": True, "job": _install_view(job)}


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
        agent_headers = _agent_headers()
        if request.headers.get("range"):
            agent_headers["range"] = request.headers["range"]
        agent_request = client.build_request(
            "GET", "http://agent/v1/fs/download", params={"path": path},
            headers=agent_headers,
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
    for name in ("content-disposition", "content-length", "content-range", "accept-ranges"):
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


@router.get("/files/trash", dependencies=[Depends(require_server_access)])
async def server_trash(request: Request):
    result = await _agent_json("GET", "/v1/fs/trash")
    _audit(request, "trash_list", {"count": len(result.get("items", []))})
    return result


@router.post("/files/trash/restore", dependencies=[Depends(require_server_access)])
async def server_trash_restore(request: Request, body: dict):
    result = await _agent_json("POST", "/v1/fs/trash/restore", json=body)
    _audit(request, "trash_restore", {"name": body.get("name", ""),
                                      "target": result.get("path", "")})
    return result


@router.post("/files/trash/delete", dependencies=[Depends(require_server_access)])
async def server_trash_delete(request: Request, body: dict):
    result = await _agent_json("POST", "/v1/fs/trash/delete", json=body)
    _audit(request, "trash_delete", {"names": body.get("names", [])[:20],
                                     "all": bool(body.get("all"))})
    return result


@router.post("/files/archive", dependencies=[Depends(require_server_access)])
async def server_archive(request: Request, body: dict):
    """把选中的文件/目录打成 zip 或 tar.gz，流式回传给浏览器。"""
    client = _client(timeout=None)
    try:
        agent_request = client.build_request(
            "POST", "http://agent/v1/fs/archive",
            json=body, headers=_agent_headers(),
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

    _audit(request, "archive", {"paths": body.get("paths", [])[:20],
                                "format": body.get("format", "zip")})
    return StreamingResponse(
        response.aiter_raw(), status_code=response.status_code,
        media_type=response.headers.get("content-type") or "application/octet-stream",
        headers=headers, background=BackgroundTask(cleanup),
    )


@router.post("/files/extract", dependencies=[Depends(require_server_access)])
async def server_extract(request: Request, body: dict):
    result = await _agent_json("POST", "/v1/fs/extract", json=body)
    _audit(request, "extract", {"path": body.get("path", ""), "dest": result.get("dest", ""),
                                "files": result.get("files")})
    return result


@router.post("/files/chmod", dependencies=[Depends(require_server_access)])
async def server_chmod(request: Request, body: dict):
    result = await _agent_json("POST", "/v1/fs/chmod", json=body)
    _audit(request, "chmod", {"path": body.get("path", ""), "mode": result.get("mode")})
    return result


@router.post("/files/upload/init", dependencies=[Depends(require_server_access)])
async def server_upload_init(request: Request, body: dict):
    result = await _agent_json("POST", "/v1/fs/upload/init", json=body)
    _audit(request, "upload_init", {"path": body.get("path", ""), "size": body.get("size"),
                                    "resumed": result.get("resumed")})
    return result


@router.put("/files/upload/chunk", dependencies=[Depends(require_server_access)])
async def server_upload_chunk(request: Request, upload_id: str, offset: int):
    async def body_stream():
        async for chunk in request.stream():
            yield chunk

    try:
        async with _client(timeout=None) as client:
            response = await client.put(
                "http://agent/v1/fs/upload/chunk",
                params={"upload_id": upload_id, "offset": offset},
                headers=_agent_headers(), content=body_stream(),
            )
    except (httpx.ConnectError, FileNotFoundError, OSError) as exc:
        raise HTTPException(503, "宿主 Agent 未安装或未启动：%s" % exc)
    if response.status_code >= 400:
        detail = _agent_detail(response)
        # 409 带当前偏移，交给前端续传，不重复写。
        raise HTTPException(response.status_code, detail)
    _audit(request, "upload_chunk", {"upload_id": upload_id, "offset": offset})
    return response.json()


@router.post("/files/upload/complete", dependencies=[Depends(require_server_access)])
async def server_upload_complete(request: Request, body: dict):
    result = await _agent_json("POST", "/v1/fs/upload/complete", json=body)
    _audit(request, "upload_complete", {"upload_id": body.get("upload_id", ""),
                                        "path": result.get("path", ""),
                                        "size": result.get("size")})
    return result


@router.delete("/files/upload/{upload_id}", dependencies=[Depends(require_server_access)])
async def server_upload_cancel(request: Request, upload_id: str):
    result = await _agent_json("DELETE", "/v1/fs/upload/%s" % quote(upload_id, safe=""))
    _audit(request, "upload_cancel", {"upload_id": upload_id})
    return result


@router.post("/exec", dependencies=[Depends(require_server_access)])
async def server_exec(request: Request, body: ExecBody):
    result = await _agent_json("POST", "/v1/exec", json=body.model_dump())
    _audit(request, "exec", {"command": body.command[:200], "code": result.get("code"),
                             "timed_out": result.get("timed_out")})
    return result


def _ws_origin_ok(websocket: WebSocket) -> bool:
    """终端 WebSocket 的同源判断，兼容 Cloudflare / 多层反代改写 Host。

    浏览器直连时 Sec-Fetch-Site 最可信；缺少该头时再比较 Origin 与 Host，
    并允许反代传入的 X-Forwarded-Host。真正的 cross-site 仍然拒绝。
    """
    site = websocket.headers.get("sec-fetch-site", "").strip().lower()
    if site == "same-origin":
        return True
    if site == "cross-site":
        return False
    origin = websocket.headers.get("origin")
    if not origin:
        return True
    hosts = [websocket.headers.get("host", "")]
    forwarded = websocket.headers.get("x-forwarded-host", "").split(",")[0].strip()
    if forwarded:
        hosts.append(forwarded)
    return any(_host_matches_origin(origin, host) for host in hosts if host)


async def _ws_error(websocket: WebSocket, message: str, code: int = 1008) -> None:
    from starlette.websockets import WebSocketState
    try:
        if websocket.client_state == WebSocketState.CONNECTING:
            await websocket.accept()
        await websocket.send_text(json.dumps({"type": "error", "message": message},
                                              ensure_ascii=False))
    except Exception:
        pass
    try:
        await websocket.close(code=code)
    except Exception:
        pass


@router.websocket("/pty")
async def server_pty(websocket: WebSocket):
    """把浏览器的 xterm WebSocket 代理到宿主 Agent 的 root PTY。"""
    if not _ws_origin_ok(websocket):
        await _ws_error(websocket, "跨站终端连接已拒绝", 1008)
        return
    panel_token = websocket.cookies.get("panel_token", "")
    if not panel_token:
        await _ws_error(websocket, "未登录面板，请重新登录", 4401)
        return
    try:
        import main
        if not main.session_ok(panel_token):
            await _ws_error(websocket, "面板登录已过期，请重新登录", 4401)
            return
    except Exception as exc:
        log.warning("server pty session check failed: %s", exc)
        await _ws_error(websocket, "面板会话校验失败，请重新登录", 4401)
        return
    if not _unlocked(websocket):
        await _ws_error(websocket, "服务器管理未解锁或已过期，请重新解锁", 4403)
        return

    cwd = str(websocket.query_params.get("cwd") or "/")
    await websocket.accept()
    _audit(websocket, "pty_open", {"cwd": cwd})
    try:
        import websockets
    except ImportError:
        await _ws_error(websocket, "面板缺少 websockets 依赖，请更新依赖后重启", 1011)
        return

    uri = "ws://agent/v1/pty?cwd=" + quote(cwd, safe="")
    header_kw = _ws_headers_kwarg(websockets)
    try:
        async with websockets.connect(
                uri, unix=True, path=AGENT_SOCKET,
                **{header_kw: _agent_headers()},
                max_size=None, open_timeout=10, ping_interval=20, ping_timeout=20) as upstream:
            async def browser_to_agent():
                while True:
                    message = await websocket.receive()
                    if message.get("type") == "websocket.disconnect":
                        return
                    if message.get("bytes") is not None:
                        await upstream.send(message["bytes"])
                    elif message.get("text") is not None:
                        await upstream.send(message["text"])

            async def agent_to_browser():
                async for message in upstream:
                    if isinstance(message, bytes):
                        await websocket.send_bytes(message)
                    else:
                        await websocket.send_text(message)

            tasks = {asyncio.create_task(browser_to_agent()),
                     asyncio.create_task(agent_to_browser())}
            done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in pending:
                task.cancel()
            for task in done:
                try:
                    task.result()
                except Exception:
                    pass
    except (OSError, FileNotFoundError) as exc:
        await _ws_error(websocket, "宿主 Agent 未安装或未启动：%s" % exc, 1011)
    except Exception as exc:
        log.warning("server pty failed: %s", exc)
        await _ws_error(websocket, "终端连接失败：%s" % str(exc)[:300], 1011)
    finally:
        try:
            await websocket.close()
        except Exception:
            pass
        _audit(websocket, "pty_close", {"cwd": cwd})
