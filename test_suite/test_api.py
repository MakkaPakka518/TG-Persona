"""完整 FastAPI 接口回归：子进程复制代码到临时目录，绝不读取真实 data。"""
import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DEPENDENCIES = ('fastapi', 'telethon', 'httpx')


class IsolatedAPITests(unittest.TestCase):
    @unittest.skipUnless(all(importlib.util.find_spec(name) for name in DEPENDENCIES), '需要 fastapi/telethon/httpx')
    def test_isolated_http_api_probe(self):
        result = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--probe'],
                                capture_output=True, text=True, timeout=90)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


def probe():
    import asyncio
    import logging
    import time
    from datetime import timedelta
    from fastapi.testclient import TestClient
    with tempfile.TemporaryDirectory(prefix='tg-api-test-') as tmp:
        base = Path(tmp)
        for name in ('main.py', 'updater.py', 'diagnostics.py', 'docker_ops.py', 'ai_assistant.py',
                     'VERSION', 'CHANGELOG.md', 'custom_workflow.py', 'knowledge.md'):
            (base / name).write_bytes((ROOT / name).read_bytes())
        shutil.copytree(ROOT / 'app', base / 'app')
        (base / 'web').mkdir()
        (base / 'web/index.html').write_bytes((ROOT / 'web/index.html').read_bytes())
        (base / 'web/desktop.css').write_bytes((ROOT / 'web/desktop.css').read_bytes())
        shutil.copytree(ROOT / 'web/static/vendor', base / 'web/static/vendor')
        for name in ('feature-search-config.js', 'feature-search.js'):
            (base / 'web/static' / name).write_bytes((ROOT / 'web/static' / name).read_bytes())
        os.environ['PANEL_PASSWORD'] = 'Only-test-password-123'
        os.environ['TRUSTED_PROXIES'] = ''
        os.environ['TG_AGENT_SOCKET'] = str(base / 'agent.sock')
        os.environ['TG_AGENT_TOKEN_FILE'] = ''
        sys.path.insert(0, str(base))
        import main
        logging.getLogger('httpx').setLevel(logging.WARNING)
        client = TestClient(main.app)
        assertions = 0

        def check(condition, label):
            nonlocal assertions
            if not condition:
                raise AssertionError(label)
            assertions += 1

        check(main.DB_PATH.parent == base / 'data', '数据库必须位于隔离目录')
        desktop_html = client.get('/').text
        check(client.get('/').status_code == 200, '首页正常')
        check('desktop.css?v=' in desktop_html, '桌面 UA 下发带版本号的工作台样式')
        for asset in ('server.js', 'server.css', 'vendor/xterm.js', 'vendor/addon-fit.js', 'vendor/xterm.css',
                      'feature-search-config.js', 'feature-search.js'):
            check(f'/static/{asset}?v=' in desktop_html, '前端静态资源必须带版本号: ' + asset)
        for asset in ('feature-search-config.js', 'feature-search.js'):
            resp = client.get('/static/' + asset)
            check(resp.status_code == 200 and len(resp.content) > 100, '搜索静态资源可访问: ' + asset)
        mobile_html = client.get('/', headers={
            'user-agent': 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 Chrome/120 Mobile Safari/537.36',
            'sec-ch-ua-mobile': '?1'}).text
        check('desktop.css' not in mobile_html, '手机 UA 不下发桌面样式')
        css = client.get('/desktop.css')
        check(css.status_code == 200 and '--rail-w' in css.text, '桌面样式可访问')
        for asset in ('xterm.js', 'addon-fit.js', 'xterm.css'):
            resp = client.get('/static/vendor/' + asset)
            check(resp.status_code == 200 and len(resp.content) > 100, '终端静态资源可访问: ' + asset)
        check(client.get('/api/settings').status_code == 401, '未登录API必须拒绝')
        check(client.get('/api/instances').status_code == 401, '未登录不能读取实例指标')
        check(client.post('/api/notify/test', json={'channel': 'bark'}).status_code == 401, '未登录不能测试通知')
        check(client.get('/api/jobs/not-a-job').status_code == 401, '未登录不能查询后台任务')
        check(client.get('/api/server/agent/install/status').status_code == 401, '未登录不能查询安装任务')
        captcha = client.get('/api/panel/captcha').json()
        check(captcha['image'].startswith('data:image/png;base64,'), '验证码为PNG dataURL')
        check('svg' not in captcha, '验证码不携带明文SVG')
        import base64
        png = base64.b64decode(captcha['image'].split(',')[1])
        check(png.startswith(b'\x89PNG\r\n\x1a\n'), '验证码PNG格式正确')
        check(b'tEXt' not in png and b'iTXt' not in png, '验证码无答案文本元数据')
        main._login_fail.clear(); main._captcha.clear()
        response = client.post('/api/panel/login', json={'password': 'Only-test-password-123'},
                               headers={'x-forwarded-proto': 'https'})
        check(response.status_code == 400, '不填验证码不能登录')
        main._captcha['testclient'] = ('AB12', time.time())
        response = client.post('/api/panel/login', json={'password': 'Only-test-password-123', 'captcha': 'ab12'},
                               headers={'x-forwarded-proto': 'https'})
        check(response.status_code == 200, '正确密码加验证码登录成功')
        check('ab12' not in (response.text or ''), '登录响应不回显验证码')
        check('secure' not in response.headers['set-cookie'].lower(), '不可信XFP不能伪造HTTPS')
        check(client.get('/api/settings').status_code == 200, '有效会话可访问API')
        web_signin = {
            'name': '隔离网页签到', 'site': 'https://signin.example.test',
            'username': 'tester', 'password': 'test-only', 'run_at': '08:30',
            'steps': [{'type': 'click', 'text': '签到'},
                      {'type': 'wait_element_text', 'selector': '#checkin-status',
                       'text': '✓ 已签到', 'match': 'contains'}],
            'cf_stages': ['open', 'login', 'checkin'],
            'login_url': 'https://signin.example.test/login',
            'browser_url': 'https://signin.example.test/checkin'}
        created_web = client.post('/api/web-signins', json=web_signin)
        check(created_web.status_code == 200, '网页签到验证配置可保存: ' + created_web.text)
        web_id = created_web.json()['id']
        rows = client.get('/api/web-signins').json().get('items', [])
        saved_web = next(row for row in rows if row['id'] == web_id)
        check(saved_web['cf_stages'] == '["open", "login", "checkin"]', '网页签到人机验证阶段可回读')
        check('wait_element_text' in saved_web['steps'] and '#checkin-status' in saved_web['steps'],
              '网页浏览器元素文本检查步骤可保存并回读')
        invalid_web_step = dict(web_signin, steps=[{'type': 'wait_element_text', 'selector': '#status'}])
        check(client.post('/api/web-signins', json=invalid_web_step).status_code == 400,
              '网页浏览器拒绝缺少期望文本的元素检查步骤')
        cf_target = {
            'name': '元素检查API测试', 'bot': '@Element_test_bot', 'confirm': '打卡',
            'steps': [{'type': 'click', 'text': '打卡'},
                      {'type': 'wait_element_text', 'selector': '#checkin-status',
                       'text': '✓ 已签到', 'match': 'contains'}],
        }
        saved_cf = client.post('/api/cf/targets', json=cf_target)
        check(saved_cf.status_code == 200, 'MiniApp 元素文本检查步骤可保存: ' + saved_cf.text)
        cf_row = next((row for row in saved_cf.json().get('targets', [])
                       if row.get('id') == saved_cf.json().get('id')), {})
        check(any(step.get('type') == 'wait_element_text' and
                  step.get('selector') == '#checkin-status' for step in cf_row.get('steps', [])),
              'MiniApp 元素文本检查配置可回读')
        cross_origin_web = dict(web_signin, login_url='https://other.example.test/login')
        check(client.post('/api/web-signins', json=cross_origin_web).status_code == 400,
              '网页签到拒绝跨源登录页，防止提交凭据到其它站点')
        cross_origin_web = dict(web_signin, browser_url='https://other.example.test/checkin')
        check(client.post('/api/web-signins', json=cross_origin_web).status_code == 400,
              '网页签到拒绝跨源签到页，防止在其它站点注入登录状态')
        legacy_before = client.get('/api/system/legacy-files')
        check(legacy_before.status_code == 200 and legacy_before.json().get('ready') == 0,
              '隔离目录没有旧版残留')
        (base / 'account_runtime.py').write_text('OLD = 1\n', encoding='utf-8')
        legacy_after = client.get('/api/system/legacy-files').json()
        check(legacy_after.get('ready') == 1, '旧版残留可预览')
        check(client.post('/api/system/legacy-files/cleanup', json={}).status_code == 400,
              '清理必须显式确认')
        cleaned = client.post('/api/system/legacy-files/cleanup', json={'confirm': True})
        check(cleaned.status_code == 200 and cleaned.json().get('moved') == ['account_runtime'],
              '旧版残留按白名单清理')
        check(not (base / 'account_runtime.py').exists(), '清理后根目录旧文件消失')
        restored = client.post('/api/system/legacy-files/restore')
        check(restored.status_code == 200 and restored.json().get('restored') == ['account_runtime'],
              '清理记录可恢复')
        check((base / 'account_runtime.py').is_file(), '恢复后根目录旧文件回来')
        instances = client.get('/api/instances')
        check(instances.status_code == 200, '已登录可读取实例指标')
        instances_payload = instances.json().get('instances') or []
        check(len(instances_payload) == 1 and instances_payload[0].get('id') == 'local', '实例列表先返回本机')
        local = instances_payload[0]
        check(local.get('name') == '本机' and local.get('online') is True, '本机实例在线')
        check((local.get('cpu') or {}).get('cores', 0) > 0, 'CPU 核心数可读')
        check((local.get('memory') or {}).get('total', 0) > 0, '内存总量可读')
        check((local.get('disk') or {}).get('total', 0) > 0, '磁盘总量可读')
        check('rx_rate' in (local.get('network') or {}) and 'read_rate' in (local.get('io') or {}), '网络与磁盘 I/O 速率字段存在')
        check((local.get('meta') or {}).get('reminder_days') == [14, 7, 3], '实例默认带续费提醒节点')
        saved = client.post('/api/instances/local/meta', json={
            'note': '香港节点，年付', 'price': 35, 'currency': 'CAD',
            'cycle': 'year', 'next_renewal': '2099-01-01'})
        check(saved.status_code == 200 and saved.json().get('meta', {}).get('currency') == 'CAD',
              '续费信息可保存加拿大元')
        saved_meta = saved.json()['meta']
        check(saved_meta.get('price') == 35 and saved_meta.get('cycle') == 'year', '续费金额和周期可回读')
        check(saved_meta.get('next_renewal') == '2099-01-01' and saved_meta.get('days_left') is not None,
              '下次续费日期可回读并计算剩余天数')
        local_meta = (client.get('/api/instances').json().get('instances') or [{}])[0].get('meta') or {}
        check(local_meta.get('note') == '香港节点，年付', '实例列表带出续费备注')
        check(client.post('/api/instances/local/meta', json={'currency': 'XXX'}).status_code == 400,
              '未知币种被拒绝')
        check(client.post('/api/instances/local/meta', json={'next_renewal': '2099/01/01'}).status_code == 400,
              '非法续费日期被拒绝')
        check(client.post('/api/instances/remote/meta', json={}).status_code == 404,
              '未知实例不能写续费信息')
        main.instance_metrics.public_ips = lambda force=False: {
            'v4': '203.0.113.8', 'v6': '2001:db8::8', 'checked_at': int(time.time())}
        ip_resp = client.get('/api/instances/local/ip')
        check(ip_resp.status_code == 200 and ip_resp.json().get('v4') == '203.0.113.8',
              '本机公网 IPv4 可读取')
        check(ip_resp.json().get('v6') == '2001:db8::8', '本机公网 IPv6 可读取')
        check(client.post('/api/notify/test', json={'channel': 'bad'}).status_code == 400,
              '通知测试拒绝未知通道')
        check(client.post('/api/notify/test', json={'channel': 'bark'}).status_code == 400,
              '未配置 Bark 时测试按钮要明确报错')
        check(client.post('/api/notify/test', json={'channel': 'tg'}).status_code == 400,
              '未配置 TG 时测试按钮要明确报错')
        renewal_date = (main.now_local().date() + timedelta(days=14)).strftime('%Y-%m-%d')
        client.post('/api/instances/local/meta', json={
            'note': '到期提醒测试', 'price': 12.5, 'currency': 'EUR',
            'cycle': 'month', 'next_renewal': renewal_date})
        delivered = []
        async def fake_bark(title, text, **kwargs):
            delivered.append(('bark', title, text)); return True
        async def fake_tg(title, text, **kwargs):
            delivered.append(('tg', title, text)); return True
        main._send_bark_notify = fake_bark
        main._send_tg_notify = fake_tg
        main.set_setting('notify_bark', 'https://api.day.app/testkey')
        main.set_setting('notify_bt', '123456:testtoken')
        main.set_setting('notify_bc', '123')
        asyncio.run(main._instance_renewal_tick())
        check(len(delivered) == 2 and {item[0] for item in delivered} == {'bark', 'tg'},
              '到期前 14 天同时推送 Bark 与 TG')
        check('12.5' in delivered[0][2] and 'EUR' not in delivered[0][2], '续费提醒包含金额')
        asyncio.run(main._instance_renewal_tick())
        check(len(delivered) == 2, '同一次续费提醒不会重复推送')
        for days_left in (7, 3):
            due = (main.now_local().date() + timedelta(days=days_left)).strftime('%Y-%m-%d')
            client.post('/api/instances/local/meta', json={
                'note': '到期提醒测试', 'price': 12.5, 'currency': 'EUR',
                'cycle': 'month', 'next_renewal': due})
            asyncio.run(main._instance_renewal_tick())
        check(len(delivered) == 6, '到期前 7 天和 3 天也会各推送一次')
        check(any('7 天后到期' in item[2] for item in delivered)
              and any('3 天后到期' in item[2] for item in delivered), '提醒文案带剩余天数')
        main.set_setting('notify_bark', '')
        main.set_setting('notify_bt', '')
        main.set_setting('notify_bc', '')
        check(client.get('/api/server/agent/install/status').json().get('job') is None, '无安装任务时返回空状态')
        check(client.get('/api/settings').json().get('ui_dock') == 'float', '默认底部导航为浮岛')
        job_start = client.post('/api/ai/bulk-apply', json={'changes': [], 'confirm': True},
                                headers={'X-Background-Job': '1'})
        check(job_start.status_code == 200 and job_start.json().get('job_id'), '面板请求可登记后台任务')
        job_id = job_start.json()['job_id']
        for _ in range(50):
            job = client.get('/api/jobs/' + job_id).json().get('job') or {}
            if job.get('status') in ('done', 'failed'):
                break
            time.sleep(0.02)
        check(job.get('status') == 'failed', '无效后台任务要落到失败终态')
        check('没有可应用' in (job.get('error') or ''), '后台任务失败原因可读')
        check(client.get('/api/jobs/not-a-job').status_code == 404, '不存在的后台任务返回 404')
        check(client.get('/api/settings').json().get('notify_update_popup') == '1', '更新弹窗默认开启')
        check(client.get('/api/settings').json().get('notify_update_push') == '1', '更新推送默认开启')
        ops_summary = client.get('/api/ai/ops/summary')
        check(ops_summary.status_code == 200, '不懂就问我摘要接口可访问')
        check(ops_summary.json().get('mode') in ('base', 'plus', 'pro'), '摘要返回合法工作方式')
        check('chats' not in ops_summary.json(), '摘要不加载对话列表')
        server_status = client.get('/api/server/status')
        check(server_status.status_code == 200, '服务器管理状态可访问')
        check(server_status.json().get('agent_installed') is False, '未安装 Agent 时状态明确')
        check(server_status.json().get('agent_outdated') is False, '未安装 Agent 时不误报版本过旧')
        check(server_status.json().get('unlocked') is False, '服务器管理默认锁定')
        check(client.post('/api/server/unlock', json={'password': 'wrong-dummy'}).status_code == 403,
              '服务器管理错误密码被拒绝')
        check(client.post('/api/server/unlock', json={'password': 'Only-test-password-123'}).status_code == 200,
              '服务器管理正确密码可解锁')
        check(client.post('/api/server/unlock', json={'password': 'Only-test-password-123'},
                         headers={'host': 'worker.internal:8090', 'origin': 'https://tg.example.com',
                                  'sec-fetch-site': 'same-origin'}).status_code == 200,
              '反代改写 Host 后同源请求仍可解锁')
        check(client.post('/api/server/unlock', json={'password': 'Only-test-password-123'},
                         headers={'host': 'tg.example.com', 'origin': 'https://evil.example',
                                  'sec-fetch-site': 'cross-site'}).status_code == 403,
              '跨站请求仍被拒绝')
        check(client.post('/api/server/unlock', json={'password': 'Only-test-password-123'},
                         headers={'host': 'tg.example.com:443', 'origin': 'https://tg.example.com'}).status_code == 200,
              '默认端口差异不影响同源判断')
        from types import SimpleNamespace
        from app import server_console
        def ws_headers(headers):
            return SimpleNamespace(headers=headers)
        check(server_console._ws_origin_ok(ws_headers({
            'host': 'worker.internal:8090', 'origin': 'https://tg.example.com',
            'sec-fetch-site': 'same-origin'})), '终端 WebSocket 反代改写 Host 后仍放行同源')
        check(server_console._ws_origin_ok(ws_headers({
            'host': 'worker.internal:8090', 'origin': 'https://tg.example.com',
            'x-forwarded-host': 'tg.example.com'})), '终端 WebSocket 缺少 Sec-Fetch-Site 时可用反代 Host 校验')
        check(not server_console._ws_origin_ok(ws_headers({
            'host': 'tg.example.com', 'origin': 'https://evil.example',
            'sec-fetch-site': 'cross-site'})), '终端 WebSocket 跨站仍拒绝')
        check(server_console._ws_origin_ok(ws_headers({
            'host': 'tg.example.com:443', 'origin': 'https://tg.example.com'})), '终端 WebSocket 默认端口差异不影响同源')
        check(server_console._host_matches_origin('https://[2606:4700:4700::1111]', '[2606:4700:4700::1111]:443'),
              'IPv6 Host 默认端口同源判断')
        check(server_console._host_matches_origin('http://[2606:4700:4700::1111]:8090', '[2606:4700:4700::1111]:8090'),
              'IPv6 Host 带端口同源判断')
        check(not server_console._host_matches_origin('https://[2606:4700:4700::1111]', '[2606:4700:4700::2222]:443'),
              '不同 IPv6 地址不能判同源')
        fake_req = SimpleNamespace(headers={'host': 'worker.internal:8090', 'x-forwarded-host': '[2606:4700:4700::1111]:8090'},
                                   client=SimpleNamespace(host='::ffff:127.0.0.1'))
        check(server_console._request_host(fake_req) == '[2606:4700:4700::1111]:8090',
              'IPv4-mapped 回环对端也能信任 IPv6 X-Forwarded-Host')
        check(client.get('/api/server/status').json().get('unlocked') is True, '解锁状态可读')
        check(client.get('/api/server/files').status_code == 503, 'Agent 未安装时文件接口返回 503')
        check(client.get('/api/proxy').json().get('ai_node') == '', 'AI 出口默认本机直连')
        check(client.get('/api/proxy').json().get('notify_node') == 'follow', '通知出口默认跟随当前出口')
        check(client.post('/api/proxy/nodes', json={'nodes': [{
            'id': 'aitest', 'name': 'AI 测试节点', 'type': 'socks5',
            'host': '203.0.113.10', 'port': 1080}]}).status_code == 200, '可保存测试出口节点')
        ai_saved = client.post('/api/proxy/ai', json={'node': 'aitest'})
        check(ai_saved.status_code == 200, '可保存 AI 专用出口')
        check(ai_saved.json().get('ai_node') == 'aitest', 'AI 出口节点写入设置')
        check(client.get('/api/proxy').json().get('ai_node') == 'aitest', 'AI 出口可回读')
        check(client.post('/api/proxy/ai', json={'node': 'missing'}).status_code == 404,
              '不存在的 AI 出口节点被拒绝')
        notify_saved = client.post('/api/proxy/notify', json={'node': 'aitest'})
        check(notify_saved.status_code == 200, '可保存通知专用出口')
        check(notify_saved.json().get('notify_node') == 'aitest', '通知出口节点写入设置')
        check(client.get('/api/proxy').json().get('notify_node') == 'aitest', '通知出口可回读')
        check(client.post('/api/proxy/notify', json={'node': 'missing'}).status_code == 404,
              '不存在的通知出口节点被拒绝')
        check(client.post('/api/server/agent/install', json={'password': 'wrong-dummy'}).status_code == 403,
              '面板安装必须再次校验面板密码')
        if os.geteuid() != 0:
            check(client.post('/api/server/agent/install', json={'password': 'Only-test-password-123'}).status_code == 409,
                  '非 root 面板不能安装宿主 Agent')
        version = client.get('/api/version').json()
        check(version.get('update_popup_enabled') is True and version.get('update_push_enabled') is True,
              '版本接口返回更新开关状态')
        history = client.get('/api/version/history?limit=10')
        check(history.status_code == 200 and history.json().get('items'), '更新中心返回本地历史版本')
        check(history.json()['items'][0]['version'] == main.updater.current_version(), '历史版本首条为当前版本')
        check(client.post('/api/settings',json={'ui_dock':'float'}).status_code == 200, '底部导航可切换为浮岛')
        check(client.get('/api/settings').json().get('ui_dock') == 'float', '底部导航选择已写入设置')
        check(client.post('/api/settings',json={'ui_dock':'bogus'}).status_code == 400, '非法底部导航值被拒绝')
        check(client.post('/api/panel/password', json={'password': 'Another-test-password-456'}).status_code in (400,403), '改密要求原密码')
        check(client.post('/api/panel/password', json={'old': 'wrong-dummy', 'password': 'Another-test-password-456'}).status_code == 403, '错误原密码被拒绝')
        check(client.post('/api/panel/password', json={'old': 'Only-test-password-123', 'password': 'Another-test-password-456'}).status_code == 200, '正确原密码可改密')
        check(client.get('/api/settings').status_code == 200, '改密后当前设备续会话')
        stale = main.create_session('testclient', 'dummy')
        main.conn.execute('UPDATE panel_sessions SET created=? WHERE token=?', (int(time.time())-60*86400,stale)); main.conn.commit()
        client.cookies.clear(); client.cookies.set('panel_token', stale)
        check(client.get('/api/settings').status_code == 401, '60天旧token必须拒绝')
        check(main.conn.execute('SELECT 1 FROM panel_sessions WHERE token=?',(stale,)).fetchone() is None, '过期token已清理')
        main._login_fail.clear();main._captcha.clear();client.cookies.clear()
        for index in range(10):
            main._captcha['testclient'] = ('DUMMY', time.time())
            response = client.post('/api/panel/login',json={'password':'invalid-dummy','captcha':'DUMMY'},
                                   headers={'x-forwarded-for':f'198.51.100.{index+1}'})
            check(response.status_code == 403, '错误密码计数不中途被伪造XFF重置')
        response = client.post('/api/panel/login',json={'password':'Another-test-password-456'},
                               headers={'x-forwarded-for':'203.0.113.99'})
        check(response.status_code == 429, '换XFF不能绕过锁定')
        main._login_fail.clear();main._captcha.clear()
        https_client = TestClient(main.app, base_url='https://testserver')
        main._captcha['testclient'] = ('CD34', time.time())
        response=https_client.post('/api/panel/login',json={'password':'Another-test-password-456','captcha':'CD34'})
        check(response.status_code == 200 and 'secure' in response.headers['set-cookie'].lower(), 'HTTPS登录启用Secure cookie')
        main.set_setting('theme_color','forest'); main.set_setting('theme_default_v','')
        main.migrate_theme_default()
        check(main.get_setting('theme_color')=='daynight' and main.get_setting('theme')=='dark', '旧默认苍绿迁移为昼夜深色')
        main.set_setting('theme_color','forest'); main.migrate_theme_default()
        check(main.get_setting('theme_color')=='forest', '主题迁移只执行一次')
        check('secure' in https_client.post('/api/panel/logout').headers['set-cookie'].lower(), 'HTTPS退出时同属性删除cookie')
        check(https_client.get('/api/settings').status_code == 401, '退出后会话立即失效')
        main._captcha['testclient'] = ('GH78', time.time())
        check(https_client.post('/api/panel/login', json={'password': 'Another-test-password-456', 'captcha': 'GH78'}).status_code == 200, '退出后可重新登录')
        check(https_client.get('/api/autos').status_code == 200, '自动任务接口可用')
        png_data = ('data:image/png;base64,'
                    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII=')
        uploaded = https_client.post('/api/ai/ops/images', json={'data': png_data})
        check(uploaded.status_code == 200 and uploaded.json()['expires_in'] == 24 * 3600,
              '问问AI截图上传成功且保留24小时')
        image_id = uploaded.json()['id']
        image_get = https_client.get('/api/ai/ops/images/' + image_id)
        check(image_get.status_code == 200 and image_get.headers['content-type'].startswith('image/png'),
              '问问AI截图可读回')
        check(https_client.post('/api/ai/ops/images', json={'data': 'data:image/png;base64,AAAA'}).status_code == 422,
              '拒绝损坏的问问AI截图')
        result=https_client.post('/api/autos',json={'name':'test-signin','type':'signin','target':'@dummy','command':'/sign','enabled':0})
        check(result.status_code == 200, '创建禁用测试签到任务成功')
        tasks=https_client.get('/api/autos').json()['autos']
        check(len(tasks)==1 and tasks[0]['signed_today'] is False, '新任务不误显示今日已签')
        main.conn.execute('UPDATE automations SET last_at=? WHERE id=?',('2000-01-01',tasks[0]['id']));main.conn.commit()
        check(https_client.get('/api/autos').json()['autos'][0]['signed_today'] is False, '旧成功日期不显示今日已签')
        aid = tasks[0]['id']
        icon = https_client.post(f'/api/autos/{aid}/icon', json={'icon_url': 'https://example.invalid/task.png'})
        check(icon.status_code == 200 and icon.json()['icon_url'] == 'https://example.invalid/task.png', '任务卡图标可单独保存')
        check(next(a for a in https_client.get('/api/autos').json()['autos'] if a['id'] == aid)['icon_url'] == 'https://example.invalid/task.png', '图标写回任务字段')
        check(https_client.post(f'/api/autos/{aid}/icon', json={'icon_url': 'javascript:alert(1)'}).status_code == 400, '拒绝脚本图标')
        check(https_client.post(f'/api/autos/{aid}/icon', json={'icon_url': 'https://user:pass@example.invalid/x.png'}).status_code == 400, '拒绝带凭据图标')
        check(https_client.post('/api/autos/999999/icon', json={'icon_url': 'https://example.invalid/x.png'}).status_code == 404, '不存在任务不能改图标')
        check(https_client.post(f'/api/autos/{aid}/icon', json={'icon_url': ''}).json()['icon_url'] == '', '图标可恢复首字')
        snap_task = next(a for a in https_client.get('/api/autos').json()['autos'] if a['id'] == aid)
        check((snap_task.get('ai_snapshot') or {}).get('source') == '修改图标', '改图标前保存完整快照')
        rollback = https_client.post(f'/api/autos/{aid}/rollback')
        check(rollback.status_code == 200, '任务卡可以回退上次修改')
        check(next(a for a in https_client.get('/api/autos').json()['autos'] if a['id'] == aid)['icon_url'] ==
              'https://example.invalid/task.png', '回退恢复修改前图标')
        listed = main._ops_task_tool('list', {'query': 'test-signin'})
        check(listed.get('ok') and listed.get('count') == 1, '巡检可以按关键词读取任务列表')
        full = main._ops_task_tool('get', {'id': aid})
        check(full.get('ok') and full['task'].get('keywords') == '', '巡检可以读取完整任务配置')
        preview = main._ops_task_tool('preview', {'id': aid, 'fields': {'keywords': 'a,b'}})
        check(preview.get('ok') and preview.get('changed') == ['keywords'], '巡检先预览任务修改')
        applied = main._ops_task_tool('apply', {'id': aid, 'fields': {'keywords': 'a,b'}})
        check(applied.get('ok') and applied.get('snapshot_saved'), '巡检修改保存修改前快照')
        check(main.get_account_db().execute('SELECT keywords FROM automations WHERE id=?', (aid,)).fetchone()['keywords'] == 'a,b',
              '巡检修改写入任务配置')
        exported = https_client.get(f'/api/templates/automation/{aid}')
        check(exported.status_code == 200 and exported.json()['template']['kind'] == 'automation', '任务模板可导出')
        tpl = exported.json()['template']
        check(tpl['data']['target'] == '@dummy' and tpl['data']['enabled'] == 0, '导出保留 @机器人并默认停用')
        imported = https_client.post('/api/templates/import', json={'template': tpl})
        check(imported.status_code == 200 and imported.json()['kind'] == 'automation', '任务模板可导入')
        imported_task = main.get_account_db().execute('SELECT * FROM automations WHERE id=?',
                                                      (imported.json()['id'],)).fetchone()
        check(imported_task['enabled'] == 0 and imported_task['groups'] == '', '导入任务默认停用且清空群')
        rule = https_client.post('/api/rules', json={'keywords': '模板测试', 'action': 'reply', 'value': 'ok',
                                                    'groups': '-1001234567890'})
        check(rule.status_code == 200, '创建测试规则成功')
        rule_tpl = https_client.get(f"/api/templates/rule/{rule.json()['id']}").json()['template']
        check(rule_tpl['data']['groups'] == '', '规则模板移除群 ID')
        rule_import = https_client.post('/api/templates/import', json={'template': rule_tpl})
        check(rule_import.status_code == 200 and rule_import.json()['kind'] == 'rule', '规则模板可导入')
        check(main.get_account_db().execute('SELECT groups FROM rules WHERE id=?',
                                           (rule_import.json()['id'],)).fetchone()['groups'] == '',
              '导入规则不继承原群')
        main.get_account_db().execute('DELETE FROM automations WHERE id=?', (imported.json()['id'],))
        main.get_account_db().execute('DELETE FROM rules WHERE id IN (?,?)',
                                      (rule.json()['id'], rule_import.json()['id']))
        main.get_account_db().commit()
        now_ts = int(time.time())
        for ts, ok in ((now_ts, 1), (now_ts - 86400, 1), (now_ts - 86400, 0)):
            main.conn.execute("INSERT INTO hits(ts,action,ok,detail) VALUES(?,?,?,?)", (ts, 'signin', ok, '{}'))
        main.conn.commit()
        dash_today = https_client.get('/api/dashboard?days=7').json()['today']
        check(dash_today['success'] >= 1, '驾驶舱统计今日成功')
        check(dash_today['prev']['success'] >= 1 and dash_today['prev']['failed'] >= 1, '驾驶舱返回昨日对比数据')
        # 新增测试端点必须经过真实 middleware/Pydantic，外部调用全部 mock。
        from unittest.mock import AsyncMock, patch
        from fastapi.testclient import TestClient
        guest=TestClient(main.app)
        check(guest.post('/api/ai/test',json={}).status_code==401, 'AI测试必须登录')
        check(guest.post('/api/captcha/test',json={'image':'invalid'}).status_code==401, '验证码测试必须登录')
        cfg={'ai_base':'https://example.invalid/v1','ai_key':'fake-api-fixture-key','ai_model':'fixture-model','ai_enabled':'0','ocr_enabled':'0'}
        with patch.object(main,'_call_ai',new=AsyncMock(return_value='测试成功')) as model:
            tested=https_client.post('/api/ai/test',json=cfg)
            check(tested.status_code==200 and tested.json()['ok'], '关闭识别开关仍可测试AI连接')
            check(tested.json()['reply']=='测试成功', 'AI测试展示实际回复')
            check(main.get_setting('ai_key','')=='', '临时测试密钥不保存')
            check(model.call_args.args[0]['model']=='fixture-model', '测试使用当前填写模型')
        with patch.object(main,'_call_ai',new=AsyncMock(return_value='A7B3')):
            image_test=https_client.post('/api/captcha/test',json={**cfg,'ai_enabled':'1','image':captcha['image'],'length':4})
            check(image_test.status_code==200 and image_test.json()['text']=='A7B3', '实际上传接口正确识别测试图片')
            check(image_test.json()['channel']=='ai', '上传接口返回使用通道')
        with patch.object(main,'_classify_local_image',return_value='OCR9'):
            image_test=https_client.post('/api/captcha/test',json={**cfg,'ocr_enabled':'1','image':captcha['image']})
            check(image_test.status_code==200 and image_test.json()['channel']=='ocr', '仅本地OCR的完整接口可用')
        check(https_client.post('/api/captcha/test',json={**cfg,'image':'invalid'}).status_code==400, '损坏图片参数拒绝')
        check(https_client.post('/api/captcha/test',json={**cfg,'image':captcha['image'],'length':17}).status_code==422, '字符长度上限校验')
        check(guest.get('/api/backups').status_code==401, '备份查询必须登录')
        check(guest.post('/api/backups/cleanup',json={'mode':'all'}).status_code==401, '备份清理必须登录')
        with patch.object(main.updater,'list_backups',return_value={'items':[],'count':0,'total_bytes':0,'cleanup_allowed':True,'reason':''}):
            check(https_client.get('/api/backups').status_code==200, '鉴权后的备份查询可用')
        with patch.object(main.updater,'cleanup_backups',return_value={'ok':True,'deleted':[],'freed_bytes':0,'remaining':1}) as cleanup:
            check(https_client.post('/api/backups/cleanup',json={'mode':'keep_latest','keep':1}).status_code==200, '保留最新备份接口可用')
            check(cleanup.call_args.args==('keep_latest',1), '保留策略参数正确')
            check(https_client.post('/api/backups/cleanup',json={'mode':'all'}).status_code==200, '清全部接口显式模式可用')
            check(cleanup.call_args.args==('all',1), '全部清理不调用其它数据路径')
            check(https_client.post('/api/backups/cleanup',json={'mode':'all','keep':True}).status_code==422, '清理保留数拒绝布尔值')
        with patch.object(main.updater,'cleanup_backups',side_effect=RuntimeError('更新正在运行')):
            check(https_client.post('/api/backups/cleanup',json={'mode':'all'}).status_code==409, '更新冲突时服务器拒绝清理')
        migration=https_client.post('/api/migration/export',json={'panel_password':'Another-test-password-456','backup_password':'offline-backup-password'})
        check(migration.status_code==200 and migration.content.startswith(b'TGPMIGRATION1\0'),'真实路由可导出加密整机迁移包')
        import base64 as _b64
        headers={'X-Panel-Password-B64':_b64.b64encode(b'Another-test-password-456').decode(),'X-Backup-Password-B64':_b64.b64encode(b'offline-backup-password').decode()}
        preview=https_client.put('/api/migration/import',headers=headers,content=migration.content)
        check(preview.status_code==200 and preview.json()['preview']['accounts']>=1,'真实路由可解密校验整机迁移包')
        new_task={'name':'delay-fixture','target':'@dummy','command':'/start','enabled':0,'command_delay':0,'button_delay':3.5,'refresh_buttons':0}
        delayed=https_client.post('/api/autos',json=new_task)
        check(delayed.status_code==200, '两段延迟任务创建可用')
        delayed_row=next(a for a in https_client.get('/api/autos').json()['autos'] if a['id']==delayed.json()['id'])
        check(delayed_row['command_delay']==0 and delayed_row['button_delay']==3.5 and delayed_row['refresh_buttons']==0, '延迟零值和固定按钮模式真实持久保存')
        check(https_client.post('/api/autos',json={**new_task,'command_delay':-1}).status_code==422, '拒绝负数延迟')
        check(https_client.post('/api/autos',json={**new_task,'button_delay':121}).status_code==422, '拒绝超长延迟')
        check(https_client.post('/api/autos',json={**new_task,'refresh_buttons':2}).status_code==422, '拒绝未知连点模式')
        check(guest.post('/api/ai/task-draft',json={'text':'任务'}).status_code==401, 'AI生成必须经过面板鉴权')
        check(guest.post('/api/ai/diagnose',json={'id':delayed.json()['id']}).status_code==401, 'AI排障必须经过面板鉴权')
        check(guest.post('/api/autos/%s/replay' % delayed.json()['id']).status_code==401, '只读试运行必须经过面板鉴权')
        provider={'note':'测试线路','base':'https://example.invalid/v1','key':'provider-fixture-secret','model':'fixture-model','enabled':True}
        check(guest.post('/api/ai/providers',json=provider).status_code==401, 'AI API 管理必须经过面板鉴权')
        check(guest.get('/api/ai/flock/jobs').status_code==401, 'AI 水群任务必须经过面板鉴权')
        check(guest.get('/api/ai/flock/skill').status_code==401, 'AI 水群 skill 必须经过面板鉴权')
        check(guest.post('/api/ai/flock/skill/distill-now').status_code==401, 'skill 蒸馏必须经过面板鉴权')
        check(guest.get('/group-avatar?chat_id=-1001').status_code==401, '群头像必须经过面板鉴权')
        created_provider=https_client.post('/api/ai/providers',json=provider)
        check(created_provider.status_code==200, '真实路由可新增 AI API')
        listed_providers=https_client.get('/api/ai/providers')
        check(listed_providers.status_code==200 and listed_providers.json()['enabled_count']==1, '真实路由可列出启用的 AI API')
        check('provider-fixture-secret' not in listed_providers.text, 'AI API 列表不回传密钥')
        provider_id=created_provider.json()['provider']['id']
        check(https_client.get('/group-avatar?chat_id=not-a-number').status_code==400, '群头像拒绝非法群 ID')
        check(https_client.post('/api/groups',json={'chat_id':'-1001','name':'测试群'}).status_code==200, '水群测试监听群可创建')
        job={'name':'测试水群','enabled':1,'groups':'-1001','start_time':'09:00','end_time':'11:00','prompt':'自然聊天','provider_ids':provider_id,'reaction':'👍','context_messages':50,'message_chars':2000,'skill_chars':200000,'max_tokens':8192}
        check(https_client.post('/api/ai/flock/jobs',json=job).status_code==200, '真实路由可创建 AI 水群任务')
        jobs=https_client.get('/api/ai/flock/jobs').json()['jobs']
        check(len(jobs)==1 and [jobs[0][key] for key in ('context_messages','message_chars','skill_chars','max_tokens')]==[50,2000,200000,8192], '真实路由可列出 AI 水群任务及预算')
        skill={'content':'- 使用短句','flock_learning_enabled':1,'flock_learning_groups':'-1001','flock_learning_start':'09:00','flock_learning_end':'11:00','flock_learning_provider_ids':provider_id,'flock_skill_upload_time':'03:00','flock_learning_batch_size':200,'flock_learning_message_chars':4096,'flock_learning_skill_chars':5242880,'flock_learning_max_tokens':32768,'flock_learning_unlimited':1,'flock_learning_unlimited_start':'2099-01-01T00:00','flock_learning_unlimited_end':'2099-01-02T00:00','flock_skill_distill_enabled':1,'flock_skill_distill_time':'04:20'}
        check(https_client.put('/api/ai/flock/skill',json=skill).status_code==200, '真实路由可保存 skill 和学习配置')
        learned=https_client.get('/api/ai/flock/skill').json()
        check('content' not in learned, 'skill 设置接口不返回完整内容')
        check([learned[key] for key in ('flock_learning_batch_size','flock_learning_message_chars','flock_learning_skill_chars','flock_learning_max_tokens')]==['200','4096','5242880','32768'], '真实路由返回学习预算')
        check(learned['flock_learning_unlimited']=='1', '真实路由返回无限学习开关')
        check((learned['flock_skill_distill_enabled'],learned['flock_skill_distill_time'])==('1','04:20'), '真实路由返回蒸馏设置')
        check(https_client.put('/api/ai/flock/skill/import',content='- 导入风格'.encode()).status_code==200, '真实路由可导入 UTF-8 skill')
        exported_skill=https_client.get('/api/ai/flock/skill/export')
        check(exported_skill.status_code==200 and exported_skill.content=='- 导入风格'.encode() and exported_skill.headers['cache-control']=='no-store','真实路由可无缓存导出 skill')
        check(https_client.post('/api/ai/flock/skill/distill-now').status_code==200, '真实路由可手动蒸馏 skill')
        with patch.object(main,'_call_ai',new=AsyncMock(return_value='{"type":"signin","name":"AI草稿","target":"@dummy","command":"/start"}')):
            draft=https_client.post('/api/ai/task-draft',json={'text':'给 @dummy 发 /start'})
            check(draft.status_code==200 and draft.json()['draft']['enabled']==0,'真实路由只生成停用草稿')
            check(len(https_client.get('/api/autos').json()['autos'])==2,'生成草稿不修改任务数据库')
            check(https_client.post('/api/ai/task-draft',headers={'X-Account-ID':'f'*32},json={'text':'test'}).status_code==404,'助手不会回退到其他账号')
        with patch.object(main,'_call_ai',new=AsyncMock(return_value='{"analysis":"暂无失败日志","suggestions":[]}')):
            diagnosed=https_client.post('/api/ai/diagnose',json={'id':delayed.json()['id']})
            check(diagnosed.status_code==200 and diagnosed.json()['ok'],'真实路由可返回排障结果')
            check(https_client.post('/api/ai/diagnose',json={'id':99999}).status_code==404,'排障拒绝不存在任务')
        cf_target=https_client.post('/api/cf/targets',json={'name':'CF排障测试','bot':'@Dummy_bot','btn_kw':'签到'})
        check(cf_target.status_code==200, '可创建 CF 签到目标')
        cf_id=cf_target.json()['id']
        with patch.object(main,'assistant_call_ai',new=AsyncMock(return_value='{"analysis":"页面已加载但卡在验证","suggestions":[{"field":"btn_kw","value":"小程序签到","reason":"按钮文字更精确"},{"field":"bot","value":"@evil","reason":"越权"}]}')):
            cf_diag=https_client.post('/api/cf/%s/diagnose' % cf_id)
            check(cf_diag.status_code==200 and cf_diag.json()['ok'], 'CF 签到有独立 AI 排障')
            check([x['field'] for x in cf_diag.json()['suggestions']]==['btn_kw'], 'CF 排障只回写安全字段')
            chat_id=cf_diag.json()['chat_id']
        with patch.object(main,'assistant_call_ai',new=AsyncMock(return_value='先说结论：卡在点 Turnstile 勾选框（Cloudflare 的人机验证）。出口 IP 是机房段，Cloudflare 不太认。')):
            prose=https_client.post('/api/cf/%s/diagnose' % cf_id).json()
            check(prose['ok'] and 'Turnstile' in prose['analysis'], 'AI 只回人话没给 JSON 时排障照样出结论')
            check(prose['suggestions']==[], '人话兜底不伪造参数建议')
        with patch.object(main,'assistant_call_ai',new=AsyncMock(return_value='{"analysis":"卡在 Turnstile 验证框根本没渲染出来，因为 Cloudflare 会把它当","suggestions":[]}')):
            cut=https_client.post('/api/cf/%s/diagnose' % cf_id).json()
            check(cut['ok'] and '被上游截断' in cut['analysis'], '排障回答被截断时给出继续追问的提示')
        with patch.object(main,'assistant_call_ai',new=AsyncMock(return_value='```json\n{"analysis":"控件没渲染出来","suggestions":[]}\n```')):
            fenced=https_client.post('/api/cf/%s/diagnose' % cf_id).json()
            check(fenced['ok'] and fenced['analysis']=='控件没渲染出来', '带代码块的 JSON 也能读')
        with patch.object(main,'assistant_call_ai',new=AsyncMock(return_value='{"analysis":"控件没渲染","suggestions":[],')):
            broken=https_client.post('/api/cf/%s/diagnose' % cf_id).json()
            check(broken['ok'] and broken['analysis']=='控件没渲染', 'JSON 写坏时退回正文而不是报错')
        with patch.object(main,'assistant_call_ai',new=AsyncMock(return_value='先确认按钮文字是否完全一致。')) as follow:
            chat= https_client.post('/api/ai/diagnose/chat',json={'chat_id':chat_id,'question':'按钮到底卡在哪？','history':[{'role':'user','content':'再看一下'}]})
            check(chat.status_code==200 and chat.json()['ok'], '排障结果可以继续追问')
            check('按钮' in chat.json()['answer'], '追问回答正常返回')
            check(follow.await_args.kwargs.get('max_tokens') is None, '追问不设置 Token 上限')
        check(guest.post('/api/ai/diagnose/chat',json={'chat_id':chat_id,'question':'test'}).status_code==401, '追问同样要求鉴权')
        check(https_client.post('/api/ai/diagnose/chat',json={'chat_id':'x'*20,'question':'test'}).status_code==410, '过期追问会提示重新排障')
        check(guest.post('/api/cf/%s/diagnose' % cf_id).status_code==401, 'CF 排障同样要求鉴权')
        emby_acc=https_client.post('/api/emby/accounts',json={'name':'观看排障测试','base_url':'https://example.invalid','username':'demo','password':'fixture','interval_days':3,'stream_cap_mb':400})
        check(emby_acc.status_code==200, '可创建观看保活账号')
        emby_id=emby_acc.json()['account']['id']
        with patch.object(main,'assistant_call_ai',new=AsyncMock(return_value='{"analysis":"拉流校验失败","suggestions":[{"field":"stream_cap_mb","value":600,"reason":"降低大码率片源失败概率"},{"field":"device_id","value":"evil","reason":"越权"}]}')):
            emby_diag=https_client.post('/api/emby/accounts/%s/diagnose' % emby_id)
            check(emby_diag.status_code==200 and emby_diag.json()['ok'], '观看保活有独立 AI 排障')
            check([x['field'] for x in emby_diag.json()['suggestions']]==['stream_cap_mb'], '观看保活排障拒绝换设备身份')
        check(guest.post('/api/emby/accounts/%s/diagnose' % emby_id).status_code==401, '观看保活排障同样要求鉴权')
        with patch.object(main.emby_keepalive,'probe_stream_domains',new=AsyncMock(return_value={
                'ok':True,'server_domain':'emby.example.com','push_domains':['push.example.com'],
                'push_domain':'push.example.com','independent':True,'same_as_server':False})):
            probe=https_client.post('/api/emby/accounts/%s/probe-stream' % emby_id)
            check(probe.status_code==200 and probe.json()['push_domains']==['push.example.com'], '观看保活可只读探测推流域名')
        with patch.object(main.emby_keepalive,'probe_stream_domains',new=AsyncMock(side_effect=ValueError('该账号已有保号任务在排队或执行，请稍后再探测'))):
            busy=https_client.post('/api/emby/accounts/%s/probe-stream' % emby_id)
            check(busy.status_code==400 and '已有保号任务' in busy.json().get('detail',''), '推流探测不抢占正在执行的保号任务')
        check(guest.post('/api/emby/accounts/%s/probe-stream' % emby_id).status_code==401, '推流探测同样要求鉴权')
        tpl_meta=https_client.get('/api/emby/templates')
        check(tpl_meta.status_code==200 and 'version_check' in tpl_meta.json(), '模板接口返回版本检查状态')
        fake_versions={'checked_at':int(time.time()),'results':[{'key':'eplayerx','name':'EPlayerX','ok':True,'status':'updated','store_version':'10.0.25','template_version':'10.0.25','error':''}],'summary':{'interval_days':15,'last_checked_at':int(time.time()),'last_success_at':int(time.time()),'items':[]}}
        with patch.object(main.emby_keepalive,'refresh_store_versions',new=AsyncMock(return_value=fake_versions)) as refresh_versions:
            refreshed=https_client.post('/api/emby/templates/refresh-versions')
            check(refreshed.status_code==200 and refreshed.json()['results'][0]['status']=='updated', '手动检查模板版本走刷新接口')
            check(refresh_versions.await_args.kwargs.get('force') is True, '手动检查强制立即获取')
        check(guest.post('/api/emby/templates/refresh-versions').status_code==401, '手动检查模板版本同样要求鉴权')
        check(https_client.post('/api/settings',json={'ai_base':'https://example.invalid/v1','ai_model':'fixture-model','ai_key':'fixture-secret-key'}).status_code==200, '可写入AI测试密钥')
        protected=https_client.get('/api/settings').json()
        check(protected.get('ai_key','')=='', '已保存AI密钥不返回浏览器')
        check(protected.get('ai_key_present') is True, '接口仅返回AI密钥存在标记')
        check(https_client.post('/api/settings',json={'ai_key':''}).status_code==200, '空AI密钥表示沿用旧值')
        check(main.get_setting('ai_key')=='fixture-secret-key', '空值保存不会清除旧密钥')
        check(https_client.post('/api/settings',json={'ai_key':'replacement-secret-key'}).status_code==200, '填写新密钥可显式替换')
        check(main.get_setting('ai_key')=='replacement-secret-key', '新密钥已写入但只写不读')
        check('replacement-secret-key' not in https_client.get('/api/settings').text, '设置响应不泄露新密钥')
        main.set_setting('ai_key','')
        import asyncio
        notify_store={'notify_update_push':'1','notify_bark':'https://api.day.app/test','notify_update_version':''}
        notified=[]
        async def fake_send(title,text):
            notified.append((title,text))
            return True
        with patch.object(main.updater,'snapshot',return_value={'available':True,'running':False,'latest':'9.9.9','current':'2.8.3','latest_commit':'a'*40}), \
             patch.object(main,'get_setting',side_effect=lambda key,default=None: notify_store.get(key,default)), \
             patch.object(main,'set_setting',side_effect=lambda key,value: notify_store.__setitem__(key,value)), \
             patch.object(main.updater,'latest_changelog_since',return_value=('9.9.9','## 9.9.9\n- test')), \
             patch.object(main,'_send_bark_notify',side_effect=fake_send):
            asyncio.run(main._notify_update_available())
            asyncio.run(main._notify_update_available())
        check(len(notified)==1 and '9.9.9' in notified[0][0], '同一版本更新推送只发一次')
        check(notify_store.get('notify_update_version')=='9.9.9', '已推送版本要落库')
        failed_store={'notify_update_push':'1','notify_bark':'https://api.day.app/test','notify_update_version':''}
        async def fail_send(title,text):
            return False
        with patch.object(main.updater,'snapshot',return_value={'available':True,'running':False,'latest':'9.9.9','current':'2.8.3','latest_commit':'a'*40}), \
             patch.object(main,'get_setting',side_effect=lambda key,default=None: failed_store.get(key,default)), \
             patch.object(main,'set_setting',side_effect=lambda key,value: failed_store.__setitem__(key,value)), \
             patch.object(main.updater,'latest_changelog_since',return_value=('9.9.9','## 9.9.9\n- test')), \
             patch.object(main,'_send_bark_notify',side_effect=fail_send):
            asyncio.run(main._notify_update_available())
        check(failed_store.get('notify_update_version')=='', '推送失败不能记为已推送')
        endpoint,bark_key=main._bark_target('https://api.day.app/abc123')
        check(endpoint=='https://api.day.app/push' and bark_key=='abc123', 'Bark 地址要拆成 JSON 推送端点')
        endpoint,bark_key=main._bark_target('https://bark.example.com/prefix/abc123')
        check(endpoint=='https://bark.example.com/prefix/push' and bark_key=='abc123', '自建 Bark 前缀要保留')
        partial={'notify_update_push':'1','notify_bark':'https://api.day.app/test','notify_bt':'bot-token','notify_bc':'chat-id','notify_update_version':''}
        calls={'bark':0,'tg':0}
        async def bark_fail(title,text):
            calls['bark']+=1
            return False
        async def tg_ok(title,text):
            calls['tg']+=1
            return True
        with patch.object(main.updater,'snapshot',return_value={'available':True,'running':False,'latest':'9.9.9','current':'2.8.3','latest_commit':'a'*40}), \
             patch.object(main,'get_setting',side_effect=lambda key,default=None: partial.get(key,default)), \
             patch.object(main,'set_setting',side_effect=lambda key,value: partial.__setitem__(key,value)), \
             patch.object(main.updater,'latest_changelog_since',return_value=('9.9.9','## 9.9.9\n- test')), \
             patch.object(main,'_send_bark_notify',side_effect=bark_fail), \
             patch.object(main,'_send_tg_notify',side_effect=tg_ok):
            asyncio.run(main._notify_update_available())
            asyncio.run(main._notify_update_available())
        check(calls['tg']==1 and calls['bark']==2, '一个通道失败时只补发失败通道，不重复TG')
        check(partial.get('notify_update_version')=='' and partial.get('notify_update_tg_version')=='9.9.9', '部分送达不能标记整条完成')
        ticks=[]
        tick_sleeps=[]
        async def fake_notify():
            ticks.append('notify')
        async def fake_sleep(seconds):
            tick_sleeps.append(seconds)
            if seconds == 5:
                return
            raise asyncio.CancelledError
        async def watch_tick():
            with patch.object(main.updater,'snapshot',return_value={'running':False}), \
                 patch.object(main.updater,'fetch_latest_version',return_value='9.9.9'), \
                 patch.object(main.updater,'is_newer',return_value=True), \
                 patch.object(main.updater,'fetch_latest',return_value='9.9.9'), \
                 patch.object(main,'_notify_update_available',side_effect=fake_notify), \
                 patch.object(main.asyncio,'sleep',side_effect=fake_sleep):
                try:
                    await main.update_watch_loop()
                except asyncio.CancelledError:
                    pass
        asyncio.run(watch_tick())
        check(ticks == ['notify'], '后台巡检无需打开面板也能推送新版本')
        check(tick_sleeps == [5, 120], '后台更新巡检按两分钟间隔执行')
        cached_calls={'fetch':0,'notify':0,'probe':0,'sleep':0,'intervals':[]}
        async def cached_notify():
            cached_calls['notify']+=1
        async def cached_sleep(seconds):
            cached_calls['intervals'].append(seconds)
            if seconds==5:return
            cached_calls['sleep']+=1
            if cached_calls['sleep']>=2:raise asyncio.CancelledError
        async def cached_watch():
            with patch.object(main.updater,'snapshot',return_value={'running':False,'latest':'9.9.9','latest_commit':'a'*40}), \
                 patch.object(main.updater,'fetch_latest_version',side_effect=lambda:(cached_calls.__setitem__('probe',cached_calls['probe']+1) or '9.9.9')), \
                 patch.object(main.updater,'is_newer',return_value=True), \
                 patch.object(main.updater,'fetch_latest',side_effect=lambda:cached_calls.__setitem__('fetch',cached_calls['fetch']+1)), \
                 patch.object(main,'_notify_update_available',side_effect=cached_notify), \
                 patch.object(main.asyncio,'sleep',side_effect=cached_sleep):
                try:await main.update_watch_loop()
                except asyncio.CancelledError:pass
        asyncio.run(cached_watch())
        check(cached_calls=={'fetch':0,'notify':2,'probe':2,'sleep':2,'intervals':[5,120,120]}, '后台已缓存同版本 pinned commit 时不重复解析 REST/refs commit')
        from types import SimpleNamespace
        class FakeResponse:
            def raise_for_status(self):
                return None
            def json(self):
                return {'code': 200}
        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                return False
            async def post(self, *args, **kwargs):
                return FakeResponse()
        async def no_runtime_notify():
            with patch.object(main,'get_setting',side_effect=lambda key,default=None: {'notify_bark':'https://api.day.app/test'}.get(key,default)), \
                 patch.object(main,'bark_icon_url',return_value=''), \
                 patch.object(main,'get_runtime',side_effect=RuntimeError('no runtime')), \
                 patch.object(main,'httpx',SimpleNamespace(AsyncClient=FakeClient)):
                task=main.send_notify('测试','消息')
                check(task is not None, '通知要能在无账号上下文时调度')
                check(await task is True, 'Bark 发送成功要返回 True')
        asyncio.run(no_runtime_notify())
        cred_task = https_client.post('/api/autos', json={
            'name': 'cred-snapshot', 'type': 'link_register', 'target': '@dummy',
            'command': '/start', 'btn_text': '注册', 'keywords': '注册成功',
            'success_kw': '欢迎', 'link_limit': 3, 'link_wait': 5, 'enabled': 0})
        check(cred_task.status_code == 200, '创建凭据任务成功: '+cred_task.text)
        cred_id = cred_task.json()['id']
        check(https_client.post(f'/api/autos/{cred_id}/link-credential',
                                json={'user': 'old-user', 'secret': 'old-secret'}).status_code == 200,
              '保存旧凭据成功')
        check(https_client.post(f'/api/autos/{cred_id}/link-credential',
                                json={'user': 'new-user', 'secret': 'new-secret'}).status_code == 200,
              '修改凭据成功')
        cred_snap = next(a for a in https_client.get('/api/autos').json()['autos'] if a['id'] == cred_id)
        check((cred_snap.get('ai_snapshot') or {}).get('source') == '修改凭据', '凭据修改也保存任务快照')
        check(https_client.post(f'/api/autos/{cred_id}/rollback').status_code == 200, '凭据修改可回退')
        old_cred = main.get_link_credential(cred_id)
        check(old_cred.get('u') == 'old-user' and old_cred.get('s') == 'old-secret', '回退同时恢复旧凭据')
        check(https_client.delete(f'/api/autos/{cred_id}').status_code == 200, '删除凭据任务成功')
        check(https_client.post(f'/api/autos/{cred_id}/rollback').status_code == 200, '删除后仍可快速照恢复')
        restored_cred = main.get_link_credential(cred_id)
        check(restored_cred.get('u') == 'old-user' and restored_cred.get('s') == 'old-secret',
              '删除任务回退也恢复凭据')
        guest.close()
        main.conn.close(); client.close();https_client.close()
        print(f'隔离HTTP接口 {assertions} 项通过；无Telegram/线上操作')


if __name__ == '__main__':
    if '--probe' in sys.argv:
        probe()
    else:
        unittest.main()
