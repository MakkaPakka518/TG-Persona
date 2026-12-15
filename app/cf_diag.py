"""CF / Turnstile 诊断：结构化事实 + 普通人看得懂的小结。

两部分刻意分开：

1. ``facts`` / ``events`` / ``clicks`` 是给机器和日志看的原始证据，全部保留，
   同时会写进 data/logs/diagnostic.jsonl；
2. ``notes`` / ``line`` 是把证据翻译成人话，只用于面板展示和 AI 排错提示，
   不会覆盖任何原始记录。

所有判断都是确定性的（不调用模型），所以同样的现场每次都得到同样的结论，
也方便单测。
"""
from __future__ import annotations

import io
import json
import time
import zipfile
from typing import Optional

LEVEL_TEXT = {"bad": "问题", "warn": "注意", "ok": "正常", "info": "说明"}
_ORDER = {"bad": 0, "warn": 1, "info": 2, "ok": 3}
_MAX_EVENTS = 80
_MAX_NOTES = 24


def new(target=None):
    target = target or {}
    return {
        "started": int(time.time()),
        "mode": "script",
        "target": str(target.get("name") or target.get("bot") or "")[:60],
        "facts": {},
        "events": [],
        "clicks": [],
        "turnstile": {"states": [], "clicks": 0, "token": 0, "clearance": False,
                      "interactive": False, "denied": 0, "last_state": ""},
        "notes": [],
        "line": "",
    }


def set_mode(diag, mode):
    """记下这次是脚本点还是 AI 看截图点，两种模式的结论口径不一样。"""
    if not isinstance(diag, dict):
        return
    mode = "ai" if str(mode or "").strip().lower() == "ai" else "script"
    diag["mode"] = mode
    if mode == "ai":
        event(diag, "control_mode", mode="ai")
    return mode


def event(diag, name, **fields):
    """记一条带时间的技术事件；超过上限就丢最早的。"""
    if not isinstance(diag, dict):
        return
    item = {"t": time.strftime("%H:%M:%S"), "name": str(name)[:40]}
    for key, value in fields.items():
        if isinstance(value, (int, float, bool)) or value is None:
            item[key] = value
        else:
            item[key] = str(value)[:240]
    events = diag.setdefault("events", [])
    events.append(item)
    if len(events) > _MAX_EVENTS:
        del events[:len(events) - _MAX_EVENTS]


def note(diag, level, text):
    """记一条人话结论。level: bad / warn / ok / info。"""
    if not isinstance(diag, dict) or not text:
        return
    level = level if level in LEVEL_TEXT else "info"
    notes = diag.setdefault("notes", [])
    entry = {"level": level, "text": str(text)[:200]}
    if entry in notes:
        return
    notes.append(entry)
    if len(notes) > _MAX_NOTES:
        del notes[:len(notes) - _MAX_NOTES]


_COLLECT_JS = r"""
() => {
  const out = {};
  const put = (k, v) => { try { out[k] = v; } catch (e) {} };
  try {
    const n = navigator, s = screen;
    put('ua', String(n.userAgent || '').slice(0, 220));
    put('platform', String(n.platform || ''));
    put('languages', (n.languages || []).join(','));
    put('webdriver', n.webdriver === true);
    put('hardware', n.hardwareConcurrency || 0);
    put('memory', n.deviceMemory || 0);
    put('plugins', n.plugins ? n.plugins.length : -1);
    put('mimeTypes', n.mimeTypes ? n.mimeTypes.length : -1);
    put('hasChrome', !!(window.chrome && window.chrome.runtime));
    put('dpr', window.devicePixelRatio || 1);
    put('inner', (window.innerWidth || 0) + 'x' + (window.innerHeight || 0));
    put('outer', (window.outerWidth || 0) + 'x' + (window.outerHeight || 0));
    put('screen', (s.width || 0) + 'x' + (s.height || 0) + 'x' + (s.colorDepth || 0));
    put('touch', ('ontouchstart' in window) || (n.maxTouchPoints || 0) > 0);
    put('maxTouch', n.maxTouchPoints || 0);
    try { put('tz', Intl.DateTimeFormat().resolvedOptions().timeZone || ''); } catch (e) {}
    put('tzOffset', new Date().getTimezoneOffset());
    put('notif', typeof Notification !== 'undefined' ? Notification.permission : 'none');
    try {
      const d = n.userAgentData;
      if (d) {
        put('brands', (d.brands || []).map(b => b.brand + ' ' + b.version).join('|'));
        put('brandsMobile', !!d.mobile);
        put('brandsPlatform', String(d.platform || ''));
      }
    } catch (e) {}
    try {
      const c = document.createElement('canvas');
      const gl = c.getContext('webgl') || c.getContext('experimental-webgl');
      if (gl) {
        const ext = gl.getExtension('WEBGL_debug_renderer_info');
        put('webglVendor', ext ? String(gl.getParameter(ext.UNMASKED_VENDOR_WEBGL)) : '');
        put('webglRenderer', ext ? String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL)) : '');
        put('webglVersion', String(gl.getParameter(gl.VERSION) || ''));
      } else {
        put('webglRenderer', 'none');
      }
    } catch (e) { put('webglRenderer', 'error'); }
    try {
      const c = document.createElement('canvas');
      c.width = 200; c.height = 40;
      const ctx = c.getContext('2d');
      ctx.textBaseline = 'top'; ctx.font = '14px Arial';
      ctx.fillStyle = '#f60'; ctx.fillRect(0, 0, 200, 40);
      ctx.fillStyle = '#069'; ctx.fillText('TG-Persona 人机验证', 2, 2);
      const data = c.toDataURL();
      let h = 2166136261;
      for (let i = 0; i < data.length; i += 7) {
        h ^= data.charCodeAt(i);
        h = Math.imul(h, 16777619) >>> 0;
      }
      put('canvasHash', h.toString(16));
      put('canvasLen', data.length);
    } catch (e) { put('canvasHash', 'error'); }
    put('cfOpt', !!(window._cf_chl_opt || window.cf_chl_opt));
    put('turnstileGlobal', !!window.turnstile);
    put('challengeStage', !!document.querySelector(
      '#challenge-stage,#cf-challenge-running,#challenge-form,#challenge-body-text,#challenge-error-text'));
    const frames = Array.from(document.querySelectorAll('iframe[src*="challenges.cloudflare.com"]'));
    put('widgetIframes', frames.length);
    const src = frames.length ? String(frames[0].src || '') : '';
    put('widgetSrc', src.slice(0, 300));
    try {
      const m = /[?&]k=([^&]+)/.exec(src);
      put('sitekey', m ? decodeURIComponent(m[1]).slice(0, 60) : '');
    } catch (e) {}
    try {
      function deep(sel, root) {
        root = root || document;
        const hit = root.querySelectorAll(sel);
        if (hit.length) return hit[0];
        const all = root.querySelectorAll('*');
        for (let i = 0; i < all.length; i++) {
          if (all[i].shadowRoot) {
            const found = deep(sel, all[i].shadowRoot);
            if (found) return found;
          }
        }
        return null;
      }
      const el = deep("[name='cf-turnstile-response']");
      put('responseLen', el && el.value ? String(el.value).length : 0);
    } catch (e) { put('responseLen', -1); }
    put('bodyText', (document.body ? String(document.body.innerText || '') : '').slice(0, 200));
    put('url', String(location.href || '').slice(0, 240));
  } catch (e) {
    out.error = String(e).slice(0, 120);
  }
  return out;
}
"""


async def collect(page, diag, expected=None):
    """抓一次页面现场。expected 里可给 timezone / locale / is_mobile / proxy_label。"""
    expected = expected or {}
    try:
        facts = await page.evaluate(_COLLECT_JS)
    except Exception as error:  # noqa: BLE001
        event(diag, "collect_fail", error=type(error).__name__)
        diag.setdefault("notes", [])
        return diag
    if not isinstance(facts, dict):
        facts = {}
    diag["facts"] = facts
    event(diag, "collect", webdriver=facts.get("webdriver"),
          widget=facts.get("widgetIframes"), stage=facts.get("challengeStage"),
          tz=facts.get("tz"))
    _judge_fingerprint(diag, facts, expected)
    return diag


def _ua_is(facts, needle):
    return needle.lower() in str(facts.get("ua") or "").lower()


def _judge_fingerprint(diag, facts, expected):
    ua = str(facts.get("ua") or "")
    platform = str(facts.get("platform") or "")
    if facts.get("webdriver") is True:
        note(diag, "bad", "浏览器把自己是自动化这件事暴露了（navigator.webdriver=true），"
                          "Cloudflare 看到这一条就会直接降分。")
    if facts.get("hasChrome") is False:
        note(diag, "warn", "页面里没有 Chrome 自带的 chrome.runtime 对象，"
                           "这在不带浏览器的环境里很常见，属于会被重点看的指纹差异。")
    if facts.get("plugins") == 0:
        note(diag, "warn", "浏览器插件列表是空的，正常桌面 Chrome 一般不会这么干净。")
    # UA 与真实系统对不上：最容易踩的是“UA 写 Windows，机器其实是 Linux”。
    if ua and platform:
        ua_windows = "windows" in ua.lower()
        ua_mac = "macintosh" in ua.lower() or "mac os x" in ua.lower()
        ua_android = "android" in ua.lower()
        ua_ios = "iphone" in ua.lower() or "ipad" in ua.lower()
        if ua_windows and "win" not in platform.lower():
            note(diag, "bad", "自称是 Windows 的浏览器，系统那一栏却是「%s」，"
                              "这种对不上是最容易被识别的指纹矛盾。" % platform[:30])
        elif ua_mac and "mac" not in platform.lower():
            note(diag, "bad", "自称 macOS，系统栏却是「%s」，指纹自相矛盾。" % platform[:30])
        elif (ua_android or ua_ios) and not (facts.get("touch") or facts.get("maxTouch")):
            note(diag, "warn", "UA 写的是手机，但页面拿不到触摸能力，移动端指纹不成立。")
        elif not (ua_android or ua_ios or ua_windows or ua_mac) and "linux" not in ua.lower():
            note(diag, "info", "UA 没有声明常见系统，指纹一致性偏弱。")
    renderer = str(facts.get("webglRenderer") or "")
    spoofed = bool(expected.get("webgl_spoof"))
    if renderer in ("none", ""):
        note(diag, "warn", "页面根本建不出 WebGL 上下文，显卡这一项是空的；"
                           "可以在任务「浏览器环境」里打开 WebGL 伪装再试一次。")
    elif renderer in ("error",):
        note(diag, "warn", "页面里取不到 WebGL 信息，显卡能力这一项是空的。")
    elif any(word in renderer.lower() for word in ("swiftshader", "llvmpipe", "softpipe", "angle (google")):
        if spoofed:
            note(diag, "info", "WebGL 伪装已开：实际是软件渲染，但页面读到的显卡名已被替换成常见型号。")
        else:
            note(diag, "warn", "显卡走的是软件渲染（%s），真实浏览器一般不会是这种渲染器；"
                               "可以在任务「浏览器环境」里打开 WebGL 伪装。" % renderer[:48])
    want_tz = str(expected.get("timezone") or "")
    got_tz = str(facts.get("tz") or "")
    if want_tz and got_tz and want_tz != got_tz:
        note(diag, "warn", "浏览器时区是「%s」，面板配置的是「%s」，"
                           "时区和出口地区不一致时 Cloudflare 会额外加权。" % (got_tz, want_tz))
    want_mobile = expected.get("is_mobile")
    if want_mobile is not None and facts.get("brandsMobile") is not None:
        if bool(want_mobile) != bool(facts.get("brandsMobile")):
            note(diag, "info", "任务按%s端配置，但浏览器自己上报的是%s端。"
                 % ("移动" if want_mobile else "桌面", "移动" if facts.get("brandsMobile") else "桌面"))
    if facts.get("cfOpt"):
        note(diag, "info", "页面带了 Cloudflare 的挑战参数（_cf_chl_opt），说明这次确实在走挑战流程。")
    if facts.get("challengeStage"):
        diag.setdefault("turnstile", {})["interactive"] = True
        note(diag, "warn", "页面进入了交互式挑战（要人工勾选或点图片那种），"
                           "这种光靠脚本点勾选框基本过不去。")
    elif facts.get("widgetIframes"):
        note(diag, "ok", "Turnstile 控件正常渲染出来了，可以走到点击这一步。")
    proxy_label = str(expected.get("proxy_label") or "")
    if proxy_label:
        note(diag, "info", "本次出口：%s。" % proxy_label)
    if "本机" in proxy_label or "直连" in proxy_label:
        note(diag, "warn", "VPS 直连属于机房 IP，Turnstile 对机房网段的判定一直比住宅宽带严，"
                           "这一条改代码改不动。")


def turnstile_state(diag, state, detail=""):
    """记录一次 Turnstile 状态采样，并顺手记人话结论。"""
    if not isinstance(diag, dict):
        return
    box = diag.setdefault("turnstile", {"states": [], "clicks": 0, "token": 0,
                                        "clearance": False, "interactive": False,
                                        "denied": 0, "last_state": ""})
    states = box.setdefault("states", [])
    if state and (not states or states[-1][1] != state):
        states.append([int(time.time()), state, str(detail or "")[:80]])
        if len(states) > 20:
            del states[:len(states) - 20]
    box["last_state"] = state
    if state == "fail" and detail:
        event(diag, "turnstile_fail", detail=detail)


def click(diag, record, attempt=0, source="cdp"):
    """记一次点击的坐标、耗时和走位点数。"""
    if not isinstance(diag, dict) or not isinstance(record, dict):
        return
    item = dict(record)
    item["attempt"] = int(attempt)
    item["source"] = str(source)[:12]
    clicks = diag.setdefault("clicks", [])
    clicks.append(item)
    if len(clicks) > 6:
        del clicks[:len(clicks) - 6]
    box = diag.setdefault("turnstile", {})
    box["clicks"] = len(clicks)


def token(diag, length, clearance=False):
    if not isinstance(diag, dict):
        return
    box = diag.setdefault("turnstile", {})
    box["token"] = max(int(box.get("token") or 0), int(length or 0))
    if clearance:
        box["clearance"] = True
    event(diag, "token", length=int(length or 0), clearance=bool(clearance))


def clearance(diag, ok=True):
    """记录是否拿到 cf_clearance；拿不到的站即使有 token 也未必放行。"""
    if not isinstance(diag, dict):
        return
    box = diag.setdefault("turnstile", {})
    box["clearance"] = bool(ok)
    event(diag, "clearance", ok=bool(ok))


def http_seen(diag, status, url=""):
    if not isinstance(diag, dict):
        return
    if int(status or 0) in (403, 429):
        box = diag.setdefault("turnstile", {})
        box["denied"] = int(box.get("denied") or 0) + 1
        event(diag, "http_denied", status=int(status), url=str(url)[:120])


def analyze(diag):
    """把已收集的事实翻成最终人话小结，并生成卡片上的一行摘要。"""
    if not isinstance(diag, dict):
        return diag
    box = diag.get("turnstile") or {}
    mode = "ai" if str(diag.get("mode") or "") == "ai" else "script"
    clicks = int(box.get("clicks") or 0)
    tok = int(box.get("token") or 0)
    if mode == "ai":
        note(diag, "info", "这次用的是 AI 操控模式：点哪里由 AI 看截图决定，"
                           "机器只负责把这一下点得像人。")
    if tok:
        note(diag, "ok", "已经拿到 Turnstile 通行证（token %d 位）。" % tok)
    if box.get("clearance"):
        note(diag, "ok", "cf_clearance 也拿到了，说明 Cloudflare 这次认了这台浏览器。")
    elif tok:
        note(diag, "warn", "有 token 但没等到 cf_clearance，站点可能还不放行，"
                           "这种情况多半是出口 IP 被盯得比较紧。")
    if clicks and not tok:
        if mode == "ai":
            note(diag, "bad", "AI 自己点了 %d 次，通行证还是没下来：这多半不是点歪了，"
                              "而是 Cloudflare 不认这台浏览器的指纹或这条出口 IP。" % clicks)
        else:
            note(diag, "bad", "点了 %d 次勾选框都没拿到通行证，说明不是“没点到”，"
                              "而是 Cloudflare 压根没给过。" % clicks)
    if int(box.get("denied") or 0):
        note(diag, "warn", "Cloudflare 直接回过 403/429，通常是出口 IP 信誉问题，先换出口再谈轨迹。")
    if not clicks and not tok and (box.get("last_state") in ("wait", "")):
        if mode == "ai":
            note(diag, "warn", "AI 这一轮一次都没点成验证框（它看截图没找着，或者给的坐标偏了），"
                               "等于没验过。")
        else:
            note(diag, "warn", "整段时间都没点成勾选框（控件在封闭 shadow root 里，或者位置没算准）。")
    facts = diag.get("facts") or {}
    expect_cf = bool((diag.get("expected") or {}).get("needs_cf"))
    if (expect_cf and not tok
            and not int(facts.get("widgetIframes") or 0)
            and not str(facts.get("sitekey") or "").strip()):
        note(diag, "warn", "这次页面上始终没有 Turnstile 控件（iframe 0、sitekey 空），"
                           "不是点歪了，是控件本身没加载出来；稍后重跑一次再看。")
    diag["line"] = summary_line(diag)
    return diag


def summary_line(diag):
    """卡片上那一行：先说卡在哪，再说一句原因。"""
    if not isinstance(diag, dict):
        return ""
    box = diag.get("turnstile") or {}
    ai = str(diag.get("mode") or "") == "ai"
    parts = []
    if box.get("interactive"):
        parts.append("卡在交互式挑战")
    elif int(box.get("token") or 0):
        parts.append("验证已通过")
    elif int(box.get("clicks") or 0):
        parts.append("%s点了 %d 次没通过验证" % ("AI " if ai else "",
                                                 int(box.get("clicks") or 0)))
    elif (diag.get("facts") or {}).get("widgetIframes"):
        parts.append("验证控件出现了但 AI 没点到" if ai else "验证控件出现了但没点到")
    else:
        parts.append("AI 没看到验证控件" if ai else "这次没出现验证控件")
    reasons = [item["text"] for item in (diag.get("notes") or []) if item.get("level") in ("bad", "warn")]
    if reasons:
        head = reasons[0].split("（")[0].split("，")[0].strip("。")
        parts.append(head[:60])
    return "；".join(parts)


def sorted_notes(diag):
    notes = list((diag or {}).get("notes") or [])
    return sorted(notes, key=lambda item: _ORDER.get(item.get("level"), 9))


# 喂给 AI 的字段白名单：只挑判断用得上的，UA 之类的长串也会被截断。
EVIDENCE_FACT_KEYS = ("ua", "platform", "languages", "webdriver", "hasChrome", "plugins",
                      "mimeTypes", "hardware", "memory", "tz", "tzOffset", "screen", "inner",
                      "outer", "dpr", "touch", "brands", "brandsMobile", "brandsPlatform",
                      "webglVendor", "webglRenderer", "canvasHash", "cfOpt", "widgetIframes",
                      "sitekey", "challengeStage", "responseLen", "notif")


def evidence(diag, redact=None, limit=160):
    """抽一份给 AI 排错用的证据；redact 由调用方注入（面板的脱敏函数）。"""
    if not isinstance(diag, dict) or not diag:
        return {}
    clean = redact or (lambda text: str(text)[:limit])
    facts = diag.get("facts") if isinstance(diag.get("facts"), dict) else {}
    safe_facts = {}
    for key in EVIDENCE_FACT_KEYS:
        if key not in facts:
            continue
        value = facts[key]
        safe_facts[key] = clean(value) if isinstance(value, str) else value
    notes = []
    for item in (diag.get("notes") or [])[:12]:
        if isinstance(item, dict):
            notes.append({"level": item.get("level"), "text": clean(item.get("text") or "")})
    return {"mode": "ai" if str(diag.get("mode") or "") == "ai" else "script",
            "line": clean(diag.get("line") or ""),
            "notes": notes,
            "turnstile": diag.get("turnstile") if isinstance(diag.get("turnstile"), dict) else {},
            "clicks": (diag.get("clicks") or [])[-3:],
            "facts": safe_facts}


def compact(diag, keep_facts=True):
    """存进设置库的瘦身版：事实字段截短，事件只留最后 20 条。"""
    if not isinstance(diag, dict):
        return {}
    data = {
        "started": diag.get("started") or 0,
        "mode": "ai" if str(diag.get("mode") or "") == "ai" else "script",
        "target": str(diag.get("target") or "")[:60],
        "line": str(diag.get("line") or "")[:160],
        "notes": sorted_notes(diag)[:_MAX_NOTES],
        "turnstile": {key: value for key, value in (diag.get("turnstile") or {}).items()
                      if key != "states"},
        "states": (diag.get("turnstile") or {}).get("states", [])[-8:],
        "clicks": (diag.get("clicks") or [])[-3:],
        "events": (diag.get("events") or [])[-20:],
    }
    if keep_facts:
        facts = {}
        for key, value in (diag.get("facts") or {}).items():
            if isinstance(value, str):
                facts[key] = value[:160]
            elif isinstance(value, (int, float, bool)) or value is None:
                facts[key] = value
        data["facts"] = facts
    return data


def markdown(diag, target=None, steps=None, extra=None):
    """导出给人看的报告：先结论，再证据，最后原始数据。"""
    target = target or {}
    diag = diag or {}
    lines = ["# 人机验证诊断报告", ""]
    lines.append("- 目标：%s（%s）" % (target.get("name") or "-", target.get("bot") or "-"))
    started = int(diag.get("started") or 0)
    if started:
        lines.append("- 时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(started)))
    lines.append("- 操控模式：%s" % ("AI 看截图点（轨迹仍拟人）"
                                 if str(diag.get("mode") or "") == "ai" else "脚本点击"))
    if diag.get("line"):
        lines.append("- 一句话结论：%s" % diag["line"])
    if extra:
        for key, value in extra.items():
            lines.append("- %s：%s" % (key, value))
    lines += ["", "## 结论", ""]
    notes = sorted_notes(diag)
    if not notes:
        lines.append("这次没有采集到可用于判断的现场信息。")
    for item in notes:
        lines.append("- 【%s】%s" % (LEVEL_TEXT.get(item.get("level"), "说明"), item.get("text")))
    facts = diag.get("facts") or {}
    if facts:
        lines += ["", "## 浏览器现场", ""]
        for key in ("ua", "platform", "languages", "webdriver", "hasChrome", "plugins",
                    "mimeTypes", "hardware", "memory", "tz", "tzOffset", "screen", "inner",
                    "outer", "dpr", "touch", "brands", "webglVendor", "webglRenderer",
                    "canvasHash", "cfOpt", "widgetIframes", "sitekey", "challengeStage",
                    "responseLen", "notif"):
            if key in facts:
                lines.append("- %s：%s" % (key, facts[key]))
    clicks = diag.get("clicks") or []
    if clicks:
        lines += ["", "## 点击记录", ""]
        for item in clicks:
            label = str(item.get("label") or "").strip()
            lines.append("- 第 %s 次：(%s, %s)，走位 %s 点 / %s 秒，按下 %s ms，落点来源 %s%s"
                         % (item.get("attempt", "?"), item.get("x", "?"), item.get("y", "?"),
                            item.get("points", "?"), item.get("seconds", "?"),
                            item.get("press_ms", "?"), item.get("source", "-"),
                            "，目标「%s」" % label[:20] if label else ""))
    events = diag.get("events") or []
    if events:
        lines += ["", "## 技术事件", ""]
        for item in events:
            rest = {key: value for key, value in item.items() if key not in ("t", "name")}
            lines.append("- [%s] %s %s" % (item.get("t", ""), item.get("name", ""),
                                           json.dumps(rest, ensure_ascii=False) if rest else ""))
    if steps:
        lines += ["", "## 执行步骤", ""]
        for item in steps:
            lines.append("- [%s] %s" % (item.get("t", ""), item.get("msg", "")))
    lines += ["", "---", "", "原始数据在同目录的 diagnostics.json，完整技术日志在面板的「日志」里。"]
    return "\n".join(lines)


def build_zip(diag, target=None, steps=None, shots=None, shot_dir=None, extra=None):
    """打包诊断：人话报告 + 原始 JSON + 本次截图。"""
    import os

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("诊断报告.md", markdown(diag, target, steps, extra))
        archive.writestr("diagnostics.json",
                         json.dumps({"diagnostic": diag, "target": target or {},
                                     "steps": steps or [], "extra": extra or {}},
                                    ensure_ascii=False, indent=2))
        for name in shots or []:
            if not shot_dir:
                continue
            path = os.path.join(shot_dir, str(name))
            try:
                if os.path.isfile(path):
                    archive.write(path, "截图/" + str(name))
            except OSError:
                continue
    buffer.seek(0)
    return buffer.getvalue()


def slug(text, fallback="cf"):
    raw = str(text or "").strip() or fallback
    out = []
    for char in raw:
        if char.isalnum() or char in "-_":
            out.append(char)
        else:
            out.append("-")
    value = "".join(out).strip("-")
    return (value or fallback)[:32]