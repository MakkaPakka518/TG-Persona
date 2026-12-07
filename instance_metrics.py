#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""实例指标采集。

当前只采集本机，接口形状按“多实例”设计，后续接远程探针时只需在
``collect_instances`` 里追加远程节点，不需要改前端渲染结构。
"""
from __future__ import annotations

import ipaddress
import os
import platform
import shutil
import socket
import threading
import time
import urllib.request

_LOCK = threading.Lock()
_LAST_CPU = None          # (total_jiffies, idle_jiffies)
_LAST_NET = None          # (monotonic, rx_bytes, tx_bytes)
_LAST_IO = None           # (monotonic, read_bytes, write_bytes)
_SECTOR = 512


def _read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as fh:
            return fh.read()
    except OSError:
        return ""


def _cpu_times():
    line = (_read_text("/proc/stat").splitlines() or [""])[0]
    parts = line.split()
    if not parts or parts[0] != "cpu":
        return 0, 0
    values = []
    for item in parts[1:]:
        try:
            values.append(int(item))
        except ValueError:
            values.append(0)
    if not values:
        return 0, 0
    idle = values[3] if len(values) > 3 else 0
    if len(values) > 4:
        idle += values[4]          # iowait 视为空闲，避免磁盘等待把 CPU 拉满
    return sum(values), idle


def _cpu_usage():
    """两次 /proc/stat 采样；首次请求会多等约 120ms。"""
    global _LAST_CPU
    current = _cpu_times()
    with _LOCK:
        previous = _LAST_CPU
        if previous is None:
            time.sleep(0.12)
            previous = current
            current = _cpu_times()
        _LAST_CPU = current
    total_delta = current[0] - previous[0]
    idle_delta = current[1] - previous[1]
    if total_delta <= 0:
        return 0.0
    used = 100.0 * (1.0 - float(idle_delta) / float(total_delta))
    return round(max(0.0, min(100.0, used)), 1)


def _memory():
    values = {}
    for line in _read_text("/proc/meminfo").splitlines():
        if ":" not in line:
            continue
        key, raw = line.split(":", 1)
        parts = raw.strip().split()
        if parts and parts[0].isdigit():
            values[key] = int(parts[0]) * 1024
    total = values.get("MemTotal", 0)
    available = values.get("MemAvailable")
    if available is None:
        available = (values.get("MemFree", 0) + values.get("Buffers", 0)
                     + values.get("Cached", 0) + values.get("SReclaimable", 0)
                     - values.get("Shmem", 0))
    available = max(0, min(total, available))
    swap_total = values.get("SwapTotal", 0)
    swap_free = values.get("SwapFree", 0)
    return {
        "total": total,
        "used": max(0, total - available),
        "available": available,
        "swap_total": swap_total,
        "swap_used": max(0, swap_total - swap_free),
    }


def _disk():
    try:
        usage = shutil.disk_usage("/")
        return {"total": usage.total, "used": usage.used, "free": usage.free, "mount": "/"}
    except OSError:
        return {"total": 0, "used": 0, "free": 0, "mount": "/"}


def _network_totals():
    rx = tx = 0
    for line in _read_text("/proc/net/dev").splitlines():
        if ":" not in line:
            continue
        name, raw = line.split(":", 1)
        if name.strip() == "lo":
            continue
        fields = raw.split()
        if len(fields) < 16:
            continue
        try:
            rx += int(fields[0])
            tx += int(fields[8])
        except ValueError:
            continue
    return rx, tx


def _disk_io_totals():
    read_bytes = write_bytes = 0
    base = "/sys/block"
    try:
        names = os.listdir(base)
    except OSError:
        names = []
    for name in names:
        if name.startswith(("loop", "ram", "zram", "fd", "sr", "dm-")):
            continue
        fields = _read_text(os.path.join(base, name, "stat")).split()
        if len(fields) < 7:
            continue
        try:
            read_bytes += int(fields[2]) * _SECTOR
            write_bytes += int(fields[6]) * _SECTOR
        except ValueError:
            continue
    return read_bytes, write_bytes


def _network_rates(rx, tx):
    global _LAST_NET
    now = time.monotonic()
    with _LOCK:
        previous = _LAST_NET
        _LAST_NET = (now, rx, tx)
    if not previous:
        return 0.0, 0.0
    elapsed = now - previous[0]
    if elapsed <= 0:
        return 0.0, 0.0
    return (max(0.0, (rx - previous[1]) / elapsed),
            max(0.0, (tx - previous[2]) / elapsed))


def _io_rates(read_bytes, write_bytes):
    global _LAST_IO
    now = time.monotonic()
    with _LOCK:
        previous = _LAST_IO
        _LAST_IO = (now, read_bytes, write_bytes)
    if not previous:
        return 0.0, 0.0
    elapsed = now - previous[0]
    if elapsed <= 0:
        return 0.0, 0.0
    return (max(0.0, (read_bytes - previous[1]) / elapsed),
            max(0.0, (write_bytes - previous[2]) / elapsed))


def _uptime():
    parts = _read_text("/proc/uptime").split()
    try:
        return max(0.0, float(parts[0]))
    except (IndexError, ValueError):
        return 0.0


def _cpu_model():
    for line in _read_text("/proc/cpuinfo").splitlines():
        if line.lower().startswith("model name"):
            value = line.split(":", 1)[-1].strip()
            return value[:120]
    return ""


def _process_count():
    try:
        return len([name for name in os.listdir("/proc") if name.isdigit()])
    except OSError:
        return 0


def collect_local():
    """返回一个实例的只读快照；所有字段都可能为 0，绝不抛异常。"""
    uptime = _uptime()
    now = time.time()
    rx, tx = _network_totals()
    io_read, io_write = _disk_io_totals()
    rx_rate, tx_rate = _network_rates(rx, tx)
    io_read_rate, io_write_rate = _io_rates(io_read, io_write)
    try:
        load1, load5, load15 = os.getloadavg()
    except (AttributeError, OSError):
        load1 = load5 = load15 = 0.0
    memory = _memory()
    return {
        "id": "local",
        "name": "本机",
        "kind": "local",
        "online": True,
        "hostname": socket.gethostname(),
        "os": "%s %s" % (platform.system(), platform.release()),
        "arch": platform.machine(),
        "cpu": {
            "usage": _cpu_usage(),
            "cores": os.cpu_count() or 0,
            "model": _cpu_model(),
        },
        "load": {"1": round(load1, 2), "5": round(load5, 2), "15": round(load15, 2)},
        "memory": memory,
        "disk": _disk(),
        "network": {
            "rx": rx, "tx": tx,
            "rx_rate": round(rx_rate, 1), "tx_rate": round(tx_rate, 1),
        },
        "io": {
            "read": io_read, "write": io_write,
            "read_rate": round(io_read_rate, 1), "write_rate": round(io_write_rate, 1),
        },
        "uptime": int(uptime),
        "boot_time": int(now - uptime),
        "processes": _process_count(),
        "updated_at": int(now),
    }


def collect_instances():
    """当前只有本机；后续远程探针在此追加节点。"""
    return [collect_local()]


_IP_LOCK = threading.Lock()
_IP_CACHE = {"at": 0.0, "v4": "", "v6": ""}


def _is_public_ip(value):
    try:
        ip = ipaddress.ip_address(value)
    except ValueError:
        return False
    return ip.is_global and not ip.is_multicast


def _local_source_ip(family):
    """取默认路由出口地址；只有它是公网地址时才采用。"""
    target = ("1.1.1.1", 80) if family == socket.AF_INET else ("2606:4700:4700::1111", 80)
    sock = None
    try:
        sock = socket.socket(family, socket.SOCK_DGRAM)
        sock.settimeout(1.2)
        sock.connect(target)
        value = sock.getsockname()[0]
        return value if _is_public_ip(value) else ""
    except OSError:
        return ""
    finally:
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


def _fetch_public_ip(url):
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "TG-Persona/1.0"})
        with urllib.request.urlopen(request, timeout=2.5) as response:
            value = response.read(64).decode("ascii", "ignore").strip()
        return value if _is_public_ip(value) else ""
    except Exception:
        return ""


def public_ips(force=False):
    """公网 IPv4 / IPv6，10 分钟缓存；失败结果 2 分钟缓存，避免拖慢点击。"""
    now = time.time()
    with _IP_LOCK:
        age = now - float(_IP_CACHE.get("at") or 0)
        if not force and _IP_CACHE.get("at") and age < (120 if not (_IP_CACHE.get("v4") or _IP_CACHE.get("v6")) else 600):
            return {"v4": _IP_CACHE["v4"], "v6": _IP_CACHE["v6"],
                    "checked_at": int(_IP_CACHE["at"])}
    v4 = _local_source_ip(socket.AF_INET) or _fetch_public_ip("https://api.ipify.org")
    v6 = _local_source_ip(socket.AF_INET6) or _fetch_public_ip("https://api6.ipify.org")
    with _IP_LOCK:
        _IP_CACHE.update({"at": now, "v4": v4, "v6": v6})
    return {"v4": v4, "v6": v6, "checked_at": int(now)}
