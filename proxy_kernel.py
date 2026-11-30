"""Pro 出口：VLESS / VMess 等节点靠本机内核转成 127.0.0.1 上的 SOCKS5。

设计约束（很重要）：
- 只服务本项目的 Telegram 客户端：内核对内只监听 127.0.0.1 的高位端口，
  不接管系统路由、不改默认网关、不设全局代理，因此不影响宿主 VPS 自己的出口。
- 内核和配置都放在项目自己的 relay 目录，服务名、路径都跟系统里的 xray / 3x-ui 分开；
  已经装了内核的机器可以直接复用，不重复下载。
- 安装动作完全由用户点按钮触发，默认不下载任何东西。
"""
from __future__ import annotations

import base64
import json
import os
import random
import re
import shutil
import socket
import subprocess
import tarfile
import threading
import time
import zipfile
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import httpx

PORT_MIN, PORT_MAX = 20000, 40100
KERNEL_FLAVORS = ("xray", "sing-box")

KERNEL_META = {
    "xray": {
        "title": "Xray-core",
        "repo": "XTLS/Xray-core",
        "pros": "协议最全（VLESS/VMess/Trojan/SS，含 REALITY、XTLS），节点链接基本拿来就用",
        "cons": "配置是 JSON 手写风格，参数多，日志偏硬核",
        "size": "二进制约 35 MB，常驻内存 25–60 MB",
    },
    "sing-box": {
        "title": "sing-box",
        "repo": "SagerNet/sing-box",
        "pros": "一套配置吃多种协议（含 Hysteria/TUIC），配置结构较直观",
        "cons": "体积和内存更大，版本迭代快、字段时有变更，冷门 xray 参数不支持",
        "size": "二进制约 50 MB，常驻内存 40–90 MB",
    },
}

_log = None
_lock = threading.RLock()
_state = {"proc": None, "flavor": None, "config_sig": "", "started": 0,
          "error": "", "log_path": "", "nodes": []}


def _lazy_log():
    global _log
    if _log is None:
        import logging
        _log = logging.getLogger("proxy_kernel")
    return _log


def _root(base: Path) -> Path:
    return Path(base) / "relay"


def _paths(base: Path, flavor: str):
    root = _root(base)
    return {
        "bin": root / "bin" / ("xray" if flavor == "xray" else "sing-box"),
        "conf": root / "config" / ("%s.json" % flavor),
        "log": root / "logs" / ("%s.log" % flavor),
        "dir": root,
    }


# ---------------------------------------------------------------- 节点链接解析

def _b64(text: str) -> str:
    text = (text or "").strip().replace("-", "+").replace("_", "/")
    text += "=" * (-len(text) % 4)
    try:
        return base64.b64decode(text).decode("utf-8", "replace")
    except Exception:
        return ""


def parse_link(link: str) -> dict:
    """把 vless:// 或 vmess:// 链接解析成结构化节点；解析不了直接抛 ValueError。"""
    raw = (link or "").strip()
    if not raw:
        raise ValueError("链接为空")
    if raw.lower().startswith("vmess://"):
        body = _b64(raw[8:])
        try:
            data = json.loads(body)
        except Exception:
            raise ValueError("vmess 链接解析失败（应为 vmess://base64）") from None
        host = str(data.get("add") or "").strip()
        if not host or not str(data.get("id") or "").strip():
            raise ValueError("vmess 链接缺少地址或 uuid")
        net = str(data.get("net") or "tcp").lower()
        return {
            "protocol": "vmess",
            "name": str(data.get("ps") or host)[:40],
            "host": host,
            "port": int(data.get("port") or 443),
            "uuid": str(data.get("id")),
            "aid": int(data.get("aid") or 0),
            "cipher": str(data.get("scy") or "auto"),
            "network": net,
            "security": "tls" if str(data.get("tls") or "").lower() in ("tls", "reality") else "none",
            "sni": str(data.get("sni") or data.get("host") or ""),
            "ws_path": str(data.get("path") or "/"),
            "ws_host": str(data.get("host") or ""),
            "alpn": str(data.get("alpn") or ""),
            "fp": str(data.get("fp") or ""),
            "link": raw,
        }
    if raw.lower().startswith("vless://"):
        parsed = urlparse(raw)
        host = parsed.hostname or ""
        if not host or not parsed.username:
            raise ValueError("vless 链接缺少地址或 uuid")
        query = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        name = unquote(parsed.fragment or host)[:40]
        security = (query.get("security") or "none").lower()
        return {
            "protocol": "vless",
            "name": name,
            "host": host,
            "port": int(parsed.port or 443),
            "uuid": unquote(parsed.username),
            "aid": 0,
            "cipher": "none",
            "network": (query.get("type") or "tcp").lower(),
            "security": security,
            "sni": query.get("sni") or query.get("host") or "",
            "ws_path": query.get("path") or "/",
            "ws_host": query.get("host") or "",
            "alpn": query.get("alpn") or "",
            "fp": query.get("fp") or "",
            "flow": query.get("flow") or "",
            "pbk": query.get("pbk") or "",
            "sid": query.get("sid") or "",
            "spx": query.get("spx") or "",
            "link": raw,
        }
    raise ValueError("只支持 vless:// 与 vmess:// 链接")


def node_summary(node: dict) -> dict:
    params = []
    if node.get("network") and node["network"] != "tcp":
        params.append(node["network"])
    if node.get("security") and node["security"] != "none":
        params.append(node["security"].upper())
    if node.get("flow"):
        params.append(node["flow"])
    return {
        "remote": "%s:%s" % (node.get("host"), node.get("port")),
        "protocol": node.get("protocol"),
        "params": " · ".join(params),
    }


# ---------------------------------------------------------------- 端口

def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def allocate_ports(nodes, rng=None):
    """给每个节点分配一个稳定的本机高位端口；被占用就重新挑。"""
    rng = rng or random
    used = set()
    for node in nodes:
        port = int(node.get("local_port") or 0)
        if not (PORT_MIN <= port <= PORT_MAX) or port in used or not _port_free(port):
            for _ in range(200):
                candidate = rng.randint(PORT_MIN, PORT_MAX)
                if candidate in used or not _port_free(candidate):
                    continue
                port = candidate
                break
            else:
                raise RuntimeError("本机没有可用的高位端口了")
        used.add(port)
        node["local_port"] = port
    return nodes


# ---------------------------------------------------------------- 配置生成

def build_xray_config(nodes) -> dict:
    inbounds, outbounds, rules = [], [], []
    for node in nodes:
        tag = "in-%s" % node["id"]
        inbounds.append({
            "tag": tag, "listen": "127.0.0.1", "port": int(node["local_port"]),
            "protocol": "socks",
            "settings": {"auth": "noauth", "udp": False, "ip": "127.0.0.1"},
            "sniffing": {"enabled": True, "destOverride": ["http", "tls"]},
        })
        stream = {"network": node.get("network") or "tcp"}
        if stream["network"] == "ws":
            stream["wsSettings"] = {"path": node.get("ws_path") or "/",
                                    "headers": {"Host": node.get("ws_host") or node["host"]}}
        security = (node.get("security") or "none").lower()
        if "security" not in ("", "none"):
            stream["security"] = security
            tls = {"serverName": node.get("sni") or node.get("ws_host") or node["host"]}
            if node.get("alpn"):
                tls["alpn"] = [x for x in re.split(r"[,\s]+", node["alpn"]) if x]
            if node.get("fp"):
                tls["fingerprint"] = node["fp"]
            if security == "reality":
                stream["realitySettings"] = {**tls,
                                             "publicKey": node.get("pbk") or "",
                                             "shortId": node.get("sid") or "",
                                             "spiderX": node.get("spx") or ""}
            else:
                stream["tlsSettings"] = tls
        if node["protocol"] == "vless":
            user = {"id": node["uuid"], "encryption": "none"}
            if node.get("flow"):
                user["flow"] = node["flow"]
            outbound = {"tag": "out-%s" % node["id"], "protocol": "vless",
                        "settings": {"vnext": [{"address": node["host"], "port": int(node["port"]),
                                                "users": [user]}]},
                        "streamSettings": stream}
        else:
            outbound = {"tag": "out-%s" % node["id"], "protocol": "vmess",
                        "settings": {"vnext": [{"address": node["host"], "port": int(node["port"]),
                                                "users": [{"id": node["uuid"],
                                                           "alterId": int(node.get("aid") or 0),
                                                           "security": node.get("cipher") or "auto"}]}]},
                        "streamSettings": stream}
        outbounds.append(outbound)
        rules.append({"type": "field", "inboundTag": [tag], "outboundTag": "out-%s" % node["id"]})
    return {
        "log": {"loglevel": "warning"},
        "inbounds": inbounds,
        "outbounds": outbounds + [{"tag": "direct", "protocol": "freedom"}],
        "routing": {"domainStrategy": "AsIs", "rules": rules},
    }


def build_singbox_config(nodes) -> dict:
    inbounds, outbounds, rules = [], [], []
    for node in nodes:
        tag = "in-%s" % node["id"]
        inbounds.append({"type": "socks", "tag": tag, "listen": "127.0.0.1",
                         "listen_port": int(node["local_port"]), "users": []})
        out = {"type": node["protocol"], "tag": "out-%s" % node["id"],
               "server": node["host"], "server_port": int(node["port"]), "uuid": node["uuid"]}
        if node["protocol"] == "vless" and node.get("flow"):
            out["flow"] = node["flow"]
        if node["protocol"] == "vmess":
            out["security"] = node.get("cipher") or "auto"
            out["alter_id"] = int(node.get("aid") or 0)
        security = (node.get("security") or "none").lower()
        if security in ("tls", "reality"):
            tls = {"enabled": True, "server_name": node.get("sni") or node["host"]}
            if node.get("alpn"):
                tls["alpn"] = [x for x in re.split(r"[,\s]+", node["alpn"]) if x]
            if security == "reality":
                tls["reality"] = {"enabled": True,
                                  "public_key": node.get("pbk") or "",
                                  "short_id": node.get("sid") or ""}
                if node.get("fp"):
                    tls["utls"] = {"enabled": True, "fingerprint": node["fp"]}
            out["tls"] = tls
        if (node.get("network") or "tcp") == "ws":
            out["transport"] = {"type": "ws", "path": node.get("ws_path") or "/",
                                "headers": {"Host": node.get("ws_host") or node["host"]}}
        outbounds.append(out)
        rules.append({"inbound": [tag], "outbound": "out-%s" % node["id"]})
    return {
        "log": {"level": "warn", "output": "stdout"},
        "inbounds": inbounds,
        "outbounds": outbounds,
        "route": {"rules": rules, "final": outbounds[0]["tag"] if outbounds else "direct"},
    }


def build_config(flavor: str, nodes) -> dict:
    if flavor == "xray":
        return build_xray_config(nodes)
    if flavor == "sing-box":
        return build_singbox_config(nodes)
    raise ValueError("不支持的内核类型")


# ---------------------------------------------------------------- 内核安装 / 检测

def _version_of(binary: Path):
    try:
        out = subprocess.run([str(binary), "version"], capture_output=True, text=True, timeout=8)
        text = (out.stdout or "") + (out.stderr or "")
        match = re.search(r"(\d+\.\d+\.\d+)", text)
        return match.group(1) if match else "unknown"
    except Exception:
        return "unknown"


def detect_kernels(base: Path):
    """优先用项目自己装的内核，其次复用系统里已存在的（如 xray / 3x-ui 那套）。"""
    found = {}
    for flavor in KERNEL_FLAVORS:
        paths = _paths(base, flavor)
        candidates = [paths["bin"], Path("/usr/local/bin") / flavor, Path("/usr/bin") / flavor]
        path = next((p for p in candidates if p.is_file() and os.access(p, os.X_OK)), None)
        if path is None:
            which = shutil.which(flavor)
            path = Path(which) if which else None
        if path:
            found[flavor] = {"path": str(path), "version": _version_of(path),
                             "own": str(path).startswith(str(paths["dir"])), "source": "project" if str(path).startswith(str(paths["dir"])) else "system"}
    return found


def _download(url: str, dest: Path, timeout=120):
    dest.parent.mkdir(parents=True, exist_ok=True)
    with httpx.stream("GET", url, follow_redirects=True, timeout=timeout) as resp:
        resp.raise_for_status()
        with open(dest, "wb") as handle:
            for chunk in resp.iter_bytes(1 << 16):
                handle.write(chunk)


def _latest_asset(repo: str, pattern: str) -> str:
    """从 GitHub releases/latest 里挑出符合平台的资产直链。"""
    resp = httpx.get("https://api.github.com/repos/%s/releases/latest" % repo,
                     timeout=30, follow_redirects=True)
    resp.raise_for_status()
    data = resp.json()
    assets = data.get("assets") or []
    for asset in assets:
        if re.search(pattern, asset.get("name") or ""):
            return asset.get("browser_download_url") or ""
    raise RuntimeError("没找到适配本机的安装包（%s）" % pattern)


def install_kernel(base: Path, flavor: str) -> dict:
    """下载官方 release 到项目目录并解压；不改系统路径、不注册系统服务。"""
    if flavor not in KERNEL_FLAVORS:
        raise ValueError("不支持的内核类型")
    meta = KERNEL_META[flavor]
    paths = _paths(base, flavor)
    paths["dir"].mkdir(parents=True, exist_ok=True)
    paths["bin"].parent.mkdir(parents=True, exist_ok=True)
    arch = "arm64" if os.uname().machine in ("aarch64", "arm64") else "64"
    tmp = paths["dir"] / "download.tmp"
    if flavor == "xray":
        pattern = r"^Xray-linux-%s\.zip$" % arch
        url = _latest_asset(meta["repo"], pattern)
        _download(url, tmp)
        with zipfile.ZipFile(tmp) as archive:
            member = next((n for n in archive.namelist() if n == "xray"), None)
            if not member:
                raise RuntimeError("安装包里没找到 xray 可执行文件")
            with archive.open(member) as src, open(paths["bin"], "wb") as dst:
                shutil.copyfileobj(src, dst)
    else:
        pattern = r"sing-box-[\d.]+-linux-%s\.tar\.gz$" % ("arm64" if arch == "arm64" else "amd64")
        url = _latest_asset(meta["repo"], pattern)
        _download(url, tmp)
        with tarfile.open(tmp, "r:gz") as archive:
            member = next((m for m in archive.getmembers()
                           if m.isfile() and m.name.endswith("/sing-box")), None)
            if not member:
                raise RuntimeError("安装包里没找到 sing-box 可执行文件")
            with archive.extractfile(member) as src, open(paths["bin"], "wb") as dst:
                shutil.copyfileobj(src, dst)
    try:
        tmp.unlink()
    except OSError:
        pass
    paths["bin"].chmod(0o755)
    version = _version_of(paths["bin"])
    _lazy_log().info("已安装 %s %s 到 %s", flavor, version, paths["bin"])
    return {"flavor": flavor, "version": version, "path": str(paths["bin"]), "url": url}


# ---------------------------------------------------------------- 进程管理

def _alive(proc) -> bool:
    return proc is not None and proc.poll() is None


def stop_kernel():
    with _lock:
        proc = _state.get("proc")
        if _alive(proc):
            proc.terminate()
            try:
                proc.wait(timeout=6)
            except Exception:
                proc.kill()
        _state.update(proc=None, flavor=None, config_sig="", started=0, nodes=[])


def _launch(base: Path, flavor: str, paths) -> None:
    paths["conf"].parent.mkdir(parents=True, exist_ok=True)
    paths["log"].parent.mkdir(parents=True, exist_ok=True)
    cmd = [str(paths["bin"]), "run", "-c", str(paths["conf"])]
    with open(paths["log"], "ab") as log_handle:
        proc = subprocess.Popen(cmd, stdout=log_handle, stderr=log_handle, cwd=str(paths["dir"]))
    _state.update(proc=proc, flavor=flavor, started=int(time.time()), error="",
                  log_path=str(paths["log"]))


def apply_nodes(base: Path, flavor: str, nodes, force=False) -> dict:
    """按当前节点重写配置，必要时（重新）启动内核。返回运行状态。"""
    with _lock:
        nodes = [dict(node) for node in (nodes or [])]
        if not nodes:
            stop_kernel()
            return kernel_status(base, detail=False)
        allocate_ports(nodes)
        paths = _paths(base, flavor)
        if not (paths["bin"].is_file() and os.access(paths["bin"], os.X_OK)):
            raise RuntimeError("本机还没装 %s，先点安装" % KERNEL_META[flavor]["title"])
        config = build_config(flavor, nodes)
        text = json.dumps(config, ensure_ascii=False, indent=2)
        signature = "%s:%s" % (flavor, text)
        running_same = _alive(_state.get("proc")) and _state.get("flavor") == flavor
        if running_same and _state.get("config_sig") == signature and not force:
            _state["nodes"] = nodes
            return kernel_status(base, detail=False)
        paths["conf"].parent.mkdir(parents=True, exist_ok=True)
        paths["conf"].write_text(text, encoding="utf-8")
        if _alive(_state.get("proc")):
            _state["proc"].terminate()
            try:
                _state["proc"].wait(timeout=6)
            except Exception:
                _state["proc"].kill()
        _launch(base, flavor, paths)
        _state["config_sig"] = signature
        _state["nodes"] = nodes
        time.sleep(0.6)
        proc = _state.get("proc")
        if not _alive(proc):
            tail = _tail_log(paths["log"], 400)
            _state["error"] = "内核启动后立即退出：%s" % tail
            return kernel_status(base, detail=False)
        return kernel_status(base, detail=False)


def _tail_log(path: Path, limit=400) -> str:
    try:
        data = Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""
    return data.strip()[-limit:]


def kernel_status(base: Path, detail=True) -> dict:
    proc = _state.get("proc")
    runtime = {
        "running": _alive(proc),
        "flavor": _state.get("flavor"),
        "pid": proc.pid if _alive(proc) else 0,
        "since": _state.get("started", 0),
        "error": _state.get("error", ""),
        "log_path": _state.get("log_path", ""),
    }
    if detail:
        runtime["log_tail"] = _tail_log(_state.get("log_path") or "", 600) if runtime["running"] else runtime.get("error", "")
        runtime["ports"] = [{"id": n.get("id"), "port": n.get("local_port")} for n in _state.get("nodes") or []]
    return runtime


def test_local_port(port: int, timeout=15):
    """经本地 SOCKS5 口读出口 IP，用来验证节点是不是真的通了。"""
    import asyncio

    async def probe():
        from python_socks.async_.asyncio import Proxy as SocksProxy
        proxy = SocksProxy.from_url("socks5://127.0.0.1:%d" % int(port))
        sock = await proxy.connect(dest_host="api.ipify.org", dest_port=80, timeout=timeout)
        reader, writer = await asyncio.open_connection(sock=sock)
        try:
            writer.write(b"GET / HTTP/1.1\r\nHost: api.ipify.org\r\nUser-Agent: tg-persona\r\nConnection: close\r\n\r\n")
            await writer.drain()
            raw = await asyncio.wait_for(reader.read(-1), timeout)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass
        body = raw.decode("utf-8", "replace").split("\r\n\r\n")[-1].strip()
        match = re.search(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", body)
        if not match:
            raise RuntimeError("节点没返回出口 IP：%s" % body[:60])
        return match.group(0)

    return asyncio.run(probe())


# ---------------------------------------------------------------- 机场订阅

UA_PRESETS = {
    "default": {"label": "默认（Clash Meta）", "ua": "clash.meta/1.18.0"},
    "clash": {"label": "Clash", "ua": "Clash/v1.18.0"},
    "clash-meta": {"label": "Clash Meta", "ua": "clash.meta/1.18.0"},
    "v2rayn": {"label": "v2rayN", "ua": "v2rayN/6.31"},
    "shadowrocket": {"label": "Shadowrocket", "ua": "Shadowrocket/2.2.20"},
    "sing-box": {"label": "sing-box", "ua": "sing-box/1.9.3"},
    "surge": {"label": "Surge", "ua": "Surge/1951"},
    "openwrt": {"label": "OpenWrt / v2rayA", "ua": "v2rayA/v2.2.5"},
}

MAX_SUB_BYTES = 2 * 1024 * 1024
SUPPORTED_PROTOCOLS = ("vless", "vmess")


def ua_for(preset: str, custom: str = "") -> str:
    """机场常用 UA 白名单：预设名或自定义 UA 字符串，留空走默认。"""
    preset = (preset or "").strip().lower()
    if preset == "custom":
        return (custom or "").strip() or UA_PRESETS["default"]["ua"]
    return (UA_PRESETS.get(preset) or UA_PRESETS["default"])["ua"]


def _decode_body(text: str) -> str:
    """订阅正文常见两种：base64 包裹的链接列表，或直接就是链接/Clash YAML。"""
    body = (text or "").strip()
    if "://" in body or "proxies:" in body or "\n" in body:
        return body
    if re.fullmatch(r"[A-Za-z0-9+/=\s]+", body) and len(body) > 16:
        return _b64(body)
    return body


def _vmess_link(cfg: dict) -> str:
    payload = {"v": "2", "ps": cfg.get("name") or "", "add": cfg.get("host") or "",
               "port": str(cfg.get("port") or ""), "id": cfg.get("uuid") or "",
               "aid": str(cfg.get("aid") or 0), "scy": cfg.get("cipher") or "auto",
               "net": cfg.get("network") or "tcp", "type": "none",
               "host": cfg.get("ws_host") or "", "path": cfg.get("ws_path") or "/",
               "tls": "" if (cfg.get("security") or "none") == "none" else "tls",
               "sni": cfg.get("sni") or ""}
    return "vmess://" + base64.b64encode(json.dumps(payload, ensure_ascii=False).encode()).decode()


def _vless_link(cfg: dict) -> str:
    from urllib.parse import urlencode
    query = {"encryption": "none", "security": cfg.get("security") or "none",
             "type": cfg.get("network") or "tcp"}
    if cfg.get("sni"):
        query["sni"] = cfg["sni"]
    if cfg.get("ws_path"):
        query["path"] = cfg["ws_path"]
    if cfg.get("ws_host"):
        query["host"] = cfg["ws_host"]
    if cfg.get("flow"):
        query["flow"] = cfg["flow"]
    if cfg.get("pbk"):
        query["pbk"] = cfg["pbk"]
    if cfg.get("sid"):
        query["sid"] = cfg["sid"]
    if cfg.get("fp"):
        query["fp"] = cfg["fp"]
    name = cfg.get("name") or cfg.get("host") or ""
    return "vless://%s@%s:%s?%s#%s" % (cfg.get("uuid") or "", cfg.get("host") or "",
                                       cfg.get("port") or 443, urlencode(query), quote(name))


def parse_clash_proxies(text: str):
    """把 Clash 订阅里的 proxies 转成统一节点；vless/vmess 才能转成本地节点。"""
    try:
        import yaml
    except ImportError:
        raise RuntimeError("服务器缺 PyYAML，读不了 Clash 配置；换成链接版订阅或先装 pyyaml") from None
    try:
        data = yaml.safe_load(text) or {}
    except Exception as error:
        raise ValueError("Clash 配置解析失败：%s" % str(error)[:80]) from None
    proxies = data.get("proxies") if isinstance(data, dict) else None
    if not isinstance(proxies, list):
        return []
    nodes = []
    for item in proxies:
        if not isinstance(item, dict):
            continue
        ptype = str(item.get("type") or "").lower()
        server = str(item.get("server") or "")
        port = item.get("port")
        name = str(item.get("name") or server)[:40]
        ws = ((item.get("ws-opts") or {}).get("headers") or {}).get("Host") or ""
        ws_path = (item.get("ws-opts") or {}).get("path") or (item.get("ws-path") or "/")
        cfg = {"name": name, "host": server, "port": int(port or 443),
               "network": str(item.get("network") or "tcp").lower(),
               "sni": str(item.get("servername") or item.get("sni") or ""),
               "ws_host": ws, "ws_path": ws_path,
               "skip_cert": item.get("skip-cert-verify"), "uuid": str(item.get("uuid") or "")}
        tls = bool(item.get("tls")) or ptype in ("trojan",)
        reality = item.get("reality-opts") or {}
        cfg["security"] = "reality" if reality else ("tls" if tls else "none")
        if reality:
            cfg["pbk"] = str(reality.get("public-key") or "")
            cfg["sid"] = str(reality.get("short-id") or "")
        if ptype == "vless":
            cfg["flow"] = str(item.get("flow") or "")
            cfg["fp"] = str((item.get("client-fingerprint") or ""))
            nodes.append({"link": _vless_link(cfg), "name": name, "protocol": "vless",
                          "remote": "%s:%s" % (server, cfg["port"]), "supported": True})
        elif ptype == "vmess":
            cfg["uuid"] = str(item.get("uuid") or "")
            cfg["aid"] = int(item.get("alterId") or item.get("alter-id") or 0)
            cfg["cipher"] = str(item.get("cipher") or "auto")
            nodes.append({"link": _vmess_link(cfg), "name": name, "protocol": "vmess",
                          "remote": "%s:%s" % (server, cfg["port"]), "supported": True})
        else:
            nodes.append({"link": "", "name": name, "protocol": ptype or "unknown",
                          "remote": "%s:%s" % (server, cfg["port"]), "supported": False})
    return nodes


def _generic_remote(link: str):
    """不支持转换的协议也尽量把地址和备注显示出来，别让用户只看到一个「-」。"""
    body = link.split("://", 1)[-1]
    frag = ""
    if "#" in body:
        body, frag = body.split("#", 1)
    name = unquote(frag).strip()
    if "?" in body:
        body = body.split("?", 1)[0]
    tail = body.rsplit("@", 1)[-1].strip("/")
    remote = tail if ":" in tail else (tail + ":443" if tail else "")
    return name, remote


def parse_subscription_text(text: str):
    """订阅正文 → 节点候选列表（不分配端口、不进内核配置）。"""
    body = _decode_body(text).lstrip("\ufeff")
    if "proxies:" in body:
        return parse_clash_proxies(body)
    nodes = []
    for line in body.replace("\r", "\n").split("\n"):
        link = line.strip()
        if not link or link.startswith("#"):
            continue
        proto = link.split("://", 1)[0].lower() if "://" in link else ""
        if proto not in ("vless", "vmess", "trojan", "ss", "ssr", "hysteria", "hysteria2", "tuic"):
            continue
        supported = proto in SUPPORTED_PROTOCOLS
        if supported:
            try:
                parsed = parse_link(link)
                nodes.append({"link": link, "name": parsed["name"],
                              "protocol": proto, "remote": "%s:%s" % (parsed["host"], parsed["port"]),
                              "params": node_summary(parsed)["params"], "supported": True})
                continue
            except ValueError:
                supported = False
        name, remote = _generic_remote(link)
        nodes.append({"link": link if supported else "", "name": name or ("%s 节点" % proto.upper()),
                      "protocol": proto, "remote": remote, "supported": False})
    return nodes


def fetch_subscription(url: str, ua: str = "", timeout=20):
    if not re.match(r"^https?://", (url or "").strip(), re.I):
        raise ValueError("订阅链接要以 http:// 或 https:// 开头")
    headers = {"User-Agent": ua or UA_PRESETS["default"]["ua"],
               "Accept": "*/*", "Accept-Encoding": "gzip, deflate"}
    with httpx.stream("GET", url.strip(), headers=headers, follow_redirects=True, timeout=timeout) as resp:
        resp.raise_for_status()
        chunks, size = [], 0
        for chunk in resp.iter_bytes(1 << 14):
            size += len(chunk)
            if size > MAX_SUB_BYTES:
                raise RuntimeError("订阅内容超过 2 MB，先精简一下")
            chunks.append(chunk)
        raw = b"".join(chunks)
        content_type = resp.headers.get("content-type", "")
    if "clash" in content_type and b"proxies:" not in raw[:4000]:
        pass
    text = raw.decode("utf-8", "replace")
    nodes = parse_subscription_text(text)
    if not nodes:
        raise ValueError("没解析出节点：确认订阅还在有效期内，或换一个 UA 再试")
    for index, node in enumerate(nodes):
        node["key"] = "c%d_" % index + (node["protocol"] or "x")
    return nodes
