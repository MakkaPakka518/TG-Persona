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
        "pros": "VLESS / VMess / Trojan / SS，含 REALITY 与 XTLS；机场给的这四类链接基本拿来就用",
        "cons": "不支持 Hysteria2 / TUIC（这两类得换 sing-box）；配置是 JSON 手写风格，参数多",
        "size": "二进制约 35 MB，常驻内存 25–60 MB",
    },
    "sing-box": {
        "title": "sing-box",
        "repo": "SagerNet/sing-box",
        "pros": "覆盖面最广：VLESS / VMess / Trojan / SS 之外还有 Hysteria2 / TUIC，一套配置吃下来",
        "cons": "体积和内存更大，版本迭代快、字段时有变更，个别 xray 专有参数（如 XTLS 私有流控）不支持",
        "size": "二进制约 50 MB，常驻内存 40–90 MB",
    },
}

# 各内核真正能跑的协议。写清楚的原因：SSR 已被两家内核移除，Hysteria2 / TUIC 只有 sing-box 能吃，
# 面板上不能笼统说「都支持」，也不能把用户能用的节点一律标成不支持。
KERNEL_PROTOCOLS = {
    "xray": ("vless", "vmess", "trojan", "ss"),
    "sing-box": ("vless", "vmess", "trojan", "ss", "hysteria", "hysteria2", "tuic"),
}
SUPPORTED_PROTOCOLS = ("vless", "vmess", "trojan", "ss", "hysteria", "hysteria2", "tuic")
PROTOCOL_TITLES = {"vless": "VLESS", "vmess": "VMess", "trojan": "Trojan", "ss": "SS",
                   "ssr": "SSR", "hysteria": "Hysteria", "hysteria2": "Hysteria2",
                   "hy2": "Hysteria2", "tuic": "TUIC"}


def protocol_kernels(protocol: str):
    """这个协议有哪些内核能跑，按 KERNEL_FLAVORS 顺序返回。"""
    proto = (protocol or "").lower()
    if proto == "hy2":
        proto = "hysteria2"
    return [flavor for flavor in KERNEL_FLAVORS if proto in KERNEL_PROTOCOLS[flavor]]


def protocol_supported(protocol: str, flavor: str = ""):
    proto = (protocol or "").lower()
    if proto == "hy2":
        proto = "hysteria2"
    if flavor:
        return proto in KERNEL_PROTOCOLS.get(flavor, ())
    return bool(protocol_kernels(proto))


def protocol_note(protocol: str):
    """不能转的协议给个实话实说的理由，别只丢一个「不支持」。"""
    proto = (protocol or "").lower()
    if proto == "ssr":
        return "SSR 已被 xray / sing-box 移除，两家内核都跑不了"
    kernels = protocol_kernels(proto)
    if not kernels:
        return "%s 暂不支持" % PROTOCOL_TITLES.get(proto, proto)
    return "需 %s 内核" % " / ".join(KERNEL_META[k]["title"] for k in kernels)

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
    # Docker 版把内核、配置和日志放进持久卷，重建容器不用重装。
    override = str(os.environ.get("TG_RELAY_DIR") or "").strip()
    return Path(override) if override else Path(base) / "relay"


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
    """把 vless / vmess / trojan / ss / hysteria2 / tuic 链接解析成结构化节点；解析不了抛 ValueError。"""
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
    scheme = raw.split("://", 1)[0].lower() if "://" in raw else ""
    if scheme == "trojan":
        return _parse_trojan(raw)
    if scheme == "ss":
        return _parse_ss(raw)
    if scheme == "hysteria":
        return _parse_hysteria(raw)
    if scheme in ("hysteria2", "hy2"):
        return _parse_hysteria2(raw)
    if scheme == "tuic":
        return _parse_tuic(raw)
    raise ValueError("只支持 vless / vmess / trojan / ss / hysteria2 / tuic 链接")


def _q(parsed):
    return {k: v[0] for k, v in parse_qs(parsed.query).items()}


def _parse_trojan(raw: str) -> dict:
    parsed = urlparse(raw)
    host = parsed.hostname or ""
    password = unquote(parsed.username or "")
    if not host or not password:
        raise ValueError("trojan 链接缺少地址或密码")
    query = _q(parsed)
    secure = (query.get("security") or "tls").lower() != "none"
    return {
        "protocol": "trojan",
        "name": unquote(parsed.fragment or host)[:40],
        "host": host,
        "port": int(parsed.port or 443),
        "password": password,
        "uuid": "", "aid": 0, "cipher": "",
        "network": (query.get("type") or "tcp").lower(),
        "security": "tls" if secure else "none",
        "sni": query.get("sni") or query.get("peer") or host,
        "ws_path": query.get("path") or "/",
        "ws_host": query.get("host") or "",
        "alpn": query.get("alpn") or "",
        "fp": query.get("fp") or "",
        "allow_insecure": query.get("allowInsecure") in ("1", "true"),
        "link": raw,
    }


def _parse_ss(raw: str) -> dict:
    """SS：SIP002（ss://base64(method:pass)@host:port）和老式整体 base64 两种写法都认。"""
    body = raw[5:]
    name = ""
    if "#" in body:
        body, frag = body.split("#", 1)
        name = unquote(frag).strip()
    query = {}
    if "?" in body:
        body, qs = body.split("?", 1)
        query = {k: v[0] for k, v in parse_qs(qs).items()}
    body = body.strip().strip("/")
    if "@" in body:
        userinfo, hostpart = body.rsplit("@", 1)
        userinfo = unquote(userinfo) if ":" in userinfo else _b64(userinfo)
    else:
        decoded = _b64(body)
        if "@" not in decoded:
            raise ValueError("ss 链接解析失败（要 ss://方法:密码@地址:端口，或 base64 形式）")
        userinfo, hostpart = decoded.rsplit("@", 1)
    hostpart = hostpart.split("/", 1)[0]
    host, _, port = hostpart.rpartition(":")
    host = host.strip().strip("[]")
    if ":" not in userinfo:
        raise ValueError("ss 链接缺少加密方式或密码")
    if not host or not port.isdigit():
        raise ValueError("ss 链接地址或端口不对")
    method, password = userinfo.split(":", 1)
    return {
        "protocol": "ss",
        "name": (name or host)[:40],
        "host": host,
        "port": int(port),
        "password": password,
        "uuid": "", "aid": 0,
        "cipher": method.strip().lower(),
        "network": "tcp",
        "security": "none",
        "sni": "", "ws_path": "", "ws_host": "", "alpn": "", "fp": "",
        "plugin": (query.get("plugin") or "").strip(),
        "link": raw,
    }


def _parse_hysteria(raw: str) -> dict:
    """Hysteria v1：hysteria://host:port?auth=xx&peer=xx&upmbps=xx&downmbps=xx&obfs=x"""
    parsed = urlparse(raw)
    host = parsed.hostname or ""
    query = _q(parsed)
    auth = query.get("auth") or unquote(parsed.username or "")
    if parsed.password:
        auth += ":" + unquote(parsed.password)
    if not host:
        raise ValueError("hysteria 链接缺少地址")
    return {
        "protocol": "hysteria",
        "name": unquote(parsed.fragment or host)[:40],
        "host": host,
        "port": int(parsed.port or 443),
        "password": auth,
        "uuid": "", "aid": 0, "cipher": "",
        "network": "udp",
        "security": "tls",
        "sni": query.get("peer") or query.get("sni") or host,
        "ws_path": "", "ws_host": "",
        "alpn": query.get("alpn") or "",
        "fp": "",
        "insecure": query.get("insecure") in ("1", "true"),
        "up_mbps": int(query.get("upmbps") or query.get("up") or 0),
        "down_mbps": int(query.get("downmbps") or query.get("down") or 0),
        "obfs": (query.get("obfs") or "").strip(),
        "obfs_password": query.get("obfs-password") or query.get("obfsparam") or "",
        "link": raw,
    }


def _parse_hysteria2(raw: str) -> dict:
    parsed = urlparse(raw)
    host = parsed.hostname or ""
    auth = unquote(parsed.username or "")
    if parsed.password:
        auth += ":" + unquote(parsed.password)
    if not host or not auth:
        raise ValueError("hysteria2 链接缺少地址或密码")
    query = _q(parsed)
    return {
        "protocol": "hysteria2",
        "name": unquote(parsed.fragment or host)[:40],
        "host": host,
        "port": int(parsed.port or 443),
        "password": auth,
        "uuid": "", "aid": 0, "cipher": "",
        "network": "quic",
        "security": "tls",
        "sni": query.get("sni") or query.get("peer") or host,
        "ws_path": "", "ws_host": "",
        "alpn": query.get("alpn") or "",
        "fp": query.get("fp") or "",
        "insecure": query.get("insecure") in ("1", "true"),
        "obfs": (query.get("obfs") or "").strip(),
        "obfs_password": query.get("obfs-password") or "",
        "link": raw,
    }


def _parse_tuic(raw: str) -> dict:
    parsed = urlparse(raw)
    host = parsed.hostname or ""
    uuid = unquote(parsed.username or "")
    password = unquote(parsed.password or "")
    if not host or not uuid:
        raise ValueError("tuic 链接缺少地址或 uuid")
    query = _q(parsed)
    return {
        "protocol": "tuic",
        "name": unquote(parsed.fragment or host)[:40],
        "host": host,
        "port": int(parsed.port or 443),
        "password": password,
        "uuid": uuid, "aid": 0, "cipher": "",
        "network": "quic",
        "security": "tls",
        "sni": query.get("sni") or host,
        "ws_path": "", "ws_host": "",
        "alpn": query.get("alpn") or "h3",
        "fp": query.get("fp") or "",
        "insecure": query.get("insecure") in ("1", "true"),
        "congestion_control": query.get("congestion_control") or query.get("congestion") or "bbr",
        "udp_relay_mode": query.get("udp_relay_mode") or "native",
        "link": raw,
    }


def node_summary(node: dict) -> dict:
    params = []
    if node.get("network") and node["network"] != "tcp":
        params.append(node["network"])
    if node.get("security") and node["security"] != "none":
        params.append(node["security"].upper())
    if node.get("flow"):
        params.append(node["flow"])
    if node.get("cipher") and node.get("protocol") == "ss":
        params.append(str(node["cipher"]).upper())
    if node.get("obfs"):
        params.append("obfs " + str(node["obfs"]))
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
        proto = node["protocol"]
        if proto == "vless":
            user = {"id": node["uuid"], "encryption": "none"}
            if node.get("flow"):
                user["flow"] = node["flow"]
            outbound = {"tag": "out-%s" % node["id"], "protocol": "vless",
                        "settings": {"vnext": [{"address": node["host"], "port": int(node["port"]),
                                                "users": [user]}]},
                        "streamSettings": stream}
        elif proto == "vmess":
            outbound = {"tag": "out-%s" % node["id"], "protocol": "vmess",
                        "settings": {"vnext": [{"address": node["host"], "port": int(node["port"]),
                                                "users": [{"id": node["uuid"],
                                                           "alterId": int(node.get("aid") or 0),
                                                           "security": node.get("cipher") or "auto"}]}]},
                        "streamSettings": stream}
        elif proto == "trojan":
            outbound = {"tag": "out-%s" % node["id"], "protocol": "trojan",
                        "settings": {"servers": [{"address": node["host"], "port": int(node["port"]),
                                                  "password": node.get("password") or ""}]},
                        "streamSettings": stream}
        elif proto == "ss":
            outbound = {"tag": "out-%s" % node["id"], "protocol": "shadowsocks",
                        "settings": {"servers": [{"address": node["host"], "port": int(node["port"]),
                                                  "method": node.get("cipher") or "aes-128-gcm",
                                                  "password": node.get("password") or ""}]},
                        "streamSettings": {"network": "tcp"}}
        else:
            raise ValueError("xray 不支持 %s 节点，换 sing-box" % PROTOCOL_TITLES.get(proto, proto))
        outbounds.append(outbound)
        rules.append({"type": "field", "inboundTag": [tag], "outboundTag": "out-%s" % node["id"]})
    return {
        "log": {"loglevel": "warning"},
        "inbounds": inbounds,
        "outbounds": outbounds + [{"tag": "direct", "protocol": "freedom"}],
        "routing": {"domainStrategy": "AsIs", "rules": rules},
    }


SINGBOX_TYPES = {"ss": "shadowsocks", "hysteria2": "hysteria2", "tuic": "tuic"}


def build_singbox_config(nodes) -> dict:
    inbounds, outbounds, rules = [], [], []
    for node in nodes:
        tag = "in-%s" % node["id"]
        inbounds.append({"type": "socks", "tag": tag, "listen": "127.0.0.1",
                         "listen_port": int(node["local_port"]), "users": []})
        proto = node["protocol"]
        out = {"type": SINGBOX_TYPES.get(proto, proto), "tag": "out-%s" % node["id"],
               "server": node["host"], "server_port": int(node["port"])}
        if proto in ("vless", "vmess"):
            out["uuid"] = node["uuid"]
            if proto == "vless" and node.get("flow"):
                out["flow"] = node["flow"]
            if proto == "vmess":
                out["security"] = node.get("cipher") or "auto"
                out["alter_id"] = int(node.get("aid") or 0)
        elif proto == "trojan":
            out["password"] = node.get("password") or ""
        elif proto == "ss":
            out["method"] = node.get("cipher") or "aes-128-gcm"
            out["password"] = node.get("password") or ""
        elif proto == "hysteria":
            out["auth_str"] = node.get("password") or ""
            out["up_mbps"] = int(node.get("up_mbps") or 0) or 50
            out["down_mbps"] = int(node.get("down_mbps") or 0) or 100
            out["tls"] = {"enabled": True, "server_name": node.get("sni") or node["host"]}
            if node.get("insecure"):
                out["tls"]["insecure"] = True
            if node.get("obfs"):
                out["obfs"] = node.get("obfs_password") or node["obfs"]
        elif proto == "hysteria2":
            out["password"] = node.get("password") or ""
            out["tls"] = {"enabled": True, "server_name": node.get("sni") or node["host"]}
            if node.get("insecure"):
                out["tls"]["insecure"] = True
            if node.get("obfs"):
                out["obfs"] = {"type": node["obfs"], "password": node.get("obfs_password") or ""}
        elif proto == "tuic":
            out["uuid"] = node["uuid"]
            out["password"] = node.get("password") or ""
            out["congestion_control"] = node.get("congestion_control") or "bbr"
            out["udp_relay_mode"] = node.get("udp_relay_mode") or "native"
            alpn = [x for x in re.split(r"[,\s]+", node.get("alpn") or "h3") if x]
            out["tls"] = {"enabled": True, "server_name": node.get("sni") or node["host"],
                          "alpn": alpn}
            if node.get("insecure"):
                out["tls"]["insecure"] = True
        else:
            raise ValueError("sing-box 不支持 %s 节点" % PROTOCOL_TITLES.get(proto, proto))
        security = (node.get("security") or "none").lower()
        if proto in ("vless", "vmess", "trojan") and security in ("tls", "reality"):
            tls = {"enabled": True, "server_name": node.get("sni") or node["host"]}
            if node.get("alpn"):
                tls["alpn"] = [x for x in re.split(r"[,\s]+", node["alpn"]) if x]
            if node.get("allow_insecure"):
                tls["insecure"] = True
            if security == "reality":
                tls["reality"] = {"enabled": True,
                                  "public_key": node.get("pbk") or "",
                                  "short_id": node.get("sid") or ""}
                # sing-box 的 REALITY 出站强制要 uTLS，机场链接不带 fp 时给个 chrome，
                # 否则内核直接报 "uTLS is required by reality client" 起不来。
                tls["utls"] = {"enabled": True, "fingerprint": node.get("fp") or "chrome"}
            out["tls"] = tls
        if proto in ("vless", "vmess", "trojan") and (node.get("network") or "tcp") == "ws":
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


def nodes_for_flavor(flavor: str, nodes):
    """按内核能力过滤节点，返回（能跑的, 跑不了的备注名）。混进来的 Hysteria2 不该让整个内核起不来。"""
    kept, skipped = [], []
    for node in nodes or []:
        if protocol_supported(node.get("protocol"), flavor):
            kept.append(node)
        else:
            skipped.append(node.get("name") or PROTOCOL_TITLES.get(node.get("protocol"), "节点"))
    return kept, skipped


def apply_nodes(base: Path, flavor: str, nodes, force=False) -> dict:
    """按当前节点重写配置，必要时（重新）启动内核。返回运行状态。"""
    with _lock:
        nodes = [dict(node) for node in (nodes or [])]
        nodes, skipped = nodes_for_flavor(flavor, nodes)
        if skipped:
            _lazy_log().warning("%s 内核跑不了这些节点，已跳过：%s", flavor, "、".join(skipped))
        if not nodes:
            stop_kernel()
            status = kernel_status(base, detail=False)
            status["skipped"] = skipped
            return status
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
            status = kernel_status(base, detail=False)
            status["skipped"] = skipped
            return status
        status = kernel_status(base, detail=False)
        status["skipped"] = skipped
        return status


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


def _trojan_link(cfg: dict) -> str:
    from urllib.parse import urlencode
    query = {}
    if (cfg.get("security") or "tls") == "none":
        query["security"] = "none"
    if cfg.get("sni"):
        query["sni"] = cfg["sni"]
    if (cfg.get("network") or "tcp") == "ws":
        query["type"] = "ws"
        query["path"] = cfg.get("ws_path") or "/"
        if cfg.get("ws_host"):
            query["host"] = cfg["ws_host"]
    tail = ("?" + urlencode(query)) if query else ""
    return "trojan://%s@%s:%s%s#%s" % (quote(cfg.get("password") or "", safe=""),
                                       cfg.get("host") or "", cfg.get("port") or 443, tail,
                                       quote(cfg.get("name") or ""))


def _ss_link(cfg: dict) -> str:
    userinfo = base64.urlsafe_b64encode(("%s:%s" % (cfg.get("cipher") or "aes-128-gcm",
                                                    cfg.get("password") or "")).encode()).decode().rstrip("=")
    return "ss://%s@%s:%s#%s" % (userinfo, cfg.get("host") or "", cfg.get("port") or 443,
                                 quote(cfg.get("name") or ""))


def _hysteria_link(cfg: dict) -> str:
    from urllib.parse import urlencode
    query = {"auth": cfg.get("password") or "", "peer": cfg.get("sni") or cfg.get("host") or ""}
    if cfg.get("up_mbps"):
        query["upmbps"] = cfg["up_mbps"]
    if cfg.get("down_mbps"):
        query["downmbps"] = cfg["down_mbps"]
    if cfg.get("obfs"):
        query["obfs"] = cfg["obfs"]
    if cfg.get("insecure"):
        query["insecure"] = "1"
    return "hysteria://%s:%s?%s#%s" % (cfg.get("host") or "", cfg.get("port") or 443,
                                       urlencode(query), quote(cfg.get("name") or ""))


def _hysteria2_link(cfg: dict) -> str:
    from urllib.parse import urlencode
    query = {"sni": cfg.get("sni") or cfg.get("host") or ""}
    if cfg.get("insecure"):
        query["insecure"] = "1"
    if cfg.get("obfs"):
        query["obfs"] = cfg["obfs"]
        if cfg.get("obfs_password"):
            query["obfs-password"] = cfg["obfs_password"]
    return "hysteria2://%s@%s:%s?%s#%s" % (quote(cfg.get("password") or "", safe=""),
                                           cfg.get("host") or "", cfg.get("port") or 443,
                                           urlencode(query), quote(cfg.get("name") or ""))


def _tuic_link(cfg: dict) -> str:
    from urllib.parse import urlencode
    query = {"sni": cfg.get("sni") or cfg.get("host") or "",
             "alpn": cfg.get("alpn") or "h3"}
    if cfg.get("congestion_control"):
        query["congestion_control"] = cfg["congestion_control"]
    if cfg.get("udp_relay_mode"):
        query["udp_relay_mode"] = cfg["udp_relay_mode"]
    if cfg.get("insecure"):
        query["insecure"] = "1"
    return "tuic://%s:%s@%s:%s?%s#%s" % (quote(cfg.get("uuid") or ""), quote(cfg.get("password") or ""),
                                         cfg.get("host") or "", cfg.get("port") or 443,
                                         urlencode(query), quote(cfg.get("name") or ""))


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
        cfg["fp"] = str(item.get("client-fingerprint") or "")
        remote = "%s:%s" % (server, cfg["port"])
        if ptype == "vless":
            cfg["flow"] = str(item.get("flow") or "")
            nodes.append(_candidate("vless", name, remote, _vless_link(cfg)))
        elif ptype == "vmess":
            cfg["uuid"] = str(item.get("uuid") or "")
            cfg["aid"] = int(item.get("alterId") or item.get("alter-id") or 0)
            cfg["cipher"] = str(item.get("cipher") or "auto")
            nodes.append(_candidate("vmess", name, remote, _vmess_link(cfg)))
        elif ptype == "trojan":
            cfg["password"] = str(item.get("password") or "")
            nodes.append(_candidate("trojan", name, remote, _trojan_link(cfg)))
        elif ptype == "ss":
            cfg["cipher"] = str(item.get("cipher") or "aes-128-gcm").lower()
            cfg["password"] = str(item.get("password") or "")
            if item.get("plugin"):
                nodes.append({"link": "", "name": name, "protocol": "ss", "remote": remote,
                              "supported": False, "kernels": protocol_kernels("ss"),
                              "note": "带 plugin 的 SS 暂不支持"})
            else:
                nodes.append(_candidate("ss", name, remote, _ss_link(cfg)))
        elif ptype == "hysteria":
            cfg["password"] = str(item.get("auth-str") or item.get("auth_str") or item.get("auth") or "")
            cfg["insecure"] = bool(item.get("skip-cert-verify"))
            cfg["up_mbps"] = int(item.get("up") or item.get("up-mbps") or 0)
            cfg["down_mbps"] = int(item.get("down") or item.get("down-mbps") or 0)
            cfg["obfs"] = str(item.get("obfs") or "")
            nodes.append(_candidate("hysteria", name, remote, _hysteria_link(cfg)))
        elif ptype in ("hysteria2", "hy2"):
            cfg["password"] = str(item.get("password") or item.get("auth") or "")
            cfg["insecure"] = bool(item.get("skip-cert-verify"))
            cfg["obfs"] = str(item.get("obfs") or "")
            cfg["obfs_password"] = str(item.get("obfs-password") or "")
            nodes.append(_candidate("hysteria2", name, remote, _hysteria2_link(cfg)))
        elif ptype == "tuic":
            cfg["uuid"] = str(item.get("uuid") or "")
            cfg["password"] = str(item.get("password") or "")
            cfg["congestion_control"] = str(item.get("congestion-controller") or item.get("congestion_control") or "bbr")
            cfg["udp_relay_mode"] = str(item.get("udp-relay-mode") or item.get("udp_relay_mode") or "native")
            cfg["alpn"] = str(item.get("alpn") or "h3")
            cfg["insecure"] = bool(item.get("skip-cert-verify"))
            nodes.append(_candidate("tuic", name, remote, _tuic_link(cfg)))
        else:
            proto = ptype or "unknown"
            nodes.append({"link": "", "name": name, "protocol": proto, "remote": remote,
                          "supported": False, "kernels": protocol_kernels(proto),
                          "note": protocol_note(proto)})
    return nodes


def _candidate(protocol: str, name: str, remote: str, link: str) -> dict:
    kernels = protocol_kernels(protocol)
    return {"link": link, "name": name, "protocol": protocol, "remote": remote,
            "supported": bool(kernels), "kernels": kernels,
            "note": "" if kernels else protocol_note(protocol)}


def _generic_remote(link: str):
    """不能转的协议也尽量把地址和备注显示出来，别让用户只看到一个「-」。"""
    raw = (link or "").strip()
    scheme = raw.split("://", 1)[0].lower() if "://" in raw else ""
    body = raw.split("://", 1)[-1]
    frag = ""
    if "#" in body:
        body, frag = body.split("#", 1)
    name = unquote(frag).strip()
    if scheme == "ssr":
        # SSR 整条是 base64：host:port:protocol:method:obfs:password_base64
        plain = _b64(body.split("?", 1)[0])
        parts = plain.split(":") if plain else []
        if len(parts) >= 2:
            return name, "%s:%s" % (parts[0], parts[1])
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
        if proto == "hy2":
            proto = "hysteria2"
        if proto not in ("vless", "vmess", "trojan", "ss", "ssr", "hysteria", "hysteria2", "tuic"):
            continue
        kernels = protocol_kernels(proto)
        try:
            parsed = parse_link(link)
        except ValueError:
            parsed = None
        if parsed is not None:
            note = ""
            if parsed["protocol"] == "ss" and parsed.get("plugin"):
                note = "带 plugin 的 SS 暂不支持"
                kernels = []
            nodes.append({"link": link, "name": parsed["name"], "protocol": parsed["protocol"],
                          "remote": "%s:%s" % (parsed["host"], parsed["port"]),
                          "params": node_summary(parsed)["params"],
                          "supported": bool(kernels), "kernels": kernels, "note": note})
            continue
        name, remote = _generic_remote(link)
        nodes.append({"link": "", "name": name or ("%s 节点" % PROTOCOL_TITLES.get(proto, proto)),
                      "protocol": proto, "remote": remote, "params": "",
                      "supported": False, "kernels": kernels, "note": protocol_note(proto)})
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
