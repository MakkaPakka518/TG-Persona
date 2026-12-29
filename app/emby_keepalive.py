#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Emby 观看保号（伪装观看）

从反代项目里剥离出来的「自动保活」逻辑，落进 TG Persona：
- 身份层：固定 Client / Device / Version / UA / DeviceId，一台设备长期不变（防止刷爆 Emby 设备数）
- 播放链路：探活 → 登录（token 缓存复用）→ 取片 → PlaybackInfo（多源按序校验）→
  首段拉流校验 → 起播 → 10 秒心跳（前 1~2 跳起播缓冲、1~2 次快进）→ 停止 → 延迟清观看记录
- 调度：队列 + 并发上限 + 失败不消耗间隔（默认 4 小时后重试）+ 连续 4 次失败熔断 12 小时
- 自愈：进程重启时把残留的“正在播放”会话补发 Stopped 并清记录

本模块只做“观看”，不做反代、不做下载，也不改写别人的请求头。
"""
import asyncio
import base64
import json
import logging
import random
import re
import sqlite3
import time
import uuid
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote, urlencode, urljoin, urlparse

try:
    import httpx
except ImportError:          # pragma: no cover - 缺 httpx 时由上层报错
    httpx = None

log = logging.getLogger("persona.emby")

def _http_ok(status) -> bool:
    """Emby/Jellyfin 播放操作以任意 2xx 表示成功。"""
    try:
        return 200 <= int(status) < 300
    except (TypeError, ValueError):
        return False


TICK_SEC = 20                 # 调度循环间隔
HEARTBEAT_SEC = 10            # 播放心跳间隔（真实播放器节奏）
HB_FIRST_SLOW_P = 0.35        # 首跳偶尔拖到 17~20 秒，贴近真实起播
HB_FIRST_SLOW_RANGE = (1.72, 2.0)
HB_FIRST_NORMAL_RANGE = (0.91, 1.0)
HB_JITTER_RANGE = (1.0, 1.26) # 后续心跳轻微抖动，偶尔到 12.6 秒
HB_DROP_P = 0.08              # 偶发丢一拍 Progress
HB_DROP_MAX = 1
STOP_DISCONNECT_DELAY_SEC = 0.8  # 先 Stopped，再保持连接约 0.8 秒后断流
PLAN_STEP_SEC = 10            # 播放计划粒度（与心跳间隔独立，测试可只压缩心跳）
STALL_RANGE = (2.0, 5.0)      # 模拟网络卡顿时多等几秒
SEGMENT_MB = 20               # 每跳拉流分段上限
STREAM_READAHEAD_SEC = 25     # 播放器保持的读前缓冲，按码率换算成字节
CLEAN_DELAY_SEC = 1.5          # Stopped 落库后再清观看记录
# 真实 SenPlayer 三件套共用的 browse query；query 不带 token。
SESSION_PLAYING_QUERY = (
    "StartIndex=0&Limit=30&Fields=BasicSyncInfo,ProviderIds,MediaSources,MediaStreams,"
    "Chapters,Overview,Genres,People,ParentId,SortName,DateCreated,CanDelete,CanDownload,"
    "UserData,UserDataLastPlayedDate,ProductionYear,EndDate,CollectionType,"
    "PrimaryImageAspectRatio,CommunityRating,Container,OfficialRating,ChildCount,Studios,"
    "AlternateMediaSources&Recursive=true&EnableImageTypes=Primary,Backdrop,Thumb,Logo"
)
ZOMBIE_SEC = 300              # running 任务超过该时长无更新 → 判僵尸
DEVICE_ID_RE = re.compile(r"^[0-9a-zA-Z-]{8,64}$")

BUILTIN_PROFILE = {
    "client": "SenPlayer",
    "version": "6.4.1",
    "device": "iPhone",
    # 只做默认占位；账号创建/套用模板时统一走 new_device_id()，不复制任何真实设备号。
    "device_id": str(uuid.uuid4()),
    "ua": "SenPlayer/6.4.1",
}

# 预设身份：与 CF 面板「保活专用 UA」同一套值，可直接套用
# 模板里的 device_id 留空，套用模板时按账号随机生成，不写入真实设备号。
BUILTIN_TEMPLATES = [
    ("senplayer", "SenPlayer", "SenPlayer", "6.4.1", "iPhone", "SenPlayer/6.4.1"),
    ("eplayerx", "EPlayerX", "EPlayerX", "10.0.24", "iPhone", "EPlayerX/10.0.24 (iPhone;iOS 27.3; Apple)"),
    ("forward", "Forward", "Forward", "1.3.18", "iPhone", "Forward-Standard/1.3.18"),
    ("rex", "Rex", "Rex", "1.2", "iPhone17,2", "Rex-Standard/1.2"),
    ("hills", "Hills", "Hills", "1.11.0", "PD2608", "Hills/1.11.0 (android; 17)"),
    ("yamby", "Yamby", "Yamby", "2.1.0.11", "vivo-V2608A", "Yamby/2.1.0.11(Android)"),
    ("capyplayer", "CapyPlayer", "CapyPlayer", "1.1.8", "V2608A", "CapyPlayer/1.1.8"),
    ("lenna", "Lenna", "Lenna", "1.0.18", "iPhone", "Lenna/1.0.18"),
]

# 只自动检测 App Store 仍公开可查的 iOS 客户端；Forward 已下架，保持固定。
APP_STORE_IOS_TEMPLATES = (
    ("senplayer", "6443975850"),
    ("eplayerx", "6747369377"),
    ("rex", "6801583759"),
    ("lenna", "6502967807"),
)
APP_STORE_IOS_IDS = dict(APP_STORE_IOS_TEMPLATES)
# Android 内置模板按 Google Play 包名查当前版本，同样只升不降。
GOOGLE_PLAY_ANDROID_TEMPLATES = (
    ("hills", "com.mountains.hills"),
    ("yamby", "com.hush.yamby"),
    ("capyplayer", "com.feifeiduck.capyplayer"),
)
GOOGLE_PLAY_ANDROID_IDS = dict(GOOGLE_PLAY_ANDROID_TEMPLATES)
APP_STORE_VERSION_INTERVAL_SEC = 15 * 86400
APP_STORE_VERSION_RETRY_SEC = 6 * 3600
APP_STORE_LOOKUP_URL = "https://itunes.apple.com/lookup?id=%s&country=cn"
GOOGLE_PLAY_LOOKUP_URL = "https://play.google.com/store/apps/details?id=%s&hl=en_US&gl=US"
GOOGLE_PLAY_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# 真机名与各客户端自己的设备代号。模板只展示真机名，写入请求时再按当前软件换代号。
ANDROID_DEVICE_MODELS = (
    {"name": "vivo X500 Pro", "android": "17", "hills": "PD2608",
     "capyplayer": "V2608A", "yamby": "vivo-V2608A"},
    {"name": "vivo X500 Pro Max", "android": "17", "hills": "PD2602",
     "capyplayer": "V2602A", "yamby": "vivo-V2602A"},
    {"name": "vivo X500", "android": "17", "hills": "PD2609",
     "capyplayer": "V2609A", "yamby": "vivo-V2609A"},
    {"name": "iQOO 16", "android": "17", "hills": "PD2606",
     "capyplayer": "V2606A", "yamby": "vivo-V2606A"},
    {"name": "iQOO 15", "android": "16", "hills": "PD2505",
     "capyplayer": "V2505A", "yamby": "vivo-V2505A"},
    {"name": "iQOO 10", "android": "15", "hills": "PD2217",
     "capyplayer": "V2217A", "yamby": "vivo-V2217A"},
)

# Rex 只给具体 iPhone 机型；去掉 Plus 和 e，保留 14~18 代 16 个。
REX_IPHONE_MODELS = (
    ("iPhone 14", "iPhone14,7"),
    ("iPhone 14 Pro", "iPhone15,2"),
    ("iPhone 14 Pro Max", "iPhone15,3"),
    ("iPhone 15", "iPhone15,4"),
    ("iPhone 15 Pro", "iPhone16,1"),
    ("iPhone 15 Pro Max", "iPhone16,2"),
    ("iPhone 16", "iPhone17,3"),
    ("iPhone 16 Pro", "iPhone17,1"),
    ("iPhone 16 Pro Max", "iPhone17,2"),
    ("iPhone 17", "iPhone18,3"),
    ("iPhone 17 Pro", "iPhone18,1"),
    ("iPhone 17 Pro Max", "iPhone18,2"),
    ("iPhone Air", "iPhone18,4"),
    ("iPhone 18 Pro", "iPhone19,2"),
    ("iPhone 18 Pro Max", "iPhone19,7"),
    ("iPhone Duo", "iPhone19,4"),
)

# 只有这些 Hills 设备锁死 Android 版本；其它机型允许 16/17，18 一律拒绝。
HILLS_ANDROID_LOCK = {
    "PD2608": "17", "PD2602": "17", "PD2609": "17",   # X500 全系出厂 17，不能降级
    "PD2217": "15",                                    # iQOO 10 只允许 15
}
HILLS_ANDROID_DEFAULT = {
    "PD2608": "17", "PD2602": "17", "PD2609": "17",
    "PD2606": "17", "PD2505": "16", "PD2217": "15",
}
HILLS_ANDROID_COMMON = ("16", "17")

TEMPLATE_DEVICE_META = {
    "senplayer": {
        "platform": "ios", "device_form": "iPhone",
        "device_options": [{"name": "iPhone（通用）", "code": "iPhone"}],
        "behavior": "三件套带 browse query，query 不带 token；心跳 10 秒，首跳偶发 17~20 秒；Stopped 后约 0.8 秒断流；需先登录。",
    },
    "eplayerx": {
        "platform": "ios", "device_form": "iPhone",
        "device_options": [{"name": "iPhone（通用）", "code": "iPhone"}],
        "behavior": "三件套不带 query；心跳 10 秒；Stopped 后约 0.8 秒断流；需先登录。",
    },
    "forward": {
        "platform": "ios", "device_form": "iPhone",
        "device_options": [{"name": "iPhone（通用）", "code": "iPhone"}],
        "behavior": "三件套不带 query；心跳 10 秒；Stopped 后约 0.8 秒断流。偶发没有 Playing 不单独做规则。",
    },
    "rex": {
        "platform": "ios", "device_form": "iPhoneXX,X",
        "device_options": [{"name": name, "code": code} for name, code in REX_IPHONE_MODELS],
        "behavior": "三件套不带 query；Device 必须是 iPhoneXX,X 具体机型；心跳 10 秒；Stopped 后约 0.8 秒断流。",
    },
    "hills": {
        "platform": "android", "device_form": "PD",
        "device_options": [{"name": item["name"], "code": item["hills"],
                            "android": item["android"]} for item in ANDROID_DEVICE_MODELS],
        "behavior": "三件套带完整 auth query，token 在 query；Device 只允许 PDxxxx；X500 全系只允许 Android 17，iQOO 10 只允许 15，其它常规 16/17，18 拒绝；Stopped 后约 0.8 秒断流。",
    },
    "yamby": {
        "platform": "android", "device_form": "vivo-V",
        "device_options": [{"name": item["name"], "code": item["yamby"],
                            "android": item["android"]} for item in ANDROID_DEVICE_MODELS],
        "behavior": "三件套不带 query；Device 只允许 vivo-VxxxxA；心跳 10 秒；Stopped 后约 0.8 秒断流。",
    },
    "capyplayer": {
        "platform": "android", "device_form": "V",
        "device_options": [{"name": item["name"], "code": item["capyplayer"],
                            "android": item["android"]} for item in ANDROID_DEVICE_MODELS],
        "behavior": "三件套不带 query；Device 只允许 VxxxxA；心跳 10 秒；Stopped 后约 0.8 秒断流。",
    },
    "lenna": {
        "platform": "ios", "device_form": "iPhone",
        "device_options": [{"name": "iPhone（通用）", "code": "iPhone"}],
        "behavior": "三件套不带 query；心跳 10 秒；Stopped 后约 0.8 秒断流；需先登录。",
    },
}

CLIENT_TEMPLATE_KEYS = {
    "senplayer": "senplayer", "eplayerx": "eplayerx", "forward": "forward",
    "rex": "rex", "rex-standard": "rex", "hills": "hills", "yamby": "yamby",
    "capyplayer": "capyplayer", "lenna": "lenna",
}
WEB_CLIENTS = ("emby web", "emby theater", "emby for web", "web", "theater")

# 拉流上限与观看时长都是「每个任务自己的事」，这里只留全局调度参数。
CAP_PING_DEFAULT_WINDOWS = (
    {"start": "12:00", "end": "14:00"},
    {"start": "18:00", "end": "22:00"},
)
CAP_PING_PRE_SEC = 600          # 正式观看开始前 10 分钟额外发一次 Capabilities
CAP_PING_KEEP_SEC = 7 * 86400   # 只保留最近 7 天的 Capabilities 记录
FIRST_RUN_SPREAD_SEC = 150       # 新任务首次观看在 2.5 分钟内随机，留出调度 tick 余量

DEFAULT_CONFIG = {
    "concurrency": 1,
    "retry_hours": 4,
    "notify_mode": "all",           # all | fail | off
    "window_enabled": 0,            # 总时间范围开关：0 不限 / 1 只在时段内自动保号
    "window_start": "01:00",
    "window_end": "06:00",
    "cap_global_enabled": 0,        # 全局开 App 时间段开关：1 时覆盖所有任务
    "cap_global_windows": [dict(item) for item in CAP_PING_DEFAULT_WINDOWS],
    "default_profile": dict(BUILTIN_PROFILE),
}
ACCOUNT_DEFAULTS = {
    "stream_cap_mb": 400,           # 每个任务自己的拉流上限（20~3072MB）
    "duration_mode": "bytes",       # bytes 按流量 | range 按时长范围 | quota 累计时长任务
    "dur_min_sec": 180,
    "dur_max_sec": 300,
    "quota_days": 14,
    "quota_minutes": 20,
    "quota_mode": "rolling",        # rolling 滚动N天 | calendar 按自然日划分N天窗口
}

DURATION_MODES = ("bytes", "range", "quota")
QUOTA_MODES = ("rolling", "calendar")
WATCH_MODES = ("latest", "continue", "series")
CONTINUE_PERCENT = 70          # 进度低于 70% 视为没看完，下一次继续这一集
CONTINUE_HISTORY_LIMIT = 30    # 最多回溯多少条播放历史，避免一部烂片卡住整个任务
WATCH_MAX_ITEMS = 5            # 一次任务最多串几集/几部，够时长就停

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS emby_templates (
    key TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '',
    client TEXT NOT NULL DEFAULT '', version TEXT NOT NULL DEFAULT '',
    device TEXT NOT NULL DEFAULT '', ua TEXT NOT NULL DEFAULT '',
    device_id TEXT NOT NULL DEFAULT '', builtin INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS emby_template_version_checks (
    key TEXT PRIMARY KEY,
    store_version TEXT NOT NULL DEFAULT '',
    applied_version TEXT NOT NULL DEFAULT '',
    checked_at INTEGER NOT NULL DEFAULT 0,
    success_at INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS emby_accounts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL DEFAULT '', icon_url TEXT NOT NULL DEFAULT '',
    base_url TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '', password TEXT NOT NULL DEFAULT '',
    api_key TEXT NOT NULL DEFAULT '', user_id TEXT NOT NULL DEFAULT '',
    access_token TEXT NOT NULL DEFAULT '',
    client TEXT NOT NULL DEFAULT '', device TEXT NOT NULL DEFAULT '',
    version TEXT NOT NULL DEFAULT '', ua TEXT NOT NULL DEFAULT '',
    device_id TEXT NOT NULL DEFAULT '', template_key TEXT NOT NULL DEFAULT '',
    version_mode TEXT NOT NULL DEFAULT 'custom',
    protocol TEXT NOT NULL DEFAULT 'emby',
    mode TEXT NOT NULL DEFAULT 'play', enabled INTEGER NOT NULL DEFAULT 1,
    interval_days REAL NOT NULL DEFAULT 3, stream_cap_mb INTEGER NOT NULL DEFAULT 400,
    clean_userdata INTEGER NOT NULL DEFAULT 0, notify_mode TEXT NOT NULL DEFAULT 'all',
    duration_mode TEXT NOT NULL DEFAULT 'bytes', dur_min_sec INTEGER NOT NULL DEFAULT 180,
    dur_max_sec INTEGER NOT NULL DEFAULT 300, quota_days INTEGER NOT NULL DEFAULT 14,
    quota_minutes INTEGER NOT NULL DEFAULT 20, quota_mode TEXT NOT NULL DEFAULT 'rolling',
    cap_windows TEXT DEFAULT NULL,
    weak_net_mode TEXT NOT NULL DEFAULT 'on', seek_mode TEXT NOT NULL DEFAULT 'on',
    ending_action TEXT NOT NULL DEFAULT 'keep',
    proxy_node TEXT NOT NULL DEFAULT '',
    watch_mode TEXT NOT NULL DEFAULT 'latest',
    watch_series_id TEXT NOT NULL DEFAULT '',
    watch_series_name TEXT NOT NULL DEFAULT '',
    watch_next_episode_label TEXT NOT NULL DEFAULT '',
    series_done_at INTEGER NOT NULL DEFAULT 0,
    series_done_name TEXT NOT NULL DEFAULT '',
    next_weak_net INTEGER NOT NULL DEFAULT 1, next_seek INTEGER NOT NULL DEFAULT 1,
    next_ending_action TEXT NOT NULL DEFAULT 'keep',
    next_run_at INTEGER NOT NULL DEFAULT 0, retry_at INTEGER NOT NULL DEFAULT 0,
    fail_count INTEGER NOT NULL DEFAULT 0, circuit_until INTEGER NOT NULL DEFAULT 0,
    last_run_at INTEGER NOT NULL DEFAULT 0, last_result TEXT NOT NULL DEFAULT '',
    last_detail TEXT NOT NULL DEFAULT '', created_at INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS emby_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL, kind TEXT NOT NULL DEFAULT 'auto',
    status TEXT NOT NULL DEFAULT 'waiting',
    priority INTEGER NOT NULL DEFAULT 0,
    started_at INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0,
    item_id TEXT NOT NULL DEFAULT '', item_name TEXT NOT NULL DEFAULT '',
    target_item_id TEXT NOT NULL DEFAULT '', target_item_name TEXT NOT NULL DEFAULT '',
    media_source_id TEXT NOT NULL DEFAULT '', play_session_id TEXT NOT NULL DEFAULT '',
    start_ticks INTEGER NOT NULL DEFAULT 0, end_ticks INTEGER NOT NULL DEFAULT 0,
    play_sec INTEGER NOT NULL DEFAULT 0, elapsed INTEGER NOT NULL DEFAULT 0,
    bytes_read INTEGER NOT NULL DEFAULT 0, cap_bytes INTEGER NOT NULL DEFAULT 0,
    steps_json TEXT NOT NULL DEFAULT '[]', error TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS emby_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER NOT NULL,
    ok INTEGER NOT NULL DEFAULT 0, msg TEXT NOT NULL DEFAULT '',
    item TEXT NOT NULL DEFAULT '', play_sec INTEGER NOT NULL DEFAULT 0,
    bytes INTEGER NOT NULL DEFAULT 0, steps_json TEXT NOT NULL DEFAULT '[]',
    finished_at INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS emby_cap_pings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id INTEGER NOT NULL,
    day TEXT NOT NULL DEFAULT '',
    window_key TEXT NOT NULL DEFAULT '',
    scheduled_at INTEGER NOT NULL DEFAULT 0,
    expires_at INTEGER NOT NULL DEFAULT 0,
    sent_at INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'waiting',
    error TEXT NOT NULL DEFAULT '',
    UNIQUE(account_id, day, window_key)
);
"""

_LIVE: Dict[str, Dict[int, dict]] = {}  # 账号上下文 -> 执行编号 -> 实时进度
_TASKS: Dict[str, dict] = {}      # key -> {job_id: task}
_ADVANCING: set = set()
_PROXY_RESOLVER = None            # 由宿主注册：给观看保号解析独立出口 URL


def set_proxy_resolver(resolver) -> None:
    """宿主注入出口解析器；返回空串表示本机直连。"""
    global _PROXY_RESOLVER
    _PROXY_RESOLVER = resolver


def watch_proxy_for(account) -> str:
    """观看保号专用出口；未配置返回空串，配置失效时抛 ValueError。"""
    if _PROXY_RESOLVER is None:
        return ""
    try:
        return str(_PROXY_RESOLVER(account) or "")
    except ValueError:
        raise
    except Exception as error:
        raise ValueError("观看保号出口解析失败：%s" % error) from None


# ---------------------------------------------------------------- 基础工具
_ACCOUNT_DURATION_COLS = (
    ("duration_mode", "TEXT NOT NULL DEFAULT 'bytes'"),
    ("dur_min_sec", "INTEGER NOT NULL DEFAULT 180"),
    ("dur_max_sec", "INTEGER NOT NULL DEFAULT 300"),
    ("quota_days", "INTEGER NOT NULL DEFAULT 14"),
    ("quota_minutes", "INTEGER NOT NULL DEFAULT 20"),
    ("quota_mode", "TEXT NOT NULL DEFAULT 'rolling'"),
)
_ACCOUNT_CAP_COLS = (
    ("cap_windows", "TEXT DEFAULT NULL"),
)

FEATURE_MODES = ("on", "random", "off")
ENDING_ACTIONS = ("clean", "mark", "keep", "random")
_ACCOUNT_TASK_OPTION_COLS = (
    ("weak_net_mode", "TEXT NOT NULL DEFAULT 'on'"),
    ("seek_mode", "TEXT NOT NULL DEFAULT 'on'"),
    ("ending_action", "TEXT NOT NULL DEFAULT 'keep'"),
    ("next_weak_net", "INTEGER NOT NULL DEFAULT 1"),
    ("next_seek", "INTEGER NOT NULL DEFAULT 1"),
    ("next_ending_action", "TEXT NOT NULL DEFAULT 'keep'"),
)
_ACCOUNT_WATCH_COLS = (
    ("watch_mode", "TEXT NOT NULL DEFAULT 'latest'"),
    ("watch_series_id", "TEXT NOT NULL DEFAULT ''"),
    ("watch_series_name", "TEXT NOT NULL DEFAULT ''"),
    ("watch_next_episode_label", "TEXT NOT NULL DEFAULT ''"),
    ("series_done_at", "INTEGER NOT NULL DEFAULT 0"),
    ("series_done_name", "TEXT NOT NULL DEFAULT ''"),
)


def normalize_proxy_node(value) -> str:
    """任务出口：空串=跟随默认；direct=本机直连；其余是出口节点 id。"""
    raw = str(value or "").strip()
    if raw in ("", "follow", "default"):
        return ""
    if raw == "direct":
        return "direct"
    return raw[:60]


def normalize_watch_mode(value, default: str = "latest") -> str:
    value = str(value or "").strip().lower()
    return value if value in WATCH_MODES else default


def normalize_feature_mode(value, default: str = "on") -> str:
    value = str(value or "").strip().lower()
    return value if value in FEATURE_MODES else default


def normalize_ending_action(value, default: str = "clean") -> str:
    value = str(value or "").strip().lower()
    return value if value in ENDING_ACTIONS else default


def random_ending_action(allow_clean: bool = True) -> str:
    return random.choice(("clean", "mark", "keep") if allow_clean else ("mark", "keep"))


def ending_choices(watch_mode: str) -> tuple:
    """指定剧集模式不清理进度，否则下一次无法从剧集游标续看。"""
    return ("mark", "keep") if normalize_watch_mode(watch_mode) == "series" \
        else ("clean", "mark", "keep")


def resolve_feature(mode: str, next_value, manual: bool = False) -> bool:
    """固定模式直接决定；随机模式排期沿用已落库的下一次结果，手动任务现场掷一次。"""
    mode = normalize_feature_mode(mode)
    if mode == "on":
        return True
    if mode == "off":
        return False
    if manual:
        return random.random() < 0.5
    return bool(_as_int(next_value, 1))


def task_options(account: dict, manual: bool = False) -> dict:
    """解析本次真正执行的可选动作；排期与卡片预览共用同一份 next_*。"""
    weak_mode = normalize_feature_mode(account.get("weak_net_mode"))
    seek_mode = normalize_feature_mode(account.get("seek_mode"))
    watch_mode = normalize_watch_mode(account.get("watch_mode"))
    ending_mode = normalize_ending_action(account.get("ending_action"), "keep")
    if watch_mode == "series" and ending_mode == "clean":
        ending_mode = "keep"
    if ending_mode == "random":
        ending = random.choice(ending_choices(watch_mode)) if manual else normalize_ending_action(
            account.get("next_ending_action"),
            "keep")
        if ending not in ending_choices(watch_mode):
            ending = random.choice(ending_choices(watch_mode))
    else:
        ending = ending_mode
    return {
        "watch_mode": watch_mode,
        "weak_net_mode": weak_mode,
        "seek_mode": seek_mode,
        "ending_mode": ending_mode,
        "weak_net": resolve_feature(weak_mode, account.get("next_weak_net"), manual),
        "seek": resolve_feature(seek_mode, account.get("next_seek"), manual),
        "ending": ending,
    }


def refresh_next_options(db, account_id: int) -> None:
    """任务结束后重新掷下一轮；排期列表展示的 next_* 就是下一次真正会用的值。"""
    row = db.execute("SELECT * FROM emby_accounts WHERE id=?", (account_id,)).fetchone()
    if not row:
        return
    weak_mode = normalize_feature_mode(row["weak_net_mode"])
    seek_mode = normalize_feature_mode(row["seek_mode"])
    watch_mode = normalize_watch_mode(row["watch_mode"])
    ending_mode = normalize_ending_action(row["ending_action"])
    if watch_mode == "series" and ending_mode == "clean":
        db.execute("UPDATE emby_accounts SET ending_action='keep', clean_userdata=0 WHERE id=?",
                   (account_id,))
        ending_mode = "keep"
    next_weak = (1 if random.random() < 0.5 else 0) if weak_mode == "random" \
        else (1 if weak_mode == "on" else 0)
    next_seek = (1 if random.random() < 0.5 else 0) if seek_mode == "random" \
        else (1 if seek_mode == "on" else 0)
    next_ending = random.choice(ending_choices(watch_mode)) if ending_mode == "random" \
        else ending_mode
    if next_ending not in ending_choices(watch_mode):
        next_ending = random.choice(ending_choices(watch_mode))
    db.execute("UPDATE emby_accounts SET next_weak_net=?, next_seek=?, next_ending_action=? "
               "WHERE id=?", (next_weak, next_seek, next_ending, account_id))
    db.commit()


def _ensure_account_task_option_cols(db) -> None:
    """老库补列 + 只迁移一次旧 clean_userdata 语义，避免每次启动重掷随机状态。"""
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(emby_accounts)").fetchall()}
        for name, decl in _ACCOUNT_TASK_OPTION_COLS:
            if name not in have:
                db.execute("ALTER TABLE emby_accounts ADD COLUMN %s %s" % (name, decl))
        db.commit()
        marker = db.execute("SELECT value FROM settings WHERE key='emby_task_options_v1'").fetchone()
        if marker:
            return
        db.execute("UPDATE emby_accounts SET ending_action="
                   "CASE WHEN clean_userdata=1 THEN 'clean' ELSE 'keep' END")
        db.commit()
        for row in db.execute("SELECT id FROM emby_accounts").fetchall():
            refresh_next_options(db, int(row["id"]))
        db.execute("INSERT OR REPLACE INTO settings(key,value) "
                   "VALUES('emby_task_options_v1','1')")
        db.commit()
    except Exception:
        log.warning("观看任务可选功能字段迁移失败", exc_info=True)


_ACCOUNT_ICON_COLS = (
    ("icon_url", "TEXT NOT NULL DEFAULT ''"),
)

_ACCOUNT_PROXY_COLS = (
    ("proxy_node", "TEXT NOT NULL DEFAULT ''"),
)



def _ensure_account_proxy_cols(db) -> None:
    """老库补列：空串=跟随「出口IP设置」的默认出口，行为与升级前一致。"""
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(emby_accounts)").fetchall()}
        for name, decl in _ACCOUNT_PROXY_COLS:
            if name not in have:
                db.execute("ALTER TABLE emby_accounts ADD COLUMN %s %s" % (name, decl))
        db.commit()
    except Exception:
        log.warning("观看任务出口 IP 字段迁移失败", exc_info=True)


def _ensure_account_icon_cols(db) -> None:
    """老库补列：任务图标只存 URL，不存图片本身。"""
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(emby_accounts)").fetchall()}
        for name, decl in _ACCOUNT_ICON_COLS:
            if name not in have:
                db.execute("ALTER TABLE emby_accounts ADD COLUMN %s %s" % (name, decl))
        db.commit()
    except Exception:
        log.warning("观看任务图标字段迁移失败", exc_info=True)


_JOB_TARGET_COLS = (
    ("target_item_id", "TEXT NOT NULL DEFAULT ''"),
    ("target_item_name", "TEXT NOT NULL DEFAULT ''"),
    ("target_media_source_id", "TEXT NOT NULL DEFAULT ''"),
)
_JOB_QUEUE_COLS = (
    ("priority", "INTEGER NOT NULL DEFAULT 0"),
)


def _ensure_account_version_cols(db) -> None:
    """老库补 version_mode：已有任务默认自定义，保持原来的版本号不被模板改走。"""
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(emby_accounts)").fetchall()}
        if "version_mode" not in have:
            db.execute("ALTER TABLE emby_accounts ADD COLUMN version_mode TEXT NOT NULL DEFAULT 'custom'")
        db.commit()
    except Exception:
        log.warning("观看任务版本号模式字段迁移失败", exc_info=True)


def _ensure_account_protocol_cols(db) -> None:
    """老库补 protocol：已有任务全部按 Emby 处理，保持原行为不变。"""
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(emby_accounts)").fetchall()}
        if "protocol" not in have:
            db.execute("ALTER TABLE emby_accounts ADD COLUMN protocol TEXT NOT NULL DEFAULT 'emby'")
        db.commit()
    except Exception:
        log.warning("观看任务协议字段迁移失败", exc_info=True)


def _ensure_account_watch_cols(db) -> None:
    """老库补列：下一次观看来源；默认 latest，老任务行为完全不变。"""
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(emby_accounts)").fetchall()}
        for name, decl in _ACCOUNT_WATCH_COLS:
            if name not in have:
                db.execute("ALTER TABLE emby_accounts ADD COLUMN %s %s" % (name, decl))
        db.commit()
    except Exception:
        log.warning("观看任务来源字段迁移失败", exc_info=True)


def _ensure_job_target_cols(db) -> None:
    """老库补列：指定影片只作为执行目标，不混入 item_id 的会话收尾字段。"""
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(emby_jobs)").fetchall()}
        for name, decl in _JOB_TARGET_COLS:
            if name not in have:
                db.execute("ALTER TABLE emby_jobs ADD COLUMN %s %s" % (name, decl))
        db.commit()
    except Exception:
        log.warning("观看任务指定影片字段迁移失败", exc_info=True)


def _ensure_job_queue_cols(db) -> None:
    """老库补列：priority=1 的等待任务会被调度器优先起跑。"""
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(emby_jobs)").fetchall()}
        for name, decl in _JOB_QUEUE_COLS:
            if name not in have:
                db.execute("ALTER TABLE emby_jobs ADD COLUMN %s %s" % (name, decl))
        db.commit()
    except Exception:
        log.warning("观看任务队列优先级字段迁移失败", exc_info=True)


def _ensure_account_duration_cols(db) -> None:
    """老库补列：0 / 空串表示沿用全局默认，不改变老账号既有行为。"""
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(emby_accounts)").fetchall()}
        for name, decl in _ACCOUNT_DURATION_COLS:
            if name not in have:
                db.execute("ALTER TABLE emby_accounts ADD COLUMN %s %s" % (name, decl))
        db.commit()
    except Exception:
        log.warning("观看时长字段迁移失败", exc_info=True)


def _ensure_account_cap_cols(db) -> None:
    """老库补列：NULL=默认 12-14/18-22，'[]'=该任务不发开 App 请求。"""
    try:
        have = {row[1] for row in db.execute("PRAGMA table_info(emby_accounts)").fetchall()}
        for name, decl in _ACCOUNT_CAP_COLS:
            if name not in have:
                db.execute("ALTER TABLE emby_accounts ADD COLUMN %s %s" % (name, decl))
        db.commit()
    except Exception:
        log.warning("开 App 时间段字段迁移失败", exc_info=True)


def _migrate_per_task_config(db) -> None:
    """1.44.0 起拉流上限与观看时长只存在账号上：把老版本存在全局的值一次性灌到每个任务。"""
    try:
        row = db.execute("SELECT value FROM settings WHERE key='emby_per_task_v1'").fetchone()
        if row:
            return
        old = {}
        old_row = db.execute("SELECT value FROM settings WHERE key='emby_ka_config'").fetchone()
        if old_row and old_row["value"]:
            try:
                old = json.loads(old_row["value"]) or {}
            except ValueError:
                old = {}
        mode = old.get("duration_mode")
        if mode not in DURATION_MODES:
            mode = ACCOUNT_DEFAULTS["duration_mode"]
        lo = max(30, min(7200, _as_int(old.get("dur_min_sec"), ACCOUNT_DEFAULTS["dur_min_sec"])))
        hi = max(lo, min(7200, _as_int(old.get("dur_max_sec"), ACCOUNT_DEFAULTS["dur_max_sec"])))
        days = max(1, min(90, _as_int(old.get("quota_days"), ACCOUNT_DEFAULTS["quota_days"])))
        minutes = max(1, min(600, _as_int(old.get("quota_minutes"),
                                           ACCOUNT_DEFAULTS["quota_minutes"])))
        cap = max(20, min(3072, _as_int(old.get("cap_mb"), ACCOUNT_DEFAULTS["stream_cap_mb"])))
        # 时长字段全部由全局值接管；只有 0（旧的“跟随全局”）才改写拉流上限
        db.execute("UPDATE emby_accounts SET duration_mode=?, dur_min_sec=?, dur_max_sec=?, "
                   "quota_days=?, quota_minutes=?", (mode, lo, hi, days, minutes))
        db.execute("UPDATE emby_accounts SET stream_cap_mb=? WHERE stream_cap_mb<=0", (cap,))
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('emby_per_task_v1','1')")
        db.commit()
    except Exception:
        log.warning("单任务配置迁移失败", exc_info=True)


def _now() -> int:
    return int(time.time())


def _monotonic() -> float:
    """Monotonic clock seam for elapsed playback-session diagnostics."""
    return time.monotonic()


def first_run_at(now: Optional[int] = None) -> int:
    """新加入任务首次观看的时刻：3 分钟内随机，避免所有新任务同时启动。"""
    base = int(now if now is not None else _now())
    return base + random.randint(0, FIRST_RUN_SPREAD_SEC)


def promote_first_run_accounts(db, now: Optional[int] = None) -> int:
    """把从未观看过、却被窗口纠偏推到未来的任务拉回 3 分钟内。

    新加的 Emby 服如果不立刻看一次，可能被服务端回收；首次观看是硬性
    例外，不受总时间范围和后续随机间隔限制。已有 last_run_at 的任务不动。
    """
    now = int(now if now is not None else _now())
    rows = db.execute(
        "SELECT id FROM emby_accounts WHERE enabled=1 AND last_run_at=0 "
        "AND retry_at=0 AND circuit_until=0 AND last_result!='quota' AND next_run_at>?",
        (now + FIRST_RUN_SPREAD_SEC,)).fetchall()
    changed = 0
    for row in rows:
        target = first_run_at(now)
        db.execute("UPDATE emby_accounts SET next_run_at=? WHERE id=? AND enabled=1 "
                   "AND last_run_at=0 AND retry_at=0 AND circuit_until=0 "
                   "AND last_result!='quota'",
                   (target, row["id"]))
        changed += 1
    return changed


def new_device_id() -> str:
    return str(uuid.uuid4())


# ---------------------------------------------------------------- 应用商店版本检测
_APP_VERSION_RE = re.compile(r"^\d+(?:\.\d+){0,3}$")
_GOOGLE_PLAY_META_PATTERNS = (
    re.compile(r'<meta[^>]+itemprop=["\']softwareVersion["\'][^>]+content=["\']([^"\']+)["\']', re.I),
    re.compile(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+itemprop=["\']softwareVersion["\']', re.I),
)
_GOOGLE_PLAY_SDK_VERSION_RE = re.compile(r'\[\[\["([0-9][0-9A-Za-z._-]{1,30})"\]\],\[\[\[\d+\]\]')


def version_sort_key(value: str) -> tuple:
    text = str(value or "").strip()
    if not _APP_VERSION_RE.match(text):
        raise ValueError("版本号格式无效")
    parts = [int(piece) for piece in text.split(".")]
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])


def compare_versions(left: str, right: str) -> int:
    a, b = version_sort_key(left), version_sort_key(right)
    return (a > b) - (a < b)


def builtin_ua_for_version(key: str, version: str, fallback_ua: str = "") -> str:
    """按每个客户端自己的 UA 格式只替换版本号，其它字符原样保留。"""
    key = str(key or "").strip().lower()
    version = str(version or "").strip()
    if not version:
        return str(fallback_ua or "")
    patterns = {
        "senplayer": "SenPlayer/%s",
        "eplayerx": "EPlayerX/%s (iPhone;iOS 27.3; Apple)",
        "rex": "Rex-Standard/%s",
        "lenna": "Lenna/%s",
        "hills": "Hills/%s (android; 17)",
        "yamby": "Yamby/%s(Android)",
        "capyplayer": "CapyPlayer/%s",
    }
    if key in ("hills", "yamby", "capyplayer") and fallback_ua:
        updated = replace_ua_version(str(fallback_ua), version)
        if updated and updated != str(fallback_ua):
            return updated
    pattern = patterns.get(key)
    if not pattern:
        return str(fallback_ua or "")
    return pattern % version


def _app_store_state(db, key: str) -> dict:
    row = db.execute("SELECT * FROM emby_template_version_checks WHERE key=?", (key,)).fetchone()
    if not row:
        return {"key": key, "store_version": "", "applied_version": "",
                "checked_at": 0, "success_at": 0, "status": "", "error": ""}
    return dict(row)


def _app_store_state_map(db) -> dict:
    try:
        rows = db.execute("SELECT * FROM emby_template_version_checks").fetchall()
    except sqlite3.Error:
        return {}
    return {str(row["key"]): dict(row) for row in rows}


def _store_source_for(key: str) -> tuple:
    key = str(key or "").strip()
    if key in GOOGLE_PLAY_ANDROID_IDS:
        return "google_play", GOOGLE_PLAY_ANDROID_IDS[key]
    if key in APP_STORE_IOS_IDS:
        return "app_store", APP_STORE_IOS_IDS[key]
    return "", ""


def parse_app_store_version(payload, expected_id) -> str:
    if not isinstance(payload, dict):
        raise ValueError("App Store 返回格式异常")
    for item in payload.get("results") or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("trackId") or "") != str(expected_id):
            continue
        version = str(item.get("version") or "").strip()
        version_sort_key(version)
        return version
    raise ValueError("App Store 未返回匹配的版本号")


def parse_google_play_version(html, expected_package: str = "") -> str:
    """从 Google Play 应用详情页提取当前版本号。"""
    text = str(html or "")
    if not text.strip():
        raise ValueError("Google Play 返回为空")
    candidates = []
    for pattern in _GOOGLE_PLAY_META_PATTERNS:
        match = pattern.search(text)
        if match:
            candidates.append(match.group(1))
    match = _GOOGLE_PLAY_SDK_VERSION_RE.search(text)
    if match:
        candidates.append(match.group(1))
    for candidate in candidates:
        version = str(candidate or "").strip()
        try:
            version_sort_key(version)
        except ValueError:
            continue
        if expected_package and expected_package not in text:
            raise ValueError("Google Play 返回的应用不匹配")
        return version
    raise ValueError("Google Play 未返回匹配的版本号")


def is_cancellation_error(error) -> bool:
    """识别任务取消：httpx/anyio 的取消可能被包进 ExceptionGroup。"""
    if isinstance(error, asyncio.CancelledError):
        return True
    nested = getattr(error, "exceptions", None)
    if isinstance(nested, tuple) and any(is_cancellation_error(item) for item in nested):
        return True
    try:
        task = asyncio.current_task()
    except RuntimeError:
        task = None
    return bool(task is not None and task.cancelling())


async def fetch_app_store_version(app_id: str) -> str:
    if httpx is None:
        raise RuntimeError("缺少 httpx 依赖")
    url = APP_STORE_LOOKUP_URL % str(app_id)
    async with httpx.AsyncClient(
            timeout=httpx.Timeout(10.0), follow_redirects=True,
            headers={"User-Agent": "TG-Persona-AppStoreVersion/1"}) as client:
        response = await client.get(url)
        response.raise_for_status()
        return parse_app_store_version(response.json(), app_id)


async def fetch_google_play_version(package_id: str) -> str:
    if httpx is None:
        raise RuntimeError("缺少 httpx 依赖")
    url = GOOGLE_PLAY_LOOKUP_URL % quote(str(package_id), safe=".")
    headers = {
        "User-Agent": GOOGLE_PLAY_USER_AGENT,
        "Accept-Language": "en-US,en;q=0.9",
    }
    async with httpx.AsyncClient(
            timeout=httpx.Timeout(15.0), follow_redirects=True,
            headers=headers) as client:
        response = await client.get(url)
        response.raise_for_status()
        return parse_google_play_version(response.text, str(package_id))


def version_check_summary(db) -> dict:
    states = _app_store_state_map(db)
    items = []
    last_checked_at = 0
    last_success_at = 0
    entries = [(key, "app_store", app_id, "app_store_id")
               for key, app_id in APP_STORE_IOS_TEMPLATES]
    entries += [(key, "google_play", package_id, "package_id")
                for key, package_id in GOOGLE_PLAY_ANDROID_TEMPLATES]
    for key, source, source_id, id_field in entries:
        state = states.get(key) or {}
        checked_at = _as_int(state.get("checked_at"))
        success_at = _as_int(state.get("success_at"))
        last_checked_at = max(last_checked_at, checked_at)
        last_success_at = max(last_success_at, success_at)
        items.append({
            "key": key,
            "source": source,
            "source_id": source_id,
            id_field: source_id,
            "store_version": str(state.get("store_version") or ""),
            "applied_version": str(state.get("applied_version") or ""),
            "checked_at": checked_at,
            "success_at": success_at,
            "status": str(state.get("status") or ""),
            "error": str(state.get("error") or ""),
        })
    return {
        "interval_days": APP_STORE_VERSION_INTERVAL_SEC // 86400,
        "last_checked_at": last_checked_at,
        "last_success_at": last_success_at,
        "items": items,
    }


async def _refresh_store_templates(db, templates, *, source: str, store_name: str,
                                   force: bool, now: int, fetcher) -> list:
    """对一组内置模板检查商店版本：只升不降，请求失败不覆盖模板。"""
    results = []
    for key, app_id in templates:
        state = _app_store_state(db, key)
        checked_at = _as_int(state.get("checked_at"))
        success_at = _as_int(state.get("success_at"))
        due = bool(force) or (
            (not success_at or now - success_at >= APP_STORE_VERSION_INTERVAL_SEC)
            and (not checked_at or now - checked_at >= APP_STORE_VERSION_RETRY_SEC)
        )
        if not due:
            continue
        try:
            remote = str(await fetcher(app_id) or "").strip()
            version_sort_key(remote)
        except Exception as error:
            if is_cancellation_error(error):
                raise asyncio.CancelledError from None
            message = (str(error) or error.__class__.__name__)[:300]
            db.execute(
                "INSERT INTO emby_template_version_checks"
                "(key,store_version,applied_version,checked_at,success_at,status,error) "
                "VALUES(?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
                "store_version=excluded.store_version, applied_version=excluded.applied_version, "
                "checked_at=excluded.checked_at, success_at=excluded.success_at, "
                "status=excluded.status, error=excluded.error",
                (key, str(state.get("store_version") or ""),
                 str(state.get("applied_version") or ""), now, success_at, "error", message),
            )
            db.commit()
            row = db.execute(
                "SELECT name, version FROM emby_templates WHERE key=? AND builtin=1", (key,)
            ).fetchone()
            results.append({
                "key": key,
                "name": str(row["name"]) if row else key,
                "source": source,
                "ok": False,
                "status": "error",
                "store_version": str(state.get("store_version") or ""),
                "template_version": str(row["version"]) if row else "",
                "error": message,
            })
            continue

        tpl = db.execute(
            "SELECT name, version, ua FROM emby_templates WHERE key=? AND builtin=1", (key,)
        ).fetchone()
        baseline = next((item for item in BUILTIN_TEMPLATES if item[0] == key), None)
        current = str(tpl["version"]) if tpl else (baseline[3] if baseline else "")
        try:
            cmp = compare_versions(remote, current)
        except ValueError:
            current = baseline[3] if baseline else current
            cmp = compare_versions(remote, current)

        applied = str(state.get("applied_version") or "")
        template_version = current
        if cmp > 0:
            new_ua = builtin_ua_for_version(key, remote, str(tpl["ua"]) if tpl else "")
            if tpl:
                db.execute(
                    "UPDATE emby_templates SET version=?, ua=?, device_id='' "
                    "WHERE key=? AND builtin=1", (remote, new_ua, key)
                )
                _sync_follow_accounts(db, key)
            applied = remote
            template_version = remote
            status = "updated"
            log.info("%s 内置模板版本已更新：%s %s -> %s", store_name, key, current, remote)
        elif cmp == 0:
            status = "latest"
        else:
            status = "behind"

        db.execute(
            "INSERT INTO emby_template_version_checks"
            "(key,store_version,applied_version,checked_at,success_at,status,error) "
            "VALUES(?,?,?,?,?,?,?) ON CONFLICT(key) DO UPDATE SET "
            "store_version=excluded.store_version, applied_version=excluded.applied_version, "
            "checked_at=excluded.checked_at, success_at=excluded.success_at, "
            "status=excluded.status, error=excluded.error",
            (key, remote, applied, now, now, status, ""),
        )
        db.commit()
        results.append({
            "key": key,
            "name": str(tpl["name"]) if tpl else key,
            "source": source,
            "ok": True,
            "status": status,
            "store_version": remote,
            "template_version": template_version,
            "error": "",
        })
    return results


async def refresh_app_store_versions(db, *, force: bool = False,
                                     now: Optional[int] = None, fetcher=None) -> dict:
    """检查 iOS 内置模板的 App Store 当前版本；只升不降，失败不覆盖模板。"""
    now = int(now if now is not None else _now())
    results = await _refresh_store_templates(
        db, APP_STORE_IOS_TEMPLATES, source="app_store", store_name="App Store",
        force=force, now=now, fetcher=fetcher or fetch_app_store_version)
    return {"checked_at": now, "results": results, "summary": version_check_summary(db)}


async def refresh_google_play_versions(db, *, force: bool = False,
                                       now: Optional[int] = None, fetcher=None) -> dict:
    """检查 Android 内置模板的 Google Play 当前版本；只升不降，失败不覆盖模板。"""
    now = int(now if now is not None else _now())
    results = await _refresh_store_templates(
        db, GOOGLE_PLAY_ANDROID_TEMPLATES, source="google_play", store_name="Google Play",
        force=force, now=now, fetcher=fetcher or fetch_google_play_version)
    return {"checked_at": now, "results": results, "summary": version_check_summary(db)}


async def refresh_store_versions(db, *, force: bool = False, now: Optional[int] = None,
                                 app_store_fetcher=None, google_play_fetcher=None) -> dict:
    """同时检查 iOS App Store 与 Android Google Play 的内置模板版本。"""
    now = int(now if now is not None else _now())
    ios, android = await asyncio.gather(
        refresh_app_store_versions(db, force=force, now=now, fetcher=app_store_fetcher),
        refresh_google_play_versions(db, force=force, now=now, fetcher=google_play_fetcher))
    return {
        "checked_at": now,
        "results": list(ios.get("results") or []) + list(android.get("results") or []),
        "summary": version_check_summary(db),
    }


def init_schema(db) -> None:
    """建表 + 播种内置身份模板（幂等，不覆盖用户改过的自定义模板）"""
    db.executescript(SCHEMA_SQL)
    _ensure_account_duration_cols(db)
    _ensure_account_cap_cols(db)
    _ensure_account_task_option_cols(db)
    _ensure_account_version_cols(db)
    _ensure_account_protocol_cols(db)
    _ensure_account_watch_cols(db)
    _ensure_account_icon_cols(db)
    _ensure_account_proxy_cols(db)
    _ensure_job_target_cols(db)
    _ensure_job_queue_cols(db)
    _migrate_per_task_config(db)
    for key, name, client, base_version, device, base_ua in BUILTIN_TEMPLATES:
        version, ua = base_version, base_ua
        try:
            check = db.execute(
                "SELECT applied_version FROM emby_template_version_checks WHERE key=?", (key,)
            ).fetchone()
            applied = str(check["applied_version"] or "") if check else ""
            if applied and compare_versions(applied, base_version) > 0:
                version = applied
                ua = builtin_ua_for_version(key, version, base_ua)
        except (sqlite3.Error, ValueError):
            version, ua = base_version, base_ua
        db.execute(
            "INSERT OR IGNORE INTO emby_templates(key,name,client,version,device,ua,device_id,builtin) "
            "VALUES(?,?,?,?,?,?,?,1)",
            (key, name, client, version, device, ua, ""),
        )
        # 老库里的内置模板也要跟上客户端版本；已自动升级的版本取基线/检测值中的
        # 较高者，避免重启被硬编码基线降级。DeviceId 不写死在模板里，每次套用/
        # 新建账号时再生成，避免所有账号共用同一个设备号。
        db.execute(
            "UPDATE emby_templates SET name=?, client=?, version=?, device=?, ua=?, device_id='' "
            "WHERE key=? AND builtin=1",
            (name, client, version, device, ua, key),
        )
    # 老库若把 SenPlayer 6.2.2 存进了全局默认身份，只迁移这一组旧值；
    # 用户自定义的其它版本保持不动，device_id 仍保留账号自己的随机值。
    try:
        row = db.execute("SELECT value FROM settings WHERE key='emby_ka_config'").fetchone()
        if row and row["value"]:
            cfg = json.loads(row["value"])
            default_profile = cfg.get("default_profile") if isinstance(cfg, dict) else None
            if isinstance(default_profile, dict) \
                    and default_profile.get("client") == "SenPlayer" \
                    and default_profile.get("version") == "6.2.2" \
                    and str(default_profile.get("ua") or "").startswith("SenPlayer/6.2.2"):
                default_profile["version"] = "6.4.1"
                default_profile["ua"] = "SenPlayer/6.4.1"
                db.execute("UPDATE settings SET value=? WHERE key='emby_ka_config'",
                           (json.dumps(cfg, ensure_ascii=False),))
    except Exception:
        pass
    # 1.29.63：观看保活默认改成成功/失败都通知。只迁移一次，之后显式选的“仅失败”保持。
    try:
        if db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='settings'").fetchone():
            if not db.execute("SELECT value FROM settings WHERE key='emby_notify_all_v1'").fetchone():
                db.execute("UPDATE emby_accounts SET notify_mode='all' WHERE notify_mode='fail'")
                db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('emby_notify_all_v1','1')")
    except sqlite3.Error:
        pass
    try:
        _sync_all_follow_accounts(db)
    except Exception:
        log.warning("追新任务模板同步失败", exc_info=True)
    db.commit()


def _row_dict(row) -> Optional[dict]:
    return dict(row) if row is not None else None


def _as_int(value, default=0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _as_float(value, default=0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _json_list(text) -> list:
    try:
        value = json.loads(text or "[]")
        return value if isinstance(value, list) else []
    except (TypeError, ValueError):
        return []


def redact(url: str) -> str:
    """日志/错误里的 api_key 一律打码"""
    return re.sub(r"api_key=[^&\s]+", "api_key=***", str(url or ""))


# ---------------------------------------------------------------- 身份层
def _identity_key(client: str, template_key: str = "") -> str:
    key = str(template_key or "").strip()
    if key in TEMPLATE_DEVICE_META:
        return key
    return CLIENT_TEMPLATE_KEYS.get(str(client or "").strip().lower(), "")


def _ua_platform(ua: str) -> str:
    lower = str(ua or "").lower()
    if "android" in lower:
        return "android"
    if "iphone" in lower or "ipad" in lower or re.search(r"\bios\b", lower):
        return "ios"
    return ""


def _device_platform(device: str) -> str:
    value = str(device or "").strip()
    if re.match(r"^iPhone(?:\d+,\d+)?$", value):
        return "ios"
    if re.match(r"^(?:PD\d{4}|V\d{4}[A-Z]?|vivo-V\d{4}[A-Z]?)$", value):
        return "android"
    return ""


def _android_version(ua: str) -> str:
    match = re.search(r"android\s*;?\s*(\d+)", str(ua or ""), re.I)
    return match.group(1) if match else ""


def hills_ua_for_device(version: str, device: str, fallback_ua: str = "") -> str:
    """Hills 的 Android 版本跟着真机走；X500 固定 17，iQOO 10 固定 15。"""
    android = HILLS_ANDROID_DEFAULT.get(str(device or "").strip()) \
        or _android_version(fallback_ua) or "17"
    return "Hills/%s (android; %s)" % (str(version or "1.11.0").strip(), android)


def template_public_meta(key: str) -> dict:
    meta = TEMPLATE_DEVICE_META.get(str(key or "").strip())
    if not meta:
        return {"platform": "", "device_form": "", "device_options": [], "behavior": ""}
    return {
        "platform": meta.get("platform", ""),
        "device_form": meta.get("device_form", ""),
        "device_options": [dict(item) for item in meta.get("device_options") or []],
        "behavior": meta.get("behavior", ""),
    }


def validate_profile(client: str, version: str, device: str, ua: str, device_id: str,
                     template_key: str = "") -> Tuple[bool, str]:
    """保存前校验身份自洽，避免 UA 是 SenPlayer、Client 却是 Emby Web 这种一眼假的组合"""
    client = (client or "").strip()
    version = (version or "").strip()
    device = (device or "").strip()
    ua = (ua or "").strip()
    device_id = (device_id or "").strip()
    if not client or len(client) > 40:
        return False, "Client 不能为空且不超过 40 字"
    if client.lower() in WEB_CLIENTS or "web" in client.lower():
        return False, "Client 不能用 Web 身份（很多 Emby 会拒绝 Web 客户端）"
    if not version or not re.search(r"\d", version):
        return False, "Version 必须包含版本号"
    if not device or len(device) > 60:
        return False, "Device 不能为空且不超过 60 字"
    if not device_id or not DEVICE_ID_RE.match(device_id):
        return False, "DeviceId 需为 8~64 位字母、数字或连字符"
    if not ua or len(ua) > 300:
        return False, "UA 不能为空且不超过 300 字"
    if version not in ua:
        return False, "UA 里必须包含 Version（%s）" % version
    if not ua.lower().startswith(client.lower()):
        return False, "UA 应当以 Client 开头（如 %s/%s），否则身份不自洽" % (client, version)
    if "web" in ua.lower() and "web" not in client.lower():
        return False, "UA 不能用 Web 浏览器标识"

    key = _identity_key(client, template_key)
    meta = TEMPLATE_DEVICE_META.get(key)
    platform = meta.get("platform", "") if meta else _ua_platform(ua)
    device_platform = _device_platform(device)
    if platform == "android" and device_platform == "ios":
        return False, "Android UA 只能选 Android 设备，不能写 iPhone 代号"
    if platform == "ios" and device_platform == "android":
        return False, "iOS UA 只能选 iPhone 设备，不能写 Android 代号"

    if meta:
        form = meta.get("device_form", "")
        if form == "iPhone" and device != "iPhone":
            return False, "这个客户端只允许通用 Device=iPhone"
        if form == "iPhoneXX,X" and not re.match(r"^iPhone\d+,\d+$", device):
            return False, "Rex 的 Device 必须是 iPhoneXX,X 具体机型"
        if form == "PD" and not re.match(r"^PD\d{4}$", device):
            return False, "Hills 的 Device 必须是 PDxxxx"
        if form == "V" and not re.match(r"^V\d{4}[A-Z]?$", device):
            return False, "CapyPlayer 的 Device 必须是 VxxxxA"
        if form == "vivo-V" and not re.match(r"^vivo-V\d{4}[A-Z]?$", device):
            return False, "Yamby 的 Device 必须是 vivo-VxxxxA"

    android_version = _android_version(ua)
    if key == "hills":
        if not android_version:
            return False, "Hills 的 UA 必须写明 Android 版本，如 Hills/1.11.0 (android; 17)"
        locked = HILLS_ANDROID_LOCK.get(device)
        if locked and android_version != locked:
            if device in ("PD2608", "PD2602", "PD2609"):
                return False, "vivo X500 全系出厂 Android 17，不能降级到 %s" % android_version
            if device == "PD2217":
                return False, "iQOO 10 只允许 Android 15，不能写 %s" % android_version
            return False, "该机型的 Hills Android 版本只允许 %s" % locked
        if not locked and android_version not in HILLS_ANDROID_COMMON:
            return False, "Hills 的 Android 版本只允许 16/17；X500 只能 17，iQOO 10 只能 15"
    elif platform == "android" and android_version == "18":
        return False, "Android 18 尚未发布，不能写入 UA"

    return True, ""


VERSION_MODES = ("follow", "custom")


def normalize_version_mode(value, default: str = "custom") -> str:
    raw = str(value or "").strip().lower()
    if raw in ("follow", "latest", "chase"):
        return "follow"
    if raw in ("custom", "manual", "fixed"):
        return "custom"
    return default if default in VERSION_MODES else "custom"


def replace_ua_version(ua: str, version: str, old_version: str = "") -> str:
    """只替换 UA 开头的客户端版本段，保留前后缀格式。"""
    text = str(ua or "")
    version = str(version or "").strip()
    if not text or not version:
        return text
    match = re.match(r"^([^/\s]+)/([^\s;(]+)(.*)$", text, re.S)
    if match:
        return match.group(1) + "/" + version + match.group(3)
    old_version = str(old_version or "").strip()
    if old_version and old_version in text:
        return text.replace(old_version, version, 1)
    return text


def template_ua_for_version(key: str, version: str, device: str,
                            template_ua: str, template_version: str = "") -> str:
    """按模板所属客户端的格式，把模板 UA 的版本号换成目标版本。"""
    key = str(key or "").strip().lower()
    version = str(version or "").strip()
    if key in ("senplayer", "eplayerx", "rex", "lenna"):
        return builtin_ua_for_version(key, version, template_ua)
    if key == "hills" or str(template_ua or "").lstrip().lower().startswith("hills/"):
        return hills_ua_for_device(version, device, template_ua)
    return replace_ua_version(template_ua, version, template_version)


def _sync_follow_accounts(db, template_key: str) -> int:
    """把追新任务同步到当前模板版本；设备号、设备代号与登录状态保持不变。"""
    key = str(template_key or "").strip()
    if not key:
        return 0
    tpl_row = db.execute("SELECT * FROM emby_templates WHERE key=?", (key,)).fetchone()
    if not tpl_row:
        return 0
    tpl = dict(tpl_row)
    version = str(tpl.get("version") or "").strip()
    client = str(tpl.get("client") or "").strip()
    template_ua = str(tpl.get("ua") or "")
    template_version = str(tpl.get("version") or "").strip()
    if not version or not client:
        return 0
    rows = db.execute(
        "SELECT * FROM emby_accounts WHERE template_key=? AND version_mode='follow'",
        (key,)).fetchall()
    changed = 0
    for row in rows:
        account = dict(row)
        device = str(account.get("device") or "").strip()
        new_ua = template_ua_for_version(key, version, device, template_ua, template_version)
        ok, msg = validate_profile(client, version, device, new_ua,
                                   str(account.get("device_id") or ""), template_key=key)
        if not ok:
            log.warning("追新任务 %s 无法同步模板 %s：%s", account.get("id"), key, msg)
            continue
        if (str(account.get("client") or "") == client
                and str(account.get("version") or "") == version
                and str(account.get("ua") or "") == new_ua):
            continue
        db.execute("UPDATE emby_accounts SET client=?, version=?, ua=? WHERE id=?",
                   (client, version, new_ua, account["id"]))
        changed += 1
    return changed


def _sync_all_follow_accounts(db) -> int:
    rows = db.execute(
        "SELECT DISTINCT template_key FROM emby_accounts "
        "WHERE version_mode='follow' AND template_key!='' ORDER BY template_key").fetchall()
    total = 0
    for row in rows:
        total += _sync_follow_accounts(db, str(row["template_key"]))
    return total


def build_headers(profile: dict, token: str = "", user_id: str = "") -> dict:
    """所有 API 请求（登录/取片/播放/心跳/停止/清记录）统一走这里。

    Emby 沿用 X-Emby-Authorization / X-Emby-Token；Jellyfin 使用标准
    Authorization: MediaBrowser，不再发送 Emby 专属的 UserId/旧头。
    """
    protocol = normalize_protocol((profile or {}).get("protocol"))
    if protocol == "jellyfin":
        client = profile["client"]
        version = profile["version"]
        device = profile["device"]
        device_id = profile["device_id"]
        auth = []
        if token:
            auth.append('Token="%s"' % token)
        auth.extend([
            'Client="%s"' % client,
            'Device="%s"' % device,
            'DeviceId="%s"' % device_id,
            'Version="%s"' % version,
        ])
        return {
            "Authorization": "MediaBrowser " + ", ".join(auth),
            "User-Agent": profile["ua"],
            "Accept": "*/*",
            "Accept-Language": "zh-CN,zh-Hans;q=0.9",
        }
    client = profile["client"]
    version = profile["version"]
    device = profile["device"]
    device_id = profile["device_id"]
    auth = []
    if token:
        auth.append('Token="%s"' % token)
    if user_id:
        auth.append('Emby UserId="%s"' % user_id)
    auth.extend([
        'Client="%s"' % client,
        'Device="%s"' % device,
        'DeviceId="%s"' % device_id,
        'Version="%s"' % version,
    ])
    headers = {
        "X-Emby-Authorization": "MediaBrowser " + ", ".join(auth),
        "User-Agent": profile["ua"],
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh-Hans;q=0.9",
    }
    if token:
        headers["X-Emby-Token"] = token
    return headers


def build_stream_headers(profile: dict, token: str = "", user_id: str = "") -> dict:
    """真实 SenPlayer 取流头：UserId + Token，带 Icy-MetaData，不带 Accept-Language。

    Jellyfin 取流复用标准 Authorization 头，不套用 Emby 的 UserId / X-Emby-Authorization。
    """
    if normalize_protocol((profile or {}).get("protocol")) == "jellyfin":
        return build_headers(profile, token, user_id)
    client = profile["client"]
    version = profile["version"]
    device = profile["device"]
    device_id = profile["device_id"]
    auth = []
    if user_id:
        auth.append('UserId="%s"' % user_id)
    auth.extend([
        'Client="%s"' % client,
        'Device="%s"' % device,
        'DeviceId="%s"' % device_id,
        'Version="%s"' % version,
    ])
    if token:
        auth.append('Token="%s"' % token)
    headers = {
        "X-Emby-Authorization": "MediaBrowser " + ", ".join(auth),
        "User-Agent": profile["ua"],
        "Accept": "*/*",
        "Icy-MetaData": "1",
    }
    if token:
        headers["X-Emby-Token"] = token
    return headers


def profile_of(account: dict) -> dict:
    return {
        "client": account.get("client") or BUILTIN_PROFILE["client"],
        "version": account.get("version") or BUILTIN_PROFILE["version"],
        "device": account.get("device") or BUILTIN_PROFILE["device"],
        "device_id": account.get("device_id") or BUILTIN_PROFILE["device_id"],
        "ua": account.get("ua") or BUILTIN_PROFILE["ua"],
        "protocol": protocol_of(account),
    }


# ---------------------------------------------------------------- 节奏层
def play_sec_by_runtime(runtime_ticks: int) -> int:
    """时长按片长映射：15 分钟→90 秒、60 分钟→390 秒，线性；未知片长 90~390 随机"""
    minutes = (runtime_ticks or 0) / 600000000.0
    if minutes <= 0:
        return 90 + random.randint(0, 300)
    t = (minutes - 15) / 45.0
    t = min(1.0, max(0.0, t))
    return int(round(90 + t * 300))


def heartbeat_delay(index: int) -> float:
    """模拟真实 SenPlayer 的心跳节奏：首跳有概率拖到 17~20 秒，后续轻微抖动。"""
    base = float(HEARTBEAT_SEC)
    if index == 0:
        if random.random() < HB_FIRST_SLOW_P:
            return base * random.uniform(*HB_FIRST_SLOW_RANGE)
        return base * random.uniform(*HB_FIRST_NORMAL_RANGE)
    return base * random.uniform(*HB_JITTER_RANGE)


def should_drop_heartbeat(index: int, total: int) -> bool:
    """偶发少发一拍；首尾不收，避免起播/收尾看起来不完整。"""
    return 0 < index < max(1, total - 1) and random.random() < HB_DROP_P


def build_plan(start_ticks: int, end_ticks: int, play_sec: int,
               step_sec: int = PLAN_STEP_SEC, weak_net: bool = True,
               seek: bool = True) -> Tuple[List[int], dict]:
    """把播放切成每 10 秒一跳：可选起播缓冲 / 中段快进，位置序列严格单调、总和等于 end_ticks。"""
    n = max(1, int(round((play_sec or step_sec) / float(step_sec))))
    total = max(10000000, int(end_ticks) - int(start_ticks))
    base = total / float(n)
    delta = [base] * n
    meta = {"buffer_ticks": 0, "seeks": []}
    buffer_n = min(n - 1, 2 if n >= 5 else 1) if weak_net else 0
    if buffer_n > 0:
        meta["buffer_ticks"] = buffer_n
        cut = base * 0.55 * buffer_n
        for i in range(buffer_n):
            delta[i] = base * 0.45
        rest = n - buffer_n
        if rest > 0:
            for i in range(buffer_n, n):
                delta[i] += cut / rest
    seek_count = 0
    if seek:
        seek_count = (2 if random.random() < 0.5 else 1) if n >= 8 else (1 if n >= 5 else 0)
    for s in range(seek_count):
        lo = int(n * (0.3 + s * 0.32))
        hi = max(lo, int(n * (0.45 + s * 0.3)))
        if hi <= lo:
            continue
        k = random.randint(lo, hi)
        if k >= n - 1:
            continue
        later = n - k - 1
        jump = min(base * later * 0.55, total * (0.06 + random.random() * 0.05))
        if jump <= 0:
            continue
        delta[k] += jump
        for i in range(k + 1, n):
            delta[i] = max(base * 0.3, delta[i] - jump / float(later))
        meta["seeks"].append({"tick": k + 1, "jump": int(round(jump / 10000000.0))})
    diff = total - sum(delta)
    delta[n - 1] = max(1, delta[n - 1] + diff)
    plan = []
    cur = int(start_ticks)
    for i in range(n):
        cur += int(round(delta[i]))
        plan.append(min(cur, int(end_ticks)))
    plan[n - 1] = int(end_ticks)
    for i in range(1, n):
        if plan[i] < plan[i - 1]:
            plan[i] = plan[i - 1]
    return plan, meta


def cap_bytes(size_bytes: int, bit_rate: int, play_sec: int, cap_mb: int = 400) -> int:
    """按流量换算模式的拉流上限：max(文件 35%, 播放所需)，再受面板上限约束。"""
    hard = max(1, _as_int(cap_mb, 400)) * 1024 * 1024
    need = int(play_sec * bit_rate / 8.0) if play_sec > 0 and bit_rate > 0 else 0
    by_pct = int(size_bytes * 0.35) if size_bytes > 0 else 0
    cap = max(by_pct, need)
    if cap <= 0:
        return hard
    return min(cap, hard)


def stream_rate_bytes(size_bytes: int, bit_rate: int, runtime_sec: int) -> float:
    """每秒需要读多少字节；码率缺失时用文件大小/片长估算。"""
    if bit_rate and bit_rate > 0:
        return bit_rate / 8.0
    if size_bytes and size_bytes > 0 and runtime_sec and runtime_sec > 0:
        return float(size_bytes) / float(runtime_sec)
    return 0.0


MIN_STREAM_FLOOR = 1024 * 1024        # 至少真正读到 1MB，纯心跳不算观看成功
MIN_STREAM_CEIL = 10 * 1024 * 1024    # 最低值再高也不超过 10MB，避免低码率小站被误杀
MIN_STREAM_RATIO = 0.1                # 或本次计划所需流量的 10%，取较大者


def minimum_stream_bytes(play_sec: int, rate: float,
                         size_bytes: int = 0, cap_bytes: int = 0) -> int:
    """判定观看成功的最低实际拉流量：零字节/只有响应头一律不算成功。

    有码率时按「计划时长所需字节的 10%」估一个下限，夹在 1~10MB；
    再被文件大小（最多一半）和本次流量上限压住，避免小文件测试片被误判。
    码率未知时只要求 1MB（同样不能超过文件大小）。
    """
    planned = max(1, _as_int(play_sec, 1)) * max(0.0, float(rate or 0))
    need = max(MIN_STREAM_FLOOR, min(int(planned * MIN_STREAM_RATIO), MIN_STREAM_CEIL))
    size_bytes = _as_int(size_bytes, 0)
    if size_bytes > 0:
        need = min(need, max(256 * 1024, int(size_bytes * 0.5)))
    else:
        # 站点没报文件大小时无法按比例估，只要求 1MB，避免把正常小站误杀。
        need = MIN_STREAM_FLOOR
    cap_bytes = _as_int(cap_bytes, 0)
    if cap_bytes > 0:
        need = min(need, cap_bytes)
    return max(1, need)


UNUSUAL_SOURCE_CONTAINERS = ("strm", "m3u", "m3u8", "hls", "mpd", "dash")
UNUSUAL_SOURCE_SUFFIXES = (".strm", ".m3u", ".m3u8", ".mpd")
UNUSUAL_SOURCE_PROTOCOLS = ("hls", "httplivestreaming", "m3u8")


def unusual_source_kind(source: dict) -> str:
    """识别「拉流量天然偏小」的来源：strm / hls（含 m3u、m3u8、mpd）。

    只在能从 Emby 元数据里明确判断时返回类型，判断不出来一律返回 ""，
    让这类来源继续按普通视频的最低拉流量门槛检查，避免凭 Size=0 放宽。
    """
    src = source or {}
    container = str(src.get("container") or src.get("Container") or "").strip().lower()
    path = str(src.get("path") or src.get("Path") or "").strip().lower()
    name = str(src.get("name") or src.get("Name") or "").strip().lower()
    protocol = str(src.get("protocol") or src.get("Protocol") or "").strip().lower()
    for value in (container, path, name):
        if not value:
            continue
        if value == "strm" or value.endswith(".strm"):
            return "strm"
    for value in (container, path, name):
        if not value:
            continue
        if value in UNUSUAL_SOURCE_CONTAINERS:
            return "hls"
        for suffix in UNUSUAL_SOURCE_SUFFIXES:
            if value.endswith(suffix) and suffix != ".strm":
                return "hls"
    if protocol in UNUSUAL_SOURCE_PROTOCOLS:
        return "hls"
    if bool(src.get("is_infinite_stream") or src.get("IsInfiniteStream")):
        return "hls"
    return ""


def stream_kind_summary(kinds: List[str]) -> str:
    """把本任务命中的小流量来源类型翻成用户能看懂的完成说明。"""
    labels: List[str] = []
    for kind in kinds or []:
        label = {"strm": "STRM 壳源", "hls": "HLS 分片源"}.get(str(kind or "").strip().lower())
        if label and label not in labels:
            labels.append(label)
    if not labels:
        return ""
    prefix = labels[0] if len(labels) == 1 else "含 " + "、".join(labels)
    return prefix + "，拉流只统计主连接（非整片流量）"


def stream_threshold_ok(stream_bytes: int, min_bytes: int, kind: str = "") -> bool:
    """本次实际拉流够不够观看成功的门槛。

    普通视频照旧按 minimum_stream_bytes() 比较；
    STRM / HLS 这类来源本身只有一个壳或几 KB 的播放列表，服务端已经在按心跳
    记录观看时长，只要真读到数据就不再按 1MB 门槛判失败。
    零字节（完全没数据）任何来源都不算成功。
    """
    got = max(0, _as_int(stream_bytes))
    if got <= 0:
        return False
    if kind:
        return True
    return got >= max(1, _as_int(min_bytes))


def next_stream_bytes(pos_ticks: int, bytes_read: int, rate: float, cap: int,
                      readahead_sec: int = STREAM_READAHEAD_SEC,
                      segment_bytes: int = SEGMENT_MB * 1024 * 1024) -> int:
    """按“当前位置 + 读前缓冲”算这一跳该补多少，避免一次把上限拉满。

    真实播放器不会在起播后 20 秒内把整部片拉完；它保持一段缓冲，
    随着播放位置推进持续补流。rate=0 时退回旧的分段行为。
    """
    cap = max(0, _as_int(cap))
    bytes_read = max(0, _as_int(bytes_read))
    if bytes_read >= cap:
        return 0
    if rate > 0:
        target = int((max(0, pos_ticks) / 10000000.0 + max(0, readahead_sec)) * rate)
        return max(0, min(segment_bytes, target - bytes_read, cap - bytes_read))
    return max(0, min(segment_bytes, cap - bytes_read))


def effective_cap_mb(account: dict) -> int:
    """每个任务自己的拉流上限，20~3072MB，不再跟随全局。"""
    raw = _as_int(account.get("stream_cap_mb"), 0)
    if raw <= 0:
        raw = ACCOUNT_DEFAULTS["stream_cap_mb"]
    return max(20, min(3072, raw))


def duration_mode_label(mode: str) -> str:
    return {"range": "按时长范围", "quota": "观看时长任务"}.get(mode, "按流量上限")


def time_budget_bytes(play_sec: int, rate: float) -> int:
    """按时长观看时本次取流所需字节：计划时长 + 读前缓冲 + 10 秒余量。"""
    return max(1, int((max(1, play_sec) + STREAM_READAHEAD_SEC + 10)
                      * max(0.0, rate)) + 4 * 1024 * 1024)


def target_play_sec(mode: str, dur: dict, runtime_sec: int, bit_rate: int,
                    cap_total: int, remaining_sec=None) -> int:
    """本次观看目标秒数：按模式取期望值，被片长/剩余时长压住；bytes 模式再受流量上限。"""
    runtime = max(0, _as_int(runtime_sec))
    mode = mode if mode in DURATION_MODES else "bytes"
    if mode == "range":
        lo = max(30, _as_int(dur.get("dur_min_sec"), 180))
        hi = max(lo, _as_int(dur.get("dur_max_sec"), 300))
        want = random.randint(lo, hi)
    elif mode == "quota":
        want = _as_int(remaining_sec, 0) or _as_int(dur.get("quota_minutes"), 20) * 60
    else:
        bps = (bit_rate or 0) / 8.0
        want = int(cap_total / bps) if bps > 0 and cap_total > 0 else 600
    if remaining_sec is not None:
        remaining = max(0, _as_int(remaining_sec))
        if remaining > 0:
            want = min(want, remaining)
    if runtime > 0:
        want = min(want, max(30, int(runtime * 0.97)))
    # 只有「按拉流上限换算」模式才被流量上限截断；按时长范围 / 周期累计只看时间。
    if mode == "bytes":
        bps = (bit_rate or 0) / 8.0
        if bps > 0 and cap_total > 0:
            want = min(want, max(20, int(cap_total / bps)))
    return max(10, int(want))


def normalize_quota_mode(value) -> str:
    """累计方式：rolling 滚动窗口 | calendar 自然日（本地时区 00:00 重置）。"""
    text = str(value or "").strip().lower()
    if text in ("calendar", "day", "daily", "natural"):
        return "calendar"
    return "rolling"


def local_midnight(ts: Optional[int] = None) -> int:
    """本地时区当天 00:00 的时间戳。"""
    stamp = datetime.fromtimestamp(int(ts if ts is not None else _now()))
    return int(stamp.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def quota_since(days: int) -> int:
    return _now() - max(1, min(90, _as_int(days, 14))) * 86400


def _clip_sec(began: int, finished: int, start: int, end: int) -> int:
    """一段观看记录落在 [start, end) 内的秒数，用于跨午夜 / 跨窗口边界拆分。"""
    return max(0, min(finished, end) - max(began, start))


def calendar_window_start(days: int, ts: Optional[int] = None) -> int:
    """自然日模式的窗口起点：含当天在内往前数 N 天的 00:00。

    21 天窗口在 14 日就是 上月25日 00:00（14 日 + 往前 20 天），
    和滚动窗口的“此刻减 21*86400”不同，边界永远落在整天上。
    """
    days = max(1, min(90, _as_int(days, 14)))
    return local_midnight(ts) - (days - 1) * 86400


def quota_progress(db, account_id: int, days: int, target_minutes: int,
                   mode: str = "rolling") -> dict:
    """统计窗口内累计观看（只算成功记录），返回剩余秒数与完成度。

    rolling：最近 N 天滚动窗口（此刻往前推 N*86400 秒）。
    calendar：按自然日划分的 N 天窗口（含今天的整天），每天 00:00 平移一天，
    周期填 1 天时就等于「每天 00:00 重置」；跨午夜的记录按日期拆分计入。
    """
    days = max(1, min(90, _as_int(days, 14)))
    target_sec = max(1, min(600, _as_int(target_minutes, 20))) * 60
    mode = normalize_quota_mode(mode)
    now = _now()
    if mode == "calendar":
        today_start = local_midnight(now)
        window_start = calendar_window_start(days, now)
        rows = db.execute(
            "SELECT play_sec, finished_at FROM emby_runs "
            "WHERE account_id=? AND ok=1 AND finished_at>=? "
            "ORDER BY finished_at ASC, id ASC", (account_id, window_start)).fetchall()
        watched = 0
        watched_today = 0
        for row in rows:
            played = max(0, _as_int(row["play_sec"]))
            finished = _as_int(row["finished_at"])
            began = finished - played
            watched += _clip_sec(began, finished, window_start, now)
            watched_today += _clip_sec(began, finished, today_start, now)
        return {"mode": mode, "period": mode, "days": days,
                "day_start": window_start, "today_start": today_start,
                "watched_today_sec": watched_today,
                "target_sec": target_sec, "watched_sec": watched,
                "remaining_sec": max(0, target_sec - watched), "runs": len(rows),
                "pct": min(100, int(watched * 100 / target_sec))}
    row = db.execute(
        "SELECT COALESCE(SUM(play_sec),0) AS s, COUNT(*) AS n FROM emby_runs "
        "WHERE account_id=? AND ok=1 AND finished_at>=?",
        (account_id, quota_since(days))).fetchone()
    watched = _as_int(row["s"]) if row else 0
    runs = _as_int(row["n"]) if row else 0
    return {"mode": mode, "period": mode, "days": days, "target_sec": target_sec, "watched_sec": watched,
            "remaining_sec": max(0, target_sec - watched), "runs": runs,
            "pct": min(100, int(watched * 100 / target_sec))}


def quota_watch_plan(base_sec: int) -> int:
    """quota 实际观看时长：在目标上随机多出 10 秒到 3 分钟，避免整分整秒太机械。"""
    base = max(0, _as_int(base_sec))
    if base <= 0:
        return 0
    return base + random.randint(10, 180)


def quota_next_free_at(db, account_id: int, days: int, target_minutes: int,
                       mode: str = "rolling", grace_sec: int = 60) -> int:
    """累计观看已达标时，返回重新需要观看的时间。

    rolling：最早一条成功记录滚出窗口的时刻。
    calendar：窗口每天 00:00 整体前移一天，最早那天掉出窗口后累计重新不足的时刻。
    随机排期如果落在 quota 窗口内，会反复空跑并把下一次执行继续往后推，
    最终可能跨过整个周期。这里算出真正重新缺时长的时刻，作为下一次检查时间。
    """
    days = max(1, min(90, _as_int(days, 14)))
    if normalize_quota_mode(mode) == "calendar":
        progress = quota_progress(db, account_id, days, target_minutes, "calendar")
        if progress["remaining_sec"] > 0:
            return 0
        # 自然日窗口每天 00:00 整体前移一天：最早那天的记录掉出窗口，
        # 累计才会重新不足。找到第一个掉出后仍够量的午夜就是下次该看的时刻。
        target_sec = progress["target_sec"]
        now = _now()
        window_start = progress["day_start"]
        rows = db.execute(
            "SELECT play_sec, finished_at FROM emby_runs "
            "WHERE account_id=? AND ok=1 AND finished_at>=? "
            "ORDER BY finished_at ASC, id ASC", (account_id, window_start)).fetchall()
        runs = []
        for row in rows:
            played = max(0, _as_int(row["play_sec"]))
            finished = _as_int(row["finished_at"])
            runs.append((finished - played, finished))
        base = local_midnight(now)
        for step in range(1, days + 1):
            # 第 step 个午夜之后，窗口起点整体前移 step 天，最早那天的记录掉出去。
            start = window_start + step * 86400
            total = sum(max(0, finished - max(began, start))
                        for began, finished in runs)
            if total < target_sec:
                return base + step * 86400 + grace_sec
        return base + days * 86400 + grace_sec
    target_sec = max(1, min(600, _as_int(target_minutes, 20))) * 60
    rows = db.execute(
        "SELECT finished_at, play_sec FROM emby_runs "
        "WHERE account_id=? AND ok=1 AND finished_at>=? "
        "ORDER BY finished_at ASC, id ASC",
        (account_id, quota_since(days))).fetchall()
    watched = sum(max(0, _as_int(row["play_sec"])) for row in rows)
    if watched < target_sec:
        return 0
    need_release = watched - target_sec + 1
    released = 0
    for row in rows:
        released += max(0, _as_int(row["play_sec"]))
        if released >= need_release:
            return max(_now() + grace_sec,
                       _as_int(row["finished_at"]) + days * 86400 + grace_sec)
    return _now() + grace_sec


def next_run_offset_ms(days: float) -> int:
    """成功后的下次时间：天数设置只是上限，实际在「上限的 50% ~ 上限」之间随机。

    连续随机（不取整到天），所以每次连「日期」和「几点几分」都会变，
    不会出现每 14 天准点看一次这种一眼就假的规律。
    """
    days = max(0.1, min(60, _as_float(days, 3)))
    lo = days * 0.5
    hi = max(lo, days)
    offset_days = lo + random.random() * (hi - lo)
    return max(1, int(offset_days * 86400000))


def fmt_pos(ticks) -> str:
    sec = max(0, int(_as_int(ticks) / 10000000))
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return ("%02d:" % h if h else "") + "%02d:%02d" % (m, s)


# ---------------------------------------------------------------- 配置
def normalize_hhmm(value, default="00:00") -> str:
    text = str(value or "").strip()
    match = re.match(r"^(\d{1,2}):(\d{2})$", text)
    if not match:
        return default
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return default
    return "%02d:%02d" % (hour, minute)


def cap_default_windows() -> list:
    return [dict(item) for item in CAP_PING_DEFAULT_WINDOWS]


def _parse_cap_window(item) -> Optional[dict]:
    """接受 {start,end}、[start,end] 或 "HH:MM-HH:MM"；非法返回 None。"""
    start = end = ""
    if isinstance(item, dict):
        start = item.get("start") or item.get("start_time") or ""
        end = item.get("end") or item.get("end_time") or ""
    elif isinstance(item, (list, tuple)) and len(item) >= 2:
        start, end = item[0], item[1]
    elif isinstance(item, str):
        text = item.replace("–", "-").replace("—", "-").strip()
        parts = re.split(r"\s*-\s*", text, maxsplit=1)
        if len(parts) == 2:
            start, end = parts
    start = normalize_hhmm(start, "")
    end = normalize_hhmm(end, "")
    if not start or not end or start == end:
        return None
    return {"start": start, "end": end}


def normalize_cap_windows(value, fallback=None, strict: bool = False) -> list:
    """把任务/全局的 Capabilities 时间段规范成 [{start,end}]。

    `None` 表示沿用 fallback（默认 12-14、18-22）；显式 `[]` 表示不发。
    结束时间早于开始时间时按跨午夜处理，和总观看窗口一致。
    """
    default = cap_default_windows() if fallback is None else [dict(x) for x in fallback]
    if value is None:
        return default
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return default
        try:
            value = json.loads(text)
        except ValueError:
            value = [part for part in re.split(r"[,，;；\n]+", text) if part.strip()]
    if not isinstance(value, list):
        if strict:
            raise ValueError("开 App 时间段需要是列表")
        return default
    if not value:
        return []
    out = []
    for item in value:
        window = _parse_cap_window(item)
        if window is None:
            if strict:
                raise ValueError("时间段格式必须是 HH:MM-HH:MM，且开始和结束不能相同")
            continue
        out.append(window)
    if strict and not out:
        raise ValueError("至少保留一个有效时间段，或清空表示不发送")
    return out if out else default


def account_cap_windows(raw) -> list:
    """读取任务自己的时间段；NULL/空串表示默认，[] 表示该任务不发送。"""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return cap_default_windows()
    return normalize_cap_windows(raw, fallback=[])


def effective_cap_windows(cfg: dict, account: dict) -> list:
    if _as_int((cfg or {}).get("cap_global_enabled"), 0):
        return normalize_cap_windows((cfg or {}).get("cap_global_windows"),
                                     fallback=cap_default_windows())
    return account_cap_windows((account or {}).get("cap_windows"))


def _cap_day(ts: int) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(int(ts)))


def _cap_window_bounds(window: dict, day: str) -> Tuple[int, int]:
    base = datetime.strptime(day, "%Y-%m-%d")
    start = base.replace(hour=int(window["start"][:2]), minute=int(window["start"][3:5]))
    end = base.replace(hour=int(window["end"][:2]), minute=int(window["end"][3:5]))
    if end <= start:
        end = end + timedelta(days=1)
    return int(start.timestamp()), int(end.timestamp())


def get_config(db) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    try:
        row = db.execute("SELECT value FROM settings WHERE key='emby_ka_config'").fetchone()
        if row and row["value"]:
            data = json.loads(row["value"])
            if isinstance(data, dict):
                cfg.update({k: v for k, v in data.items() if v is not None})
    except (TypeError, ValueError, Exception):
        pass
    profile = cfg.get("default_profile") or {}
    if not isinstance(profile, dict):
        profile = {}
    merged = dict(BUILTIN_PROFILE)
    for key in ("client", "version", "device", "ua", "device_id"):
        if profile.get(key):
            merged[key] = str(profile[key])
    cfg["default_profile"] = merged
    cfg["concurrency"] = max(1, min(3, _as_int(cfg.get("concurrency"), 1)))
    cfg["retry_hours"] = max(0.5, min(48, _as_float(cfg.get("retry_hours"), 4)))
    if cfg.get("notify_mode") not in ("all", "fail", "off"):
        cfg["notify_mode"] = "all"
    cfg["window_enabled"] = 1 if _as_int(cfg.get("window_enabled"), 0) else 0
    cfg["window_start"] = normalize_hhmm(cfg.get("window_start"), "01:00")
    cfg["window_end"] = normalize_hhmm(cfg.get("window_end"), "06:00")
    cfg["cap_global_enabled"] = 1 if _as_int(cfg.get("cap_global_enabled"), 0) else 0
    cfg["cap_global_windows"] = normalize_cap_windows(
        cfg.get("cap_global_windows"), fallback=cap_default_windows())
    return cfg


def _window_minutes(cfg: dict):
    start = normalize_hhmm(cfg.get("window_start"), "01:00")
    end = normalize_hhmm(cfg.get("window_end"), "06:00")
    sh, sm = (int(part) for part in start.split(":"))
    eh, em = (int(part) for part in end.split(":"))
    return sh * 60 + sm, eh * 60 + em


def in_watch_window(cfg: dict, ts: Optional[int] = None) -> bool:
    """总时间范围内才自动保号；支持跨午夜。未启用时永远为真。"""
    if not _as_int((cfg or {}).get("window_enabled"), 0):
        return True
    start, end = _window_minutes(cfg or {})
    now = datetime.fromtimestamp(ts if ts is not None else _now())
    cur = now.hour * 60 + now.minute
    if start == end:
        return False
    if start < end:
        return start <= cur < end
    return cur >= start or cur < end


def next_window_start(cfg: dict, ts: Optional[int] = None) -> int:
    """下一次总时间范围开始的时间戳；用于把范围外的到期任务推迟。"""
    start, _ = _window_minutes(cfg or {})
    now = datetime.fromtimestamp(ts if ts is not None else _now())
    target = now.replace(hour=start // 60, minute=start % 60, second=0, microsecond=0)
    if now >= target:
        target = target + timedelta(days=1)
    return int(target.timestamp())


def _window_bounds_for_ts(cfg: dict, ts: int) -> tuple:
    """返回 ts 所属观看窗口的 (开始, 结束) 时间戳，支持跨午夜。"""
    start, end = _window_minutes(cfg or {})
    dt = datetime.fromtimestamp(int(ts))
    begin = dt.replace(hour=start // 60, minute=start % 60, second=0, microsecond=0)
    finish = dt.replace(hour=end // 60, minute=end % 60, second=0, microsecond=0)
    if finish <= begin:
        finish += timedelta(days=1)
    begin_ts, finish_ts = int(begin.timestamp()), int(finish.timestamp())
    if int(ts) < begin_ts:
        # 跨午夜窗口的凌晨部分属于前一天开始的窗口。
        prev_begin = begin_ts - 86400
        prev_finish = finish_ts - 86400
        if prev_begin <= int(ts) < prev_finish:
            return prev_begin, prev_finish
    return begin_ts, finish_ts


def random_window_time(cfg: dict, ts: int, not_before: Optional[int] = None) -> int:
    """在 ts 所属窗口内随机取一个时刻，避免所有任务都落在窗口起点。"""
    begin, finish = _window_bounds_for_ts(cfg, ts)
    hi = finish - 1
    lo = max(begin + 60, int(not_before or begin))
    if lo >= hi:
        # 窗口尾部空间不足时退到当前时刻附近，避免随机到已经过去的时刻。
        lo = max(begin, min(int(not_before or begin), hi))
    return random.randint(min(lo, hi), hi)


def random_next_window_time(cfg: dict, ts: Optional[int] = None,
                            not_before: Optional[int] = None) -> int:
    """从 ts 之后的下一个观看窗口内随机取一个时刻。"""
    begin = next_window_start(cfg, ts)
    return random_window_time(cfg, begin + 1, max(begin, int(not_before or 0)))


def _spread_start_aligned(db, cfg: dict, now: int) -> int:
    """把已经卡在窗口起点的未来排期重新打散到窗口内。

    旧逻辑把所有窗口外任务统一推到 window_start，导致面板上全部显示
    01:00。这里只处理未到期的普通排期，重试排期不动。
    """
    changed = 0
    rows = db.execute(
        "SELECT id,next_run_at,retry_at FROM emby_accounts "
        "WHERE enabled=1 AND next_run_at>? AND retry_at=0 AND last_run_at>0", (now,)
    ).fetchall()
    for row in rows:
        next_at = int(row["next_run_at"] or 0)
        if not in_watch_window(cfg, next_at):
            continue
        begin, _ = _window_bounds_for_ts(cfg, next_at)
        if next_at - begin > 90:
            continue
        target = random_window_time(cfg, next_at, now + 60)
        if target == next_at:
            continue
        db.execute("UPDATE emby_accounts SET next_run_at=? WHERE id=? AND enabled=1 "
                   "AND retry_at=0", (target, row["id"]))
        changed += 1
    return changed


def reschedule_outside_window(db, cfg: dict, ts: Optional[int] = None) -> int:
    """把启用中、但下次排期落在时间范围外的账号移到下一次窗口内的随机时刻。

    只改自动排期，不碰正在执行/排队的任务。失败重试由 retry_at 精确控制，
    完全绕过这里，即使重试时刻落在窗口外也保持原样。
    返回实际更新的账号数。
    """
    now = int(ts if ts is not None else _now())
    changed = promote_first_run_accounts(db, now)
    if not _as_int((cfg or {}).get("window_enabled"), 0):
        return changed
    rows = db.execute(
        "SELECT id,next_run_at,retry_at,last_run_at FROM emby_accounts "
        "WHERE enabled=1 AND next_run_at>0"
    ).fetchall()
    for row in rows:
        # 待重试任务按 retry_hours 精确排期，不受观看窗口影响。
        if int(row["retry_at"] or 0):
            continue
        # 新任务首次观看必须在 3 分钟内执行，不能被窗口纠偏推到下一个时段。
        if not int(row["last_run_at"] or 0):
            continue
        next_at = int(row["next_run_at"] or 0)
        if next_at <= now:
            if in_watch_window(cfg, now):
                continue
            target = random_next_window_time(cfg, now, now)
        else:
            if in_watch_window(cfg, next_at):
                continue
            target = random_next_window_time(cfg, next_at)
        if target == next_at:
            continue
        db.execute("UPDATE emby_accounts SET next_run_at=? WHERE id=? AND enabled=1",
                   (target, row["id"]))
        changed += 1
    changed += _spread_start_aligned(db, cfg, now)
    return changed


def account_duration(account: dict) -> dict:
    """单个任务自己的观看时长配置（不再有全局默认）。"""
    def pick(field: str, default: int, lo: int, hi: int) -> int:
        raw = _as_int(account.get(field), 0)
        if raw <= 0:
            raw = default
        return max(lo, min(hi, raw))

    mode = str(account.get("duration_mode") or "")
    if mode not in DURATION_MODES:
        mode = ACCOUNT_DEFAULTS["duration_mode"]
    lo = pick("dur_min_sec", ACCOUNT_DEFAULTS["dur_min_sec"], 30, 7200)
    hi = pick("dur_max_sec", ACCOUNT_DEFAULTS["dur_max_sec"], 30, 7200)
    if hi < lo:
        lo, hi = hi, lo
    return {"mode": mode, "dur_min_sec": lo, "dur_max_sec": hi,
            "quota_days": pick("quota_days", ACCOUNT_DEFAULTS["quota_days"], 1, 90),
            "quota_minutes": pick("quota_minutes", ACCOUNT_DEFAULTS["quota_minutes"], 1, 600),
            "quota_mode": normalize_quota_mode(account.get("quota_mode"))}


def duration_columns(data: dict, base: dict = None) -> dict:
    """把请求体里的观看时长字段规范化成待写库的列。"""
    src = dict(base or {})
    src.update({k: v for k, v in (data or {}).items() if k in
                ("duration_mode", "dur_min_sec", "dur_max_sec", "quota_days", "quota_minutes",
                 "quota_mode")})
    d = account_duration(src)
    return {"duration_mode": d["mode"], "dur_min_sec": d["dur_min_sec"],
            "dur_max_sec": d["dur_max_sec"], "quota_days": d["quota_days"],
            "quota_minutes": d["quota_minutes"], "quota_mode": d["quota_mode"]}


def save_config(db, patch: dict) -> dict:
    cfg = get_config(db)
    if "concurrency" in patch:
        cfg["concurrency"] = max(1, min(3, _as_int(patch.get("concurrency"), 1)))
    if "retry_hours" in patch:
        cfg["retry_hours"] = max(0.5, min(48, _as_float(patch.get("retry_hours"), 4)))
    if "notify_mode" in patch and patch.get("notify_mode") in ("all", "fail", "off"):
        cfg["notify_mode"] = patch["notify_mode"]
    if "window_enabled" in patch:
        cfg["window_enabled"] = 1 if _as_int(patch.get("window_enabled"), 0) else 0
    if "window_start" in patch:
        cfg["window_start"] = normalize_hhmm(patch.get("window_start"), "01:00")
    if "window_end" in patch:
        cfg["window_end"] = normalize_hhmm(patch.get("window_end"), "06:00")
    if cfg.get("window_enabled") and cfg["window_start"] == cfg["window_end"]:
        raise ValueError("总时间范围的开始和结束不能相同")
    if "cap_global_enabled" in patch:
        cfg["cap_global_enabled"] = 1 if _as_int(patch.get("cap_global_enabled"), 0) else 0
    if "cap_global_windows" in patch:
        cfg["cap_global_windows"] = normalize_cap_windows(
            patch.get("cap_global_windows"), fallback=cap_default_windows(), strict=True)
    if isinstance(patch.get("default_profile"), dict):
        p = patch["default_profile"]
        ok, msg = validate_profile(p.get("client", ""), p.get("version", ""),
                                   p.get("device", ""), p.get("ua", ""),
                                   p.get("device_id") or new_device_id())
        if not ok:
            raise ValueError(msg)
        cfg["default_profile"] = {
            "client": p["client"].strip(), "version": p["version"].strip(),
            "device": p["device"].strip(), "ua": p["ua"].strip(),
            "device_id": (p.get("device_id") or "").strip() or new_device_id(),
        }
    db.execute("INSERT INTO settings(key,value) VALUES('emby_ka_config',?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (json.dumps(cfg),))
    # 保存时间范围后立即纠正已存在的未来排期，避免列表里继续显示窗口外时间。
    reschedule_outside_window(db, cfg)
    db.commit()
    return cfg


# ---------------------------------------------------------------- 模板
def list_templates(db) -> List[dict]:
    rows = db.execute("SELECT * FROM emby_templates ORDER BY builtin DESC, name").fetchall()
    states = _app_store_state_map(db)
    out = []
    for row in rows:
        item = dict(row)
        item.update(template_public_meta(item.get("key", "")))
        state = states.get(str(item.get("key") or ""))
        if state is not None:
            source, source_id = _store_source_for(str(item.get("key") or ""))
            item["version_check"] = {
                "source": source or "app_store",
                "source_id": source_id,
                "store_version": str(state.get("store_version") or ""),
                "applied_version": str(state.get("applied_version") or ""),
                "checked_at": _as_int(state.get("checked_at")),
                "success_at": _as_int(state.get("success_at")),
                "status": str(state.get("status") or ""),
                "error": str(state.get("error") or ""),
            }
        out.append(item)
    return out


def save_template(db, payload: dict) -> dict:
    key = str(payload.get("key") or "").strip()[:40]
    if not key or not re.match(r"^[a-zA-Z0-9_-]{2,40}$", key):
        raise ValueError("模板标识需为 2~40 位字母/数字/下划线")
    client = str(payload.get("client") or "").strip()
    version = str(payload.get("version") or "").strip()
    device = str(payload.get("device") or "").strip()
    ua = str(payload.get("ua") or "").strip()
    device_id = str(payload.get("device_id") or "").strip() or new_device_id()
    ok, msg = validate_profile(client, version, device, ua, device_id, template_key=key)
    if not ok:
        raise ValueError(msg)
    db.execute("INSERT INTO emby_templates(key,name,client,version,device,ua,device_id,builtin) "
               "VALUES(?,?,?,?,?,?,?,0) ON CONFLICT(key) DO UPDATE SET "
               "name=excluded.name, client=excluded.client, version=excluded.version, "
               "device=excluded.device, ua=excluded.ua, device_id=excluded.device_id",
               (key, str(payload.get("name") or client)[:40], client, version, device, ua, device_id))
    _sync_follow_accounts(db, key)
    db.commit()
    return dict(db.execute("SELECT * FROM emby_templates WHERE key=?", (key,)).fetchone())


def delete_template(db, key: str) -> None:
    row = db.execute("SELECT builtin FROM emby_templates WHERE key=?", (key,)).fetchone()
    if not row:
        raise ValueError("模板不存在")
    if row["builtin"]:
        raise ValueError("内置模板不可删除")
    db.execute("UPDATE emby_accounts SET template_key='', version_mode='custom' "
               "WHERE template_key=?", (key,))
    db.execute("DELETE FROM emby_templates WHERE key=?", (key,))
    db.commit()


# ---------------------------------------------------------------- 账号
def _normalize_base(url: str) -> str:
    base = str(url or "").strip().rstrip("/")
    if not re.match(r"^https?://", base, re.I):
        raise ValueError("站点地址需以 http:// 或 https:// 开头")
    if len(base) > 300:
        raise ValueError("站点地址过长")
    return base


ACCOUNT_PROTOCOLS = ("emby", "jellyfin")


def normalize_protocol(value, strict: bool = False) -> str:
    """观看协议：缺省/旧任务归一到 emby；明确传错时可由 strict 拒绝。"""
    raw = str(value or "").strip().lower()
    if raw in ("", "emby"):
        return "emby"
    if raw in ("jellyfin", "jf"):
        return "jellyfin"
    if strict:
        raise ValueError("协议仅支持 Emby 或 Jellyfin")
    return "emby"


def protocol_of(account) -> str:
    if account is None:
        return "emby"
    try:
        value = account.get("protocol")
    except AttributeError:
        value = account["protocol"] if "protocol" in account.keys() else ""
    return normalize_protocol(value)


def protocol_label(protocol) -> str:
    return "Jellyfin" if normalize_protocol(protocol) == "jellyfin" else "Emby"


def _account_base(account) -> str:
    """Jellyfin 的 API 在根路径；用户误填的尾部 /emby 只在请求时去掉，不改库。"""
    raw = account.get("base_url") if hasattr(account, "get") else account["base_url"]
    base = str(raw or "").strip().rstrip("/")
    if protocol_of(account) == "jellyfin":
        base = re.sub(r"/emby$", "", base, flags=re.I)
    return base


def api_path(protocol, path: str) -> str:
    """Emby 沿用 /emby 前缀；Jellyfin 根路径。"""
    raw = "/" + str(path or "").lstrip("/")
    return raw if normalize_protocol(protocol) == "jellyfin" else "/emby" + raw


def public_account(row) -> dict:
    data = _row_dict(row) or {}
    for secret in ("password", "access_token"):
        data.pop(secret, None)
    data["has_password"] = bool(row["password"]) if row is not None else False
    data["has_api_key"] = bool(row["api_key"]) if row is not None else False
    data["protocol"] = normalize_protocol(data.get("protocol"))
    return data


AI_FIELDS = {"interval_days", "stream_cap_mb", "clean_userdata", "notify_mode",
             "duration_mode", "dur_min_sec", "dur_max_sec", "quota_days", "quota_minutes",
             "quota_mode"}


def ai_suggestion_ok(field, value):
    """观看保活 AI 排障的可回写字段；不允许换设备身份和凭据。"""
    if field not in AI_FIELDS:
        return False
    if field == "clean_userdata":
        return isinstance(value, bool)
    if field in ("notify_mode", "duration_mode", "quota_mode"):
        return value in ({"all", "fail", "off"} if field == "notify_mode"
                         else (QUOTA_MODES if field == "quota_mode"
                               else {"bytes", "range", "quota"}))
    if type(value) not in (int, float):
        return False
    limits = {"interval_days": (0.1, 60), "stream_cap_mb": (20, 3072),
              "dur_min_sec": (1, 7200), "dur_max_sec": (1, 7200),
              "quota_days": (1, 90), "quota_minutes": (1, 600)}
    low, high = limits[field]
    return low <= value <= high


def list_accounts(db) -> List[dict]:
    cfg = get_config(db)
    rows = db.execute("SELECT * FROM emby_accounts ORDER BY id").fetchall()
    out = []
    for row in rows:
        data = public_account(row)
        data["version_mode"] = normalize_version_mode(data.get("version_mode"), "custom")
        dur = account_duration(data)
        data["duration_mode"] = dur["mode"]
        data["duration"] = {"mode": dur["mode"], "min_sec": dur["dur_min_sec"],
                            "max_sec": dur["dur_max_sec"], "quota_days": dur["quota_days"],
                            "quota_minutes": dur["quota_minutes"],
                            "quota_mode": dur["quota_mode"]}
        data["cap_mb_effective"] = effective_cap_mb(data)
        data["weak_net_mode"] = normalize_feature_mode(data.get("weak_net_mode"))
        data["seek_mode"] = normalize_feature_mode(data.get("seek_mode"))
        data["ending_action"] = normalize_ending_action(data.get("ending_action"), "keep")
        data["watch_mode"] = normalize_watch_mode(data.get("watch_mode"))
        data["watch_series_id"] = str(data.get("watch_series_id") or "")[:120]
        data["watch_series_name"] = str(data.get("watch_series_name") or "")[:160]
        data["watch_next_episode_label"] = str(data.get("watch_next_episode_label") or "")[:160]
        data["series_done_at"] = _as_int(data.get("series_done_at"))
        data["series_done_name"] = str(data.get("series_done_name") or "")[:160]
        if data["watch_mode"] == "series" and data["ending_action"] == "clean":
            data["ending_action"] = "keep"
        data["next_weak_net"] = 1 if _as_int(data.get("next_weak_net"), 1) else 0
        data["next_seek"] = 1 if _as_int(data.get("next_seek"), 1) else 0
        data["next_ending_action"] = normalize_ending_action(
            data.get("next_ending_action"),
            "clean" if data["ending_action"] == "clean" else data["ending_action"])
        if data["watch_mode"] == "series" and data["next_ending_action"] == "clean":
            data["next_ending_action"] = "keep"
        data["quota"] = quota_progress(db, row["id"], dur["quota_days"], dur["quota_minutes"],
                                       dur["quota_mode"])
        data["quota"]["mode"] = dur["mode"]
        raw_caps = data.get("cap_windows")
        data["cap_windows"] = account_cap_windows(raw_caps)
        data["cap_windows_custom"] = raw_caps is not None and str(raw_caps).strip() != ""
        data["cap_windows_effective"] = effective_cap_windows(cfg, data)
        data["cap_global_enabled"] = cfg.get("cap_global_enabled", 0)
        out.append(data)
    return out


def get_account(db, account_id: int) -> Optional[dict]:
    row = db.execute("SELECT * FROM emby_accounts WHERE id=?", (account_id,)).fetchone()
    data = _row_dict(row)
    if data is not None:
        data["version_mode"] = normalize_version_mode(data.get("version_mode"), "custom")
        data["protocol"] = normalize_protocol(data.get("protocol"))
    return data


def _cap_payload(value) -> int:
    """每个任务自己的拉流上限：留空或 0 时用默认 400MB，取值收紧到 20~3072。"""
    if value in (None, ""):
        return ACCOUNT_DEFAULTS["stream_cap_mb"]
    try:
        raw = int(float(value))
    except (TypeError, ValueError):
        return ACCOUNT_DEFAULTS["stream_cap_mb"]
    if raw <= 0:
        return ACCOUNT_DEFAULTS["stream_cap_mb"]
    return max(20, min(3072, raw))


ICON_URL_MAX = 2048


def normalize_icon_url(value) -> str:
    """任务图标只接受安全的 HTTP / HTTPS URL，空串表示恢复首字图标。"""
    raw = str(value or "").strip()
    if not raw:
        return ""
    if len(raw) > ICON_URL_MAX:
        raise ValueError("图标 URL 过长")
    if re.search(r'[\x00-\x20\x7f<>"\'`\\]', raw):
        raise ValueError("图标仅支持安全的 HTTP / HTTPS URL")
    try:
        parsed = urlparse(raw)
    except Exception:
        raise ValueError("图标仅支持安全的 HTTP / HTTPS URL")
    if parsed.scheme not in ("http", "https") or not parsed.netloc \
            or parsed.username or parsed.password:
        raise ValueError("图标仅支持安全的 HTTP / HTTPS URL")
    return raw


def create_account(db, payload: dict) -> dict:
    name = str(payload.get("name") or "").strip()[:60]
    if not name:
        raise ValueError("账号名称不能为空")
    icon_url = normalize_icon_url(payload.get("icon_url"))
    base = _normalize_base(payload.get("base_url"))
    mode = payload.get("mode") if payload.get("mode") in ("play", "probe") else "play"
    template_key = str(payload.get("template_key") or "").strip()
    version_mode = normalize_version_mode(payload.get("version_mode"), "follow") \
        if template_key else "custom"
    protocol = normalize_protocol(payload.get("protocol"), strict=True)
    profile = _profile_from_payload(db, payload, template_key, version_mode=version_mode)
    interval = max(0.1, min(60, _as_float(payload.get("interval_days"), 3)))
    cap_mb = _cap_payload(payload.get("stream_cap_mb"))
    dur = duration_columns(payload)
    watch_mode = normalize_watch_mode(payload.get("watch_mode"))
    watch_series_id = str(payload.get("watch_series_id") or "").strip()[:120]
    watch_series_name = str(payload.get("watch_series_name") or "").strip()[:160]
    if watch_mode == "series" and not watch_series_id:
        raise ValueError("指定剧集模式需要先选择一部剧")
    weak_mode = normalize_feature_mode(payload.get("weak_net_mode"))
    seek_mode = normalize_feature_mode(payload.get("seek_mode"))
    # 默认保留观看进度；只有显式传 clean_userdata=1/true 才默认清理。
    ending = normalize_ending_action(
        payload.get("ending_action"),
        "clean" if payload.get("clean_userdata") in (1, True, "1") else "keep")
    if watch_mode == "series" and ending == "clean":
        ending = "keep"
    proxy_node = normalize_proxy_node(payload.get("proxy_node"))
    cap_windows_json = None
    if "cap_windows" in payload and payload.get("cap_windows") is not None:
        cap_windows_json = json.dumps(normalize_cap_windows(
            payload.get("cap_windows"), fallback=cap_default_windows(), strict=True),
            ensure_ascii=False)
    now = _now()
    enabled = payload.get("enabled") not in (0, False, "0")
    cur = db.execute(
        "INSERT INTO emby_accounts(name,icon_url,base_url,username,password,api_key,user_id,access_token,"
        "client,device,version,ua,device_id,template_key,version_mode,protocol,mode,enabled,interval_days,stream_cap_mb,"
        "clean_userdata,notify_mode,duration_mode,dur_min_sec,dur_max_sec,quota_days,quota_minutes,"
        "quota_mode,"
        "cap_windows,weak_net_mode,seek_mode,ending_action,proxy_node,watch_mode,watch_series_id,watch_series_name,"
        "next_run_at,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (name, icon_url, base, str(payload.get("username") or "").strip()[:120],
         str(payload.get("password") or ""), str(payload.get("api_key") or "").strip()[:400],
         str(payload.get("user_id") or "").strip()[:120], "",
         profile["client"], profile["device"], profile["version"], profile["ua"], profile["device_id"],
         template_key, version_mode, protocol, mode, 1 if enabled else 0,
         interval, cap_mb, 0 if ending in ("mark", "keep") else 1,
         payload.get("notify_mode") if payload.get("notify_mode") in ("all", "fail", "off") else "all",
         dur["duration_mode"], dur["dur_min_sec"], dur["dur_max_sec"],
         dur["quota_days"], dur["quota_minutes"], dur["quota_mode"], cap_windows_json,
         weak_mode, seek_mode, ending, proxy_node, watch_mode, watch_series_id, watch_series_name,
         first_run_at(now) if enabled else 0, now),
    )
    db.commit()
    if watch_mode == "series":
        db.execute("UPDATE emby_accounts SET watch_next_episode_label='从第一集开始' WHERE id=?",
                   (cur.lastrowid,))
        db.commit()
    refresh_next_options(db, int(cur.lastrowid))
    return public_account(db.execute("SELECT * FROM emby_accounts WHERE id=?", (cur.lastrowid,)).fetchone())


def _profile_from_payload(db, payload: dict, template_key: str, existing: dict = None,
                           version_mode: str = "custom") -> dict:
    existing = existing or {}
    if template_key:
        row = db.execute("SELECT * FROM emby_templates WHERE key=?", (template_key,)).fetchone()
        if not row:
            raise ValueError("身份模板不存在: %s" % template_key)
        client = row["client"]
        # 模板锁 Client；Device 允许在模板内单独选，Hills 的 Android 版本
        # 必须跟着具体机型走。版本号按任务选择追新或自定义，自定义时只替换
        # UA 的版本段，保持各客户端原有格式。
        device = str(payload.get("device") or "").strip() or row["device"]
        mode = normalize_version_mode(version_mode, "custom")
        if mode == "follow":
            version = row["version"]
        else:
            version = str(payload.get("version") or "").strip()
            if not version:
                if (str(existing.get("template_key") or "").strip() == template_key
                        and existing.get("version")):
                    version = str(existing.get("version")).strip()
                else:
                    version = row["version"]
        ua = template_ua_for_version(template_key, version, device,
                                     str(row["ua"] or ""), str(row["version"] or ""))
        # 设备号属于账号，不属于模板：优先显式提交值，其次保留当前账号，
        # 再退到模板值/随机值。避免每次编辑 Sen 模板都把 DeviceId 换掉。
        device_id = (str(payload.get("device_id") or "").strip()
                     or str(existing.get("device_id") or "").strip()
                     or row["device_id"] or new_device_id())
    else:
        cfg = get_config(db)["default_profile"]
        client = str(payload.get("client") or cfg["client"]).strip()
        version = str(payload.get("version") or cfg["version"]).strip()
        device = str(payload.get("device") or cfg["device"]).strip()
        ua = str(payload.get("ua") or cfg["ua"]).strip()
        device_id = (str(payload.get("device_id") or "").strip()
                     or str(existing.get("device_id") or "").strip() or new_device_id())
    ok, msg = validate_profile(client, version, device, ua, device_id, template_key=template_key)
    if not ok:
        raise ValueError(msg)
    return {"client": client, "version": version, "device": device, "ua": ua, "device_id": device_id}


def update_account(db, account_id: int, payload: dict) -> dict:
    row = db.execute("SELECT * FROM emby_accounts WHERE id=?", (account_id,)).fetchone()
    if not row:
        raise ValueError("账号不存在")
    changes = {}
    watch_mode = normalize_watch_mode(payload.get("watch_mode", row["watch_mode"]))
    watch_series_id = str(payload.get("watch_series_id", row["watch_series_id"]) or "").strip()[:120]
    if "watch_mode" in payload:
        changes["watch_mode"] = watch_mode
    if "watch_series_id" in payload:
        changes["watch_series_id"] = watch_series_id
    if "watch_series_name" in payload:
        changes["watch_series_name"] = str(payload.get("watch_series_name") or "").strip()[:160]
    if watch_mode == "series" and not watch_series_id:
        raise ValueError("指定剧集模式需要先选择一部剧")
    old_mode = normalize_watch_mode(row["watch_mode"])
    old_series = str(row["watch_series_id"] or "").strip()
    if watch_mode != old_mode or watch_series_id != old_series:
        changes["series_done_at"] = 0
        changes["series_done_name"] = ""
        if watch_mode != "series":
            changes["watch_next_episode_label"] = ""
        else:
            changes["watch_next_episode_label"] = "从第一集开始"
    if "name" in payload:
        name = str(payload.get("name") or "").strip()[:60]
        if not name:
            raise ValueError("账号名称不能为空")
        changes["name"] = name
    if "base_url" in payload:
        changes["base_url"] = _normalize_base(payload.get("base_url"))
    if "protocol" in payload:
        new_protocol = normalize_protocol(payload.get("protocol"), strict=True)
        old_protocol = normalize_protocol(row["protocol"] if "protocol" in row.keys() else "")
        changes["protocol"] = new_protocol
        if new_protocol != old_protocol:
            # 跨协议旧 token / 用户 ID 不通用，下一次执行重新登录/解析
            changes["access_token"] = ""
            changes["user_id"] = ""
    for field in ("username", "api_key", "user_id"):
        if field in payload:
            changes[field] = str(payload.get(field) or "").strip()[:400]
    if payload.get("password"):
        changes["password"] = str(payload.get("password"))
        changes["access_token"] = ""      # 换密码后旧 token 作废
    if "mode" in payload and payload.get("mode") in ("play", "probe"):
        changes["mode"] = payload["mode"]
    if "enabled" in payload:
        enabled = 0 if payload.get("enabled") in (0, False, "0") else 1
        changes["enabled"] = enabled
        if enabled and not row["next_run_at"]:
            changes["next_run_at"] = first_run_at()
    if "interval_days" in payload:
        changes["interval_days"] = max(0.1, min(60, _as_float(payload.get("interval_days"), 3)))
    if "stream_cap_mb" in payload:
        changes["stream_cap_mb"] = _cap_payload(payload.get("stream_cap_mb"))
    if "clean_userdata" in payload:
        changes["clean_userdata"] = 0 if payload.get("clean_userdata") in (0, False, "0") else 1
    if "notify_mode" in payload and payload.get("notify_mode") in ("all", "fail", "off"):
        changes["notify_mode"] = payload["notify_mode"]
    if "icon_url" in payload:
        changes["icon_url"] = normalize_icon_url(payload.get("icon_url"))
    if any(k in payload for k in ("duration_mode", "dur_min_sec", "dur_max_sec",
                                  "quota_days", "quota_minutes", "quota_mode")):
        changes.update(duration_columns(payload, dict(row)))
    if "cap_windows" in payload:
        raw_caps = payload.get("cap_windows")
        changes["cap_windows"] = None if raw_caps is None else json.dumps(
            normalize_cap_windows(raw_caps, fallback=cap_default_windows(), strict=True),
            ensure_ascii=False)
    if "proxy_node" in payload:
        changes["proxy_node"] = normalize_proxy_node(payload.get("proxy_node"))
    if "weak_net_mode" in payload:
        changes["weak_net_mode"] = normalize_feature_mode(payload.get("weak_net_mode"))
    if "seek_mode" in payload:
        changes["seek_mode"] = normalize_feature_mode(payload.get("seek_mode"))
    if "ending_action" in payload:
        ending = normalize_ending_action(payload.get("ending_action"))
        if watch_mode == "series" and ending == "clean":
            ending = "keep"
        changes["ending_action"] = ending
        changes["clean_userdata"] = 0 if ending in ("mark", "keep") else 1
    elif "clean_userdata" in payload:
        # 兼容旧客户端：只传 clean_userdata 时等价于选结尾动作
        ending = "clean" if changes["clean_userdata"] else "keep"
        if watch_mode == "series" and ending == "clean":
            ending = "keep"
        changes["ending_action"] = ending
        changes["clean_userdata"] = 0 if ending in ("mark", "keep") else 1
    elif watch_mode == "series" and normalize_ending_action(row["ending_action"]) == "clean":
        changes["ending_action"] = "keep"
        changes["clean_userdata"] = 0

    identity_fields = ("client", "version", "device", "ua", "device_id")
    has_identity = bool(
        "template_key" in payload or "version_mode" in payload
        or any(field in payload for field in identity_fields))
    if has_identity:
        if "template_key" in payload:
            template_key = str(payload.get("template_key") or "").strip()
        else:
            template_key = str(row["template_key"] or "").strip()
        current_mode = normalize_version_mode(row["version_mode"], "custom")
        if "version_mode" in payload:
            version_mode = normalize_version_mode(payload.get("version_mode"), current_mode)
        else:
            version_mode = current_mode
        if not template_key:
            version_mode = "custom"
        if template_key:
            profile = _profile_from_payload(db, payload, template_key, dict(row),
                                            version_mode=version_mode)
            changes.update(profile)
            changes["template_key"] = template_key
            changes["version_mode"] = version_mode
        else:
            client = str(payload.get("client") or row["client"]).strip()
            version = str(payload.get("version") or row["version"]).strip()
            device = str(payload.get("device") or row["device"]).strip()
            ua = str(payload.get("ua") or row["ua"]).strip()
            device_id = str(payload.get("device_id") or row["device_id"]).strip()
            ok, msg = validate_profile(client, version, device, ua, device_id)
            if not ok:
                raise ValueError(msg)
            changes.update({"client": client, "version": version, "device": device, "ua": ua,
                            "device_id": device_id, "template_key": "", "version_mode": "custom"})
    if not changes:
        return public_account(row)
    keys = list(changes)
    db.execute("UPDATE emby_accounts SET " + ",".join("%s=?" % k for k in keys) + " WHERE id=?",
               [changes[k] for k in keys] + [account_id])
    db.commit()
    if any(k in changes for k in ("weak_net_mode", "seek_mode", "ending_action", "watch_mode")):
        refresh_next_options(db, account_id)
    return public_account(db.execute("SELECT * FROM emby_accounts WHERE id=?", (account_id,)).fetchone())


def delete_account(db, account_id: int) -> None:
    db.execute("DELETE FROM emby_jobs WHERE account_id=?", (account_id,))
    db.execute("DELETE FROM emby_cap_pings WHERE account_id=?", (account_id,))
    db.execute("DELETE FROM emby_accounts WHERE id=?", (account_id,))
    db.commit()


# ---------------------------------------------------------------- 队列
def enqueue(db, account_id: int, kind: str = "manual",
            item_id: str = "", item_name: str = "",
            media_source_id: str = "", priority: int = 0) -> int:
    """入队；手动任务可带指定影片及版本，指定项随队列落库，异步执行时不会丢。

    priority 只影响 waiting 队列的起跑顺序，不改变同一账号的任务锁。
    """
    row = db.execute("SELECT 1 FROM emby_jobs WHERE account_id=? AND status IN ('waiting','running')",
                     (account_id,)).fetchone()
    if row:
        raise ValueError("该账号已有保活任务在排队或执行")
    kind = kind if kind in ("manual", "auto", "probe") else "manual"
    cur = db.execute(
        "INSERT INTO emby_jobs(account_id,kind,status,priority,updated_at,"
        "target_item_id,target_item_name,target_media_source_id) "
        "VALUES(?,?,'waiting',?,?,?,?,?)",
        (account_id, kind, max(0, min(9, _as_int(priority, 0))), _now(),
         str(item_id or "").strip()[:120],
         str(item_name or "").strip()[:200], str(media_source_id or "").strip()[:120]))
    db.commit()
    return int(cur.lastrowid)


def queue_snapshot(db) -> List[dict]:
    rows = db.execute(
        "SELECT j.*, a.name AS account_name FROM emby_jobs j "
        "LEFT JOIN emby_accounts a ON a.id=j.account_id "
        "WHERE j.status IN ('waiting','running') "
        "ORDER BY CASE j.status WHEN 'running' THEN 0 ELSE 1 END, "
        "j.priority DESC, j.id").fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["steps"] = _json_list(item.pop("steps_json", "[]"))
        out.append(item)
    return out


def request_immediate(db, account_id: int, confirm: bool = False) -> dict:
    """立即执行：有空位就入队，没有空位先返回待确认，确认后插到等待队列最前。

    预检（confirm=False）在并发已满时不写任何状态；前端取消确认时数据库保持原样。
    """
    account = get_account(db, account_id)
    if not account:
        raise ValueError("账号不存在")
    now = _now()
    cfg = get_config(db)
    limit = max(1, _as_int(cfg.get("concurrency"), 1))
    existing = db.execute(
        "SELECT * FROM emby_jobs WHERE account_id=? AND status IN ('waiting','running') "
        "ORDER BY CASE status WHEN 'running' THEN 0 ELSE 1 END, id",
        (account_id,)).fetchall()
    running = int(db.execute(
        "SELECT COUNT(*) AS c FROM emby_jobs WHERE status='running'").fetchone()["c"] or 0)
    for row in existing:
        if row["status"] == "running":
            return {"state": "running", "job_id": int(row["id"]),
                    "running": running, "concurrency": limit}
    waiting = next((row for row in existing if row["status"] == "waiting"), None)
    if waiting:
        if waiting["kind"] == "probe":
            return {"state": "busy", "job_id": int(waiting["id"]),
                    "running": running, "concurrency": limit,
                    "message": "该账号已有连通测试在排队，请先取消"}
        db.execute("UPDATE emby_jobs SET priority=1, kind='manual', updated_at=? "
                   "WHERE id=?", (now, waiting["id"]))
        db.execute("UPDATE emby_accounts SET next_run_at=? WHERE id=?", (now, account_id))
        db.commit()
        return {"state": "queued", "job_id": int(waiting["id"]), "promoted": True,
                "running": running, "concurrency": limit}
    if running >= limit and not confirm:
        return {"state": "needs_confirm", "running": running, "concurrency": limit}
    job_id = enqueue(db, account_id, "manual", priority=1)
    db.execute("UPDATE emby_accounts SET next_run_at=? WHERE id=?", (now, account_id))
    db.commit()
    return {"state": "queued", "job_id": job_id, "promoted": False,
            "running": running, "concurrency": limit}


def cancel_job(db, job_id: int) -> bool:
    row = db.execute("SELECT status FROM emby_jobs WHERE id=?", (job_id,)).fetchone()
    if not row or row["status"] not in ("waiting", "running"):
        return False
    if row["status"] == "waiting":
        db.execute("DELETE FROM emby_jobs WHERE id=?", (job_id,))       # 还没起跑，直接撤单
        db.commit()
        return True
    db.execute("UPDATE emby_jobs SET status='cancelled', updated_at=? WHERE id=?", (_now(), job_id))
    db.commit()
    return True


def live_snapshot(key: str) -> dict:
    # 主卡保持在最早启动的任务；它结束后再显示仍在执行的下一项。
    return dict(next(iter(_LIVE.get(key, {}).values()), {}))


def history(db, account_id: Optional[int] = None, limit: int = 60) -> List[dict]:
    limit = max(1, min(200, _as_int(limit, 60)))
    if account_id:
        rows = db.execute("SELECT * FROM emby_runs WHERE account_id=? ORDER BY id DESC LIMIT ?",
                          (account_id, limit)).fetchall()
    else:
        rows = db.execute("SELECT r.*, a.name AS account_name FROM emby_runs r "
                          "LEFT JOIN emby_accounts a ON a.id=r.account_id ORDER BY r.id DESC LIMIT ?",
                          (limit,)).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["steps"] = _json_list(item.pop("steps_json", "[]"))
        out.append(item)
    return out


# ---------------------------------------------------------------- 调度
def due_accounts(db) -> List[dict]:
    now = _now()
    rows = db.execute("SELECT * FROM emby_accounts WHERE enabled=1 ORDER BY id").fetchall()
    due = []
    for row in rows:
        if row["retry_at"] and now < row["retry_at"]:
            continue
        if row["circuit_until"] and now < row["circuit_until"]:
            continue
        # 重试到点即视为到期，不受原 next_run_at 影响；重试时间由失败分支
        # 按 retry_hours 精确写入，不能因为跨出观看窗口被再次推迟。
        if row["retry_at"] and now >= row["retry_at"]:
            due.append(dict(row))
            continue
        next_at = row["next_run_at"] or 0
        if next_at and now >= next_at:
            due.append(dict(row))
        elif not next_at and not row["last_run_at"]:
            due.append(dict(row))
    return due


async def cleanup_zombies(db) -> int:
    now = _now()
    rows = db.execute("SELECT * FROM emby_jobs WHERE status='running'").fetchall()
    cleaned = 0
    for row in rows:
        if now - (row["updated_at"] or row["started_at"] or now) <= ZOMBIE_SEC:
            continue
        db.execute("UPDATE emby_jobs SET status='interrupted', updated_at=? WHERE id=?", (now, row["id"]))
        db.commit()
        try:
            await _abort_job(db, row, "执行超时")
        except Exception:
            log.warning("僵尸任务收尾失败 job=%s", row["id"], exc_info=True)
        db.execute("DELETE FROM emby_jobs WHERE id=?", (row["id"],))
        db.commit()
        cleaned += 1
    return cleaned


async def tick(db, key: str, notify=None) -> None:
    """到期入队 + 僵尸清理；真正的启动在 advance()"""
    await cleanup_zombies(db)
    cfg = get_config(db)
    # 兼容旧数据/外部改库：先纠正所有窗口外的未来排期，再处理到期任务。
    if reschedule_outside_window(db, cfg):
        db.commit()
    if not in_watch_window(cfg):
        # 范围外不启动普通自动任务；把到期的普通排期推到下一个窗口内的
        # 随机时刻。失败重试必须按 retry_hours 到点执行，即使不在范围内。
        now = _now()
        for account in due_accounts(db):
            if account.get("retry_at") and int(account["retry_at"]) <= now:
                try:
                    enqueue(db, account["id"], "auto")
                except ValueError:
                    pass
                continue
            if account.get("circuit_until"):
                continue
            # 首次观看是硬性例外：新服必须尽快看一次，即使当前在时间范围外。
            if not _as_int(account.get("last_run_at")):
                try:
                    enqueue(db, account["id"], "auto")
                except ValueError:
                    pass
                continue
            target = random_next_window_time(cfg, now, now)
            db.execute("UPDATE emby_accounts SET next_run_at=? WHERE id=? AND enabled=1 "
                       "AND retry_at=0 AND (next_run_at=0 OR next_run_at<=?)",
                       (target, account["id"], now))
        db.commit()
        await advance(db, key, notify)
        return
    for account in due_accounts(db):
        try:
            enqueue(db, account["id"], "auto")
        except ValueError:
            continue
    await advance(db, key, notify)


def _ensure_cap_ping_rows(db, cfg: dict, now: int) -> None:
    """给每个启用任务补齐当天/昨天的独立 Capabilities 计划。

    每个时间段每天一行；时间段重叠或重复时也各自保留一行，按用户要求各发一次。
    正式观看开始前 10 分钟额外一行，不替代日常时间段。
    """
    db.execute("DELETE FROM emby_cap_pings WHERE expires_at < ?", (now - CAP_PING_KEEP_SEC,))
    today = _cap_day(now)
    yesterday = _cap_day(now - 86400)
    accounts = db.execute("SELECT * FROM emby_accounts WHERE enabled=1").fetchall()
    for raw in accounts:
        account = dict(raw)
        wanted = set()
        windows = effective_cap_windows(cfg, account)
        for offset in (-1, 0):
            day = _cap_day(now + offset * 86400)
            for index, window in enumerate(windows):
                start_ts, end_ts = _cap_window_bounds(window, day)
                if end_ts <= now:
                    continue
                key = "w%d:%s-%s" % (index, window["start"], window["end"])
                wanted.add((day, key))
                row = db.execute(
                    "SELECT * FROM emby_cap_pings WHERE account_id=? AND day=? AND window_key=?",
                    (account["id"], day, key)).fetchone()
                if row is None:
                    scheduled = random.randint(max(now, start_ts), max(now, end_ts - 1))
                    db.execute(
                        "INSERT OR IGNORE INTO emby_cap_pings"
                        "(account_id,day,window_key,scheduled_at,expires_at,status) "
                        "VALUES(?,?,?,?,?,'waiting')",
                        (account["id"], day, key, scheduled, end_ts))
                elif row["expires_at"] != end_ts:
                    db.execute("UPDATE emby_cap_pings SET expires_at=? WHERE id=?",
                               (end_ts, row["id"]))
        # 配置删改后，今天/昨天还没发的旧时间段不再执行。
        for row in db.execute(
                "SELECT id,day,window_key FROM emby_cap_pings "
                "WHERE account_id=? AND status='waiting' AND day IN (?,?)",
                (account["id"], yesterday, today)).fetchall():
            if (row["day"], row["window_key"]) not in wanted:
                db.execute("DELETE FROM emby_cap_pings WHERE id=?", (row["id"],))
        # 排期前 10 分钟的额外请求：只认当前 next_run_at，排期变化后旧计划作废。
        next_at = _as_int(account.get("next_run_at"))
        pre_key = "pre:%d" % next_at if next_at > now else ""
        if pre_key:
            day = _cap_day(next_at)
            scheduled = max(now, next_at - CAP_PING_PRE_SEC)
            row = db.execute(
                "SELECT * FROM emby_cap_pings WHERE account_id=? AND day=? AND window_key=?",
                (account["id"], day, pre_key)).fetchone()
            if row is None:
                db.execute(
                    "INSERT OR IGNORE INTO emby_cap_pings"
                    "(account_id,day,window_key,scheduled_at,expires_at,status) "
                    "VALUES(?,?,?,?,?,'waiting')",
                    (account["id"], day, pre_key, scheduled, next_at))
            elif row["expires_at"] != next_at or row["scheduled_at"] != scheduled:
                db.execute("UPDATE emby_cap_pings SET scheduled_at=?, expires_at=? WHERE id=?",
                           (scheduled, next_at, row["id"]))
        db.execute("DELETE FROM emby_cap_pings WHERE account_id=? AND status='waiting' "
                   "AND window_key LIKE 'pre:%' AND window_key!=?",
                   (account["id"], pre_key))
    db.commit()


async def _report_capabilities_once(db, account: dict) -> Tuple[bool, str]:
    """独立“打开 App”请求：只登录/复用 token 后发 Capabilities，不碰播放链路。"""
    if httpx is None:
        return False, "缺少 httpx 依赖"
    protocol = protocol_of(account)
    base = _account_base(account)
    if not base:
        return False, "未配置站点地址"
    profile = profile_of(account)
    headers = build_headers(profile)
    token = str(account.get("api_key") or account.get("access_token") or "").strip()
    user_id = str(account.get("user_id") or "").strip()
    try:
        proxy = watch_proxy_for(account)
    except ValueError as error:
        return False, str(error)
    client_kwargs = {"timeout": httpx.Timeout(connect=10.0, read=30.0, write=15.0, pool=10.0),
                     "follow_redirects": True, "trust_env": False}
    if proxy:
        client_kwargs["proxy"] = proxy
    try:
        async with httpx.AsyncClient(**client_kwargs) as client:
            if token:
                headers = build_headers(profile, token, user_id)
            if not token:
                if not account.get("username"):
                    return False, "未配置 API Key 或账号密码"
                token, user_id, login_ok, detail = await _login(client, base, headers, account)
                if not login_ok:
                    return False, detail
                db.execute("UPDATE emby_accounts SET access_token=?, user_id=? WHERE id=?",
                           (token, user_id, account["id"]))
                db.commit()
                headers = build_headers(profile, token, user_id)
            ok = await _report_capabilities(client, base, headers, token, protocol=protocol)
            if ok:
                return True, ""
            # token 失效时用账号密码补一次；API Key 用户不重复登录。
            if account.get("password") and account.get("username"):
                token, user_id, login_ok, detail = await _login(client, base, headers, account)
                if not login_ok:
                    return False, detail
                db.execute("UPDATE emby_accounts SET access_token=?, user_id=? WHERE id=?",
                           (token, user_id, account["id"]))
                db.commit()
                headers = build_headers(profile, token, user_id)
                ok = await _report_capabilities(client, base, headers, token, protocol=protocol)
            return (True, "") if ok else (False, "Capabilities 请求失败")
    except Exception as error:
        return False, type(error).__name__


async def tick_capability_pings(db, key: str = "", notify=None) -> int:
    """发送到期的独立 Capabilities 请求；不启动播放，不写观看历史。"""
    cfg = get_config(db)
    now = _now()
    _ensure_cap_ping_rows(db, cfg, now)
    rows = db.execute(
        "SELECT * FROM emby_cap_pings WHERE status='waiting' AND scheduled_at<=? "
        "AND expires_at>? ORDER BY scheduled_at,id LIMIT 20", (now, now)).fetchall()
    sent = 0
    for row in rows:
        account = get_account(db, row["account_id"])
        if not account or not _as_int(account.get("enabled")):
            db.execute("UPDATE emby_cap_pings SET status='skipped',error=? WHERE id=?",
                       ("任务未启用", row["id"]))
            db.commit()
            continue
        ok, error = await _report_capabilities_once(db, account)
        db.execute("UPDATE emby_cap_pings SET status=?,sent_at=?,error=? WHERE id=?",
                   ("sent" if ok else "failed", now, str(error or "")[:300], row["id"]))
        db.commit()
        sent += 1
    return sent


async def advance(db, key: str, notify=None) -> None:
    if key in _ADVANCING:
        return
    _ADVANCING.add(key)
    try:
        while True:
            cfg = get_config(db)
            limit = cfg["concurrency"]
            running = db.execute("SELECT account_id FROM emby_jobs WHERE status='running'").fetchall()
            if len(running) >= limit:
                return
            busy = {r["account_id"] for r in running}
            if not in_watch_window(cfg):
                # 总时间范围外只允许用户手动点「立即观看 / 只测连通」，
                # 以及已经到点的失败重试；普通自动任务继续排队。
                now = _now()
                selected = db.execute(
                    "SELECT j.* FROM emby_jobs j WHERE j.status='waiting' AND ("
                    "j.kind!='auto' OR EXISTS(SELECT 1 FROM emby_accounts a "
                    "WHERE a.id=j.account_id AND ((a.retry_at>0 AND a.retry_at<=?) "
                    "OR a.last_run_at=0))) "
                    "ORDER BY j.priority DESC, j.id", (now,)).fetchall()
            else:
                selected = db.execute("SELECT * FROM emby_jobs WHERE status='waiting' "
                                      "ORDER BY priority DESC, id").fetchall()
            picked = None
            for item in selected:
                if item["account_id"] not in busy:
                    picked = item
                    break
            if not picked:
                return
            db.execute("UPDATE emby_jobs SET status='running', started_at=?, updated_at=? "
                       "WHERE id=? AND status='waiting'", (_now(), _now(), picked["id"]))
            db.commit()
            job_id = int(picked["id"])
            task = asyncio.ensure_future(_run_job(db, key, job_id, notify))
            _TASKS.setdefault(key, {})[job_id] = task
            task.add_done_callback(lambda _t, k=key, j=job_id: _TASKS.get(k, {}).pop(j, None))
    finally:
        _ADVANCING.discard(key)


def cancel_all(key: str) -> None:
    """循环退出时取消本账号所有在跑任务（进程级清理，不做 Stopped）"""
    for task in list(_TASKS.get(key, {}).values()):
        task.cancel()
    _TASKS.pop(key, None)
    _LIVE.pop(key, None)


def _set_live(key: str, job_id: Optional[int], **fields) -> None:
    if job_id is not None:
        live = _LIVE.setdefault(key, {}).setdefault(job_id, {"job_id": job_id})
        live.update(fields)


def _clear_live(key: str, job_id: int) -> None:
    jobs = _LIVE.get(key)
    if jobs is not None:
        jobs.pop(job_id, None)
        if not jobs:
            _LIVE.pop(key, None)


def task_progress(watched_sec, plan_sec) -> int:
    """进度只代表真实观看时长占本次任务时长的比例；准备阶段不推进。"""
    plan = _as_int(plan_sec)
    if plan <= 0:
        return 0
    return max(0, min(99, int(max(0, _as_int(watched_sec)) * 100 / plan)))


async def _run_job(db, key: str, job_id: int, notify=None) -> None:
    row = db.execute("SELECT * FROM emby_jobs WHERE id=?", (job_id,)).fetchone()
    if not row:
        return
    account = get_account(db, row["account_id"])
    if not account:
        db.execute("UPDATE emby_jobs SET status='failed', error='账号已被删除' WHERE id=?", (job_id,))
        db.commit()
        return
    cfg = get_config(db)
    manual = row["kind"] == "manual"
    options = task_options(account, manual=manual)
    target_item = ({"id": row["target_item_id"], "name": row["target_item_name"],
                    "media_source_id": row["target_media_source_id"]}
                   if row["target_item_id"] and row["kind"] != "probe" else None)
    _set_live(key, job_id, running=True, account=account["name"], mode=row["kind"],
              current="准备开始", progress=0, steps=[], item="", bytes=0, started_at=_now(),
              plan_sec=0, watched_sec=0, task_started_at=_now(),
              weak_net_on=bool(options["weak_net"]), seek_on=bool(options["seek"]),
              ending_action=options["ending"])
    try:
        result = await run_keepalive(db, account, job_id, manual=manual,
                                     probe=(row["kind"] == "probe"),
                                     notify=None, key=key, options=options,
                                     target_item=target_item)
    except asyncio.CancelledError:
        _clear_live(key, job_id)
        raise
    except Exception as error:                     # 兜底：别让异常把队列堵死
        log.warning("观看保号异常 #%s: %s", job_id, type(error).__name__)
        result = {"ok": False, "msg": "执行异常: %s" % type(error).__name__, "steps": [],
                  "reason": "exception", "item": "", "play_sec": 0, "bytes": 0}
    try:
        _finish(db, key, account, job_id, result, cfg, notify,
                probe=(row["kind"] == "probe"))
    finally:
        _clear_live(key, job_id)
        # 当前任务一结束就尝试推进队列，避免等待中的「立即执行」再等下一轮 20 秒调度。
        try:
            await advance(db, key, notify)
        except Exception:
            log.warning("观看保号任务结束后推进队列失败", exc_info=True)


def _finish_finished_series(db, account: dict, series_id: str, series_name: str,
                            notify=None) -> bool:
    """指定剧已播到最后一集：只回退一次，把任务切回最新入库并发完结提醒。"""
    row = db.execute("SELECT * FROM emby_accounts WHERE id=?", (account["id"],)).fetchone()
    if not row or normalize_watch_mode(row["watch_mode"]) != "series":
        return False
    if str(row["watch_series_id"] or "") != str(series_id or ""):
        return False
    if _as_int(row["series_done_at"]):
        return False
    name = str(series_name or row["watch_series_name"] or row["watch_series_id"] or "指定剧集")[:160]
    now = _now()
    cur = db.execute(
        "UPDATE emby_accounts SET watch_mode='latest', watch_series_id='', watch_series_name='', "
        "series_done_at=?, series_done_name=? WHERE id=? AND watch_mode='series' "
        "AND watch_series_id=? AND series_done_at=0",
        (now, name, account["id"], str(series_id or "")))
    db.commit()
    if not cur.rowcount:
        return False
    if notify:
        try:
            notify("success", "🎬 观看保号 · %s" % row["name"],
                   "指定剧集《%s》已看到最后一集，没有下一集了。任务已自动切回「最新入库」，"
                   "请到面板指定新剧集或更改观看模式。" % name)
        except Exception:
            log.warning("指定剧集完结通知发送失败", exc_info=True)
    return True


def _finish(db, key: str, account: dict, job_id: int, result: dict, cfg: dict,
            notify, probe: bool = False) -> None:
    now = _now()
    ok = bool(result.get("ok"))
    msg = str(result.get("msg") or "")[:300]
    steps = result.get("steps") or []
    series_finished = bool(result.get("series_finished"))
    if series_finished:
        steps.append({"name": "指定剧集已看完", "ok": True,
                      "detail": "最后一集没有下一集，任务将切回最新入库"})
    if not probe and result.get("quota_full"):
        # 额度已满不是一次观看成功：不写 0 秒运行记录、不刷新 last_run_at，
        # 也不按随机间隔排期；直接把下次检查放到最早记录滚出窗口之后。
        next_at = _as_int(result.get("quota_next_at")) or (now + 3600)
        # 从未观看过的账号标记 quota，避免首次观看逻辑按 3 分钟反复拉回；
        # 已有观看记录的账号保留原 last_result，UI 仍显示上一次观看结果。
        db.execute("UPDATE emby_accounts SET "
                   "last_result=CASE WHEN last_run_at=0 THEN 'quota' ELSE last_result END, "
                   "last_detail=?, next_run_at=?, retry_at=0, "
                   "fail_count=0, circuit_until=0 WHERE id=?",
                   ("本周期已达标，等待配额释放（下次 %s）" %
                    time.strftime("%m-%d %H:%M", time.localtime(next_at)), next_at, account["id"]))
        db.execute("DELETE FROM emby_jobs WHERE id=?", (job_id,))
        db.commit()
        return
    db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
               "VALUES(?,?,?,?,?,?,?,?)",
               (account["id"], 1 if ok else 0, msg, str(result.get("item") or "")[:120],
                _as_int(result.get("play_sec")), _as_int(result.get("bytes")),
                json.dumps(steps, ensure_ascii=False), now))
    if not probe:
        if ok:
            next_at = now + int(next_run_offset_ms(account["interval_days"]) / 1000)
            dur = account_duration(account)
            if dur["mode"] == "quota" and dur["quota_mode"] == "calendar":
                progress = quota_progress(db, account["id"], dur["quota_days"],
                                          dur["quota_minutes"], "calendar")
                if progress["remaining_sec"] > 0:
                    # 1 天周期就是「今天必须看够」：10~30 分钟后再补一次。
                    # 多天周期没有每日硬要求，保持原来的随机排期慢慢凑。
                    if progress["days"] <= 1:
                        next_at = now + random.randint(600, 1800)
                else:
                    next_at = (quota_next_free_at(db, account["id"], dur["quota_days"],
                                                  dur["quota_minutes"], "calendar")
                               or local_midnight(now) + dur["quota_days"] * 86400) \
                        + random.randint(60, 1800)
            db.execute("UPDATE emby_accounts SET last_run_at=?, last_result='success', last_detail=?, "
                       "next_run_at=?, retry_at=0, fail_count=0, circuit_until=0 WHERE id=?",
                       (now, msg, next_at, account["id"]))
        else:
            fail_count = _as_int(account.get("fail_count")) + 1
            retry_at = now + int(max(0.5, _as_float(cfg.get("retry_hours"), 4)) * 3600)
            circuit_until = 0
            detail = msg
            if fail_count >= 4:
                circuit_until = now + 12 * 3600
                retry_at = 0
                detail = "连续失败 %d 次，已熔断至 %s" % (
                    fail_count, time.strftime("%m-%d %H:%M", time.localtime(circuit_until)))
            db.execute("UPDATE emby_accounts SET last_run_at=?, last_result=?, last_detail=?, "
                       "retry_at=?, fail_count=?, circuit_until=?, next_run_at=? WHERE id=?",
                       (now, "circuit_open" if circuit_until else "fail", detail[:300],
                        retry_at, fail_count, circuit_until,
                        circuit_until or retry_at, account["id"]))
    db.execute("DELETE FROM emby_jobs WHERE id=?", (job_id,))
    if "watch_next_episode_label" in result:
        db.execute("UPDATE emby_accounts SET watch_next_episode_label=? WHERE id=?",
                   (str(result.get("watch_next_episode_label") or "")[:160], account["id"]))
    db.commit()
    if not probe:
        refresh_next_options(db, account["id"])

    series_notified = False
    if series_finished and not probe:
        series_notified = _finish_finished_series(
            db, account, str(result.get("series_id") or ""),
            str(result.get("series_finished_name") or ""), notify)
    mode = account.get("notify_mode") or cfg.get("notify_mode")
    should_notify = mode == "all" or (mode == "fail" and not ok)
    if notify and should_notify and mode != "off" and not series_notified and not probe:
        try:
            notify("success" if ok else "fail", "观看保号 · %s" % account["name"], msg)
        except Exception:
            log.warning("观看保号通知发送失败", exc_info=True)


# ---------------------------------------------------------------- 执行链路
def item_watch_state(item: dict) -> dict:
    """从 Emby BaseItemDto.UserData 读进度；PlayedPercentage 缺失时按位置/片长补算。"""
    item = item if isinstance(item, dict) else {}
    user_data = item.get("UserData") if isinstance(item.get("UserData"), dict) else {}
    runtime_ticks = max(0, _as_int(item.get("RunTimeTicks")))
    position_ticks = max(0, _as_int(user_data.get("PlaybackPositionTicks")))
    played = bool(user_data.get("Played"))
    percent = _as_float(user_data.get("PlayedPercentage"))
    if not percent and runtime_ticks and position_ticks:
        percent = min(100.0, position_ticks * 100.0 / runtime_ticks)
    return {
        "played": played,
        "percent": max(0.0, min(100.0, percent)),
        "position_ticks": position_ticks,
        "last_played": str(user_data.get("LastPlayedDate") or ""),
        "runtime_ticks": runtime_ticks,
    }


def last_played_stamp(item: dict) -> str:
    """最近播放时间的字符串键，用来合并 IsResumable / IsPlayed 两个列表。

    Emby 的官方位置是 UserData.LastPlayedDate，且需要在 Fields 里带
    UserDataLastPlayedDate 才会返回；个别服务把它放在条目根上的 DatePlayed，
    这里一并兜底。缺字段时返回空串，排序就退化成两条列表各自的顺序。
    """
    item = item if isinstance(item, dict) else {}
    user_data = item.get("UserData") if isinstance(item.get("UserData"), dict) else {}
    for value in (user_data.get("LastPlayedDate"), item.get("DatePlayed")):
        text = str(value or "").strip()
        if text:
            return text
    return ""


def item_can_resume(item: dict) -> bool:
    """没看完且进度低于 70% 才续播；Played=true 优先视为已看完。"""
    state = item_watch_state(item)
    return not state["played"] and state["percent"] < CONTINUE_PERCENT


def ordered_episodes(rows) -> list:
    """按季/集排序；有常规季时排除第 0 季特别篇，避免“第一集”变成 SP。"""
    seen = set()
    episodes = []
    for raw in rows or []:
        if not isinstance(raw, dict) or str(raw.get("Type") or "") != "Episode":
            continue
        item_id = str(raw.get("Id") or "").strip()
        if not item_id or item_id in seen:
            continue
        seen.add(item_id)
        episodes.append(raw)
    regular = [item for item in episodes if _as_int(item.get("ParentIndexNumber")) > 0]
    episodes = regular or episodes
    episodes.sort(key=lambda item: (
        _as_int(item.get("ParentIndexNumber")), _as_int(item.get("IndexNumber")),
        str(item.get("SortName") or item.get("Name") or "")))
    return episodes


def next_episode_of(episodes: list, item_id: str) -> Optional[dict]:
    item_id = str(item_id or "")
    for index, episode in enumerate(episodes or []):
        if str(episode.get("Id") or "") == item_id:
            return episodes[index + 1] if index + 1 < len(episodes) else None
    return None


def episode_label(item: Optional[dict]) -> str:
    """把一集压成“第 N 集 · 标题”，让任务卡不用展开也能知道下一集。"""
    if not item:
        return ""
    season = _as_int(item.get("ParentIndexNumber"))
    number = _as_int(item.get("IndexNumber"))
    name = str(item.get("Name") or "").strip()
    bits = []
    if number:
        bits.append(("第 %d 季第 %d 集" % (season, number)) if season > 1 else ("第 %d 集" % number))
    elif season:
        bits.append("第 %d 季" % season)
    if name:
        bits.append(name)
    return " · ".join(bits)[:160]


def latest_played_episode(episodes: list) -> Optional[dict]:
    """按 LastPlayedDate 找最近播过的一集；没有日期时退回播放位置最大的一集。"""
    best = None
    best_key = None
    for index, episode in enumerate(episodes or []):
        state = item_watch_state(episode)
        key = (state["last_played"], state["position_ticks"], -index)
        if best_key is None or key > best_key:
            best, best_key = episode, key
    return best if best_key and (best_key[0] or best_key[1]) else None


async def run_keepalive(db, account: dict, job_id: Optional[int] = None,
                        manual: bool = False, probe: bool = False,
                        notify=None, key: str = "", options: Optional[dict] = None,
                        target_item: Optional[dict] = None) -> dict:
    """执行一次保活/观看；target_item 存在时只观看指定影片。"""
    key = key or str(id(db))
    options = options or task_options(account, manual=manual)
    target_id = str((target_item or {}).get("id") or (target_item or {}).get("Id") or "").strip()
    target_name = str((target_item or {}).get("name") or (target_item or {}).get("Name") or "").strip()
    target_source_id = str((target_item or {}).get("media_source_id")
                           or (target_item or {}).get("MediaSourceId") or "").strip()
    steps: List[dict] = []
    watch_mode = normalize_watch_mode(options.get("watch_mode") or account.get("watch_mode"))
    state = {"item": "", "play_sec": 0, "bytes": 0, "start_ticks": 0, "end_ticks": 0,
             "item_id": "", "media_source_id": "", "play_session_id": "", "cap": 0,
             "task_total_sec": 0, "task_target_sec": 0, "task_watched_before": 0,
             "last_selection": None, "watch_mode": watch_mode,
             "series_id": str(account.get("watch_series_id") or ""),
             "series_last_id": "", "series_finished": False,
             "series_finished_name": ""}
    _set_live(key, job_id, weak_net_on=bool(options["weak_net"]), seek_on=bool(options["seek"]),
              ending_action=options["ending"], plan_sec=0, watched_sec=0,
              task_started_at=_now())

    def step(name: str, ok: bool, detail: str = "") -> None:
        steps.append({"name": name, "ok": bool(ok), "detail": str(detail)[:220]})
        _update_job(db, job_id, steps=steps)
        _set_live(key, job_id, current=name, steps=list(steps), item=state["item"])

    if httpx is None:
        return {"ok": False, "msg": "缺少 httpx 依赖", "steps": steps, "reason": "exception"}

    profile = profile_of(account)
    protocol = protocol_of(account)
    base = _account_base(account)
    headers = build_headers(profile)
    cfg = get_config(db)
    timeout = httpx.Timeout(connect=10.0, read=60.0, write=20.0, pool=10.0)
    try:
        proxy = watch_proxy_for(account)
    except ValueError as error:
        step("准备观看出口", False, str(error))
        return {"ok": False, "msg": str(error), "steps": steps, "reason": "proxy"}
    if proxy:
        step("准备观看出口", True, "使用独立出口")

    client_kwargs = {"timeout": timeout, "follow_redirects": True, "trust_env": False}
    if proxy:
        client_kwargs["proxy"] = proxy
    async with httpx.AsyncClient(**client_kwargs) as client:
        # 1) 连通性
        try:
            info_path = api_path(protocol, "/System/Info/Public")
            r = await client.get(base + info_path, headers=headers)
            step("正在打开媒体库", r.status_code == 200, "GET %s → %s" % (info_path, r.status_code))
            if r.status_code != 200:
                return {"ok": False, "msg": "站点不可达（%s）" % r.status_code, "steps": steps,
                        "reason": "unreachable"}
        except Exception as error:
            step("正在打开媒体库", False, type(error).__name__)
            return {"ok": False, "msg": "站点不可达: %s" % type(error).__name__, "steps": steps,
                    "reason": "unreachable"}

        # 2) 凭据（API Key 优先，其次缓存 token，最后账号密码登录）
        token = str(account.get("api_key") or "").strip()
        user_id = str(account.get("user_id") or "").strip()
        if token:
            headers = build_headers(profile, token, user_id)
        if not token:
            token = str(account.get("access_token") or "").strip()
            if token:
                # 缓存 token 也必须先进入请求头，否则 Emby 只能从 query 认到 token，
                # X-Emby-Authorization 会退化成无 Token/UserId 的假客户端头。
                headers = build_headers(profile, token, user_id)
                try:
                    verify_url = _users_verify_url(protocol, base, user_id)
                    r = await _json_call(client, "GET", _with_key(verify_url, token, protocol), headers)
                    if r["status"] in (401, 403):
                        token = ""
                        headers = build_headers(profile)
                    elif not user_id and r["status"] == 200 and isinstance(r["data"], dict):
                        user_id = str(r["data"].get("Id") or "")
                        if user_id:
                            headers = build_headers(profile, token, user_id)
                except Exception:
                    token = ""
                    headers = build_headers(profile)
            if not token:
                if not account.get("username"):
                    return {"ok": False, "msg": "未配置 API Key 或账号密码", "steps": steps,
                            "reason": "auth_failed"}
                token, user_id, login_ok, login_detail = await _login(client, base, headers, account)
                step("正在验证账号", login_ok, login_detail)
                if not login_ok:
                    return {"ok": False, "msg": "账号登录失败，未消耗保活间隔", "steps": steps,
                            "reason": "auth_failed"}
                db.execute("UPDATE emby_accounts SET access_token=?, user_id=? WHERE id=?",
                           (token, user_id, account["id"]))
                db.commit()
                headers = build_headers(profile, token, user_id)

        if not user_id:
            try:
                r = await _json_call(
                    client, "GET", _with_key(_user_url(protocol, base, "/Users"), token, protocol), headers)
                items = r["data"] if isinstance(r["data"], list) else []
                if not items and protocol == "jellyfin":
                    # Jellyfin API Key 可能没有用户上下文；/Users 不可用时再用 /Users/Me 兜底。
                    r = await _json_call(
                        client, "GET", _with_key(_user_url(protocol, base, "/Users/Me"), token, protocol),
                        headers)
                    if r.get("status") == 200 and isinstance(r.get("data"), dict):
                        user_id = str((r.get("data") or {}).get("Id") or "")
                        if user_id:
                            items = [r["data"]]
                if items and not user_id:
                    user_id = str(items[0].get("Id") or "")
                    db.execute("UPDATE emby_accounts SET user_id=? WHERE id=?", (user_id, account["id"]))
                    db.commit()
                    headers = build_headers(profile, token, user_id)
            except Exception:
                pass

        if probe or account.get("mode") == "probe":
            step("保活探测", True, "仅探测模式，未执行观看")
            return {"ok": True, "msg": "站点连接正常（探测模式）", "steps": steps,
                    "reason": "", "item": "", "play_sec": 0, "bytes": 0}

        if not user_id:
            return {"ok": False, "msg": "未能获取观看账号 UserId（权限不足或接口异常）",
                    "steps": steps, "reason": "auth_failed"}

        # Capabilities 已改为独立的“打开 App”请求（tick_capability_pings），
        # 正式伪装播放不再在 PlaybackInfo 前夹带该请求。

        # 3~8) 观看：单部（流量 / 时长范围）或连续多部凑够累计时长（quota）
        dur = account_duration(account)
        duration_mode = dur["mode"]
        quota = None
        quota_full = False
        if duration_mode == "quota":
            quota = quota_progress(db, account["id"], dur["quota_days"], dur["quota_minutes"],
                                   dur["quota_mode"])
            if dur["quota_mode"] == "calendar" and quota["days"] <= 1:
                step("查看观看时长任务", True, "今日已看 %.1f / %d 分钟（自然日，00:00 重置）" % (
                    quota["watched_sec"] / 60.0, quota["target_sec"] // 60))
            elif dur["quota_mode"] == "calendar":
                step("查看观看时长任务", True, "最近 %d 个自然日已看 %.1f / %d 分钟（今日 %.1f 分钟）" % (
                    quota["days"], quota["watched_sec"] / 60.0,
                    quota["target_sec"] // 60, quota.get("watched_today_sec", 0) / 60.0))
            else:
                step("查看观看时长任务", True, "%d 天内已看 %.1f / %d 分钟" % (
                    quota["days"], quota["watched_sec"] / 60.0, quota["target_sec"] // 60))
            quota_full = quota["remaining_sec"] <= 0
            if quota_full and not target_id and not manual:
                if dur["quota_mode"] == "calendar" and quota["days"] <= 1:
                    msg = "今日已达标（今日累计 %.1f/%d 分钟），本次不重复观看" % (
                        quota["watched_sec"] / 60.0, quota["target_sec"] // 60)
                elif dur["quota_mode"] == "calendar":
                    msg = "本周期已达标（最近 %d 个自然日累计 %.1f/%d 分钟），本次不重复观看" % (
                        quota["days"], quota["watched_sec"] / 60.0, quota["target_sec"] // 60)
                else:
                    msg = "本周期已达标（%d 天累计 %.1f/%d 分钟），本次不重复观看" % (
                        quota["days"], quota["watched_sec"] / 60.0, quota["target_sec"] // 60)
                step("已达标", True, msg)
                return {"ok": True, "msg": msg, "steps": steps, "reason": "",
                        "item": "", "play_sec": 0, "bytes": 0,
                        "quota_full": True,
                        "quota_next_at": quota_next_free_at(
                            db, account["id"], dur["quota_days"], dur["quota_minutes"],
                            dur["quota_mode"])}
            # 手动执行按任务设置的完整时长观看，不按周期剩余时长折算；
            # 自动任务按剩余时长观看。两者都在目标上随机多出 10 秒~3 分钟，
            # 避免刚好卡在整分钟，例如 10 分钟目标实际看 10:10~13:00。
            base_sec = quota["remaining_sec"] if quota["remaining_sec"] > 0 else (
                quota["target_sec"] if (manual or target_id) else 0)
            if dur["quota_mode"] == "calendar" and quota["days"] <= 1:
                # 只设了 1 天（每天重置）时，剩余时长算到今天结束，
                # 避免今晚把明天的量提前看完；多天窗口不做这个夹取。
                left_today = local_midnight(_now()) + 86400 - _now()
                base_sec = min(base_sec, max(0, left_today))
            plan_sec = quota_watch_plan(base_sec)
            if manual:
                minute, second = divmod(plan_sec, 60)
                step("手动执行", True, "按任务设置时长观看，本次目标 %d 分 %d 秒" % (
                    minute, second))
            state["task_total_sec"] = plan_sec
            state["task_target_sec"] = plan_sec
            _set_live(key, job_id, plan_sec=plan_sec, watched_sec=0)

        series_episode_cache = {}

        async def fetch_user_items(params: dict) -> list:
            """Emby 走 /Users/{UserId}/Items；Jellyfin 走 /Items?userId=...，保留 UserData 供续播判断。"""
            url = _items_url(protocol, base, user_id, token, params)
            r = await _json_call(client, "GET", url, headers)
            if r.get("status") != 200:
                return []
            data = r.get("data") or {}
            rows = data.get("Items") if isinstance(data, dict) else data
            return [row for row in (rows or []) if isinstance(row, dict)]

        async def fetch_series_episodes(series_id: str) -> list:
            """按 ParentId 分页取完整剧集；24 集/页，单剧最多 3000 集。"""
            series_id = str(series_id or "").strip()
            if not series_id:
                return []
            cached = series_episode_cache.get(series_id)
            if cached is not None:
                return cached
            rows = []
            start = 0
            while start < 3000:
                params = {
                    "ParentId": series_id,
                    "Recursive": "true",
                    "IncludeItemTypes": "Episode",
                    "MediaTypes": "Video",
                    "Limit": "24",
                    "StartIndex": str(start),
                    "Fields": ("Overview,Path,MediaSources,MediaStreams,PrimaryImageAspectRatio"
                               if protocol == "jellyfin" else
                               "RunTimeTicks,SeriesId,SeriesName,ParentIndexNumber,IndexNumber,"
                               "Overview,DateCreated,UserData,ProductionYear"),
                    "SortBy": "ParentIndexNumber,IndexNumber",
                    "SortOrder": "Ascending,Ascending",
                    "EnableUserData": "true",
                }
                try:
                    page = await fetch_user_items(params)
                except Exception:
                    break
                if not page:
                    break
                rows.extend(page)
                if len(page) < 24:
                    break
                start += len(page)
            episodes = ordered_episodes(rows)
            series_episode_cache[series_id] = episodes
            return episodes

        async def fetch_play_history() -> list:
            """官方续播/已看查询：Filters=IsResumable 与 IsPlayed 各取一次，按最近播放合并。"""
            common = {
                "Recursive": "true",
                "IncludeItemTypes": "Movie,Episode",
                "MediaTypes": "Video",
                "Limit": str(CONTINUE_HISTORY_LIMIT),
                # UserDataLastPlayedDate 必须显式要：不写的话不少 Emby 只在
                # 明确请求时才返回 UserData.LastPlayedDate，合并排序就没依据了。
                "Fields": ("Overview,Path,MediaSources,MediaStreams,PrimaryImageAspectRatio"
                           if protocol == "jellyfin" else
                           "RunTimeTicks,SeriesId,SeriesName,ParentIndexNumber,IndexNumber,"
                           "Overview,DateCreated,UserData,UserDataLastPlayedDate,ProductionYear"),
                "SortBy": "DatePlayed",
                "SortOrder": "Descending",
                "EnableUserData": "true",
                "ExcludeLocationTypes": "Virtual",
            }
            merged = {}
            for index, filter_name in enumerate(("IsResumable", "IsPlayed")):
                try:
                    rows = await fetch_user_items(dict(common, Filters=filter_name))
                except Exception:
                    rows = []
                for rank, row in enumerate(rows):
                    item_id = str(row.get("Id") or "").strip()
                    if not item_id:
                        continue
                    stamped = (last_played_stamp(row), -rank, index)
                    if item_id in merged:
                        # 两条列表都出现时留更近播放的那条记录。
                        if stamped[0] and stamped[0] > merged[item_id][0]:
                            merged[item_id] = (stamped[0], -rank, index, row)
                        continue
                    merged[item_id] = (stamped[0], -rank, index, row)
            entries = sorted(merged.values(), key=lambda e: (e[0], e[1], -e[2]),
                             reverse=True)
            return [entry[3] for entry in entries]

        def candidate(item: dict, label: str, fresh_start: bool = False) -> dict:
            state = item_watch_state(item)
            resume = item_can_resume(item) and state["position_ticks"] > 0
            return {
                "item": item,
                "label": label[:200],
                "start_ticks": state["position_ticks"] if resume else 0,
                "fresh_start": bool(fresh_start) and not resume,
                "percent": state["percent"],
                "resume": resume,
            }

        async def following_episodes(episodes: list, item: dict, wanted: int = 3) -> list:
            """从当前集往后取还没看完的集；已看完的跳过，避免续播时原地打转。"""
            out = []
            current = item
            while len(out) < wanted:
                nxt = next_episode_of(episodes, str(current.get("Id") or ""))
                if not nxt:
                    break
                if not item_watch_state(nxt)["played"]:
                    out.append(nxt)
                current = nxt
            return out

        async def build_continue_queue() -> list:
            try:
                history = await fetch_play_history()
            except Exception:
                history = []
            queue = []
            seen = set()
            for item in history:
                item_id = str(item.get("Id") or "")
                if not item_id or item_id in seen:
                    continue
                item_type = str(item.get("Type") or "")
                state = item_watch_state(item)
                series_id = str(item.get("SeriesId") or "")
                episodes = await fetch_series_episodes(series_id) if (
                    item_type == "Episode" and series_id) else []
                if item_can_resume(item):
                    queue.append(candidate(item, "继续观看：续看《%s》" % (
                        item.get("Name") or item_id)))
                    seen.add(item_id)
                if item_type == "Episode" and episodes:
                    for nxt in await following_episodes(episodes, item):
                        nxt_id = str(nxt.get("Id") or "")
                        if nxt_id and nxt_id not in seen:
                            queue.append(candidate(nxt, "继续观看：接着看下一集《%s》" % (
                                nxt.get("Name") or nxt_id), fresh_start=True))
                            seen.add(nxt_id)
                if len(queue) >= WATCH_MAX_ITEMS:
                    break
            return queue

        async def build_series_plan() -> list:
            series_id = str(account.get("watch_series_id") or "").strip()
            if not series_id:
                return []
            episodes = await fetch_series_episodes(series_id)
            if not episodes:
                return []
            state["series_episodes"] = episodes
            last_episode = episodes[-1]
            state["series_last_id"] = str(last_episode.get("Id") or "")
            last = latest_played_episode(episodes)
            start_at = episodes[0]
            if last is not None:
                last_id = str(last.get("Id") or "")
                last_state = item_watch_state(last)
                at_final = last_id == state["series_last_id"]
                if at_final and (last_state["played"] or last_state["percent"] >= CONTINUE_PERCENT):
                    state["series_finished"] = True
                    state["series_finished_name"] = str(
                        account.get("watch_series_name") or last_episode.get("Name") or "")[:160]
                    step("指定剧集已看完", True, "最后一集已播放完成，任务将切回最新入库")
                    return []
                if item_can_resume(last):
                    start_at = last
                else:
                    nxt = next_episode_of(episodes, last_id)
                    if nxt is None and at_final:
                        state["series_finished"] = True
                        state["series_finished_name"] = str(
                            account.get("watch_series_name") or last_episode.get("Name") or "")[:160]
                        step("指定剧集已看完", True, "最后一集之后没有下一集，任务将切回最新入库")
                        return []
                    start_at = nxt or episodes[0]
            state["series_next_episode_label"] = episode_label(start_at)
            plan = []
            start_index = episodes.index(start_at) if start_at in episodes else 0
            for offset in range(min(WATCH_MAX_ITEMS, len(episodes) - start_index)):
                episode = episodes[start_index + offset]
                if offset and item_watch_state(episode)["played"]:
                    continue
                resume_here = item_can_resume(episode) and \
                    item_watch_state(episode)["position_ticks"] > 0
                plan.append(candidate(
                    episode,
                    ("续看" if offset == 0 and resume_here else "指定剧集：接着看")
                    + "《%s》" % (episode.get("Name") or episode.get("Id") or ""),
                    fresh_start=offset > 0 or not resume_here))
            return plan

        async def select_candidate(seq: int) -> Optional[dict]:
            if target_id and seq == 0:
                item = await _get_item(client, base, headers, token, user_id, target_id,
                                       protocol=protocol)
                if item:
                    if not item.get("Name"):
                        item["Name"] = target_name or target_id
                    return candidate(item, "指定影片：%s" % (item.get("Name") or target_name),
                                     fresh_start=False)
                step("指定影片不可用", False, "找不到该条目或当前账号无权访问")
                return None
            if watch_mode == "series":
                if seq == 0:
                    state["series_plan"] = await build_series_plan()
                    if not state["series_plan"]:
                        step("选择观看内容", False, "指定剧集没有可用剧集")
                        return None
                    step("选择观看内容", True, "指定剧集：《%s》" % (
                        account.get("watch_series_name") or account.get("watch_series_id")))
                elif state.get("series_plan"):
                    state["series_plan"].pop(0)
                if state.get("series_plan"):
                    return state["series_plan"][0]
                return None
            if watch_mode == "continue":
                if seq == 0:
                    state["continue_queue"] = await build_continue_queue()
                    if state["continue_queue"]:
                        step("选择观看内容", True, "继续观看：找到最近播放记录")
                    else:
                        step("选择观看内容", True, "没有可继续的播放记录，退回随机观看")
                elif state.get("continue_queue"):
                    state["continue_queue"].pop(0)
                if state.get("continue_queue"):
                    return state["continue_queue"][0]
                item = await _pick_item(client, base, headers, token, user_id, exclude=used_ids,
                                        protocol=protocol)
                if item:
                    return candidate(item, "随机观看：%s" % (item.get("Name") or item.get("Id")),
                                     fresh_start=True)
                return None
            item = await _pick_item(client, base, headers, token, user_id, exclude=used_ids,
                                    protocol=protocol)
            return candidate(item, "最新入库：%s" % (item.get("Name") or item.get("Id"))) if item else None

        async def watch_one(seq: int, budget_sec, used_ids, chosen: dict) -> dict:
            """看一部片：取片 → PlaybackInfo → 起播 → 心跳 → 停止，返回本次实际观看秒数。"""
            chosen = chosen or {}
            item = chosen.get("item") if isinstance(chosen.get("item"), dict) else None
            if not item:
                step("正在加载媒体库", False, "媒体库为空或无权访问")
                return {"ok": False, "msg": "媒体库为空或无权访问", "reason": "no_content",
                        "play_sec": 0, "bytes": 0, "item": ""}
            state["last_selection"] = chosen
            state.update(item=item.get("Name") or target_name or "未知条目",
                         item_id=item.get("Id") or target_id or "",
                         bytes=0, stream_path="", play_sec=0)
            used_ids.add(state["item_id"])
            runtime_ticks = _as_int(item.get("RunTimeTicks"))
            runtime_sec = int(runtime_ticks / 10000000) if runtime_ticks else 0
            step("正在加载媒体库", True, chosen.get("label") or (
                "指定影片：" if target_id else ("换片：" if seq else "最新入库：")) + state["item"])
            step("正在浏览详情页", True, "《%s》 · 片长 %s%s" % (
                state["item"], fmt_pos(runtime_ticks),
                " · 已看 %.0f%%" % chosen.get("percent", 0)
                if chosen.get("percent") else ""))

            info = await _playback_info(client, base, headers, token, user_id, state["item_id"],
                                        profile,
                                        media_source_id=target_source_id if target_id else "")
            if not info:
                step("正在获取播放地址", False, "PlaybackInfo POST/GET 均失败")
                return {"ok": False, "msg": "无法获取播放链接", "reason": "session_failed",
                        "play_sec": 0, "bytes": 0, "item": state["item"]}
            play_session = info.get("play_session_id") or ""
            cap_mb = effective_cap_mb(account)
            cap_total = cap_mb * 1024 * 1024

            # 5) 首段拉流校验：同一影片可能返回多个媒体源，按顺序找到第一个能播的；
            # 全都失败才判不可播，避免首源失效时整次保活直接失败。
            candidates = info.get("sources") or [info]
            if target_source_id:
                matched = [c for c in candidates
                           if str(c.get("media_source_id") or "") == target_source_id]
                if not matched:
                    step("指定版本不可用", False,
                         "该影片当前没有可播放的指定版本，已停止，不会偷偷换成其它版本")
                    return {"ok": False, "msg": "指定版本不存在或当前不可播放",
                            "reason": "no_content", "play_sec": 0, "bytes": 0,
                            "item": state["item"]}
                candidates = matched
            selected = None
            ms_id = ""
            container = ""
            gate_bytes, gate_path = 0, ""
            gate_rate = 0.0
            live_stream = None
            attempts = []
            for index, candidate in enumerate(candidates, 1):
                candidate_id = str(candidate.get("media_source_id") or "")
                candidate_container = candidate.get("container") or ""
                candidate_name = candidate.get("name") or ("媒体源 %d" % index)
                candidate_rate = stream_rate_bytes(
                    _as_int(candidate.get("size")), _as_int(candidate.get("bitrate")), runtime_sec)
                open_limit = cap_total
                if duration_mode != "bytes" and candidate_rate > 0:
                    # 时间模式不受面板流量上限约束，首段连接就按整片码率留足空间，
                    # 避免连接刚开就被 20MB 之类的上限关掉。
                    open_limit = max(open_limit, int(max(runtime_sec, 7200) * candidate_rate)
                                     + 16 * 1024 * 1024)
                live, status, path = await _open_live_stream(
                    client, base, token, user_id, profile, state["item_id"],
                    candidate_id or state["item_id"], candidate_container,
                    play_session_id=play_session, limit=open_limit, rate=candidate_rate)
                if live is not None:
                    selected = candidate
                    ms_id, container = candidate_id, candidate_container
                    gate_bytes, gate_path = live.bytes, path
                    gate_rate = candidate_rate
                    live_stream = live
                    break
                attempts.append("%s（HTTP %s）" % (candidate_name, status or "无响应"))
                if index < len(candidates):
                    steps.append({"name": "切换媒体源", "ok": True,
                                  "detail": "%s 拉流失败，换下一个源（%d/%d）" % (
                                      candidate_name, index + 1, len(candidates))})
            if not selected:
                step("视频加载中", False, "所有媒体源均未取到数据：%s" % "、".join(attempts))
                return {"ok": False, "msg": "文件不可播（所有媒体源拉流校验失败），已中止会话上报",
                        "reason": "not_playable", "play_sec": 0, "bytes": 0, "item": state["item"]}

            size_bytes = _as_int(selected.get("size"))
            # STRM / HLS / M3U 这类来源只有壳或播放列表，拉流量天然偏小，
            # 后面按类型放宽最低拉流量门槛（判断不出来时保持普通规则）。
            stream_kind = unusual_source_kind(selected)
            bit_rate = _as_int(selected.get("bitrate"))
            play_sec = target_play_sec(duration_mode, dur, runtime_sec, bit_rate,
                                       cap_total, remaining_sec=budget_sec)
            desired_sec = target_play_sec(duration_mode, dur, 0, bit_rate,
                                          cap_total, remaining_sec=budget_sec)
            if not state.get("task_target_sec"):
                # 继续观看/指定剧集按“本次任务想看的时长”计算，片短就下一集补足；
                # 最新入库保持原逻辑，单部片按片长截断，进度条仍能走满。
                task_target = desired_sec if watch_mode in ("continue", "series") else play_sec
                state["task_target_sec"] = task_target
                state["task_total_sec"] = task_target
                state["task_watched_before"] = 0
                _set_live(key, job_id, plan_sec=task_target, watched_sec=0)
            elif not state.get("task_total_sec"):
                state["task_total_sec"] = state["task_target_sec"]
            step("规划本次观看", True, "%s：计划 %ss（%s）" % (
                duration_mode_label(duration_mode), play_sec, fmt_pos(play_sec * 10000000)))
            resume_ticks = max(0, _as_int(chosen.get("start_ticks")))
            if resume_ticks:
                start_ticks = resume_ticks
            elif chosen.get("fresh_start"):
                start_ticks = 0
            else:
                start_ticks = int(runtime_ticks * (0.02 + random.random() * 0.08)) if runtime_ticks else \
                    (60 + random.randint(0, 240)) * 10000000
            end_ticks = start_ticks + play_sec * 10000000
            ended = False
            if runtime_ticks:
                cap_ticks = int(runtime_ticks * 0.97)
                if start_ticks >= cap_ticks:
                    start_ticks = max(0, cap_ticks - min(play_sec, 60) * 10000000)
                if end_ticks > cap_ticks:
                    end_ticks = cap_ticks
                    play_sec = max(1, int((end_ticks - start_ticks) / 10000000))
                ended = end_ticks >= cap_ticks - 1000000
            episode_cap_sec = max(30, int(runtime_sec * 0.97)) if runtime_sec > 0 else 0
            plan_ended = bool(runtime_ticks) and episode_cap_sec > 0 and play_sec >= episode_cap_sec
            plan, plan_meta = build_plan(start_ticks, end_ticks, play_sec,
                                         weak_net=bool(options["weak_net"]),
                                         seek=bool(options["seek"]))
            # MKV 的索引在文件尾部。真实 SenPlayer 不单独探尾部；其它客户端保留旧逻辑。
            is_sen_player = str(profile.get("client") or "").lower() == "senplayer"
            if not is_sen_player and size_bytes > 0 and "mkv" in str(container or "").lower():
                tail_size = min(256 * 1024, size_bytes)
                try:
                    await _pull(
                        client, base, headers, token, state["item_id"],
                        ms_id or state["item_id"], max(0, size_bytes - tail_size), tail_size,
                        container, gate_path, play_session_id=play_session,
                        device_id=profile["device_id"], protocol=protocol)
                except Exception:
                    pass
            stream_rate = gate_rate or stream_rate_bytes(size_bytes, bit_rate, runtime_sec)
            if duration_mode == "bytes":
                state_cap = cap_bytes(size_bytes, bit_rate, play_sec, cap_mb)
            else:
                # 按时长范围 / 周期累计：只看时间，不按面板流量上限截断；
                # 有码率时按计划时长 + 读前缓冲估算，避免提前停流；码率未知时退到文件大小。
                state_cap = (time_budget_bytes(play_sec, stream_rate) if stream_rate > 0
                             else max(cap_total, size_bytes, 64 * 1024 * 1024))
            state.update(play_sec=play_sec, start_ticks=start_ticks, end_ticks=end_ticks,
                         media_source_id=ms_id, play_session_id=play_session,
                         play_method="DirectPlay" if "/original." in gate_path else "DirectStream",
                         cap=state_cap,
                         bytes=gate_bytes, stream_path=gate_path,
                         stream_rate=stream_rate,
                         audio_stream_index=_as_int(selected.get("audio_stream_index"), -1),
                         subtitle_stream_index=_as_int(selected.get("subtitle_stream_index"), -1))
            if live_stream is not None:
                # 首段校验时连接已经打开并可能读过一点；保持同一条连接，不再断开重开 Range。
                # 按时长模式把上限抬高到本次时间所需，避免 20 分钟没看完就因流量截断。
                live_stream.limit = (min(live_stream.limit, state["cap"])
                                     if duration_mode == "bytes"
                                     else max(live_stream.limit, state["cap"]))
            step("正在获取播放地址", True, "%s · 从 %s 开始播放（本次看 %ss）" % (
                selected.get("name") or "默认媒体源", fmt_pos(start_ticks), play_sec))

            buffered = "已缓冲 %.1fMB" % (gate_bytes / 1048576.0)
            if gate_path and "/stream" in gate_path:
                buffered += "（该站只放行 %s）" % gate_path.rsplit("/", 1)[-1]
            if len(candidates) > 1 and selected is not candidates[0]:
                buffered += "，已从首源切换到备用源"
            step("视频加载中", True, buffered)

            # 6) 起播
            body = _session_body(state, user_id, profile, state["start_ticks"])
            start_ok = False
            try:
                r = await _json_call(client, "POST",
                                     session_url(base, api_path(protocol, "/Sessions/Playing"),
                                                 profile, token, user_id),
                                     dict(headers, **{"Content-Type": "application/json"}), body)
                start_ok = _http_ok(r["status"])
                step("开始观看", start_ok, "《%s》 · 从 %s 起播（HTTP %s）" % (
                    state["item"], fmt_pos(state["start_ticks"]), r["status"]))
            except Exception as error:
                step("开始观看", False, type(error).__name__)
            if not start_ok:
                if live_stream is not None:
                    await live_stream.stop()
                return {"ok": False, "msg": "播放会话建立失败", "reason": "session_failed",
                        "play_sec": 0, "bytes": state["bytes"], "item": state["item"]}
            session_started = _monotonic()

            if plan_meta.get("buffer_ticks"):
                steps.append({"name": "起播缓冲", "ok": True,
                              "detail": "网络有点慢，前 %d 跳按 45%% 速度加载" % plan_meta["buffer_ticks"]})
            for seek in plan_meta.get("seeks") or []:
                steps.append({"name": "拖动进度条", "ok": True,
                              "detail": "第 %d 跳快进了 %ss" % (seek["tick"], seek["jump"])})

            # 7) 心跳 + 单条长连接持续取流
            hb_ok = 0
            hb_fail = 0
            heartbeat_failure = ""
            hb_skipped = 0
            watched_steps = 0
            stream_warned = False
            stream_limited = False
            cancelled = False
            last_bytes = state["bytes"]
            buffer_ticks = _as_int(plan_meta.get("buffer_ticks"))
            seek_ticks = {int(s.get("tick") or 0): int(s.get("jump") or 0)
                          for s in (plan_meta.get("seeks") or [])}

            for index, pos in enumerate(plan):
                beat_delay = heartbeat_delay(index)
                await asyncio.sleep(beat_delay)
                if job_id and _job_cancelled(db, job_id):
                    cancelled = True
                    break
                watched_steps = index + 1
                label = "正常观看中"
                stall = False
                if index < buffer_ticks:
                    label = "起播缓冲中，网络有点慢"
                elif index + 1 in seek_ticks:
                    label = "拖动进度条 +%ss" % seek_ticks[index + 1]
                current_bytes = live_stream.bytes if live_stream is not None else last_bytes
                got_now = max(0, current_bytes - last_bytes)
                state["bytes"] = current_bytes
                last_bytes = current_bytes
                stream_status = 0
                if live_stream is not None and live_stream.error and not stream_warned:
                    stream_warned = True
                    stream_status = live_stream.error
                if got_now <= 0 and stream_status not in (0, -1):
                    stall = True
                    steps.append({"name": "网络卡顿", "ok": True,
                                  "detail": "拉流中断（%s），缓冲一下再继续" % stream_status})
                elif got_now <= 0 and options["weak_net"] \
                        and index > 2 and random.random() < 0.15:
                    stall = True
                    steps.append({"name": "网络卡顿", "ok": True, "detail": "网络抖动，缓冲一下"})
                if duration_mode == "bytes" and state["bytes"] >= state["cap"] and not stream_limited:
                    stream_limited = True
                    steps.append({"name": "拉流达上限", "ok": True,
                                  "detail": "已拉 %.1fMB，停止拉流，心跳继续"
                                            % (state["bytes"] / 1048576.0)})
                if stall and index < len(plan) - 1:
                    label = "网络卡顿，正在缓冲…"
                    await asyncio.sleep(random.uniform(*STALL_RANGE))
                # 真实播放器首跳可能明显晚于起播；弱网起播按 45% 速度折算，
                # 且不超过下一拍，避免第二拍位置回退。
                beat_pos = pos
                if index == 0:
                    speed = 0.45 if buffer_ticks else 1.0
                    beat_pos = int(state["start_ticks"]) + int(round(beat_delay * 10000000 * speed))
                    beat_pos = min(int(state["end_ticks"]), beat_pos)
                    if len(plan) > 1:
                        beat_pos = min(beat_pos, int(plan[1]) - 10000000)
                    beat_pos = max(int(state["start_ticks"]), beat_pos)
                if hb_skipped < HB_DROP_MAX and should_drop_heartbeat(index, len(plan)):
                    hb_skipped += 1
                else:
                    try:
                        r = await _json_call(client, "POST",
                                             session_url(base, api_path(protocol, "/Sessions/Playing/Progress"),
                                                         profile, token, user_id),
                                             dict(headers, **{"Content-Type": "application/json"}),
                                             _session_body(state, user_id, profile, beat_pos))
                        if _http_ok(r["status"]):
                            hb_ok += 1
                        else:
                            hb_fail += 1
                            if not heartbeat_failure:
                                heartbeat_failure = "HTTP %s" % r.get("status", "无响应")
                    except Exception as error:
                        hb_fail += 1
                        if not heartbeat_failure:
                            heartbeat_failure = type(error).__name__
                elapsed = watched_steps * HEARTBEAT_SEC
                watched_total = _as_int(state.get("task_watched_before")) + elapsed
                _update_job(db, job_id, steps=steps, elapsed=elapsed, bytes_read=state["bytes"])
                _set_live(key, job_id,
                          current="%s · 《%s》 %s%s" % (
                              label, state["item"], fmt_pos(beat_pos),
                              " · 已拉流 %.1fMB" % (state["bytes"] / 1048576.0) if state["bytes"] else ""),
                          steps=list(steps), progress=task_progress(watched_total, state.get("task_total_sec")),
                          item=state["item"], bytes=state["bytes"], watched_sec=watched_total)
            disconnect = None
            observed_sec = max(0, int(round(_monotonic() - session_started)))
            if live_stream is not None:
                state["bytes"] = live_stream.bytes

                async def _disconnect_stream():
                    await live_stream.stop()
                    state["bytes"] = live_stream.bytes

                disconnect = _disconnect_stream
            stream_bytes = _as_int(state["bytes"])
            min_stream = minimum_stream_bytes(play_sec, stream_rate,
                                              size_bytes, _as_int(state.get("cap")))
            stream_ok = stream_threshold_ok(stream_bytes, min_stream, stream_kind)
            if stream_kind:
                stream_note = "，%s 来源不按 %.2fMB 门槛判断" % (
                    stream_kind.upper(), min_stream / 1048576.0)
            else:
                stream_note = "，最低要求 %.2fMB" % (min_stream / 1048576.0)
            heartbeat_detail = "心跳 %d 成功 / %d 失败，丢拍 %d" % (
                hb_ok, hb_fail, hb_skipped)
            if heartbeat_failure:
                heartbeat_detail += "；首次失败 %s" % heartbeat_failure
            step("本次观看结束", hb_ok > 0 and stream_ok,
                 "已看 %ss（%s；拉流 %.2fMB%s）%s" % (
                     play_sec, heartbeat_detail, stream_bytes / 1048576.0,
                     stream_note,
                     "，中途被取消" if cancelled else ""))

            # 8) 停止 + 结尾操作（取消/异常也走这里；清理/标记/保留由任务配置决定）
            await _stop(client, base, headers, token, state, user_id, profile,
                        step, cancelled, options["ending"], disconnect=disconnect)

            if cancelled:
                return {"ok": False, "msg": "任务已被取消（会话已收尾）", "reason": "cancelled",
                        "play_sec": 0, "bytes": state["bytes"], "item": state["item"]}
            if hb_ok == 0:
                return {"ok": False,
                        "msg": "播放会话已建立，但播放进度心跳全部失败；运行约 %ss，观看记录未确认（%s；拉流 %.2fMB）" % (
                            observed_sec, heartbeat_detail, stream_bytes / 1048576.0),
                        "reason": "heartbeat_failed", "play_sec": 0,
                        "observed_sec": observed_sec, "heartbeat_failure": heartbeat_failure,
                        "bytes": stream_bytes, "item": state["item"]}
            if not stream_ok:
                if stream_bytes <= 0:
                    reason, msg = "no_data", "心跳成功但未收到任何媒体数据"
                else:
                    reason, msg = "stream_short", "拉流不足，低于本次观看的最低要求"
                return {"ok": False,
                        "msg": "%s（已读 %.2fMB / 最低 %.2fMB；%s）" % (
                            msg, stream_bytes / 1048576.0, min_stream / 1048576.0,
                            heartbeat_detail),
                        "reason": reason, "play_sec": 0, "bytes": stream_bytes,
                        "item": state["item"]}
            state["task_watched_before"] = _as_int(state.get("task_watched_before")) \
                + min(play_sec, watched_steps * HEARTBEAT_SEC)
            return {"ok": True, "msg": "已看 %ss" % play_sec, "reason": "",
                    "play_sec": play_sec, "bytes": stream_bytes, "item": state["item"],
                    "stream_kind": stream_kind,
                    "ended": bool(ended), "plan_ended": bool(plan_ended),
                    "selection": chosen}

        # 9) 按模式串起来：quota / 继续观看 / 指定剧集不够时长就继续下一集，
        #    其余模式保持原逻辑只播一部。
        total_play = 0
        total_observed = 0
        total_bytes = 0
        done_items: List[str] = []
        stream_kinds: List[str] = []
        used_ids: set = set()
        stop_reason = ""
        failed_attempts = 0
        max_items = 1 if target_id else (
            WATCH_MAX_ITEMS if watch_mode in ("continue", "series") or duration_mode == "quota"
            else 1)
        for seq in range(max_items):
            budget = None
            if duration_mode == "quota":
                budget = int(state.get("task_target_sec") or 0) - total_play
            elif state.get("task_target_sec"):
                budget = int(state["task_target_sec"]) - total_play
            if target_id:
                # 指定影片只播这一部；周期还有剩余就按剩余时长，已达标则按任务目标时长。
                if duration_mode == "quota":
                    budget = budget if budget is not None and budget >= 10 else None
            elif budget is not None and budget < 10:
                break
            chosen = await select_candidate(seq)
            if not chosen:
                if seq == 0:
                    stop_reason = "no_content"
                else:
                    step("本剧已到最后一集", True, "已没有下一集，本次任务结束")
                break
            if seq:
                step("继续看下一部" if duration_mode == "quota" else "继续看下一集", True,
                     "还差 %d 秒，接着看《%s》" % (
                         max(0, budget or 0), chosen["item"].get("Name") or "下一集"))
            state["last_selection"] = chosen
            one = await watch_one(seq, budget, used_ids, chosen)
            total_play += _as_int(one.get("play_sec"))
            total_observed += _as_int(one.get("observed_sec"))
            total_bytes += _as_int(one.get("bytes"))
            if one.get("item"):
                done_items.append(str(one["item"]))
            if not one.get("ok"):
                reason = str(one.get("reason") or "session_failed")
                # 当前集所有版本都播不了时，继续下一集；最多连续跳过 3 集，避免整剧坏源空转。
                if reason in ("not_playable", "no_content") and \
                        watch_mode in ("continue", "series") and failed_attempts < 2:
                    failed_attempts += 1
                    step("换下一集", True, "当前集所有版本都播不了，尝试下一集")
                    continue
                stop_reason = reason
                break
            failed_attempts = 0
            if one.get("stream_kind") and one["stream_kind"] not in stream_kinds:
                stream_kinds.append(str(one["stream_kind"]))
            if watch_mode == "series" and one.get("ok"):
                state["series_last_watched_id"] = str(state.get("item_id") or "")
                state["series_last_watched_label"] = str(one.get("item") or "")
                state["series_last_watched_ended"] = bool(one.get("ended"))
            if watch_mode == "series" and one.get("ended") and \
                    str(state.get("item_id") or "") == str(state.get("series_last_id") or ""):
                state["series_finished"] = True
                state["series_finished_name"] = str(
                    account.get("watch_series_name") or one.get("item") or "")[:160]
            episode_ended = bool(one.get("ended"))
            if not episode_ended and watch_mode == "continue" and duration_mode == "quota":
                # target_play_sec() 按整秒截断单集片长上限，与原始 cap_ticks 的小数位最多差 1 秒；
                # 累计时长 + 继续观看按单集计划口径判断接播，原始 cap_ticks 仍用于播放位置和断点。
                episode_ended = bool(one.get("plan_ended"))
            if not episode_ended:
                break
            if duration_mode != "quota" and state.get("task_target_sec") and \
                    total_play + 10 >= int(state["task_target_sec"]):
                break
            if watch_mode not in ("continue", "series") and duration_mode != "quota":
                break

        item_label = "、".join(done_items)[:120]
        if stop_reason == "cancelled":
            return {"ok": False, "msg": "任务已被取消（会话已收尾）", "steps": steps,
                    "reason": "cancelled", "item": item_label,
                    "play_sec": total_play, "bytes": total_bytes}
        if total_play <= 0 and state.get("series_finished"):
            return {"ok": True, "msg": "指定剧集已看完，没有下一集，任务已切回最新入库",
                    "steps": steps, "reason": "", "item": item_label,
                    "play_sec": 0, "bytes": total_bytes,
                    "series_finished": True,
                    "series_finished_name": str(state.get("series_finished_name") or "")[:160],
                    "series_id": str(state.get("series_id") or ""),
                    "watch_next_episode_label": ""}
        if total_play <= 0:
            reason = stop_reason or "session_failed"
            if reason == "heartbeat_failed":
                msg = "播放会话已建立，但播放进度心跳失败；运行约 %ss，观看记录未确认" % total_observed
            else:
                msg = "本次未能建立观看会话"
            return {"ok": False, "msg": msg, "steps": steps,
                    "reason": reason, "item": item_label,
                    "play_sec": 0, "observed_sec": total_observed, "bytes": total_bytes,
                    "series_finished": bool(state.get("series_finished")),
                    "series_finished_name": str(state.get("series_finished_name") or "")[:160],
                    "series_id": str(state.get("series_id") or ""),
                    "watch_next_episode_label": str(state.get("series_next_episode_label") or "")}

        msg = "观看完成（%ss，%d 部，拉流 %.1fMB）" % (
            total_play, len(done_items), total_bytes / 1048576.0)
        if duration_mode == "quota":
            watched = quota["watched_sec"] + total_play
            msg += "；%d 天累计 %.1f/%d 分钟" % (
                quota["days"], watched / 60.0, quota["target_sec"] // 60)
            step("观看时长任务", True, "%d 天累计 %.1f/%d 分钟" % (
                quota["days"], watched / 60.0, quota["target_sec"] // 60))
        next_label = ""
        if watch_mode == "series" and not state.get("series_finished"):
            episodes = state.get("series_episodes") or []
            watched_id = str(state.get("series_last_watched_id") or "")
            if watched_id and episodes:
                if not state.get("series_last_watched_ended"):
                    next_label = str(state.get("series_last_watched_label") or "")
                else:
                    nxt = next_episode_of(episodes, watched_id)
                    next_label = episode_label(nxt) if nxt else "本剧已到最后一集"
            elif state.get("series_next_episode_label"):
                next_label = str(state["series_next_episode_label"])
        if state.get("series_finished"):
            msg += "；指定剧集已看完，任务已切回最新入库"
        stream_note = stream_kind_summary(stream_kinds)
        if stream_note:
            msg += "；" + stream_note
        return {"ok": True, "msg": msg, "steps": steps, "reason": "",
                "item": item_label, "play_sec": total_play, "bytes": total_bytes,
                "series_finished": bool(state.get("series_finished")),
                "series_finished_name": str(state.get("series_finished_name") or "")[:160],
                "series_id": str(state.get("series_id") or ""),
                "watch_next_episode_label": next_label}


def _hills_session_query(profile: dict, token: str, user_id: str) -> str:
    auth = build_headers(profile, token, user_id).get("X-Emby-Authorization", "")
    params = {
        "reqformat": "json",
        "UserId": user_id,
        "X-Emby-Authorization": auth,
        "X-Emby-Client": profile.get("client") or "",
        "X-Emby-Device-Name": profile.get("device") or "",
        "X-Emby-Device-Id": profile.get("device_id") or "",
        "X-Emby-Client-Version": profile.get("version") or "",
        "X-Emby-Language": "zh-cn",
        "X-Emby-Token": token,
    }
    return urlencode(params)


def session_url(base: str, path: str, profile: dict, token: str = "", user_id: str = "") -> str:
    """真实客户端的三件套 query 各自不同，不能统一成 SenPlayer；Jellyfin 不带 Emby 特化 query。"""
    if normalize_protocol((profile or {}).get("protocol")) == "jellyfin":
        return base + path
    client = str(profile.get("client") or "").strip().lower()
    if client == "senplayer":
        query = SESSION_PLAYING_QUERY
    elif client == "hills":
        query = _hills_session_query(profile, token, user_id)
    else:
        # Rex / Lenna / EPlayerX / CapyPlayer / Yamby / Forward 都不带 query。
        query = ""
    return base + path + (("?" + query) if query else "")


def _session_body(state: dict, user_id: str, profile: dict, pos_ticks: int) -> dict:
    if normalize_protocol((profile or {}).get("protocol")) == "jellyfin":
        # Jellyfin 的 PlaybackStartInfo / Progress / StopInfo 以 Authorization 里的
        # DeviceId 认会话，不携带 Emby 专属字段；多出来的字段会被服务端忽略，
        # 这里仍按 Jellyfin DTO 只发送有效字段，避免版本升级后校验变严。
        return {
            "ItemId": state["item_id"],
            "MediaSourceId": state["media_source_id"] or state["item_id"],
            "PlaySessionId": state["play_session_id"],
            "PlayMethod": state.get("play_method") or "DirectPlay",
            "CanSeek": True,
            "IsPaused": False,
            "PositionTicks": pos_ticks,
            "PlaybackStartTimeTicks": _as_int(state.get("start_ticks")),
            "AudioStreamIndex": _as_int(state.get("audio_stream_index"), -1),
            "SubtitleStreamIndex": _as_int(state.get("subtitle_stream_index"), -1),
            "VolumeLevel": 100,
            "IsMuted": False,
            "RepeatMode": "RepeatNone",
        }
    return {
        "ItemId": state["item_id"],
        "MediaSourceId": state["media_source_id"] or state["item_id"],
        "PlaySessionId": state["play_session_id"],
        "UserId": user_id,
        "DeviceId": profile["device_id"],
        "Client": profile["client"],
        "Version": profile["version"],
        "PlayMethod": state.get("play_method") or "DirectPlay",
        "CanSeek": True,
        "IsPaused": False,
        "QueueableMediaTypes": ["Video"],
        "PositionTicks": pos_ticks,
        "PlaybackPositionTicks": pos_ticks,
        "PlaybackStartTimeTicks": _as_int(state.get("start_ticks")),
        "AudioStreamIndex": _as_int(state.get("audio_stream_index"), -1),
        "SubtitleStreamIndex": _as_int(state.get("subtitle_stream_index"), -1),
        "VolumeLevel": 100,
        "IsMuted": False,
        "RepeatMode": "RepeatNone",
    }


async def _stop(client, base: str, headers: dict, token: str, state: dict, user_id: str,
                profile: dict, step, cancelled: bool, ending: str = "clean",
                disconnect=None) -> None:
    """停止播放后按结尾操作收尾：清理进度 / 标记看完 / 保留进度。

    三条路径都复用 build_headers(profile) 生成的同一套 UA / Client / Device / DeviceId，
    不在这里另拼请求头。真实 SenPlayer 先发 Stopped，连接还会停留一小会儿再断。
    """
    ending = normalize_ending_action(ending)
    protocol = normalize_protocol((profile or {}).get("protocol"))
    if ending == "random":
        ending = random.choice(ending_choices(state.get("watch_mode")))
    if state.get("watch_mode") == "series" and ending == "clean":
        ending = "keep"
        step("指定剧集不清理进度", True, "已按保留进度处理，下一次才能接着看")
    try:
        r = await _json_call(client, "POST",
                             session_url(base, api_path(protocol, "/Sessions/Playing/Stopped"),
                                         profile, token, user_id),
                             dict(headers, **{"Content-Type": "application/json"}),
                             _session_body(state, user_id, profile, state["end_ticks"]))
        step("正在退出播放", _http_ok(r["status"]),
             "Stopped → %s%s" % (r["status"], "（任务取消）" if cancelled else ""))
    except Exception as error:
        step("正在退出播放", False, type(error).__name__)
    if disconnect is not None:
        await asyncio.sleep(STOP_DISCONNECT_DELAY_SEC)
        try:
            await disconnect()
        except Exception:
            pass
    if ending == "keep":
        step("保留观看进度", True, "已停止播放，保留当前续播位置（未修改 UserData）")
        return
    if ending == "mark":
        try:
            r = await _json_call(
                client, "POST",
                _played_items_url(protocol, base, user_id, state["item_id"], token),
                dict(headers, **{"Content-Type": "application/json"}))
            step("已标记看完", _http_ok(r["status"]),
                 "PlayedItems → %s（%s 官方标记已看接口）" % (r["status"], protocol_label(protocol)))
        except Exception as error:
            step("已标记看完", False, type(error).__name__)
        return
    # 等 Stopped 异步落库后再清，避免把刚写进去的记录又留下
    await asyncio.sleep(CLEAN_DELAY_SEC)
    try:
        r = await _json_call(client, "POST",
                             _userdata_url(protocol, base, user_id, state["item_id"], token),
                             dict(headers, **{"Content-Type": "application/json"}),
                             {"Played": False, "PlayCount": 0, "ResumePositionTicks": 0,
                              "PlaybackPositionTicks": 0, "PlayedPercentage": 0})
        step("已清除观看记录", _http_ok(r["status"]),
             "已重置播放状态/播放次数/续播进度（UserData → %s）" % r["status"])
    except Exception as error:
        step("已清除观看记录", False, type(error).__name__)


async def _abort_job(db, job_row, note: str) -> None:
    """自愈/超时：把残留会话补发 Stopped，并尽量清掉观看记录"""
    account = get_account(db, job_row["account_id"])
    if not account:
        return
    profile = profile_of(account)
    protocol = protocol_of(account)
    base = _account_base(account)
    headers = build_headers(profile)
    token = str(account.get("api_key") or account.get("access_token") or "")
    if token:
        headers = build_headers(profile, token, str(account.get("user_id") or ""))
    state = {"item_id": job_row["item_id"], "media_source_id": job_row["media_source_id"],
             "play_session_id": job_row["play_session_id"], "end_ticks": job_row["end_ticks"]}
    body = _session_body(state, account.get("user_id") or "", profile, state["end_ticks"])
    try:
        try:
            proxy = watch_proxy_for(account)
        except ValueError as error:
            log.warning("观看保号自愈用出口不可用，跳过清理，避免换 IP 误操作：%s", error)
            return
        client_kwargs = {"timeout": httpx.Timeout(10.0, read=20.0), "trust_env": False}
        if proxy:
            client_kwargs["proxy"] = proxy
        async with httpx.AsyncClient(**client_kwargs) as client:
            if not token and account.get("username"):
                token, account["user_id"], _ok, _detail = await _login(client, base, headers, account)
                if not token:
                    return
                headers = build_headers(profile, token, str(account.get("user_id") or ""))
            await _json_call(client, "POST",
                             session_url(base, api_path(protocol, "/Sessions/Playing/Stopped"),
                                         profile, token, str(account.get("user_id") or "")),
                             dict(headers, **{"Content-Type": "application/json"}), body)
            # 自愈只补 Stopped；保留进度 / 标记看完不在异常恢复里擅自改 UserData
            if normalize_ending_action(account.get("ending_action")) == "clean" \
                    and normalize_watch_mode(account.get("watch_mode")) != "series" \
                    and account.get("user_id"):
                await asyncio.sleep(1.2)
                await _json_call(client, "POST",
                                 _userdata_url(protocol, base, str(account["user_id"]),
                                               str(job_row["item_id"]), token),
                                 dict(headers, **{"Content-Type": "application/json"}),
                                 {"Played": False, "PlayCount": 0, "ResumePositionTicks": 0,
                                  "PlaybackPositionTicks": 0, "PlayedPercentage": 0})
    except Exception:
        log.warning("观看保号自愈失败 job=%s", job_row["id"], exc_info=True)


RECOVER_DELAY_RANGE = (300, 600)   # 服务刚起来先等 5~10 分钟，避开重启后的网络抖动


def delay_overdue_accounts(db) -> int:
    """服务重启/升级后，把已经到期的账号往后推 5~10 分钟再跑。

    刚恢复时网络、DNS、上游鉴权都可能还没热，直接跑很容易失败，
    失败一次又要等 retry_hours，反而更慢。延迟会写回 next_run_at，
    所以反复重启也不会把排队越推越远（延迟后就不再是「已到期」）。
    """
    now = _now()
    delayed = 0
    for row in db.execute("SELECT * FROM emby_accounts WHERE enabled=1").fetchall():
        if row["retry_at"] and now < row["retry_at"]:
            continue
        if row["circuit_until"] and now < row["circuit_until"]:
            continue
        next_at = row["next_run_at"] or 0
        if next_at and now >= next_at:
            wait = random.randint(*RECOVER_DELAY_RANGE)
            db.execute("UPDATE emby_accounts SET next_run_at=?, last_detail=? WHERE id=?",
                       (now + wait,
                        "服务刚恢复，延迟 %d 分钟再开始（避开刚启动时的网络波动）" % max(1, wait // 60),
                        row["id"]))
            delayed += 1
    db.commit()
    return delayed


async def startup_recover(db, key: str, notify=None) -> int:
    """进程重启后清理上一次残留的 running 任务，并把到期账号延后 5~10 分钟"""
    rows = db.execute("SELECT * FROM emby_jobs WHERE status='running'").fetchall()
    count = 0
    for row in rows:
        db.execute("UPDATE emby_jobs SET status='interrupted', updated_at=? WHERE id=?",
                   (_now(), row["id"]))
        db.commit()
        try:
            await _abort_job(db, row, "进程重启")
        except Exception:
            pass
        db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
                   "VALUES(?,0,?,?,?,?, '[]', ?)",
                   (row["account_id"], "进程重启，已补发 Stopped 并清理残留会话",
                    row["item_name"], row["play_sec"], row["bytes_read"], _now()))
        db.execute("DELETE FROM emby_jobs WHERE id=?", (row["id"],))
        count += 1
    db.commit()
    delay_overdue_accounts(db)
    return count


# ---------------------------------------------------------------- HTTP 细节
def _with_key(url: str, token: str, protocol: str = "emby") -> str:
    """补查询串 token：Emby 沿用 api_key + X-Emby-Token；Jellyfin 只带 api_key。

    请求头仍由 build_headers() 负责，查询串只作为兼容兜底。
    """
    if not token:
        return url
    sep = "&" if "?" in url else "?"
    query = "api_key=" + quote(token, safe="")
    if normalize_protocol(protocol) != "jellyfin":
        query += "&X-Emby-Token=" + quote(token, safe="")
    return url + sep + query


def _user_url(protocol: str, base: str, suffix: str) -> str:
    return base + api_path(protocol, suffix)


def _users_verify_url(protocol: str, base: str, user_id: str) -> str:
    if user_id:
        return _user_url(protocol, base, "/Users/" + quote(user_id, safe=""))
    return _user_url(protocol, base, "/Users/Me")


def _items_url(protocol: str, base: str, user_id: str, token: str,
               params: Optional[dict] = None) -> str:
    """用户媒体库条目查询：Emby 走 /emby/Users/{id}/Items，Jellyfin 走 /Items?userId=...。"""
    query = dict(params or {})
    if normalize_protocol(protocol) == "jellyfin":
        if user_id and "userId" not in query:
            query["userId"] = user_id
        endpoint = base + "/Items"
    else:
        endpoint = (base + "/emby/Users/%s/Items" % quote(user_id, safe="")) \
            if user_id else (base + "/emby/Items")
    qs = urlencode(query)
    return _with_key(endpoint + (("?" + qs) if qs else ""), token, protocol)


def _played_items_url(protocol: str, base: str, user_id: str, item_id: str, token: str) -> str:
    if normalize_protocol(protocol) == "jellyfin":
        url = base + "/UserPlayedItems/%s?%s" % (
            quote(item_id, safe=""), urlencode({"userId": user_id}))
        return _with_key(url, token, protocol)
    return _with_key(base + "/emby/Users/%s/PlayedItems/%s" % (user_id, item_id), token, protocol)


def _userdata_url(protocol: str, base: str, user_id: str, item_id: str, token: str) -> str:
    if normalize_protocol(protocol) == "jellyfin":
        url = base + "/UserItems/%s/UserData?%s" % (
            quote(item_id, safe=""), urlencode({"userId": user_id}))
        return _with_key(url, token, protocol)
    return _with_key(base + "/emby/Users/%s/Items/%s/UserData" % (user_id, item_id), token, protocol)


def _item_detail_urls(protocol: str, base: str, user_id: str, item_id: str,
                      token: str = "", fields: str = "") -> list:
    """单个条目详情 URL：Jellyfin 走 /Items/{id}?userId=...，Emby 保持用户路径优先。"""
    protocol = normalize_protocol(protocol)
    item_path = quote(str(item_id or ""), safe="")
    urls = []
    if protocol == "jellyfin":
        query = {}
        if user_id:
            query["userId"] = user_id
        if fields:
            query["Fields"] = fields
        url = base + "/Items/" + item_path + (("?" + urlencode(query)) if query else "")
        urls.append(_with_key(url, token, protocol))
        return urls
    query = {"Fields": fields} if fields else {}
    qs = ("?" + urlencode(query)) if query else ""
    if user_id:
        urls.append(_with_key(
            base + "/emby/Users/%s/Items/%s" % (quote(user_id, safe=""), item_path) + qs,
            token, protocol))
    urls.append(_with_key(base + "/emby/Items/%s" % item_path + qs, token, protocol))
    return urls


async def _json_call(client, method: str, url: str, headers: dict, payload=None) -> dict:
    r = await client.request(method, url, headers=headers, json=payload) if payload is not None \
        else await client.request(method, url, headers=headers)
    text = r.text
    data = None
    try:
        data = r.json()
    except Exception:
        data = None
    log.debug("[emby-ka] %s %s → %s", method, redact(url), r.status_code)
    return {"status": r.status_code, "data": data, "text": text}


async def _login(client, base: str, headers: dict, account: dict) -> Tuple[str, str, bool, str]:
    try:
        protocol = protocol_of(account)
        r = await _json_call(client, "POST",
                             base + api_path(protocol, "/Users/AuthenticateByName"),
                             dict(headers, **{"Content-Type": "application/json"}),
                             {"Username": account.get("username") or "",
                              "Pw": account.get("password") or ""})
        data = r.get("data") or {}
        token = str(data.get("AccessToken") or "")
        user_id = str((data.get("User") or {}).get("Id") or "")
        if token:
            return token, user_id, True, "AuthenticateByName → %s" % r["status"]
        return "", "", False, "AuthenticateByName → %s（账号密码错误或站点拒绝）" % r["status"]
    except Exception as error:
        return "", "", False, "登录异常: %s" % type(error).__name__


# 真实客户端登录后会同步一次能力，服务端会话列表里才不是 PlayableMediaTypes=[]。
CAPABILITIES_COMMANDS = (
    "Play", "Pause", "Unpause", "Stop", "Seek", "MoveUp", "MoveDown", "MoveLeft",
    "MoveRight", "PageUp", "PageDown", "PreviousTrack", "NextTrack", "Select", "Back",
    "ToggleContextMenu", "ToggleOsd", "ToggleOsdMenu", "VolumeUp", "VolumeDown",
    "Mute", "Unmute", "ToggleMute", "SetVolume", "SetAudioStreamIndex",
    "SetSubtitleStreamIndex", "SetRepeatMode", "SetShuffleQueue", "PlayMediaSource",
    "PlayTrailers", "PlayState", "DisplayMessage", "SetMaxStreamingBitrate",
    "SetPlaybackOrder",
)


async def _report_capabilities(client, base: str, headers: dict, token: str,
                               protocol: str = "emby") -> bool:
    """按真实播放器上报可播放类型和遥控命令；失败不阻断观看。"""
    if not token:
        return False
    body = {
        "PlayableMediaTypes": ["Audio", "Video"],
        "SupportedCommands": list(CAPABILITIES_COMMANDS),
        "SupportsMediaControl": True,
        "SupportsPersistentIdentifier": True,
        "SupportsContentUploading": False,
        "SupportsSync": False,
    }
    try:
        r = await _json_call(
            client, "POST", base + api_path(protocol, "/Sessions/Capabilities/Full"),
            dict(headers, **{"Content-Type": "application/json"}), body)
        return _http_ok(r["status"])
    except Exception:
        return False


async def search_items(db, account: dict, query: str, limit: int = 20) -> dict:
    """搜索当前账号媒体库里的电影 / 单集，供手动保活指定影片。

    Emby 官方接口：GET /Users/{UserId}/Items
    关键参数：SearchTerm、Recursive=true、IncludeItemTypes=Movie,Episode、
    Limit、Fields=RunTimeTicks,ProductionYear,Overview。请求身份仍统一走
    build_headers(profile)，与登录、播放、停止、结尾操作保持同一套 UA / 设备参数。
    """
    query = str(query or "").strip()
    if not query:
        raise ValueError("搜索关键词不能为空")
    if len(query) > 80:
        raise ValueError("搜索关键词最多 80 个字符")
    if httpx is None:
        raise ValueError("缺少 httpx 依赖")
    limit = max(1, min(120, _as_int(limit, 20)))
    profile = profile_of(account)
    protocol = protocol_of(account)
    base = _account_base(account)
    if not base:
        raise ValueError("账号未配置站点地址")
    headers = build_headers(profile)
    try:
        proxy = watch_proxy_for(account)
    except ValueError as error:
        raise ValueError(str(error)) from None
    client_kwargs = {"timeout": httpx.Timeout(10.0, read=30.0),
                     "follow_redirects": True, "trust_env": False}
    if proxy:
        client_kwargs["proxy"] = proxy
    async with httpx.AsyncClient(**client_kwargs) as client:
        token = str(account.get("api_key") or "").strip()
        user_id = str(account.get("user_id") or "").strip()
        if token:
            headers = build_headers(profile, token, user_id)
        if not token:
            token = str(account.get("access_token") or "").strip()
            if token:
                headers = build_headers(profile, token, user_id)
                try:
                    verify_url = _users_verify_url(protocol, base, user_id)
                    r = await _json_call(client, "GET", _with_key(verify_url, token, protocol), headers)
                    if r["status"] in (401, 403):
                        token = ""
                        headers = build_headers(profile)
                    elif not user_id and r["status"] == 200 and isinstance(r["data"], dict):
                        user_id = str(r["data"].get("Id") or "")
                        if user_id:
                            headers = build_headers(profile, token, user_id)
                except Exception:
                    token = ""
                    headers = build_headers(profile)
            if not token:
                if not account.get("username"):
                    raise ValueError("未配置 API Key 或账号密码")
                token, user_id, login_ok, login_detail = await _login(
                    client, base, headers, account)
                if not login_ok:
                    raise ValueError("账号登录失败：%s" % login_detail)
                db.execute("UPDATE emby_accounts SET access_token=?, user_id=? WHERE id=?",
                           (token, user_id, account["id"]))
                db.commit()
                headers = build_headers(profile, token, user_id)
        if not user_id:
            try:
                r = await _json_call(
                    client, "GET", _with_key(_user_url(protocol, base, "/Users"), token, protocol), headers)
                items = r["data"] if isinstance(r["data"], list) else []
                if not items and protocol == "jellyfin":
                    r = await _json_call(
                        client, "GET", _with_key(_user_url(protocol, base, "/Users/Me"), token, protocol),
                        headers)
                    if r.get("status") == 200 and isinstance(r.get("data"), dict):
                        items = [r["data"]]
                if items and not user_id:
                    user_id = str(items[0].get("Id") or "")
                    db.execute("UPDATE emby_accounts SET user_id=? WHERE id=?",
                               (user_id, account["id"]))
                    db.commit()
                    headers = build_headers(profile, token, user_id)
            except Exception:
                pass

        def make_url(params: dict, token: str) -> str:
            return _items_url(protocol, base, user_id, token, params)

        async def fetch(params: dict, token: str) -> dict:
            url = make_url(params, token)
            try:
                return await _json_call(client, "GET", url, headers)
            except Exception as error:
                raise ValueError("搜索请求失败：%s" % type(error).__name__) from None

        def is_strm_source(source: dict) -> bool:
            """STRM 在 Emby 里可能只有壳、没有可播放的视频流；既然播放会失败，就不当版本展示。"""
            for key in ("Container", "Path", "Name", "Protocol"):
                value = str(source.get(key) or "").strip().lower()
                if not value:
                    continue
                if value == "strm" or value.endswith(".strm") or value.endswith(" strm"):
                    return True
            return False

        def version_from_source(source: dict, item_id: str, item_name: str,
                                fallback_runtime: int) -> dict:
            video = {}
            for stream in (source.get("MediaStreams") or []):
                if isinstance(stream, dict) and str(stream.get("Type") or "").lower() == "video":
                    video = stream
                    break
            height = _as_int(video.get("Height"))
            width = _as_int(video.get("Width"))
            if height >= 2000:
                quality = "4K"
            elif height >= 1400:
                quality = "2K"
            elif height >= 1000:
                quality = "1080p"
            elif height >= 700:
                quality = "720p"
            elif height > 0:
                quality = "%dp" % height
            else:
                # MediaSource.Name 可能只是文件名，不是画质；没有视频流高度就如实显示未知。
                quality = "未知" if source else "默认"
            video_range = str(video.get("VideoRange") or "").upper()
            if height > 0 and ("DOLBY" in video_range or "DV" in video_range):
                quality += " DV"
            elif height > 0 and video_range in ("HDR", "HDR10", "HDR10+", "HLG"):
                quality += " HDR"
            runtime_ticks = _as_int(source.get("RunTimeTicks"))
            return {
                "item_id": item_id,
                "media_source_id": str(source.get("Id") or "").strip()[:120],
                "name": str(source.get("Name") or item_name or "").strip()[:120],
                "quality": quality[:40],
                "size": _as_int(source.get("Size")),
                "bitrate": _as_int(source.get("Bitrate")) or _as_int(source.get("BitRate"))
                           or _as_int(video.get("BitRate")),
                "codec": str(video.get("Codec") or "").strip()[:40],
                "container": str(source.get("Container") or "").strip()[:40],
                "video_range": video_range[:40],
                "height": height,
                "width": width,
                "runtime_sec": max(0, int(runtime_ticks / 10000000)) if runtime_ticks else fallback_runtime,
            }

        def movie_provider_key(raw: dict, item_id: str) -> str:
            ids = raw.get("ProviderIds") or {}
            if isinstance(ids, dict):
                values = {str(k).lower(): str(v).strip() for k, v in ids.items()
                          if str(v or "").strip()}
                for key in ("tmdb", "tvdb", "imdb"):
                    if values.get(key):
                        return key + ":" + values[key]
            # 没有 Emby 提供的 ProviderIds 时不能按标题猜同一部电影，只能按条目独立显示。
            return "item:" + item_id

        def normalize(raw: dict, fallback_series: str = "",
                      fallback_series_id: str = "") -> Optional[dict]:
            item_id = str(raw.get("Id") or "").strip()
            item_type = str(raw.get("Type") or "").strip()
            if not item_id or item_type not in ("Movie", "Episode"):
                return None
            name = str(raw.get("Name") or item_id).strip()[:160]
            series = str(raw.get("SeriesName") or fallback_series or "").strip()
            series_id = str(raw.get("SeriesId") or fallback_series_id or "").strip()
            season = _as_int(raw.get("ParentIndexNumber"), 0)
            episode = _as_int(raw.get("IndexNumber"), 0)
            code = "S%02dE%02d" % (season, episode) if season > 0 and episode > 0 else ""
            title = name
            if series and title.lower().startswith(series.lower()):
                title = title[len(series):].strip(" -·:：")
            if code and title.lower().startswith(code.lower()):
                title = title[len(code):].strip(" -·:：")
            if not title and episode > 0:
                title = "第 %d 集" % episode
            label = name
            if item_type == "Episode":
                if series and code:
                    label = series + " " + code
                elif series:
                    label = series
                elif code:
                    label = code
                if title and title != code and label != title:
                    label += " · " + title
            runtime_sec = max(0, _as_int(raw.get("RunTimeTicks"), 0) // 10000000)
            movie_key = ""
            if item_type == "Movie":
                movie_key = movie_provider_key(raw, item_id)
            # 电影和单集都可能有多个 MediaSource；只按 Emby 返回的源列表展开，不从文件名猜版本。
            raw_sources = [source for source in (
                list(raw.get("MediaSources") or []) + list(
                    raw.get("AlternateMediaSources") or []))
                if isinstance(source, dict)]
            sources = []
            seen_sources = set()
            for source in raw_sources:
                if is_strm_source(source):
                    continue
                source_id = str(source.get("Id") or "").strip()
                if source_id and source_id in seen_sources:
                    continue
                if source_id:
                    seen_sources.add(source_id)
                sources.append(source)
            # 只有 STRM 壳的条目没有任何可播放源，直接不返回，避免前端把它当正常版本。
            if raw_sources and not sources:
                return None
            versions = [version_from_source(source, item_id, label, runtime_sec)
                        for source in sources]
            if not versions:
                versions = [version_from_source({}, item_id, label, runtime_sec)]
            return {
                "id": item_id,
                "name": name,
                "display_name": label[:240],
                "type": item_type,
                "series": series[:160],
                "series_id": series_id[:120],
                "season": season,
                "episode": episode,
                "episode_code": code,
                "episode_title": title[:160],
                "year": _as_int(raw.get("ProductionYear"), 0),
                "runtime_sec": runtime_sec,
                "overview": str(raw.get("Overview") or "").strip()[:240],
                "played": bool((raw.get("UserData") or {}).get("Played")),
                "movie_key": movie_key,
                "versions": versions,
            }

        def raw_items(data) -> list:
            rows = data.get("Items") if isinstance(data, dict) else data
            return rows if isinstance(rows, list) else []

        base_params = {
            "SearchTerm": query,
            "Recursive": "true",
            "IncludeItemTypes": "Movie,Episode",
            "MediaTypes": "Video",
            "Limit": str(limit),
            "Fields": ("Overview,ProviderIds,Path,MediaSources,MediaStreams,PrimaryImageAspectRatio"
                       if protocol == "jellyfin" else
                       "RunTimeTicks,ProductionYear,Overview,PrimaryImageAspectRatio,ProviderIds,Path,MediaSources,AlternateMediaSources"),
            "SortBy": "SortName",
            "SortOrder": "Ascending",
            "EnableUserData": "true",
        }
        r = await fetch(base_params, token)
        if r["status"] in (401, 403) and account.get("username"):
            # 缓存的 access_token 失效时重新登录一次，再按新身份搜索。
            token, user_id, login_ok, login_detail = await _login(
                client, base, headers, account)
            if not login_ok:
                raise ValueError("账号登录失败：%s" % login_detail)
            db.execute("UPDATE emby_accounts SET access_token=?, user_id=? WHERE id=?",
                       (token, user_id, account["id"]))
            db.commit()
            headers = build_headers(profile, token, user_id)
            r = await fetch(base_params, token)
        if r["status"] != 200:
            raise ValueError("搜索失败：站点返回 HTTP %s" % r["status"])
        items = [x for x in (normalize(raw) for raw in raw_items(r["data"])) if x]
        seen_ids = {x["id"] for x in items}

        # 搜到剧集时，limit 只限制第一轮混合搜索，不限制整部剧的集数。
        # 否则一部 200 集的剧会被截成前 100 集，面板还会误显示“共 100 集”。
        series_targets = {}

        def add_series_target(series_id, series_name):
            sid = str(series_id or "").strip()
            if sid and sid not in series_targets:
                series_targets[sid] = str(series_name or "").strip()

        for item in items:
            add_series_target(item.get("series_id"), item.get("series"))

        # Emby 的 SearchTerm 对剧集通常先命中 Series，而不是逐集命中；
        # 第一轮没有取全时，再按 Series 找剧，候选只取少量，避免把无关剧全部展开。
        if len(items) < limit:
            series_params = {
                "SearchTerm": query,
                "Recursive": "true",
                "IncludeItemTypes": "Series",
                "Limit": str(min(3, max(1, limit))),
                "Fields": ("Overview,ProviderIds,Path,MediaSources,MediaStreams,PrimaryImageAspectRatio"
                           if protocol == "jellyfin" else
                           "RunTimeTicks,ProductionYear,Overview,PrimaryImageAspectRatio,ProviderIds,Path,MediaSources,AlternateMediaSources"),
                "SortBy": "SortName",
                "SortOrder": "Ascending",
                "EnableUserData": "true",
            }
            try:
                sr = await fetch(series_params, token)
            except ValueError:
                sr = {"status": 0, "data": {}}
            if sr.get("status") == 200:
                for series in raw_items(sr.get("data")):
                    if not isinstance(series, dict) or str(series.get("Type") or "") != "Series":
                        continue
                    add_series_target(series.get("Id"), series.get("Name"))
                    if len(series_targets) >= 3:
                        break

        async def fetch_series_episodes(series_id: str, series_name: str) -> list:
            """分页取完整剧集；limit 是混合搜索结果上限，不是单部剧的集数上限。"""
            page_size = 24
            max_episodes = 3000
            collected = []
            local_seen = set()
            start = 0
            while start < max_episodes:
                want = min(page_size, max_episodes - start)
                episode_params = {
                    "ParentId": series_id,
                    "Recursive": "true",
                    "IncludeItemTypes": "Episode",
                    "MediaTypes": "Video",
                    "Limit": str(want),
                    "StartIndex": str(start),
                    "Fields": ("Overview,ProviderIds,Path,MediaSources,MediaStreams,PrimaryImageAspectRatio"
                               if protocol == "jellyfin" else
                               "RunTimeTicks,ProductionYear,Overview,PrimaryImageAspectRatio,ProviderIds,Path,MediaSources,AlternateMediaSources"),
                    "SortBy": "ParentIndexNumber,IndexNumber",
                    "SortOrder": "Ascending,Ascending",
                    "EnableUserData": "true",
                }
                try:
                    er = await fetch(episode_params, token)
                except ValueError:
                    break
                if er.get("status") != 200:
                    break
                rows = [raw for raw in raw_items(er.get("data")) if isinstance(raw, dict)]
                if not rows:
                    break
                added = 0
                for raw in rows:
                    item = normalize(raw, series_name, series_id)
                    if item and item["id"] not in local_seen:
                        local_seen.add(item["id"])
                        collected.append(item)
                        added += 1
                if not added:
                    break
                total = _as_int((er.get("data") or {}).get("TotalRecordCount"))
                start += len(rows)
                if total and start >= total:
                    break
                if not total and len(rows) < want:
                    break
            return collected

        for series_id, series_name in list(series_targets.items())[:3]:
            for item in await fetch_series_episodes(series_id, series_name):
                if item["id"] not in seen_ids:
                    items.append(item)
                    seen_ids.add(item["id"])

        async def series_meta(series_id: str, count: int) -> dict:
            """按 SeriesId 取剧集海报与状态；图片仍由 Emby 的 Images/Primary 提供。"""
            data = {}
            for url in _item_detail_urls(protocol, base, user_id, series_id, token):
                try:
                    r = await _json_call(client, "GET", url, headers)
                    if r.get("status") == 200 and isinstance(r.get("data"), dict):
                        data = r["data"]
                        break
                except Exception:
                    continue
            image_tag = ""
            tags = data.get("ImageTags") if isinstance(data.get("ImageTags"), dict) else {}
            image_tag = str(tags.get("Primary") or data.get("PrimaryImageTag") or "").strip()
            poster = ""
            if data:
                image_url = base + api_path(
                    protocol, "/Items/%s/Images/Primary" % quote(series_id, safe="")) \
                    + "?maxHeight=240"
                if image_tag:
                    image_url += "&tag=" + quote(image_tag, safe="")
                try:
                    response = await client.get(
                        _with_key(image_url, token, protocol), headers=headers)
                    if response.status_code == 200 and response.content:
                        mime = (response.headers.get("content-type") or "image/jpeg").split(";")[0]
                        poster = "data:%s;base64,%s" % (
                            mime, base64.b64encode(response.content).decode("ascii"))
                except Exception:
                    poster = ""
            status = str(data.get("Status") or "").strip()
            status_label = "已完结" if status.lower() == "ended" else (
                "连载中" if status else "")
            episode_count = _as_int(data.get("RecursiveItemCount")) or _as_int(
                data.get("ChildCount")) or count
            return {
                "id": series_id,
                "name": str(data.get("Name") or "").strip()[:160],
                "overview": str(data.get("Overview") or "").strip()[:240],
                "status": status,
                "status_label": status_label,
                "episode_count": max(count, episode_count),
                "poster": poster,
            }

        counts = {}
        order = []
        for item in items:
            sid = str(item.get("series_id") or "").strip()
            if not sid:
                continue
            if sid not in counts:
                order.append(sid)
                counts[sid] = 0
            counts[sid] += 1
        meta = {}
        for sid in order:
            meta[sid] = await series_meta(sid, counts[sid])
        return {"items": items, "total": len(items), "query": query, "series_meta": meta}


async def refresh_next_episode_label(db, account: dict) -> dict:
    """按当前播放记录即时算下一次看哪一集，并写回账号供任务卡直接展示。"""
    series_id = str(account.get("watch_series_id") or "").strip()
    if normalize_watch_mode(account.get("watch_mode")) != "series" or not series_id:
        db.execute("UPDATE emby_accounts SET watch_next_episode_label='' WHERE id=?",
                   (account["id"],))
        db.commit()
        return {"ok": True, "label": "", "finished": False}
    if httpx is None:
        raise ValueError("缺少 httpx 依赖")
    profile = profile_of(account)
    protocol = protocol_of(account)
    base = _account_base(account)
    if not base:
        raise ValueError("账号未配置站点地址")
    headers = build_headers(profile)
    try:
        proxy = watch_proxy_for(account)
    except ValueError as error:
        raise ValueError(str(error)) from None
    client_kwargs = {"timeout": httpx.Timeout(10.0, read=30.0),
                     "follow_redirects": True, "trust_env": False}
    if proxy:
        client_kwargs["proxy"] = proxy
    async with httpx.AsyncClient(**client_kwargs) as client:
        token = str(account.get("api_key") or "").strip()
        user_id = str(account.get("user_id") or "").strip()
        if token:
            headers = build_headers(profile, token, user_id)
        if not token:
            token = str(account.get("access_token") or "").strip()
            if not token:
                if not account.get("username"):
                    raise ValueError("未配置 API Key 或账号密码")
                token, user_id, ok, detail = await _login(client, base, headers, account)
                if not ok:
                    raise ValueError("账号登录失败：%s" % detail)
                db.execute("UPDATE emby_accounts SET access_token=?, user_id=? WHERE id=?",
                           (token, user_id, account["id"]))
                db.commit()
                headers = build_headers(profile, token, user_id)
        if not user_id:
            r = await _json_call(
                client, "GET", _with_key(_user_url(protocol, base, "/Users"), token, protocol), headers)
            users = r["data"] if isinstance(r["data"], list) else []
            if not users and protocol == "jellyfin":
                r = await _json_call(
                    client, "GET", _with_key(_user_url(protocol, base, "/Users/Me"), token, protocol),
                    headers)
                if r.get("status") == 200 and isinstance(r.get("data"), dict):
                    users = [r["data"]]
            if users:
                user_id = str(users[0].get("Id") or "")
                db.execute("UPDATE emby_accounts SET user_id=? WHERE id=?",
                           (user_id, account["id"]))
                db.commit()
                headers = build_headers(profile, token, user_id)
        rows, start = [], 0
        while start < 3000:
            params = {"ParentId": series_id, "Recursive": "true",
                      "IncludeItemTypes": "Episode", "EnableUserData": "true",
                      "Fields": ("Overview,Path,MediaSources,MediaStreams"
                                 if protocol == "jellyfin" else
                                 "RunTimeTicks,ParentIndexNumber,IndexNumber,SeriesId,SeriesName"),
                      "SortBy": "ParentIndexNumber,IndexNumber,SortName",
                      "SortOrder": "Ascending", "StartIndex": start, "Limit": 24}
            r = await _json_call(
                client, "GET", _items_url(protocol, base, user_id, token, params), headers)
            if r["status"] != 200 or not isinstance(r["data"], dict):
                raise ValueError("读取剧集失败（HTTP %s）" % r["status"])
            items = r["data"].get("Items") or []
            rows.extend(item for item in items if isinstance(item, dict))
            total = _as_int(r["data"].get("TotalRecordCount"), len(rows))
            start += len(items)
            if not items or start >= total:
                break
    episodes = ordered_episodes(rows)
    if not episodes:
        raise ValueError("这部剧还没有可读取的集")
    last = latest_played_episode(episodes)
    final_id = str(episodes[-1].get("Id") or "")
    start_at = episodes[0]
    finished = False
    if last is not None:
        last_id = str(last.get("Id") or "")
        watch = item_watch_state(last)
        at_final = last_id == final_id
        if at_final and (watch["played"] or watch["percent"] >= CONTINUE_PERCENT):
            finished = True
        elif item_can_resume(last):
            start_at = last
        else:
            nxt = next_episode_of(episodes, last_id)
            if nxt is None and at_final:
                finished = True
            else:
                start_at = nxt or episodes[0]
    label = "本剧已到最后一集" if finished else episode_label(start_at)
    db.execute("UPDATE emby_accounts SET watch_next_episode_label=? WHERE id=?",
               (label, account["id"]))
    db.commit()
    return {"ok": True, "label": label, "finished": finished,
            "episode_id": "" if finished else str(start_at.get("Id") or "")}


async def _get_item(client, base: str, headers: dict, token: str,
                    user_id: str, item_id: str, protocol: str = "emby") -> Optional[dict]:
    """按 Id 取单个条目详情，供手动指定影片使用；优先用户视角接口。"""
    item_id = str(item_id or "").strip()
    if not item_id:
        return None
    protocol = normalize_protocol(protocol)
    fields = "" if protocol == "jellyfin" else "RunTimeTicks,ProductionYear"
    for url in _item_detail_urls(protocol, base, user_id, item_id, token, fields=fields):
        try:
            r = await _json_call(client, "GET", url, headers)
            data = r.get("data")
            if r["status"] == 200 and isinstance(data, dict):
                if isinstance(data.get("Items"), list) and data["Items"]:
                    data = data["Items"][0]
                if str(data.get("Id") or ""):
                    return data
        except Exception:
            continue
    return None


async def _candidate_items(client, base: str, headers: dict, token: str, user_id: str,
                           protocol: str = "emby") -> list:
    """按「最新入库」取一批候选影片；主列表为空时退回最近观看列表。"""
    protocol = normalize_protocol(protocol)
    if protocol == "jellyfin":
        url = _items_url(protocol, base, user_id, token, {
            "Recursive": "true", "IncludeItemTypes": "Movie,Episode", "MediaTypes": "Video",
            "Limit": "12", "SortBy": "DateCreated", "SortOrder": "Descending",
        })
    else:
        url = _with_key(base + "/emby/Items?Recursive=true&IncludeItemTypes=Movie,Episode"
                              "&Limit=12&SortBy=DateCreated&SortOrder=Descending&Fields=RunTimeTicks", token)
    try:
        r = await _json_call(client, "GET", url, headers)
        data = r["data"] or {}
        items = data.get("Items") if isinstance(data, dict) else (data if isinstance(data, list) else [])
        items = [x for x in (items or []) if isinstance(x, dict) and str(x.get("Id") or "").strip()]
        if items:
            return items
    except Exception:
        pass
    try:
        if protocol == "jellyfin":
            url = _with_key(base + "/UserItems/Resume?" + urlencode(
                {"userId": user_id, "Limit": "1"}), token, protocol)
        else:
            url = _with_key(
                base + "/emby/Users/%s/Items/Recents?Limit=1&Fields=RunTimeTicks" % user_id, token)
        r = await _json_call(client, "GET", url, headers)
        data = r["data"] or {}
        items = data.get("Items") if isinstance(data, dict) else []
        return [x for x in (items or []) if isinstance(x, dict) and str(x.get("Id") or "").strip()]
    except Exception:
        return []


async def _pick_item(client, base: str, headers: dict, token: str, user_id: str,
                      exclude=None, protocol: str = "emby") -> Optional[dict]:
    exclude = {str(x) for x in (exclude or set()) if x}
    items = [x for x in await _candidate_items(client, base, headers, token, user_id, protocol)
             if str(x.get("Id") or "") not in exclude]
    if not items:
        return None
    return items[0] if len(items) == 1 else random.choice(items[:8])


def _device_profile(profile: dict) -> dict:
    """客户端能力声明；没有它 PlaybackInfo 只能拿到一条“裸”媒体源。

    这里只声明容器/编解码和 HLS 兜底，不声明任何服务端不存在的硬解能力。
    """
    return {
        "Name": profile.get("client") or "SenPlayer",
        "MaxStreamingBitrate": 500000000,
        "MaxStaticBitrate": 500000000,
        "MusicStreamingTranscodingBitrate": 384000,
        "DirectPlayProfiles": [{
            "Container": "mkv,mp4,mov,m4v,webm,ts,avi",
            "VideoCodec": "h264,hevc,vp9,av1,mpeg4",
            "AudioCodec": "aac,ac3,eac3,dts,truehd,flac,mp3,opus,vorbis",
            "Type": "Video",
        }],
        "TranscodingProfiles": [{
            "Container": "ts",
            "Type": "Video",
            "VideoCodec": "h264",
            "AudioCodec": "aac",
            "Protocol": "hls",
            "Context": "Streaming",
            "MaxAudioChannels": "6",
            "MinSegments": 1,
            "BreakOnNonKeyFrames": True,
        }],
        "SubtitleProfiles": [
            {"Format": "srt", "Method": "External"},
            {"Format": "ass", "Method": "External"},
            {"Format": "pgssub", "Method": "Embed"},
            {"Format": "dvdsub", "Method": "Embed"},
        ],
        "CodecProfiles": [],
        "ContainerProfiles": [],
        "ResponseProfiles": [],
    }


def _stream_default_index(streams: list, stream_type: str, fallback: int) -> int:
    """优先取 IsDefault 的轨道，没有就取第一条同类型轨道。"""
    first = None
    for stream in streams or []:
        if not isinstance(stream, dict):
            continue
        if str(stream.get("Type") or "").lower() != stream_type.lower():
            continue
        index = _as_int(stream.get("Index"), -1)
        if first is None:
            first = index
        if stream.get("IsDefault"):
            return index
    return first if first is not None else fallback


async def _playback_info(client, base: str, headers: dict, token: str, user_id: str,
                         item_id: str, profile: dict,
                         media_source_id: str = "",
                         is_playback: bool = False) -> Optional[dict]:
    protocol = normalize_protocol((profile or {}).get("protocol"))
    payload = {"UserId": user_id,
               "AutoOpenLiveStream": False, "IsPlayback": bool(is_playback),
               "MaxStreamingBitrate": 500000000, "StartTimeTicks": 0,
               "DeviceProfile": _device_profile(profile),
               "EnableDirectPlay": True, "EnableDirectStream": True,
               "EnableTranscoding": True}
    if protocol != "jellyfin":
        payload.update({"DeviceId": profile["device_id"], "MediaSources": []})
    if media_source_id:
        payload["MediaSourceId"] = media_source_id
    # Emby 真实 SenPlayer 的 PlaybackInfo query 只有四个参数；Jellyfin 用标准小写
    # userId / autoOpenLiveStream / mediaSourceId，不套用 Emby 的 IsPlayback 等参数。
    if protocol == "jellyfin":
        params = {"userId": user_id, "autoOpenLiveStream": "false"}
    else:
        params = {
            "UserId": user_id,
            "IsPlayback": "true" if is_playback else "false",
            "AutoOpenLiveStream": "false",
        }
    if media_source_id:
        params["MediaSourceId" if protocol != "jellyfin" else "mediaSourceId"] = media_source_id
    playback_path = base + api_path(protocol, "/Items/%s/PlaybackInfo" % item_id)
    data = None
    try:
        r = await _json_call(
            client, "POST", playback_path + "?" + urlencode(params),
            dict(headers, **{"Content-Type": "application/json"}), payload)
        data = r.get("data")
    except Exception:
        data = None
    if not data or not (data.get("MediaSources") or data.get("PlaySessionId")):
        try:
            if protocol == "jellyfin":
                query = {"userId": user_id}
                if media_source_id:
                    query["mediaSourceId"] = media_source_id
            else:
                query = {
                    "UserId": user_id,
                    "IsPlayback": "true" if is_playback else "false",
                    "AutoOpenLiveStream": "false",
                }
                if media_source_id:
                    query["MediaSourceId"] = media_source_id
            r = await _json_call(
                client, "GET", playback_path + "?" + urlencode(query), headers)
            data = r.get("data")
        except Exception:
            data = None
    if not data:
        return None
    raw_sources = data.get("MediaSources") or []
    sources = []
    for raw in raw_sources:
        if not isinstance(raw, dict):
            continue
        streams = raw.get("MediaStreams") or []
        bit_rate = 0
        for stream in streams:
            if str(stream.get("Type") or "").lower() == "video":
                bit_rate = _as_int(stream.get("BitRate")) or bit_rate
                break
        if not bit_rate:
            bit_rate = _as_int(raw.get("Bitrate"))
        audio_index = raw.get("DefaultAudioStreamIndex")
        if audio_index is None:
            audio_index = _stream_default_index(streams, "Audio", -1)
        subtitle_index = raw.get("DefaultSubtitleStreamIndex")
        if subtitle_index is None:
            subtitle_index = _stream_default_index(streams, "Subtitle", -1)
        sources.append({"media_source_id": str(raw.get("Id") or ""),
                        "name": str(raw.get("Name") or ""),
                        "container": str(raw.get("Container") or ""),
                        "size": _as_int(raw.get("Size")),
                        "bitrate": bit_rate,
                        "audio_stream_index": _as_int(audio_index, -1),
                        "subtitle_stream_index": _as_int(subtitle_index, -1),
                        "supports_direct_play": bool(raw.get("SupportsDirectPlay")),
                        "supports_direct_stream": bool(raw.get("SupportsDirectStream")),
                        "path": str(raw.get("Path") or ""),
                        "transcoding_url": str(raw.get("TranscodingUrl") or ""),
                        "protocol": str(raw.get("Protocol") or ""),
                        "is_infinite_stream": bool(raw.get("IsInfiniteStream"))})
    source = sources[0] if sources else {}
    result = {"play_session_id": str(data.get("PlaySessionId") or ""),
              "error_code": str(data.get("ErrorCode") or ""),
              "sources": sources}
    result.update(source)
    return result


CONTAINER_HINTS = ("mp4", "mkv", "avi", "mov", "webm", "ts", "m4v", "flv", "wmv", "mpg", "mpeg")
CONTAINER_ALIASES = {
    "matroska": "mkv", "webm": "webm", "mpegts": "ts", "mpeg-ts": "ts",
    "mpeg4": "mp4", "mpeg-4": "mp4", "m4v": "m4v", "quicktime": "mov",
}
CONTAINER_PRIORITY = ("mkv", "mp4", "webm", "avi", "mov", "ts", "m4v", "flv", "wmv", "mpg", "mpeg")


def _container_exts(container: str) -> list:
    """把 Emby 的 Container 列表收敛成真实客户端会用的后缀，mp4 优先于 mov。"""
    found = []
    for part in str(container or "").replace(";", ",").split(","):
        part = part.strip().strip(".").lower()
        part = CONTAINER_ALIASES.get(part, part)
        if part in CONTAINER_HINTS and part not in found:
            found.append(part)
    ordered = [ext for ext in CONTAINER_PRIORITY if ext in found]
    return ordered or ["mp4", "mkv"]


def _stream_variants(item_id: str, container: str = "", protocol: str = "emby") -> list:
    """候选取流路径：Emby 优先 original.{ext} 再退回 Static 直连；Jellyfin 走官方 stream。"""
    exts = _container_exts(container)
    if normalize_protocol(protocol) == "jellyfin":
        # Jellyfin 没有 /original.{ext} 路由；静态原文件走 /Videos/{id}/stream.{ext}?Static=true。
        paths = ["/Videos/%s/stream.%s" % (item_id, ext) for ext in exts]
        paths.append("/Videos/%s/stream" % item_id)
        return paths
    paths = ["/emby/videos/%s/original.%s" % (item_id, ext) for ext in exts]
    for ext in exts:
        paths.append("/emby/Videos/%s/stream.%s" % (item_id, ext))
    paths.append("/emby/Videos/%s/stream" % item_id)
    return paths


def _stream_url(base: str, path: str, ms_id: str, item_id: str,
                play_session_id: str = "", device_id: str = "",
                token: str = "", protocol: str = "emby") -> str:
    params = {}
    if device_id:
        params["DeviceId"] = device_id
    params["MediaSourceId"] = ms_id or item_id
    if play_session_id:
        params["PlaySessionId"] = play_session_id
    if "/original." not in path:
        params["Static"] = "true"
    if token:
        params["api_key"] = token
        if normalize_protocol(protocol) != "jellyfin":
            params["X-Emby-Token"] = token
    return base + path + "?" + urlencode(params)


class _LiveStream:
    """一条持续到观看结束的取流连接，按播放码率节流，不每 10 秒重开 Range。"""

    def __init__(self, client, url: str, headers: dict, path: str,
                 limit: int, rate: float):
        self.client = client
        self.url = url
        self.headers = headers
        self.path = path
        self.limit = max(0, int(limit))
        self.rate = max(0.0, float(rate or 0))
        self.bytes = 0
        self.status = 0
        self.error = ""
        self.task = None
        self.stop_event = asyncio.Event()
        self.done = asyncio.Event()

    def start(self) -> None:
        self.task = asyncio.create_task(self._run())

    async def _run(self) -> None:
        started = time.monotonic()
        try:
            async with self.client.stream("GET", self.url, headers=self.headers) as resp:
                self.status = resp.status_code
                if self.status not in (200, 206):
                    self.error = "HTTP %s" % self.status
                    return
                async for chunk in resp.aiter_bytes():
                    if self.stop_event.is_set():
                        break
                    if not chunk:
                        continue
                    self.bytes += len(chunk)
                    if self.bytes >= self.limit:
                        break
                    if self.rate > 0:
                        # 允许先缓冲 25 秒，之后按码率消费；连接保持打开，
                        # 不再像旧逻辑那样每 10 秒断开重开。
                        target = (time.monotonic() - started + STREAM_READAHEAD_SEC) * self.rate
                        if self.bytes > target:
                            await asyncio.sleep((self.bytes - target) / self.rate)
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.error = type(error).__name__
        finally:
            self.done.set()

    async def wait_ready(self, min_bytes: int = 1048576, timeout: float = 20.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.error:
                return False
            if self.bytes >= min_bytes:
                return True
            if self.done.is_set():
                return self.bytes > 0 and not self.error
            await asyncio.sleep(0.05)
        return self.bytes > 0 and not self.error

    async def stop(self) -> None:
        self.stop_event.set()
        if self.task is not None and not self.task.done():
            self.task.cancel()
        if self.task is not None:
            await asyncio.gather(self.task, return_exceptions=True)


async def _open_live_stream(client, base: str, token: str, user_id: str, profile: dict,
                            item_id: str, ms_id: str, container: str = "",
                            play_session_id: str = "", prefer: str = "",
                            limit: int = 0, rate: float = 0.0):
    """按候选路径打开一条持续取流连接；返回 (_LiveStream, 状态码, 命中路径)。"""
    protocol = normalize_protocol((profile or {}).get("protocol"))
    variants = _stream_variants(item_id, container, protocol)
    if prefer in variants:
        variants.remove(prefer)
        variants.insert(0, prefer)
    if protocol != "jellyfin" and str(profile.get("client") or "").lower() == "senplayer":
        headers = build_stream_headers(profile, token, user_id)
    else:
        # 其它客户端沿用原来的 API 头，避免把 SenPlayer 的 header 形态套过去。
        headers = build_headers(profile, token, user_id)
    last_status = 0
    for path in variants:
        url = _stream_url(base, path, ms_id, item_id, play_session_id,
                          profile.get("device_id") or "", token, protocol)
        stream = _LiveStream(client, url, headers, path, limit, rate)
        stream.start()
        if await stream.wait_ready(min_bytes=min(1048576, max(1, limit)), timeout=20.0):
            return stream, stream.status, path
        last_status = stream.status or last_status
        await stream.stop()
    return None, last_status, ""


async def _pull(client, base: str, headers: dict, token: str, item_id: str, ms_id: str,
                offset: int, size: int, container: str = "", prefer: str = "",
                play_session_id: str = "", device_id: str = "",
                protocol: str = "emby") -> Tuple[int, int, str]:
    """拉一段流（开放式 Range），读到量即断；返回 (字节数, 状态码, 命中的路径)

    真实客户端使用 Range: bytes=N- 的开放式请求；这里不再发 bytes=N-M 的有界区间。
    302 由 httpx 的 follow_redirects 自动跟随。
    """
    if size <= 0:
        return 0, 0, ""
    variants = _stream_variants(item_id, container, protocol)
    if prefer in variants:
        variants.remove(prefer)
        variants.insert(0, prefer)
    last_status = 0
    for path in variants:
        url = _stream_url(base, path, ms_id, item_id, play_session_id,
                          device_id, token, protocol)
        try:
            req_headers = dict(headers, **{
                "Range": "bytes=%d-" % offset,
                "Accept": "*/*",
            })
            async with client.stream("GET", url, headers=req_headers) as resp:
                if resp.status_code not in (200, 206):
                    last_status = resp.status_code
                    continue
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total >= size:
                        break
                if total > 0:
                    return total, resp.status_code, path
                last_status = resp.status_code
        except Exception:
            continue
    return 0, last_status, ""


def _url_host(url: str) -> str:
    """提取绝对 HTTP(S) URL 的域名；本地文件路径 / 相对路径返回空串。"""
    try:
        parsed = urlparse(str(url or "").strip())
        if parsed.scheme.lower() in ("http", "https") and parsed.hostname:
            return parsed.hostname.lower()
    except Exception:
        pass
    return ""


async def _probe_stream_redirects(client, url: str, headers: dict) -> dict:
    """打开取流地址并手动跟踪 302，拿到推流域名后立刻断开，不读整段视频。"""
    current = url
    chain: List[str] = []
    seen = set()
    status = 0
    last_error = ""
    for _ in range(6):
        if current in seen:
            return {"ok": False, "status": status, "chain": chain,
                    "final_host": _url_host(current), "error": "重定向循环"}
        seen.add(current)
        host = _url_host(current)
        if host and host not in chain:
            chain.append(host)
        try:
            async with client.stream("GET", current, headers=headers,
                                     follow_redirects=False) as resp:
                status = resp.status_code
                if status in (301, 302, 303, 307, 308):
                    location = str(resp.headers.get("location") or "").strip()
                    if not location:
                        return {"ok": False, "status": status, "chain": chain,
                                "final_host": host, "error": "跳转缺少 Location"}
                    current = urljoin(current, location)
                    continue
                if status in (200, 206):
                    got = 0
                    async for chunk in resp.aiter_bytes():
                        if chunk:
                            got += len(chunk)
                            break
                    if got > 0:
                        return {"ok": True, "status": status, "chain": chain,
                                "final_host": host, "error": ""}
                    last_error = "未收到媒体数据"
                    return {"ok": False, "status": status, "chain": chain,
                            "final_host": host, "error": last_error}
                last_error = "HTTP %s" % status
                return {"ok": False, "status": status, "chain": chain,
                        "final_host": host, "error": last_error}
        except Exception as error:
            last_error = type(error).__name__
            return {"ok": False, "status": status, "chain": chain,
                    "final_host": host, "error": last_error}
    return {"ok": False, "status": status, "chain": chain,
            "final_host": _url_host(current), "error": "重定向次数过多"}


async def probe_stream_domains(db, account: dict) -> dict:
    """只读探测推流域名：复用登录/选片/PlaybackInfo/取流，但绝不进入保号流程。

    不写 emby_jobs / emby_runs / emby_accounts，不改排期、失败次数、熔断、额度，
    不发送 Playing / Progress / Stopped，不碰 Emby UserData。成功和失败都只返回给按钮显示。
    """
    if httpx is None:
        raise ValueError("缺少 httpx 依赖")
    busy = db.execute(
        "SELECT id FROM emby_jobs WHERE account_id=? AND status IN ('waiting','running') LIMIT 1",
        (account["id"],)).fetchone()
    if busy:
        raise ValueError("该账号已有保号任务在排队或执行，请稍后再探测")
    profile = profile_of(account)
    protocol = protocol_of(account)
    base = _account_base(account)
    if not base:
        raise ValueError("账号未配置站点地址")
    server_domain = _url_host(base)
    headers = build_headers(profile)
    try:
        proxy = watch_proxy_for(account)
    except ValueError as error:
        raise ValueError(str(error)) from None
    client_kwargs = {"timeout": httpx.Timeout(10.0, read=30.0, write=20.0, pool=10.0),
                     "follow_redirects": False, "trust_env": False}
    if proxy:
        client_kwargs["proxy"] = proxy
    async with httpx.AsyncClient(**client_kwargs) as client:
        try:
            r = await client.get(base + api_path(protocol, "/System/Info/Public"), headers=headers)
        except Exception as error:
            raise ValueError("站点不可达: %s" % type(error).__name__) from None
        if r.status_code != 200:
            raise ValueError("站点不可达（HTTP %s）" % r.status_code)

        # 探测只读账号配置；登录拿到的 token 只在本次内存里用，不写数据库。
        token = str(account.get("api_key") or "").strip()
        user_id = str(account.get("user_id") or "").strip()
        if token:
            headers = build_headers(profile, token, user_id)
        if not token:
            token = str(account.get("access_token") or "").strip()
            if token:
                headers = build_headers(profile, token, user_id)
                try:
                    verify_url = _users_verify_url(protocol, base, user_id)
                    r = await _json_call(client, "GET", _with_key(verify_url, token, protocol), headers)
                    if r["status"] in (401, 403):
                        token = ""
                        headers = build_headers(profile)
                    elif not user_id and r["status"] == 200 and isinstance(r["data"], dict):
                        user_id = str(r["data"].get("Id") or "")
                        if user_id:
                            headers = build_headers(profile, token, user_id)
                except Exception:
                    token = ""
                    headers = build_headers(profile)
            if not token:
                if not account.get("username"):
                    raise ValueError("未配置 API Key 或账号密码")
                token, user_id, login_ok, login_detail = await _login(
                    client, base, headers, account)
                if not login_ok:
                    raise ValueError("账号登录失败：%s" % login_detail)
                headers = build_headers(profile, token, user_id)

        if not user_id:
            try:
                r = await _json_call(
                    client, "GET", _with_key(_user_url(protocol, base, "/Users"), token, protocol), headers)
                items = r["data"] if isinstance(r["data"], list) else []
                if items:
                    user_id = str(items[0].get("Id") or "")
            except Exception:
                pass
        if not user_id:
            try:
                r = await _json_call(
                    client, "GET", _with_key(_user_url(protocol, base, "/Users/Me"), token, protocol), headers)
                if r["status"] == 200 and isinstance(r["data"], dict):
                    user_id = str(r["data"].get("Id") or "")
            except Exception:
                pass
        if not user_id:
            raise ValueError("未能获取观看账号 UserId（权限不足或接口异常）")
        if not token:
            raise ValueError("账号登录失败：未拿到 Token")
        headers = build_headers(profile, token, user_id)

        candidates = await _candidate_items(client, base, headers, token, user_id, protocol)
        if not candidates:
            raise ValueError("媒体库为空或无权访问")
        if protocol != "jellyfin" and str(profile.get("client") or "").lower() == "senplayer":
            stream_headers = build_stream_headers(profile, token, user_id)
        else:
            stream_headers = headers
        device_id = str(profile.get("device_id") or "")
        opened = None
        attempts = []
        item = None
        item_id = ""
        item_name = ""
        info = None
        # Jellyfin 的片库里可能夹着没有媒体源的孤立条目（PlaybackInfo 返回
        # MediaSources=[] + ErrorCode=NoCompatibleStream）；探测遇到这种条目
        # 不能拿空 source 拼三条假地址去撞 400，而是跳过它继续测下一部。
        for candidate in candidates[:6]:
            cid = str(candidate.get("Id") or "").strip()
            cname = str(candidate.get("Name") or cid or "未命名条目")
            cinfo = await _playback_info(client, base, headers, token, user_id, cid, profile)
            if not cinfo:
                attempts.append("《%s》PlaybackInfo 失败" % cname)
                continue
            sources = cinfo.get("sources") or []
            if not sources:
                code = str(cinfo.get("error_code") or "").strip()
                attempts.append("《%s》无可用媒体源%s" % (cname, "（%s）" % code if code else ""))
                continue
            play_session = str(cinfo.get("play_session_id") or "")
            for source in sources:
                ms_id = str(source.get("media_source_id") or cid)
                container = source.get("container") or ""
                for path in _stream_variants(cid, container, protocol):
                    url = _stream_url(base, path, ms_id, cid, play_session, device_id, token, protocol)
                    result = await _probe_stream_redirects(client, url, stream_headers)
                    if result.get("ok"):
                        opened = {"source": source, "path": path, **result}
                        break
                    attempts.append("%s（%s）" % (path, result.get("error") or result.get("status") or "失败"))
                if opened:
                    break
            if opened:
                item, item_id, item_name, info = candidate, cid, cname, cinfo
                break
        if not opened:
            detail = "、".join(attempts[:3]) or "没有可用取流路径"
            raise ValueError("推流探测失败：%s" % detail)

        source_domains: List[str] = []
        for source in (info or {}).get("sources") or []:
            for key in ("path", "transcoding_url"):
                host = _url_host(source.get(key) or "")
                if host and host not in source_domains:
                    source_domains.append(host)
        observed: List[str] = list(source_domains)
        for host in opened.get("chain") or []:
            if host and host not in observed:
                observed.append(host)
        final_host = str(opened.get("final_host") or "")
        if final_host and final_host not in observed:
            observed.append(final_host)
        independent = [host for host in observed if host and host != server_domain]
        push_domains = independent or ([final_host] if final_host else [server_domain])
        return {"ok": True, "server_domain": server_domain,
                "push_domains": push_domains, "push_domain": push_domains[0] if push_domains else "",
                "independent": bool(independent), "same_as_server": not bool(independent),
                "redirect_chain": opened.get("chain") or [],
                "item": item_name,
                "media_source": str((opened.get("source") or {}).get("name") or ""),
                "stream_path": opened.get("path") or "",
                "status": _as_int(opened.get("status"))}


def _job_cancelled(db, job_id: int) -> bool:
    row = db.execute("SELECT status FROM emby_jobs WHERE id=?", (job_id,)).fetchone()
    return (not row) or row["status"] == "cancelled"


def _update_job(db, job_id: Optional[int], **fields) -> None:
    if not job_id:
        return
    mapping = {"steps": "steps_json", "bytes_read": "bytes_read", "elapsed": "elapsed",
               "item": "item_name", "item_id": "item_id", "media_source_id": "media_source_id",
               "play_session_id": "play_session_id", "start_ticks": "start_ticks",
               "end_ticks": "end_ticks", "play_sec": "play_sec", "cap_bytes": "cap_bytes"}
    pairs = []
    values = []
    for key, value in fields.items():
        column = mapping.get(key)
        if not column:
            continue
        pairs.append("%s=?" % column)
        values.append(json.dumps(value, ensure_ascii=False) if column == "steps_json" else value)
    if not pairs:
        return
    try:
        db.execute("UPDATE emby_jobs SET " + ",".join(pairs) + ", updated_at=? WHERE id=?",
                   values + [_now(), job_id])
        db.commit()
    except Exception:
        pass
