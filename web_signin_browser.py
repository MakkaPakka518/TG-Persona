"""网页签到的浏览器流程模块。

只复用 cf_signin 里已经验证过的 Turnstile/点击/等结果能力，不把 Telegram
MiniApp 的 WebView UA 混进来：这里的预设都是真实浏览器的网页 UA。
"""

import asyncio
import json
import re
import time

import cf_signin

DEFAULT_WEB_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36")

WEB_BROWSER_PRESETS = [
    {
        "key": "web_default",
        "label": "默认（桌面 Chrome）",
        "base": "current",
        "ua": "",
    },
    {
        "key": "web_windows",
        "label": "Windows Chrome",
        "base": "windows_chrome",
        "ua": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"),
    },
    {
        "key": "web_mac",
        "label": "macOS Chrome",
        "base": "mac_chrome",
        "ua": ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"),
    },
    {
        "key": "web_android",
        "label": "Android Chrome（网页）",
        "base": "android_pixel8",
        "ua": ("Mozilla/5.0 (Linux; Android 15; Pixel 8) AppleWebKit/537.36 "
               "(KHTML, like Gecko) Chrome/146.0.0.0 Mobile Safari/537.36"),
    },
    {
        "key": "web_iphone",
        "label": "iPhone Safari（网页）",
        "base": "ios_iphone15",
        "ua": ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_6 like Mac OS X) "
               "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.6 "
               "Mobile/15E148 Safari/604.1"),
    },
]
WEB_BROWSER_PRESET_MAP = {item["key"]: item for item in WEB_BROWSER_PRESETS}

# 网页步骤只保留 MiniApp 的三类动作；「回机器人」不属于网页签到。
WEB_STEP_TYPES = ("wait_cf", "click", "wait_result")


def _guess_base(ua):
    text = str(ua or "")
    if re.search(r"Android", text, re.I):
        return "android_pixel8"
    if re.search(r"iPhone|iPad|iPod", text, re.I):
        return "ios_iphone15"
    if re.search(r"Windows NT", text, re.I):
        return "windows_chrome"
    if re.search(r"Macintosh|Mac OS X", text, re.I):
        return "mac_chrome"
    return "current"


def preset_of(row):
    row = row or {}
    key = str(row.get("ua_preset") or "web_default").strip()
    preset = WEB_BROWSER_PRESET_MAP.get(key)
    if preset is None:
        key = "custom" if key == "custom" else "web_default"
        preset = WEB_BROWSER_PRESET_MAP.get(key) or WEB_BROWSER_PRESET_MAP["web_default"]
    return key, preset


def web_browser_profile(row):
    """真实网页浏览器的 UA + 与 UA 配套的窗口/触摸/DPR。"""
    row = row or {}
    key, preset = preset_of(row)
    ua = re.sub(r"[\r\n]+", " ", str(row.get("ua") or "")).strip()[:512]
    base_key = preset.get("base") or "current"
    if key == "custom":
        base_key = _guess_base(ua)
    profile = cf_signin.browser_profile({"browser_preset": base_key})
    profile["ua"] = ua or str(preset.get("ua") or "") or DEFAULT_WEB_UA
    profile["label"] = "自定义网页浏览器" if key == "custom" else preset["label"]
    return profile


def http_ua(row):
    """纯 HTTP 阶段也必须使用同一套网页 UA，不能退回 httpx 默认 UA。"""
    return web_browser_profile(row)["ua"] or DEFAULT_WEB_UA


def steps_of(row):
    row = row or {}
    raw = row.get("steps")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except Exception:
            raw = []
    fallback = str(row.get("btn_kw") or "签到")
    steps = cf_signin.normalize_steps(raw, fallback)
    out = []
    for step in steps:
        kind = step.get("type")
        if kind not in WEB_STEP_TYPES:
            continue
        if kind == "click":
            text = str(step.get("text") or "").strip()[:40]
            if not text:
                continue
            step = {"type": "click", "text": text}
        out.append(step)
    return out


def _message(data):
    if isinstance(data, dict):
        for key in ("message", "msg", "detail", "error"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()[:200]
    return ""


def _token(data):
    if not isinstance(data, dict):
        return ""
    for key in ("accessToken", "access_token", "token", "jwt"):
        value = data.get(key)
        if isinstance(value, str) and value:
            return value
    for key in ("data", "user", "result"):
        inner = data.get(key)
        if isinstance(inner, dict):
            for name in ("accessToken", "access_token", "token", "jwt"):
                value = inner.get(name)
                if isinstance(value, str) and value:
                    return value
    return ""


def _number(data, keys):
    if not isinstance(data, dict):
        return 0
    for source in (data, data.get("data"), data.get("user"), data.get("checkin")):
        if not isinstance(source, dict):
            continue
        for key in keys:
            value = source.get(key)
            if isinstance(value, (int, float)):
                return int(value)
    return 0


def _solve(question):
    text = str(question or "").translate(str.maketrans({"×": "*", "÷": "/", "＋": "+", "－": "-", "−": "-"}))
    tokens = re.findall(r"\d+(?:\.\d+)?|[+\-*/]", text)
    while tokens and tokens[0] in "+-*/":
        tokens.pop(0)
    while tokens and tokens[-1] in "+-*/":
        tokens.pop()
    if not tokens or len(tokens) % 2 == 0:
        return None
    expr = "".join(tokens)
    if "**" in expr or "//" in expr or not re.fullmatch(r"[0-9.+\-*/]+", expr):
        return None
    try:
        value = eval(expr, {"__builtins__": {}}, {})
    except Exception:
        return None
    if not isinstance(value, (int, float)) or value != int(value):
        return None
    return int(value)


_FETCH_JS = """async ({method, url, payload, token}) => {
  const headers = {"Accept": "application/json, text/plain, */*"};
  if (payload !== null) headers["Content-Type"] = "application/json";
  if (token) headers["Authorization"] = "Bearer " + token;
  const resp = await fetch(url, {
    method, headers, credentials: "include",
    body: payload === null ? undefined : JSON.stringify(payload)
  });
  const text = await resp.text();
  let data;
  try { data = JSON.parse(text); } catch (e) { data = {raw: text.slice(0, 300)}; }
  return {status: resp.status, data};
}"""


async def _api(page, site, method, path, payload=None, token=""):
    return await page.evaluate(_FETCH_JS, {
        "method": method,
        "url": site.rstrip("/") + path,
        "payload": payload,
        "token": token,
    })


async def _inject_token(page, key, token):
    key = key or "accessToken"
    await page.evaluate("""({key, token}) => {
      try { localStorage.setItem(key, token); } catch (e) {}
      try { localStorage.setItem('accessToken', token); } catch (e) {}
      try { localStorage.setItem('token', token); } catch (e) {}
      try { document.cookie = key + '=' + encodeURIComponent(token) + '; path=/'; } catch (e) {}
    }""", {"key": key, "token": token})


def _target(row, steps):
    return {
        "steps": steps,
        "flow": cf_signin.steps_text(steps),
        "success_kw": str((row or {}).get("success_kw") or "签到成功"),
        "confirm": str((row or {}).get("btn_kw") or "签到"),
        "bot": "",
        "auto_sign": not any(step.get("type") == "click" for step in steps),
    }


async def run(row, log=print, timezone_name="Asia/Shanghai"):
    """登录接口 -> 浏览器过 CF/按步骤点击 -> 返回签到结果。"""
    from playwright.async_api import async_playwright

    row = dict(row or {})
    site = str(row.get("site") or "").strip().rstrip("/")
    username = str(row.get("username") or "").strip()
    password = str(row.get("password") or "")
    steps = steps_of(row)
    result = {"site": site, "username": username, "question": "", "answer": None,
              "points": 0, "balance": 0, "message": "", "ok": False, "already": False,
              "stage": "login", "steps": steps}
    if not site.startswith(("http://", "https://")):
        result["message"] = "站点地址需以 http:// 或 https:// 开头"
        return result
    if not steps:
        result["message"] = "没有配置浏览器步骤"
        return result
    chrome = cf_signin.chrome_path()
    if not chrome:
        result["message"] = "没有检测到官方 Chrome，网页浏览器流程需要它"
        return result
    profile = web_browser_profile(row)
    timezone_name = str(timezone_name or "Asia/Shanghai")
    xs = max(200, int(round(profile["screen_width"] * profile["device_scale_factor"])))
    ys = max(200, int(round(profile["screen_height"] * profile["device_scale_factor"])))
    display = cf_signin.ensure_display(xs, ys)
    headless = not bool(display)
    target = _target(row, steps)
    browser_url = str(row.get("browser_url") or "").strip() or site
    token_key = str(row.get("token_storage_key") or "accessToken").strip()
    log("网页浏览器流程：%s；窗口 %d×%d；viewport %s；时区 %s；UA %s"
        % (profile["label"], profile["screen_width"], profile["screen_height"],
           profile["viewport_mode"], timezone_name, (profile["ua"] or "官方默认")[:100]))
    cf_signin.sweep_stale_chrome(log)
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(
            executable_path=chrome, headless=headless,
            ignore_default_args=["--enable-automation"],
            args=[
                "--no-sandbox", "--disable-dev-shm-usage",
                "--disable-blink-features=AutomationControlled",
                "--lang=zh-CN", "--no-first-run", "--no-default-browser-check",
                "--window-size=%d,%d" % (profile["viewport_width"], profile["viewport_height"]),
                "--window-position=0,0",
                "--disable-backgrounding-occluded-windows",
                "--disable-renderer-backgrounding",
                "--disable-background-timer-throttling",
            ] + cf_signin.LANG_ARGS + cf_signin.GL_ARGS,
        )
        viewport = profile["viewport"] or {
            "width": profile["screen_width"],
            "height": max(200, profile["screen_height"] - cf_signin.NATIVE_APP_FRAME_H),
        }
        context = await browser.new_context(
            locale=profile["locale"],
            timezone_id=timezone_name,
            viewport=viewport,
            screen={"width": profile["screen_width"], "height": profile["screen_height"]},
            is_mobile=profile["is_mobile"],
            has_touch=profile["has_touch"],
            device_scale_factor=profile["device_scale_factor"],
            **({"user_agent": profile["ua"]} if profile["ua"] else {}),
        )
        context.set_default_timeout(20000)
        await context.add_init_script(
            "Object.defineProperty(navigator,'webdriver',{get:()=>undefined});"
            "window.chrome=window.chrome||{runtime:{}};")
        page = await context.new_page()
        try:
            await page.goto(site, wait_until="domcontentloaded", timeout=45000)
            await page.wait_for_timeout(1200)
            # 先把开头的 CF 步骤过掉；如果 CF 在点击之后，后面还会按顺序再走。
            for step in steps:
                if step.get("type") != "wait_cf":
                    break
                await cf_signin._step_wait_cf(page, target, log)
            result["stage"] = "login"
            status, data = await _api(page, site, "POST", "/api/auth/login",
                                      {"username": username, "password": password})
            token = _token(data)
            if status != 200 or not token:
                result["message"] = _message(data) or ("登录失败(HTTP %s)" % status)
                return result
            page_steps = [step for step in steps
                          if step.get("type") in ("click", "wait_result")]
            if page_steps:
                result["stage"] = "browser"
                await _inject_token(page, token_key, token)
                await page.goto(browser_url, wait_until="domcontentloaded", timeout=45000)
                await page.wait_for_timeout(1600)
                text = await cf_signin._page_text(page)
                for step in steps:
                    kind = step.get("type")
                    arg = step.get("text") or ""
                    if kind == "wait_cf":
                        text = await cf_signin._step_wait_cf(page, target, log)
                    elif kind == "click":
                        text = await cf_signin._step_click(page, target, arg, log)
                    elif kind == "wait_result":
                        text = await cf_signin._step_wait_result(page, target, log)
                    if cf_signin._hit_success(text, target):
                        break
                if cf_signin._hit_success(text, target):
                    result["ok"] = True
                    result["message"] = "签到成功"
                else:
                    result["message"] = (text.strip()[:200] or "浏览器流程没看到签到成功")
                return result
            # 没有点击步骤：仍按叶子的算术验证码接口签到，只是在浏览器上下文里发请求。
            result["stage"] = "captcha"
            status, data = await _api(page, site, "GET", "/api/auth/me/checkin/captcha",
                                      token=token)
            if status != 200:
                result["message"] = _message(data) or ("取验证码失败(HTTP %s)" % status)
                return result
            question = ""
            captcha_token = ""
            if isinstance(data, dict):
                question = str(data.get("question") or data.get("challenge") or data.get("expression") or "")
                captcha_token = str(data.get("token") or data.get("captchaToken") or "")
            result["question"] = question
            answer = _solve(question)
            if answer is None:
                result["message"] = "验证码题目无法解析: " + (question or "(空)")
                return result
            result["answer"] = answer
            result["stage"] = "checkin"
            status, data = await _api(page, site, "POST", "/api/auth/me/checkin",
                                      {"captchaToken": captcha_token,
                                       "captchaAnswer": str(answer)}, token=token)
            result["points"] = _number(data, ("reward", "todayReward", "points", "score", "totalPoints", "total_points"))
            result["balance"] = _number(data, ("balance", "totalPoints", "total_points", "points", "score"))
            checked = data.get("checkedIn") if isinstance(data, dict) else None
            if status != 200 or (isinstance(data, dict) and (data.get("success") is False or data.get("ok") is False)):
                result["message"] = _message(data) or ("HTTP %s" % status)
            elif checked is False:
                result["already"] = True
                result["message"] = "今日已签到"
            else:
                result["ok"] = True
                result["message"] = _message(data) or "签到成功"
            return result
        finally:
            try:
                await context.close()
            except Exception:
                pass
            try:
                await browser.close()
            except Exception:
                pass
