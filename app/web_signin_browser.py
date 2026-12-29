"""网页签到的浏览器流程模块。

只复用 cf_signin 里已经验证过的 Turnstile/点击/等结果能力，不把 Telegram
MiniApp 的 WebView UA 混进来：这里的预设都是真实浏览器的网页 UA。
"""

import asyncio
import json
import re
import time
from urllib.parse import urlsplit

from . import cf_signin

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

# 网页签到只开放浏览器内动作；「回机器人」不属于网页签到。
WEB_STEP_TYPES = ("wait_cf", "click", "solve_arithmetic", "wait_result", "wait_element_text")

# 人机验证出现的位置。旧任务没有该字段时为空，只按 steps / 纯 HTTP 老流程跑。
WEB_CF_STAGE_OPTIONS = [
    {"key": "open", "label": "打开站点后"},
    {"key": "login", "label": "登录时"},
    {"key": "checkin", "label": "签到时"},
]
WEB_CF_STAGES = tuple(item["key"] for item in WEB_CF_STAGE_OPTIONS)

LOGIN_USER_SELECTORS = (
    "input[name=\"username\"]", "input[name=\"user\"]", "input[name=\"email\"]",
    "input[type=\"email\"]", "input[autocomplete=\"username\"]", "form input[type=\"text\"]",
)
LOGIN_PASS_SELECTORS = (
    "input[type=\"password\"]", "input[name=\"password\"]", "input[autocomplete=\"current-password\"]",
)
LOGIN_SUBMIT_SELECTORS = (
    "button[type=\"submit\"]", "input[type=\"submit\"]",
    "button:has-text(\"登录\")", "button:has-text(\"登入\")",
    "button:has-text(\"Log in\")", "button:has-text(\"Login\")",
)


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


def steps_of(row, strict=False):
    row = row or {}
    raw = row.get("steps")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except Exception:
            raw = []
    fallback = str(row.get("btn_kw") or "签到")
    out = []
    for item in raw if isinstance(raw, list) else []:
        if isinstance(item, dict) and str(item.get("type") or "").strip().lower() == "solve_arithmetic":
            out.append({"type": "solve_arithmetic",
                        "text": str(item.get("text") or "签到").strip()[:40] or "签到"})
            continue
        for step in cf_signin.normalize_steps([item], fallback, strict=strict):
            if step.get("type") in WEB_STEP_TYPES:
                out.append(step)
    if strict and sum(step.get("type") == "wait_element_text" for step in out) > 1:
        raise ValueError("每条流程最多配置一个元素文本检查步骤")
    return out[:8]


def cf_stages_of(row):
    """人机验证阶段：open / login / checkin，顺序固定、去重、忽略未知值。"""
    row = row or {}
    raw = row.get("cf_stages")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw or "[]")
        except Exception:
            raw = []
    if not isinstance(raw, list):
        raw = []
    wanted = {str(item or "").strip().lower() for item in raw}
    return [key for key in WEB_CF_STAGES if key in wanted]


def configured(row):
    """有显式步骤或有人机验证阶段时才需要浏览器；否则保持旧纯 HTTP。"""
    return bool(steps_of(row) or cf_stages_of(row))


def _selectors(row, key, defaults):
    value = str((row or {}).get(key) or "").strip()
    return (value,) if value else defaults


async def _first_visible(page, selectors):
    for selector in selectors:
        try:
            locator = page.locator(selector).first
            if await locator.count() and await locator.is_visible():
                return locator
        except Exception:
            continue
    return None


async def _login_form_visible(page, row):
    """判断当前页面是否仍停在普通账号密码登录表单。"""
    user = await _first_visible(
        page, _selectors(row, "login_user_selector", LOGIN_USER_SELECTORS))
    password = await _first_visible(
        page, _selectors(row, "login_pass_selector", LOGIN_PASS_SELECTORS))
    return user is not None and password is not None


async def _cf_on_page(page):
    """快速判断当前页有没有 CF/Turnstile，避免没验证的站白等 30 秒。"""
    try:
        state, _detail = await cf_signin._turnstile_state(page)
        if state in ("wait", "ok", "fail"):
            return True
        if await cf_signin._turnstile_token(page):
            return True
        if await cf_signin._clearance_value(page):
            return True
        text = (await cf_signin._page_text(page) or "").lower()
        return any(word in text for word in (
            "verify you are human", "checking your browser", "确认您是真人",
            "正在检查您的浏览器", "人机验证", "turnstile",
        ))
    except Exception:
        return False


async def _wait_cf_stage(page, target, log):
    """按配置的阶段等人机验证；当前页没有验证控件就快速跳过。"""
    for _ in range(4):
        if await _cf_on_page(page):
            return await cf_signin._step_wait_cf(page, target, log)
        await asyncio.sleep(1.2)
    log("本阶段没检测到 Turnstile，跳过")
    return await cf_signin._page_text(page)


async def _read_token(page, key):
    """从 localStorage / sessionStorage / cookie 读登录 token。"""
    keys = [key or "accessToken", "accessToken", "access_token", "token", "jwt"]
    return await page.evaluate("""({keys}) => {
      for (const k of keys) {
        try { const v = localStorage.getItem(k); if (v) return v; } catch (e) {}
        try { const v = sessionStorage.getItem(k); if (v) return v; } catch (e) {}
      }
      try {
        const pairs = String(document.cookie || '').split(';');
        for (const pair of pairs) {
          const i = pair.indexOf('=');
          if (i < 0) continue;
          const k = pair.slice(0, i).trim();
          if (keys.includes(k)) return decodeURIComponent(pair.slice(i + 1).trim());
        }
      } catch (e) {}
      return '';
    }""", {"keys": keys})


async def _form_login(page, row, stages, log, site=""):
    """登录页表单登录：填账号密码，必要时在提交前后过 CF。返回 token（可能为空）。"""
    if site and not _same_origin(page.url, site):
        raise RuntimeError("登录页跳转到不同源地址，已拒绝填写账号密码")
    user = await _first_visible(page, _selectors(row, "login_user_selector", LOGIN_USER_SELECTORS))
    password = await _first_visible(page, _selectors(row, "login_pass_selector", LOGIN_PASS_SELECTORS))
    submit = await _first_visible(page, _selectors(row, "login_submit_selector", LOGIN_SUBMIT_SELECTORS))
    if user is None or password is None:
        raise RuntimeError("登录页没找到账号/密码输入框")
    if site and not _same_origin(page.url, site):
        raise RuntimeError("登录页跳转到不同源地址，已拒绝填写账号密码")
    await user.fill(str(row.get("username") or ""))
    await password.fill(str(row.get("password") or ""))
    if site and not _same_origin(page.url, site):
        raise RuntimeError("登录页跳转到不同源地址，已拒绝提交账号密码")
    if "login" in stages:
        await _wait_cf_stage(page, _target(row, []), log)
    if site and not _same_origin(page.url, site):
        raise RuntimeError("登录验证期间跳转到不同源地址，已停止提交账号密码")
    if submit is not None:
        await submit.click()
    else:
        await password.press("Enter")
    log("已提交登录表单，等待登录结果")
    await page.wait_for_timeout(1500)
    if "login" in stages:
        await _wait_cf_stage(page, _target(row, []), log)
    if site and not _same_origin(page.url, site):
        raise RuntimeError("登录提交后跳转到不同源地址，已停止后续操作")
    token = await _read_token(page, str(row.get("token_storage_key") or "accessToken"))
    if token:
        return token
    # CF 通过后有些站还要再点一次提交；只补一次，避免连点。
    if submit is not None:
        if site and not _same_origin(page.url, site):
            raise RuntimeError("登录验证期间跳转到不同源地址，已停止补交账号密码")
        try:
            if await submit.is_visible():
                if site and not _same_origin(page.url, site):
                    raise RuntimeError("登录验证期间跳转到不同源地址，已停止补交账号密码")
                await submit.click()
                await page.wait_for_timeout(1500)
                if "login" in stages:
                    await _wait_cf_stage(page, _target(row, []), log)
                if site and not _same_origin(page.url, site):
                    raise RuntimeError("登录提交后跳转到不同源地址，已停止后续操作")
                token = await _read_token(page, str(row.get("token_storage_key") or "accessToken"))
        except RuntimeError:
            raise
        except Exception:
            pass
    return token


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


async def _solve_arithmetic_step(page, target, submit_text, log, deadline=None):
    """网页流程使用和 MiniApp 相同的显式算术验证码步骤。"""
    return await cf_signin._step_solve_arithmetic(
        page, target, submit_text, log, deadline=deadline)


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
    return cf_signin.solve_arithmetic(question)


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


def _same_origin(left, right):
    a, b = urlsplit(str(left or "")), urlsplit(str(right or ""))
    return bool(a.scheme and a.netloc and b.scheme and b.netloc and
                (a.scheme.lower(), a.netloc.lower()) == (b.scheme.lower(), b.netloc.lower()))


async def _goto_same_origin(page, url, site, timeout=45000, settle_ms=1600):
    await page.goto(url, wait_until="domcontentloaded", timeout=timeout)
    await page.wait_for_timeout(settle_ms)
    if not _same_origin(page.url, site):
        raise RuntimeError("签到页跳转到不同源地址，已停止后续操作")


async def _api(page, site, method, path, payload=None, token=""):
    if not _same_origin(page.url, site):
        raise RuntimeError("浏览器当前页面与站点不同源，已拒绝发送账号或 Token")
    response = await page.evaluate(_FETCH_JS, {
        "method": method,
        "url": site.rstrip("/") + path,
        "payload": payload,
        "token": token,
    })
    # _FETCH_JS 返回 {status, data} 对象；不能直接二元解包，否则 Python
    # 会迭代字典键名（"status"、"data"），导致登录状态和 token 永远读错。
    if not isinstance(response, dict):
        return 0, {"message": "浏览器接口返回格式异常"}
    return response.get("status", 0), response.get("data")


async def _authenticated_session(page, site, token=""):
    """登录接口返回 200 不等于登录完成；区分明确拒绝与探测服务故障。"""
    try:
        status, _data = await _api(page, site, "GET", "/api/auth/me/checkin/captcha", token=token)
        if status == 200:
            return True
        if status in (401, 403, 404):
            # 401/403 是明确未授权；404 兼容没有该探测路由的站点。
            return False
        # 5xx/其它状态不能证明登录失败或成功，禁止降级确认。
        return None
    except Exception:
        # 网络/驱动异常不能当成站点明确拒绝。
        return None


async def _form_login_confirmed(page, site, login_url, row, token=""):
    """确认表单登录：优先鉴权接口，否则确认同源页面已离开登录态。"""
    if not _same_origin(page.url, site):
        return False
    probe = await _authenticated_session(page, site, token)
    if probe is True:
        return True
    if probe is None:
        return False
    if token:
        return False
    if await _login_form_visible(page, row):
        return False
    current = urlsplit(page.url)
    configured = urlsplit(login_url)
    moved = (current.path, current.query) != (configured.path, configured.query)
    # 部分站点把登录页配置为受保护的 dashboard：未登录时先重定向到
    # /login?redirect=...，登录成功后又回到原 dashboard，因此最终地址
    # 可能与 login_url 完全相同。只要当前已离开常见登录路径且表单消失，
    # 这是同源站点自身的登录态确认，不能再要求 URL 必须变化。
    login_like = re.search(r"/(?:login|signin|sign-in|auth)(?:/|$)",
                           (current.path or "").lower()) is not None
    return moved or not login_like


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


async def _result_matches(page, text, target, element_step=None):
    if element_step:
        return await cf_signin._element_text_matches(
            page, element_step.get("selector"), element_step.get("text"),
            element_step.get("match", "exact"))
    return cf_signin._hit_success(text, target)


async def run(row, log=print, timezone_name="Asia/Shanghai"):
    """登录接口 -> 浏览器过 CF/按步骤点击 -> 返回签到结果。"""
    from playwright.async_api import async_playwright

    row = dict(row or {})
    site = str(row.get("site") or "").strip().rstrip("/")
    username = str(row.get("username") or "").strip()
    password = str(row.get("password") or "")
    steps = steps_of(row, strict=True)
    stages = cf_stages_of(row)
    result = {"site": site, "username": username, "question": "", "answer": None,
              "points": 0, "balance": 0, "message": "", "ok": False, "already": False,
              "stage": "login", "steps": steps, "cf_stages": stages}
    if not site.startswith(("http://", "https://")):
        result["message"] = "站点地址需以 http:// 或 https:// 开头"
        return result
    login_url = str(row.get("login_url") or "").strip() or site
    browser_url = str(row.get("browser_url") or "").strip() or site
    for label, target_url in (("登录页", login_url), ("签到页", browser_url)):
        parts = urlsplit(target_url)
        if (not _same_origin(target_url, site) or parts.username is not None or
                parts.password is not None or "\\" in target_url):
            result["message"] = label + "必须是无凭据的同源地址，已拒绝发送账号或登录凭据"
            return result
    if not steps and not stages:
        result["message"] = "没有配置浏览器步骤或人机验证阶段"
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
    element_step = next((step for step in steps if step.get("type") == "wait_element_text"), None)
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
            # 兼容旧配置：步骤开头的 wait_cf 仍然按原顺序执行。
            for step in steps:
                if step.get("type") != "wait_cf":
                    break
                await cf_signin._step_wait_cf(page, target, log)
            if "open" in stages:
                result["stage"] = "open_cf"
                log("阶段：打开站点后的人机验证")
                await _wait_cf_stage(page, target, log)
            if "login" in stages:
                result["stage"] = "login_cf"
                log("阶段：登录前的人机验证（登录页：%s）" % login_url)
                if (not _same_origin(page.url, site) or
                        urlsplit(page.url).path != urlsplit(login_url).path):
                    await page.goto(login_url, wait_until="domcontentloaded", timeout=45000)
                    await page.wait_for_timeout(1200)
                await _wait_cf_stage(page, target, log)
            # API 登录必须在站点同源页面里发，登录页只是用来过 CF / 取 Cookie。
            if not _same_origin(page.url, site):
                await page.goto(site, wait_until="domcontentloaded", timeout=45000)
                await page.wait_for_timeout(800)
            if not _same_origin(page.url, site):
                result["message"] = "站点打开后跳转到不同源地址，已拒绝发送登录凭据"
                return result
            result["stage"] = "login"
            status, data = await _api(page, site, "POST", "/api/auth/login",
                                      {"username": username, "password": password})
            token = _token(data)
            api_ok = status == 200 and not (
                isinstance(data, dict) and (data.get("success") is False or data.get("ok") is False))
            if api_ok:
                api_ok = await _authenticated_session(page, site, token)
                if not api_ok:
                    log("登录接口返回成功，但签到鉴权探测未通过")
            form_login_ok = False
            if not api_ok and "login" in stages:
                # 登录接口被 CF 挡住时，退回真实登录表单：先提交，再等人机验证，
                # CF 通过后有些站需要补点一次提交。
                result["stage"] = "login_form"
                log("API 登录未通过，尝试登录表单")
                try:
                    await _goto_same_origin(page, login_url, site, settle_ms=1000)
                    token = await _form_login(page, row, stages, log, site=site)
                    form_login_ok = await _form_login_confirmed(
                        page, site, login_url, row, token)
                    if form_login_ok:
                        status, data = 200, {"message": "登录表单已确认成功"}
                    else:
                        result["message"] = "登录表单提交后未能确认站点认证成功"
                except Exception as error:
                    token = token or ""
                    log("登录表单失败：%s: %s" % (type(error).__name__, error))
            if not token and not form_login_ok and not api_ok and not any(
                    step.get("type") in ("click", "solve_arithmetic", "wait_result", "wait_element_text")
                    for step in steps):
                result["message"] = _message(data) or ("登录失败(HTTP %s)" % status)
                return result
            page_steps = [step for step in steps
                          if step.get("type") in ("click", "solve_arithmetic", "wait_result",
                                                   "wait_element_text")]
            leading_cf = 0
            if page_steps or "checkin" in stages:
                result["stage"] = "browser"
                if token:
                    await _inject_token(page, token_key, token)
                try:
                    await _goto_same_origin(page, browser_url, site)
                except RuntimeError as error:
                    result["message"] = str(error)
                    return result
                if page_steps:
                    # 有些站点的 API 登录虽返回 token，但前端不接受外部注入的通用
                    # storage key。若页面仍显示账号密码表单，回退到真实网页登录，
                    # 让站点自己的前端建立会话；不绑定任何特定站点或 storage key。
                    if await _login_form_visible(page, row):
                        log("签到页仍显示登录表单，回退到浏览器表单登录")
                        fallback_token = await _form_login(page, row, stages, log, site=site)
                        form_login_ok = await _form_login_confirmed(
                            page, site, login_url, row, fallback_token)
                        if not form_login_ok:
                            raise RuntimeError("API 登录后仍停在登录表单，浏览器表单登录也未成功")
                        if fallback_token:
                            await _inject_token(page, token_key, fallback_token)
                        await _goto_same_origin(page, browser_url, site)
                    # 先执行步骤开头的 wait_cf，不能让人机验证页面干等签到按钮。
                    for step in steps:
                        if step.get("type") != "wait_cf":
                            break
                        await cf_signin._step_wait_cf(page, target, log)
                        leading_cf += 1
                    click_texts = [step.get("text") for step in steps
                                   if step.get("type") == "click" and step.get("text")]
                    wait_target = dict(target)
                    if click_texts:
                        wait_target["confirm"] = click_texts[0]
                    ready_text = await cf_signin._page_text(page)
                    if click_texts:
                        # SPA 的签到面板可能晚于首屏 DOM 才渲染；按实际要点的
                        # 按钮文案等待签到区，避免页面还在空白加载时误报找不到按钮。
                        async def element_ready():
                            return await cf_signin._element_text_matches(
                                page, element_step.get("selector"), element_step.get("text"),
                                element_step.get("match", "exact")) if element_step else False
                        ready_text = await cf_signin._wait_for_sign_area(
                            page, wait_target, log,
                            success_check=element_ready if element_step else None)
                    # 登录表单也可能由 SPA 延迟渲染；等待页面稳定后再做一次回退判断。
                    if await _login_form_visible(page, row):
                        log("页面加载后仍显示登录表单，回退到浏览器表单登录")
                        fallback_token = await _form_login(page, row, stages, log, site=site)
                        form_login_ok = await _form_login_confirmed(
                            page, site, login_url, row, fallback_token)
                        if not form_login_ok:
                            raise RuntimeError("浏览器表单登录未通过站点鉴权确认")
                        if fallback_token:
                            await _inject_token(page, token_key, fallback_token)
                        await page.goto(browser_url, wait_until="domcontentloaded", timeout=45000)
                        await page.wait_for_timeout(1600)
                        if not _same_origin(page.url, site):
                            raise RuntimeError("签到页跳转到不同源地址，已停止后续操作")
                        for step in steps[:leading_cf]:
                            await cf_signin._step_wait_cf(page, target, log)
                        ready_text = await cf_signin._page_text(page)
                        if click_texts:
                            ready_text = await cf_signin._wait_for_sign_area(
                                page, wait_target, log,
                                success_check=element_ready if element_step else None)
                    if await _result_matches(page, ready_text, target, element_step):
                        result["ok"] = True
                        result["message"] = "签到成功"
                        return result
                if "checkin" in stages and not any(
                        step.get("type") == "wait_cf" for step in steps):
                    result["stage"] = "checkin_cf"
                    log("阶段：签到前的人机验证")
                    await _wait_cf_stage(page, target, log)
                if page_steps:
                    result["stage"] = "browser"
                    text = await cf_signin._page_text(page)
                    for step in steps[leading_cf:]:
                        kind = step.get("type")
                        arg = step.get("text") or ""
                        if kind == "wait_cf":
                            text = await cf_signin._step_wait_cf(page, target, log)
                        elif kind == "click":
                            text = await cf_signin._step_click(page, target, arg, log)
                        elif kind == "solve_arithmetic":
                            text = await _solve_arithmetic_step(page, target, arg, log)
                        elif kind == "wait_result":
                            if element_step:
                                text = await cf_signin._step_wait_element_text(page, element_step, log)
                            else:
                                text = await cf_signin._step_wait_result(page, target, log)
                        elif kind == "wait_element_text":
                            text = await cf_signin._step_wait_element_text(page, step, log)
                        if await _result_matches(page, text, target, element_step):
                            break
                    if await _result_matches(page, text, target, element_step):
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
