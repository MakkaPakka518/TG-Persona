#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Docker 运行时自检与容器内可执行的配置修复。

这个模块只做两件事：
- 检测 /app/data 是否真的是持久挂载、是命名卷还是匿名卷，并给出宿主机迁移命令；
- 在容器内用独立会话同步 supervisord 配置并 reread/update，面板断开也会继续。

匿名卷本身无法由容器内自动改挂载；这里不尝试调用 Docker socket，避免把宿主
Docker 权限暴露给面板进程。
"""
from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

STATE_NAME = "docker-repair.json"
SOURCE_STOPWAITS = re.compile(r"^\s*stopwaitsecs\s*=\s*(\d+)\s*$", re.M)
VOLUME_ROOT = re.compile(r"/volumes/([^/]+)/_data(?:/|$)")
ANONYMOUS_VOLUME = re.compile(r"^[0-9a-f]{64}$")


def _unescape_mount(value: str) -> str:
    return (value.replace("\\040", " ").replace("\\011", "\t")
            .replace("\\012", "\n").replace("\\134", "\\"))


def _deploy_mode() -> str:
    return str(os.environ.get("TG_DEPLOY_MODE") or "").strip().lower()


def is_docker() -> bool:
    return _deploy_mode() == "docker"


def parse_mountinfo(text: str) -> dict:
    """从 /proc/self/mountinfo 提取 /app/data 的挂载来源。

    mountinfo 的 root 字段在 Docker 命名卷下通常是
    /var/lib/docker/volumes/<name>/_data；匿名卷名是 64 位十六进制。
    """
    for raw in (text or "").splitlines():
        parts = raw.split()
        if len(parts) < 5:
            continue
        mount_point = _unescape_mount(parts[4])
        if mount_point != "/app/data":
            continue
        root = _unescape_mount(parts[3])
        fstype = source = ""
        if " - " in raw:
            tail = raw.split(" - ", 1)[1].split()
            if tail:
                fstype = tail[0]
            if len(tail) > 1:
                source = _unescape_mount(tail[1])
        match = VOLUME_ROOT.search(root)
        name = match.group(1) if match else ""
        return {
            "mounted": True,
            "mount_point": mount_point,
            "root": root,
            "fstype": fstype,
            "source": source,
            "volume_name": name,
            "anonymous": bool(name and ANONYMOUS_VOLUME.fullmatch(name)),
        }
    return {"mounted": False, "mount_point": "/app/data", "root": "",
            "fstype": "", "source": "", "volume_name": "", "anonymous": False}


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _stopwaitsecs(path: Path) -> Optional[int]:
    match = SOURCE_STOPWAITS.search(_read_text(path))
    return int(match.group(1)) if match else None


def config_status(source: Path, target: Path) -> dict:
    source_exists = source.is_file()
    target_exists = target.is_file()
    synced = False
    if source_exists and target_exists:
        try:
            synced = source.read_bytes() == target.read_bytes()
        except OSError:
            synced = False
    return {
        "source_exists": source_exists,
        "target_exists": target_exists,
        "source_stopwaitsecs": _stopwaitsecs(source),
        "target_stopwaitsecs": _stopwaitsecs(target),
        "synced": synced,
    }


def _state_path(data_dir: Path) -> Path:
    return data_dir / STATE_NAME


def _read_state(data_dir: Path) -> dict:
    path = _state_path(data_dir)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    data.setdefault("running", False)
    data.setdefault("ok", None)
    data.setdefault("phase", "idle")
    data.setdefault("log", [])
    data.setdefault("pid", 0)
    data.setdefault("started_at", 0)
    data.setdefault("updated_at", 0)
    if data.get("running"):
        pid = int(data.get("pid") or 0)
        alive = False
        if pid > 0:
            try:
                os.kill(pid, 0)
                alive = True
            except OSError:
                alive = False
        if not alive:
            data.update(running=False, ok=False, phase="stale",
                        error="后台修复进程已退出，请重新检测或重试")
    return data


def _write_state(data_dir: Path, state: dict) -> None:
    path = _state_path(data_dir)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _host_commands(container: str, mount: dict) -> dict:
    commands = {}
    volume_name = str(mount.get("volume_name") or "")
    if mount.get("mounted") and volume_name:
        # 匿名卷可以直接用卷名挂回去，不需要先复制数据；命名卷则通常不用修。
        if mount.get("anonymous"):
            commands["volume"] = "\n".join([
                "# 1) 先确认旧匿名卷确实存在（将 <容器ID> 换成当前容器）",
                f"docker inspect {container} --format '{{{{range .Mounts}}}}{{{{if eq .Destination \"/app/data\"}}}}{{{{.Name}}}}{{{{end}}}}{{{{end}}}}'",
                "# 2) 用旧匿名卷按原端口/环境变量重建新容器（IMAGE 换成当前镜像）",
                f"docker stop {container}",
                f"docker run -d --name tg-persona-new --restart unless-stopped -p 8090:8090 -v {volume_name}:/app/data IMAGE",
                "# 3) 确认新容器健康后，再删除旧容器；旧卷不要删",
                "docker ps --filter name=tg-persona-new",
            ])
    elif mount.get("mounted"):
        commands["volume"] = "\n".join([
            "# 当前 /app/data 不是 Docker 命名卷（可能是 bind mount），请确认宿主机路径已持久化：",
            f"docker inspect {container} --format '{{{{range .Mounts}}}}{{{{if eq .Destination \"/app/data\"}}}}{{{{.Source}}}}{{{{end}}}}{{{{end}}}}'",
        ])
    else:
        commands["volume"] = "\n".join([
            "# /app/data 没有持久挂载，先停止并备份当前容器数据：",
            f"docker stop {container}",
            f"docker cp {container}:/app/data ./tg-persona-data-backup",
            "# 再按原端口/环境变量用命名卷重建，启动后把备份写回：",
            "docker run -d --name tg-persona-new --restart unless-stopped -p 8090:8090 -v tg-persona-data:/app/data IMAGE",
            "docker cp ./tg-persona-data-backup/. tg-persona-new:/app/data",
            "docker start tg-persona-new",
        ])
    return commands


def diagnose(base: Optional[Path] = None, data_dir: Optional[Path] = None,
             mountinfo_text: Optional[str] = None,
             supervisor_target: Optional[Path] = None) -> dict:
    base = Path(base or Path(__file__).resolve().parent)
    data_dir = Path(data_dir or base / "data")
    if mountinfo_text is None:
        mountinfo_text = _read_text(Path("/proc/self/mountinfo"))
    mount = parse_mountinfo(mountinfo_text)
    source = base / "docker" / "supervisord.conf"
    target = Path(supervisor_target or "/etc/supervisor/supervisord.conf")
    supervisor = config_status(source, target)
    container = str(os.environ.get("HOSTNAME") or socket.gethostname() or "")
    commands = _host_commands(container, mount) if is_docker() else {}
    if is_docker() and not supervisor["synced"]:
        commands["supervisor"] = (
            f"# 让当前容器里的 supervisord 重新读取 60 秒停机配置\n"
            f"docker restart {container}"
        )
    return {
        "docker": is_docker(),
        "container": container,
        "data": mount,
        "supervisor": supervisor,
        "state": _read_state(data_dir),
        "commands": commands,
    }


def start_supervisor_sync(base: Optional[Path] = None,
                          data_dir: Optional[Path] = None) -> dict:
    """在独立会话中复制配置并执行 supervisorctl reread/update。

    独立会话很关键：supervisorctl update 可能重启当前应用，普通子进程会跟着
    应用进程组一起被杀；start_new_session 让它继续写完成状态。
    """
    if not is_docker():
        raise RuntimeError("只有 TG_DEPLOY_MODE=docker 的容器内才能执行此修复")
    base = Path(base or Path(__file__).resolve().parent)
    data_dir = Path(data_dir or base / "data")
    source = base / "docker" / "supervisord.conf"
    target = Path("/etc/supervisor/supervisord.conf")
    if not source.is_file():
        raise RuntimeError("镜像内缺少 docker/supervisord.conf")
    if not target.parent.is_dir():
        raise RuntimeError("当前容器没有 /etc/supervisor 目录，不是 Docker 镜像")
    state = _read_state(data_dir)
    if state.get("running"):
        raise RuntimeError("已有修复任务在执行，请等它结束")
    state = {
        "running": True,
        "ok": None,
        "phase": "sync",
        "action": "supervisor",
        "pid": 0,
        "started_at": int(time.time()),
        "updated_at": int(time.time()),
        "log": ["准备同步 supervisord 配置"],
    }
    _write_state(data_dir, state)
    log_path = data_dir / "docker-repair-helper.log"
    try:
        log_path.parent.mkdir(mode=0o700, exist_ok=True)
        with log_path.open("ab") as out:
            proc = subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()),
                 str(_state_path(data_dir)), str(source), str(target)],
                stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                start_new_session=True, close_fds=True,
            )
    except OSError as error:
        state.update(running=False, ok=False, phase="error", error=str(error))
        _write_state(data_dir, state)
        raise RuntimeError(f"无法启动修复进程：{error}") from error
    state["pid"] = proc.pid
    state["updated_at"] = int(time.time())
    _write_state(data_dir, state)
    return state


def _helper_main(argv: List[str]) -> int:
    if len(argv) < 4:
        return 2
    state_path, source, target = Path(argv[1]), Path(argv[2]), Path(argv[3])
    data_dir = state_path.parent
    state = _read_state(data_dir)

    def note(message: str) -> None:
        state["log"] = (list(state.get("log") or []) + [str(message)])[-200:]
        state["updated_at"] = int(time.time())
        _write_state(data_dir, state)

    try:
        note(f"复制 {source} -> {target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(source.read_bytes())
        # 只 reread，不在修复过程中 update/restart：update 可能用旧的
        # stopwaitsecs 立刻停应用，反而制造“修复完又掉登录”。
        # 新配置在宿主机 docker restart 后由 supervisord 重新读取。
        note("执行 supervisorctl reread")
        proc = subprocess.run(["supervisorctl", "reread"], capture_output=True,
                              text=True, timeout=180, check=False)
        for stream in (proc.stdout, proc.stderr):
            for line in str(stream or "").splitlines():
                if line.strip():
                    note(line.strip())
        if proc.returncode != 0:
            raise RuntimeError(f"supervisorctl reread 返回 {proc.returncode}")
        state.update(running=False, ok=True, phase="done", error="")
        note("配置已写入；请在宿主机执行 docker restart 后再更新，当前 supervisord 才会使用新的 90 秒停机配置")
        return 0
    except Exception as error:  # noqa: BLE001
        state.update(running=False, ok=False, phase="error", error=str(error))
        note(f"修复失败：{error}")
        return 1
    finally:
        _write_state(data_dir, state)


if __name__ == "__main__":
    raise SystemExit(_helper_main(sys.argv))
