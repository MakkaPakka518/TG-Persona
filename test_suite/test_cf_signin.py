"""MiniApp 签到（小程序 + 可选 Turnstile）：配置与载荷的纯逻辑，不联网、不起浏览器。"""
import asyncio
import json
import random
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch
from types import SimpleNamespace
from pathlib import Path

from app import cf_signin
from app import cf_diag, human_mouse
from app import web_signin_browser
from app.account_runtime import get_runtime, use_runtime
from test_backend import load_backend


class CfReturnUrlTests(unittest.TestCase):
    def test_userpic_in_photo_is_not_return_url(self):
        body = json.dumps({
            'success': True,
            'user': {'photo_url': 'https://t.me/i/userpic/320/abc.svg'},
        })
        self.assertEqual(cf_signin._extract_return_url(body, '@Bocchi_the_Roc_bot'), '')

    def test_return_url_must_be_bot_deep_link(self):
        body = json.dumps({'return_url': 'https://t.me/i/userpic/320/abc.svg'})
        self.assertEqual(cf_signin._extract_return_url(body, '@Bocchi_the_Roc_bot'), '')
        body = json.dumps({'return_url': 'https://example.com/start'})
        self.assertEqual(cf_signin._extract_return_url(body, '@Bocchi_the_Roc_bot'), '')

    def test_return_url_bot_must_match_target(self):
        body = json.dumps({'return_url': 'https://t.me/Other_bot?start=abc'})
        self.assertEqual(cf_signin._extract_return_url(body, '@Bocchi_the_Roc_bot'), '')
        body = json.dumps({'return_url': 'https://t.me/Bocchi_the_Roc_bot?start=abc'})
        self.assertEqual(cf_signin._extract_return_url(body, '@Bocchi_the_Roc_bot'),
                         'https://t.me/Bocchi_the_Roc_bot?start=abc')

    def test_tg_resolve_is_supported(self):
        body = json.dumps({
            'return_url': 'tg://resolve?domain=Bocchi_the_Roc_bot&start=abc',
        })
        self.assertEqual(cf_signin._extract_return_url(body, '@Bocchi_the_Roc_bot'),
                         'tg://resolve?domain=Bocchi_the_Roc_bot&start=abc')


class CfConfigTests(unittest.TestCase):
    def test_defaults_fill_missing_fields(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot'})
        self.assertEqual(row['bot'], '@Levildebot')
        self.assertEqual(row['start_cmd'], '/start')
        self.assertEqual(row['btn_kw'], '签到')
        self.assertEqual(row['confirm'], '立即签到')
        self.assertIn('签到成功', row['success_kw'])
        self.assertEqual(row['name'], 'Levildebot')
        self.assertEqual(len(row['id']), 10)

    def test_bot_username_normalized_and_validated(self):
        self.assertEqual(cf_signin.normalize_target({'bot': 'Levildebot'})['bot'], '@Levildebot')
        with self.assertRaises(ValueError):
            cf_signin.normalize_target({'bot': '  '})
        with self.assertRaises(ValueError):
            cf_signin.normalize_target({'bot': '@ab'})
        with self.assertRaises(ValueError):
            cf_signin.normalize_target({'bot': '@lev ildebot'})

    def test_blank_button_texts_fall_back_to_defaults(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'btn_kw': '  ', 'confirm': ''})
        self.assertEqual(row['btn_kw'], '签到')
        self.assertEqual(row['confirm'], '立即签到')

    def test_control_mode_defaults_to_script(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot'})
        self.assertEqual(row['control_mode'], 'script')
        self.assertEqual(cf_signin.control_mode({}), 'script')
        self.assertEqual(cf_signin.control_mode({'control_mode': 'bad'}), 'script')

    def test_control_mode_ai_is_kept_without_changing_steps(self):
        row = cf_signin.normalize_target({
            'bot': '@Levildebot', 'control_mode': 'ai',
            'steps': [{'type': 'click', 'text': '立即签到'}],
        })
        self.assertEqual(row['control_mode'], 'ai')
        self.assertEqual(row['steps'], [{'type': 'click', 'text': '立即签到'}])
        self.assertEqual(cf_signin.control_mode(row), 'ai')

    def test_browser_env_defaults_keep_current_desktop_baseline(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot'})
        self.assertEqual(row['browser_preset'], 'current')
        self.assertEqual(row['ua'], '')
        self.assertEqual((row['screen_width'], row['screen_height']), (1366, 900))
        self.assertEqual(row['viewport_mode'], 'off')
        self.assertFalse(row['is_mobile'])
        self.assertFalse(row['has_touch'])
        self.assertEqual(row['device_scale_factor'], 1)
        profile = cf_signin.browser_profile(row)
        self.assertIsNone(profile['viewport'])
        self.assertEqual(profile['locale'], 'zh-CN')
        self.assertFalse(profile['is_mobile'])

    def test_browser_presets_keep_ua_and_geometry_together(self):
        default = next(p for p in cf_signin.BROWSER_PRESETS if p['key'] == 'current')
        self.assertEqual(default['label'], '默认')
        for preset in cf_signin.BROWSER_PRESETS:
            row = cf_signin.normalize_target({'bot': '@Levildebot',
                                              'browser_preset': preset['key']})
            self.assertEqual(row['screen_width'], preset['screen_width'])
            self.assertEqual(row['screen_height'], preset['screen_height'])
            self.assertEqual(row['viewport_mode'], preset['viewport'])
            self.assertEqual(row['is_mobile'], preset['is_mobile'])
            self.assertEqual(row['has_touch'], preset['has_touch'])
            self.assertAlmostEqual(row['device_scale_factor'], preset['device_scale_factor'])
            if preset['key'] == 'current':
                self.assertEqual(row['ua'], '')
            else:
                self.assertTrue(row['ua'])
            if row['is_mobile']:
                self.assertTrue(row['has_touch'])
                self.assertLessEqual(row['screen_width'], 500)
            else:
                self.assertFalse(row['has_touch'])
                self.assertGreaterEqual(row['screen_width'], 1200)

    def test_known_preset_refuses_empty_ua_override(self):
        row = cf_signin.normalize_env({'browser_preset': 'android_pixel8', 'ua': ''})
        self.assertIn('Pixel 8', row['ua'])
        profile = cf_signin.browser_profile({'browser_preset': 'android_pixel8', 'ua': ''})
        self.assertIn('Pixel 8', profile['ua'])
        self.assertTrue(profile['is_mobile'])
        self.assertTrue(profile['has_touch'])
        custom = cf_signin.normalize_env({'browser_preset': 'custom', 'ua': ''})
        self.assertEqual(custom['ua'], '')

    def test_custom_browser_env_is_clamped_and_sanitized(self):
        row = cf_signin.normalize_target({
            'bot': '@Levildebot', 'browser_preset': 'custom',
            'ua': '  Mozilla/5.0\r\n(Windows NT 10.0; Win64; x64)  ',
            'screen_width': 99999, 'screen_height': 1,
            'viewport_mode': 'on', 'viewport_width': 1, 'viewport_height': 99999,
            'is_mobile': 'true', 'has_touch': 'yes', 'device_scale_factor': 9,
        })
        self.assertEqual(row['browser_preset'], 'custom')
        self.assertEqual(row['ua'], 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)')
        self.assertEqual(row['screen_width'], 7680)
        self.assertEqual(row['screen_height'], 200)
        self.assertEqual(row['viewport_mode'], 'on')
        self.assertEqual(row['viewport_width'], 200)
        self.assertEqual(row['viewport_height'], 4320)
        self.assertTrue(row['is_mobile'])
        self.assertTrue(row['has_touch'])
        self.assertEqual(row['device_scale_factor'], 4)
        self.assertEqual(cf_signin.browser_profile(row)['viewport'],
                         {'width': 200, 'height': 4320})

    def test_native_window_and_args_follow_preset(self):
        android = cf_signin.browser_profile(cf_signin.normalize_target(
            {'bot': '@Levildebot', 'browser_preset': 'android_pixel8'}))
        self.assertEqual(cf_signin.native_window_size(android), (412, 915 + cf_signin.NATIVE_APP_FRAME_H))
        args = cf_signin.native_extra_args(android)
        self.assertTrue(any(a.startswith('--user-agent=Mozilla/5.0 (Linux; Android 14; Pixel 8)') for a in args))
        self.assertIn('--touch-events=enabled', args)
        self.assertIn('--force-device-scale-factor=2.625', args)
        current = cf_signin.browser_profile(cf_signin.normalize_target({'bot': '@Levildebot'}))
        self.assertEqual(cf_signin.native_window_size(current), (1366, 900))
        self.assertEqual(cf_signin.native_extra_args(current), [])

    def test_existing_id_is_kept(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot'}, existing_id='abc123')
        self.assertEqual(row['id'], 'abc123')

    def test_load_targets_drops_garbage(self):
        blob = json.dumps([
            {'id': 'a1', 'name': '好', 'bot': '@goodbot'},
            {'id': 'a2', 'bot': 'bad name'},
            'not-a-dict',
            {'id': 'a3', 'bot': '@anotherbot'},
        ], ensure_ascii=False)
        rows = cf_signin.load_targets(blob)
        self.assertEqual([row['id'] for row in rows], ['a1', 'a3'])
        self.assertEqual(cf_signin.load_targets('{oops'), [])
        self.assertEqual(cf_signin.load_targets(None), [])

    def test_load_targets_caps_count(self):
        rows = [{'id': 'x%d' % i, 'bot': '@bot%d' % i} for i in range(cf_signin.MAX_TARGETS + 5)]
        self.assertEqual(len(cf_signin.load_targets(json.dumps(rows))), cf_signin.MAX_TARGETS)

    def test_upsert_replaces_or_appends(self):
        first = cf_signin.normalize_target({'bot': '@onebot'}, existing_id='id1')
        second = cf_signin.normalize_target({'bot': '@twobot'}, existing_id='id2')
        rows = cf_signin.upsert_target([first], second)
        self.assertEqual([row['id'] for row in rows], ['id1', 'id2'])
        renamed = dict(first, name='改过')
        rows = cf_signin.upsert_target(rows, renamed)
        self.assertEqual(len(rows), 2)
        self.assertEqual([row['name'] for row in rows if row['id'] == 'id1'], ['改过'])

    def test_upsert_respects_max(self):
        rows = [cf_signin.normalize_target({'bot': '@bot%d' % i}, existing_id='x%d' % i)
                for i in range(cf_signin.MAX_TARGETS)]
        extra = cf_signin.normalize_target({'bot': '@extra'}, existing_id='new')
        with self.assertRaises(ValueError):
            cf_signin.upsert_target(rows, extra)

    def test_drop_target(self):
        rows = [{'id': 'a', 'bot': '@a'}, {'id': 'b', 'bot': '@b'}]
        self.assertEqual([row['id'] for row in cf_signin.drop_target(rows, 'a')], ['b'])
        self.assertEqual(len(rows), 2)  # 不改原列表

    def test_split_accepts_chinese_and_pipe(self):
        self.assertEqual(cf_signin._split('签到成功,今日已签到|已签到'), ['签到成功', '今日已签到', '已签到'])
        self.assertEqual(cf_signin._split('  '), [])

    def test_proxy_mapping(self):
        self.assertIsNone(cf_signin._proxy_of(None))
        node = cf_signin._proxy_of({'type': 'socks5', 'host': '127.0.0.1', 'port': 23001})
        self.assertEqual(node, {'server': 'socks5://127.0.0.1:23001'})
        node = cf_signin._proxy_of({'type': 'http', 'host': '1.2.3.4', 'port': 8080,
                                    'user': 'u', 'pass': 'p'})
        self.assertEqual(node['server'], 'http://1.2.3.4:8080')
        self.assertEqual((node['username'], node['password']), ('u', 'p'))

    def test_preset_is_levilde(self):
        preset = cf_signin.PRESETS[0]
        self.assertEqual(preset['target']['bot'], '@Levildebot')
        self.assertEqual(preset['target']['confirm'], '立即签到')
        self.assertTrue(cf_signin.normalize_target(preset['target'])['id'])

    def test_ensure_theme_params_for_nebula(self):
        url = 'https://web.example.org/#tgWebAppData=abc&tgWebAppVersion=9.6'
        filled = cf_signin.ensure_theme_params(url)
        self.assertIn('tgWebAppThemeParams=', filled)
        self.assertTrue(filled.startswith(url))
        self.assertEqual(cf_signin.ensure_theme_params(filled), filled)

    def test_nebula_preset_has_no_turnstile(self):
        preset = next(item for item in cf_signin.PRESETS if item['key'] == 'nebula')
        target = preset['target']
        self.assertEqual(target['bot'], '@Nebula_Account_bot')
        self.assertNotIn('wait_cf', target['flow'])
        self.assertEqual([step['type'] for step in target['steps']],
                         ['click', 'click', 'wait_result'])
        self.assertEqual([step['text'] for step in target['steps'][:2]],
                         ['前往签到', '签到'])

    def test_env_status_shape(self):
        env = cf_signin.env_status()
        self.assertEqual(set(env), {'chromium', 'playwright', 'xvfb', 'fonts'})
        self.assertIsInstance(env['playwright'], bool)
        self.assertIsInstance(env['xvfb'], bool)
        self.assertIsInstance(env['fonts'], bool)


class CfBrowserEnvRuntimeTests(unittest.IsolatedAsyncioTestCase):
    def test_playwright_context_uses_task_profile_and_panel_timezone(self):
        context = SimpleNamespace(
            set_default_timeout=Mock(),
            add_init_script=AsyncMock(),
            new_page=AsyncMock(return_value=object()),
            close=AsyncMock(),
        )
        browser = SimpleNamespace(new_context=AsyncMock(return_value=context), close=AsyncMock())
        pw = SimpleNamespace(chromium=SimpleNamespace(launch=AsyncMock(return_value=browser)))
        target = cf_signin.normalize_target({
            'bot': '@Levildebot', 'browser_preset': 'android_pixel8',
            'flow': 'click:签到|wait_result',
            'steps': [{'type': 'click', 'text': '签到'}, {'type': 'wait_result'}],
        })
        with patch.object(cf_signin, '_drive_page', AsyncMock(return_value={'ok': True})):
            result = asyncio.run(cf_signin._run_browser_session(
                pw, '/usr/bin/google-chrome', ':99', False, 'https://example.test/app',
                target, None, False, lambda message: None, None, [], None, None,
                profile=cf_signin.browser_profile(target), timezone_name='Asia/Hong_Kong'))
        self.assertTrue(result['ok'])
        kwargs = browser.new_context.call_args.kwargs
        self.assertIn('Pixel 8', kwargs['user_agent'])
        self.assertEqual(kwargs['timezone_id'], 'Asia/Hong_Kong')
        self.assertEqual(kwargs['viewport'], {'width': 412, 'height': 915})
        self.assertEqual(kwargs['screen'], {'width': 412, 'height': 915})
        self.assertTrue(kwargs['is_mobile'])
        self.assertTrue(kwargs['has_touch'])
        self.assertEqual(kwargs['device_scale_factor'], 2.625)
        self.assertEqual(kwargs['locale'], 'zh-CN')

    def test_playwright_viewport_off_uses_screen_content_area(self):
        context = SimpleNamespace(set_default_timeout=Mock(), add_init_script=AsyncMock(),
                                  new_page=AsyncMock(return_value=object()), close=AsyncMock())
        browser = SimpleNamespace(new_context=AsyncMock(return_value=context), close=AsyncMock())
        pw = SimpleNamespace(chromium=SimpleNamespace(launch=AsyncMock(return_value=browser)))
        target = cf_signin.normalize_target({'bot': '@Levildebot',
                                             'flow': 'click:签到|wait_result',
                                             'steps': [{'type': 'click', 'text': '签到'},
                                                       {'type': 'wait_result'}]})
        with patch.object(cf_signin, '_drive_page', AsyncMock(return_value={'ok': True})):
            asyncio.run(cf_signin._run_browser_session(
                pw, '/usr/bin/google-chrome', ':99', False, 'https://example.test/app',
                target, None, False, lambda message: None, None, [], None, None,
                profile=cf_signin.browser_profile(target), timezone_name='Asia/Hong_Kong'))
        kwargs = browser.new_context.call_args.kwargs
        self.assertEqual(kwargs['viewport'], {'width': 1366, 'height': 848})
        self.assertNotIn('user_agent', kwargs)


class CfPayloadTests(unittest.TestCase):
    def setUp(self):
        self.b = load_backend()

    def test_store_and_payload(self):
        self.b['set_setting']('cf_targets', '[]')
        self.b['set_setting']('cf_last', '{}')
        row = cf_signin.normalize_target({'name': 'Levilde', 'bot': '@Levildebot'}, existing_id='t1')
        self.b['_cf_store']([row])
        payload = self.b['_cf_payload']()
        self.assertEqual([item['id'] for item in payload['targets']], ['t1'])
        self.assertIn('env', payload)
        self.assertIn('presets', payload)
        self.assertFalse(payload['busy'])
        self.assertEqual(payload['targets'][0]['control_mode'], 'script')

    def test_payload_maps_shot_names_to_urls(self):
        self.b['set_setting']('cf_targets', '[]')
        self.b['set_setting']('cf_last', json.dumps({
            't1': {'ts': 1764540000, 'ok': True, 'text': '签到成功', 'shots': ['cf-20261130-005012-1-open.png']}
        }))
        payload = self.b['_cf_payload']()
        self.assertEqual(payload['last']['t1']['shot_urls'],
                         ['/api/cf/shot/cf-20261130-005012-1-open.png'])

    def test_broken_last_json_does_not_crash(self):
        self.b['set_setting']('cf_last', 'not json')
        self.assertEqual(self.b['_cf_last'](), {})

    def test_saved_probe_is_not_shown_as_a_signin(self):
        self.b['set_setting']('cf_last', json.dumps({
            'probe': {'ok': True, 'dry': True, 'tries': 2},
            'signin': {'ok': True, 'dry': False, 'tries': 1},
        }))
        self.assertEqual(set(self.b['_cf_payload']()['last']), {'signin'})

    def test_queue_only_lists_targets_owned_by_current_account(self):
        self.b['CF_QUEUE'].update({('default', 'own'): time.time(), ('secondary', 'other'): time.time()})
        self.assertEqual([row['id'] for row in self.b['_cf_payload']()['queue']], ['own'])


class CfProbeTests(unittest.IsolatedAsyncioTestCase):
    async def test_successful_and_failed_probes_leave_signin_history_intact(self):
        b = load_backend()
        self.addCleanup(b['conn'].close)
        target = cf_signin.normalize_target({'bot': '@example_bot'}, 't1')
        previous = {'t1': {'day': '2026-12-02', 'ok': False, 'tries': 1,
                           'shots': ['cf-20261202-091500-1-open.png']}}
        b['set_setting']('cf_last', json.dumps(previous))
        prepare = AsyncMock(side_effect=[{'url': 'https://example.com/miniapp', 'signed': True},
                                         RuntimeError('没有找到小程序地址')])
        browser = AsyncMock()
        prune, hit = Mock(), Mock()
        with patch.dict(b, {'use_runtime': use_runtime, '_cf_prune_shots': prune, 'add_hit': hit}), \
             patch.object(cf_signin, 'prepare', prepare), patch.object(cf_signin, 'run_browser', browser):
            for ok in (True, False):
                job = b['_cf_start'](target, True, b['get_runtime']())
                await job['task']
                self.assertIs(job['ok'], ok)
                self.assertEqual(json.loads(b['get_setting']('cf_last')), previous)
        self.assertTrue(all(not call.kwargs['allow_click'] for call in prepare.await_args_list))
        browser.assert_not_awaited()
        prune.assert_not_called()
        hit.assert_not_called()

    async def test_saved_signin_history_does_not_keep_one_time_launch_url(self):
        b = load_backend()
        self.addCleanup(b['conn'].close)
        runtime = b['get_runtime']()
        target = cf_signin.normalize_target({'bot': '@example_bot'}, 't1')
        hit = Mock()
        b.update(use_runtime=use_runtime, add_hit=hit,
                 cf_proxy_for_run=Mock(return_value=(None, 'test出口')),
                 _cf_prune_shots=Mock())
        signed_url = 'https://mini.example/start?tgWebAppData=one-time-secret'
        with patch.dict(b), \
                patch.object(cf_signin, 'prepare', new=AsyncMock(
                    return_value={'url': signed_url, 'signed': True, 'button': {}})), \
                patch.object(cf_signin, 'run_browser', new=AsyncMock(
                    return_value={'ok': True, 'text': '签到成功', 'shots': []})), \
                use_runtime(runtime):
            job = b['_cf_start'](target, False, runtime)
            await job['task']
        hit.assert_called_once()
        detail = hit.call_args.kwargs['detail']
        self.assertTrue(detail['signed'])
        self.assertNotIn('url', detail)
        self.assertNotIn('one-time-secret', json.dumps(detail, ensure_ascii=False))

    async def test_polling_keeps_the_original_run_and_filters_other_accounts(self):
        b = load_backend()
        self.addCleanup(b['conn'].close)
        owner = b['get_runtime']()
        other = SimpleNamespace(id='secondary', closed=False, cf_runs={}, db=owner.db)
        b.update(get_runtime=get_runtime, use_runtime=use_runtime)
        target = cf_signin.normalize_target({'bot': '@example_bot'}, 't1')
        prepare = AsyncMock(side_effect=[{'url': 'https://example.com/first', 'signed': True},
                                         {'url': 'https://example.com/next', 'signed': True}])
        with patch.object(cf_signin, 'prepare', prepare), use_runtime(owner):
            first = b['_cf_start'](target, True, owner)
            await first['task']
            second = b['_cf_start'](target, True, owner)
            await second['task']
            self.assertNotEqual(second['run_id'], first['run_id'])
            status = await b['cf_run_status'](first['run_id'])
            self.assertEqual(status['job']['url'], 'https://example.com/first')
            self.assertEqual(status['run']['run_id'], second['run_id'])
        with use_runtime(other):
            self.assertEqual((await b['cf_run_status']())['job'], {'running': False})
            with self.assertRaises(b['HTTPException']) as error:
                await b['cf_run_status'](first['run_id'])
            self.assertEqual(error.exception.status_code, 404)

    async def test_old_watchdog_does_not_cancel_next_run_after_screenshot(self):
        b = load_backend()
        self.addCleanup(b['conn'].close)
        old, next_task = Mock(), Mock()
        old.done.return_value = next_task.done.return_value = False
        first = {'id': 'same-target', 'running': True, 'task': old}
        next_job = {'id': 'same-target', 'running': True, 'task': next_task}
        b['_cf_run_job'] = first

        async def capture(_job):
            first['running'] = False
            old.done.return_value = True
            b['_cf_run_job'] = next_job
            return ''

        clock = SimpleNamespace(monotonic=Mock(side_effect=[0, b['CF_HARD_TIMEOUT']]))
        loop = SimpleNamespace(sleep=AsyncMock(), wait_for=asyncio.wait_for)
        with patch.dict(b, {'time': clock, 'asyncio': loop}), \
                patch.object(cf_signin, 'capture_timeout', capture), \
                patch.object(cf_signin, 'sweep_stale_chrome') as sweep:
            await b['_cf_watchdog'](first, old)
        next_task.cancel.assert_not_called()
        sweep.assert_not_called()
        self.assertTrue(next_job['running'])


class CfProxyTests(unittest.TestCase):
    """CF 签到出口只传给浏览器，默认行为不变，结束后不改全局设置。"""
    NODES = [
        {'id': 'n1', 'name': '香港', 'type': 'socks5', 'host': '1.2.3.4', 'port': '1080'},
        {'id': 'n2', 'name': '日本', 'type': 'http', 'host': '5.6.7.8', 'port': '8080'},
    ]

    def setUp(self):
        self.b = load_backend()
        self.b['set_setting']('proxy_nodes', json.dumps(self.NODES, ensure_ascii=False))
        self.b['set_setting']('proxy_active', 'n1')

    def test_default_follows_current_exit(self):
        self.assertEqual(self.b['cf_proxy_choice'](), 'account')
        node, label = self.b['cf_proxy_for_run']('a1')
        self.assertEqual(node['id'], 'n1')
        self.assertIn('跟随当前出口', label)

    def test_direct_means_local_ip(self):
        self.b['set_setting']('proxy_cf_node', 'direct')
        node, label = self.b['cf_proxy_for_run']('a1')
        self.assertIsNone(node)
        self.assertIn('本机 IP', label)

    def test_fixed_node_wins_and_does_not_touch_global(self):
        self.b['set_setting']('proxy_cf_node', 'n2')
        node, label = self.b['cf_proxy_for_run']('a1')
        self.assertEqual(node['id'], 'n2')
        self.assertIn('指定节点', label)
        self.assertEqual(self.b['proxy_active_id'](), 'n1')  # 全局出口没被改

    def test_missing_fixed_node_fails_loudly(self):
        self.b['set_setting']('proxy_cf_node', 'gone')
        with self.assertRaises(ValueError):
            self.b['cf_proxy_for_run']('a1')

    def test_payload_lists_nodes_without_password(self):
        payload = self.b['_cf_proxy_payload']()
        self.assertEqual(payload['choice'], 'account')
        self.assertTrue(payload['valid'])
        ids = [item['id'] for item in payload['options']]
        self.assertEqual(ids, ['account', 'direct', 'n1', 'n2'])
        self.assertNotIn('pass', json.dumps(payload))


class Socks5BridgeTests(unittest.TestCase):
    """Chrome/Playwright 不支持 SOCKS5 账号密码，本机转发要真的能通。"""

    def test_auth_socks5_is_relayed_to_browser(self):
        seen = {}

        async def upstream(reader, writer):
            try:
                head = await reader.readexactly(2)
                methods = await reader.readexactly(head[1])
                assert 2 in methods
                writer.write(b'\x05\x02')
                await writer.drain()
                auth = await reader.readexactly(2)
                user = await reader.readexactly(auth[1])
                size = (await reader.readexactly(1))[0]
                password = await reader.readexactly(size)
                seen['user'], seen['pass'] = user, password
                writer.write(b'\x01\x00')
                await writer.drain()
                req = await reader.readexactly(4)
                if req[3] == 3:
                    size = (await reader.readexactly(1))[0]
                    host = await reader.readexactly(size)
                elif req[3] == 1:
                    host = await reader.readexactly(4)
                else:
                    host = await reader.readexactly(16)
                seen['host'] = host
                await reader.readexactly(2)
                writer.write(b'\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00')
                await writer.drain()
                data = await reader.read(64)
                if data:
                    writer.write(data)
                    await writer.drain()
            finally:
                writer.close()

        async def scenario():
            server = await asyncio.start_server(upstream, '127.0.0.1', 0)
            port = server.sockets[0].getsockname()[1]
            bridge = cf_signin._Socks5Bridge({'host': '127.0.0.1', 'port': port,
                                              'user': 'u', 'pass': 'p'})
            await bridge.start()
            try:
                reader, writer = await asyncio.open_connection('127.0.0.1', bridge.port)
                writer.write(b'\x05\x01\x00')
                await writer.drain()
                self.assertEqual(await reader.readexactly(2), b'\x05\x00')
                host = b'example.com'
                writer.write(b'\x05\x01\x00\x03' + bytes([len(host)]) + host + b'\x00\x50')
                await writer.drain()
                reply = await reader.readexactly(10)
                self.assertEqual(reply[:2], b'\x05\x00')
                writer.write(b'ping')
                await writer.drain()
                self.assertEqual(await reader.readexactly(4), b'ping')
                writer.close()
            finally:
                await bridge.close()
                server.close()
                await server.wait_closed()

        asyncio.run(scenario())
        self.assertEqual((seen.get('user'), seen.get('pass')), (b'u', b'p'))
        self.assertEqual(seen.get('host'), b'example.com')


class CfRefreshWiringTests(unittest.TestCase):
    def test_worker_really_passes_refresh_callback(self):
        source = Path(__file__).resolve().parents[1].joinpath('main.py').read_text(encoding='utf-8')
        assert 'refresh_url=refresh_url' in source
        assert 'cf_signin._signed_url(runtime.client, target, link, emit)' in source


class CfEnvProgressTests(unittest.TestCase):
    def test_parse_percent_and_speed(self):
        info = cf_signin.parse_progress("Downloading playwright-1.64.1 |████░░| 45% 2.3 MB/s of 130.1 MB")
        self.assertEqual(info["percent"], 45.0)
        self.assertEqual(info["speed"], "2.3 MB/s")
        self.assertEqual(info["total"], "130.1 MB")

    def test_parse_rejects_out_of_range_and_empty(self):
        self.assertIsNone(cf_signin.parse_progress("1000% done")["percent"])
        self.assertIsNone(cf_signin.parse_progress("")["percent"])
        self.assertEqual(cf_signin.parse_progress("Using cached wheel")["speed"], "")

    def test_stage_plan_full_and_single(self):
        self.assertEqual([stage for stage, _, _ in cf_signin.stage_plan("all")],
                         ["playwright", "chromium", "xvfb", "fonts"])
        self.assertEqual(cf_signin.stage_plan("chromium"), [("chromium", 0, 100)])
        self.assertEqual(cf_signin.stage_bounds("all", "chromium"), (25, 80))
        self.assertEqual(cf_signin.stage_bounds("all", "fonts"), (92, 100))
        self.assertEqual(cf_signin.stage_bounds("all", "unknown"), (0, 100))

    def test_env_detail_shape(self):
        detail = cf_signin.env_detail()
        for key in ("playwright", "playwright_version", "chromium", "chromium_version",
                    "chrome_official", "xvfb", "root", "ready", "arch", "chrome_supported"):
            self.assertIn(key, detail)
        self.assertIsInstance(detail["ready"], bool)
        self.assertIsInstance(detail["chrome_official"], bool)
        self.assertIn(detail["arch"], ("amd64", "arm64"))

    def test_arm64_reports_supported_but_missing_chrome(self):
        with patch.object(cf_signin, "arch_name", return_value="arm64"), \
             patch.object(cf_signin, "chrome_path", return_value=""), \
             patch.object(cf_signin, "playwright_ready", return_value=True):
            detail = cf_signin.env_detail()
            self.assertTrue(detail["chrome_supported"])
            self.assertFalse(detail["ready"])
            self.assertTrue(any("没有检测到官方 Chrome" in item for item in detail["problems"]))
            self.assertFalse(any("只支持 amd64 / arm64" in item for item in detail["problems"]))

    def test_chrome_deb_url_by_arch(self):
        with patch.object(cf_signin, "arch_name", return_value="amd64"):
            self.assertEqual(cf_signin.chrome_deb_url(), cf_signin.CHROME_DEB_URL)
        with patch.object(cf_signin, "arch_name", return_value="arm64"):
            self.assertEqual(cf_signin.chrome_deb_url(), cf_signin.CHROME_DEB_URL_ARM64)
            self.assertTrue(cf_signin.CHROME_DEB_URL_ARM64.endswith("_arm64.deb"))

    def test_official_chrome_ranks_first(self):
        self.assertIn("google-chrome-stable", cf_signin.CHROME_CANDIDATES[0])
        self.assertEqual(cf_signin.CHROME_CANDIDATES[0], "/usr/bin/google-chrome-stable")

    def test_chrome_official_flag(self):
        self.assertTrue(cf_signin.chrome_official("/usr/bin/google-chrome-stable"))
        self.assertFalse(cf_signin.chrome_official(
            "/root/.cache/ms-playwright/chromium-1140/chrome-linux/chrome"))
        with patch.object(cf_signin, "chrome_path", return_value=""):
            self.assertFalse(cf_signin.chrome_official(""))

    def test_missing_official_chrome_is_reported(self):
        status = cf_signin.env_detail()
        if not status["chromium"]:
            self.assertTrue(any("官方 Chrome" in item for item in status["problems"]))

    def test_only_official_chrome_is_accepted(self):
        # 不认 chromium / chromium-browser，也不读 Playwright 的浏览器缓存
        names = [path.rsplit("/", 1)[-1] for path in cf_signin.CHROME_CANDIDATES]
        self.assertTrue(all(name.startswith("google-chrome") or name == "chrome" for name in names))
        self.assertNotIn("/usr/bin/chromium", cf_signin.CHROME_CANDIDATES)
        self.assertFalse(cf_signin.chrome_official("/usr/bin/chromium"))
        self.assertFalse(cf_signin.chrome_official(
            "/root/.cache/ms-playwright/chromium-1140/chrome-linux/chrome"))

    def test_apt_candidates_prefer_t64_for_ubuntu_24_04(self):
        self.assertEqual(cf_signin.apt_package_candidates("libasound2"),
                         ["libasound2t64", "libasound2"])
        self.assertEqual(cf_signin.apt_package_candidates("libasound2t64"),
                         ["libasound2t64"])

    def test_apt_pick_uses_available_t64_or_base(self):
        with patch.object(cf_signin, "_apt_package_exists", side_effect=lambda name: name.endswith("t64")):
            self.assertEqual(cf_signin._apt_pick_package("libcups2"), "libcups2t64")
        with patch.object(cf_signin, "_apt_package_exists", side_effect=lambda name: name == "libcups2"):
            self.assertEqual(cf_signin._apt_pick_package("libcups2"), "libcups2")

    def test_apt_install_installs_one_package_at_a_time(self):
        calls = []
        with patch.object(cf_signin.os, "geteuid", return_value=0), \
             patch.object(cf_signin, "_apt_package_exists",
                          side_effect=lambda name: name in ("libasound2t64", "libgbm1")), \
             patch.object(cf_signin, "_run_step", side_effect=lambda *args, **kwargs: (True, 0)) as step:
            self.assertTrue(cf_signin._apt_install(["libasound2", "libgbm1"], calls.append))
        installs = [call.args[0] for call in step.call_args_list
                    if call.args and call.args[0][:2] == ["apt-get", "install"]]
        self.assertEqual(len(installs), 2)
        self.assertEqual([cmd[-1] for cmd in installs], ["libasound2t64", "libgbm1"])

    def test_apt_install_keeps_going_after_one_failure(self):
        attempted = []

        def run(cmd, *args, **kwargs):
            if cmd[:2] == ["apt-get", "install"]:
                attempted.append(cmd[-1])
                return (cmd[-1] != "libgbm1", 100 if cmd[-1] == "libgbm1" else 0)
            return True, 0

        with patch.object(cf_signin.os, "geteuid", return_value=0), \
             patch.object(cf_signin, "_apt_package_exists",
                          side_effect=lambda name: name in ("libasound2t64", "libgbm1")), \
             patch.object(cf_signin, "_run_step", side_effect=run):
            self.assertFalse(cf_signin._apt_install(["libasound2", "libgbm1"], lambda message: None))
        self.assertEqual(attempted, ["libasound2t64", "libgbm1"])

    def test_ldd_missing_parser(self):
        text = ("\tlinux-vdso.so.1 (0x00007fff)\n"
                "\tlibasound.so.2 => not found\n"
                "\tlibnss3.so => /usr/lib/x86_64-linux-gnu/libnss3.so (0x00007f)\n"
                "\tlibgbm.so.1 => not found\n")
        self.assertEqual(cf_signin.parse_ldd_missing(text),
                         ["libasound.so.2", "libgbm.so.1"])

    def test_env_detail_reports_missing_chrome_libs(self):
        with patch.object(cf_signin, "chrome_path", return_value="/opt/google/chrome/chrome"),              patch.object(cf_signin, "chrome_missing_libs", return_value=["libasound.so.2"]),              patch.object(cf_signin, "playwright_ready", return_value=True),              patch.object(cf_signin, "arch_name", return_value="amd64"):
            detail = cf_signin.env_detail()
        self.assertEqual(detail["chrome_missing_libs"], ["libasound.so.2"])
        self.assertFalse(detail["ready"])
        self.assertTrue(any("Chrome 缺系统库" in item for item in detail["problems"]))

    def test_chrome_missing_libs_checks_binary_next_to_unpacked_launcher(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            launcher = root / "google-chrome"
            binary = root / "chrome"
            launcher.write_text("#!/bin/sh\n", encoding="utf-8")
            binary.write_bytes(b"test binary")
            launcher.chmod(0o755)
            binary.chmod(0o755)
            proc = SimpleNamespace(stdout="libnspr4.so => not found\n", stderr="")
            with patch.object(cf_signin.shutil, "which", return_value="/usr/bin/ldd"), \
                 patch.object(cf_signin.subprocess, "run", return_value=proc) as run:
                self.assertEqual(cf_signin.chrome_missing_libs(str(launcher)), ["libnspr4.so"])
            self.assertEqual(run.call_args.args[0], ["ldd", str(binary)])

    def test_custom_chrome_launcher_does_not_fall_back_to_unrelated_system_binary(self):
        with tempfile.TemporaryDirectory() as directory:
            launcher = Path(directory) / "google-chrome"
            launcher.write_text("#!/bin/sh\n", encoding="utf-8")
            launcher.chmod(0o755)
            original_is_file = Path.is_file

            def is_file(candidate):
                return (str(candidate) in (str(launcher), "/opt/google/chrome/chrome")
                        or original_is_file(candidate))

            proc = SimpleNamespace(stdout="libexample.so => not found\n", stderr="")
            with patch.object(Path, "is_file", is_file), \
                 patch.object(cf_signin.os, "access", return_value=True), \
                 patch.object(cf_signin.shutil, "which", return_value="/usr/bin/ldd"), \
                 patch.object(cf_signin.subprocess, "run", return_value=proc) as run:
                self.assertEqual(cf_signin.chrome_missing_libs(str(launcher)), ["libexample.so"])
            self.assertEqual(run.call_args.args[0], ["ldd", str(launcher)])

    def test_chrome_stderr_tail_filters_and_redacts(self):
        path = Path(tempfile.mkdtemp()) / "chrome.err"
        path.write_text(
            "benign line\n"
            "[ERROR:gpu_init.cc] Failed to create GL context\n"
            "url https://example.test/app?tgWebAppData=secret123&x=1\n",
            encoding="utf-8")
        tail = cf_signin._chrome_stderr_tail(str(path))
        self.assertIn("gpu_init", tail)
        self.assertNotIn("secret123", tail)
        self.assertNotIn("benign line", tail)


class CfEnvJobTests(unittest.TestCase):
    def setUp(self):
        self.b = load_backend()

    def test_progress_maps_into_stage_range(self):
        self.b['_cf_env_job']().update({"running": True, "target": "all", "stage": "", "percent": 0.0,
                                        "speed": "", "total": "", "log": []})
        note = self.b['_cf_env_note']
        note("== 安装 Chrome（官方 deb）")
        note("45% 3.1 MB/s of 130 MB")
        job = self.b['_cf_env_snapshot']()
        self.assertEqual(job["stage"], "chromium")
        self.assertAlmostEqual(job["percent"], 25 + 55 * 0.45, places=1)
        self.assertEqual(job["speed"], "3.1 MB/s")
        self.assertEqual(job["total"], "130 MB")

    def test_progress_never_goes_backwards_on_new_stage(self):
        job = self.b['_cf_env_job']()
        job.update({"running": True, "target": "all", "stage": "chromium", "percent": 80.0, "log": []})
        self.b['_cf_env_note']("== 安装 Xvfb（有头模式需要，缺了会自动退到无头）")
        self.assertEqual(job["stage"], "xvfb")
        self.assertGreaterEqual(job["percent"], 80.0)

    def test_log_is_capped(self):
        job = self.b['_cf_env_job']()
        job.update({"running": True, "target": "all", "log": []})
        for index in range(460):
            self.b['_cf_env_note']("line %d" % index)
        self.assertLessEqual(len(job["log"]), 400)


class CfEnvResourceTests(unittest.TestCase):
    def test_small_machine_suggests_swap(self):
        problems, suggest = cf_signin.resource_advice({
            "mem_total_mb": 964, "mem_available_mb": 400, "swap_total_mb": 0,
            "disk_free_gb": 20})
        self.assertEqual(problems, [])
        self.assertGreaterEqual(suggest, 1)

    def test_disk_and_memory_problems(self):
        problems, _ = cf_signin.resource_advice({
            "mem_total_mb": 964, "mem_available_mb": 120, "swap_total_mb": 1024,
            "disk_free_gb": 0.8})
        joined = "；".join(problems)
        self.assertIn("磁盘", joined)
        self.assertIn("可用内存", joined)

    def test_big_machine_needs_nothing(self):
        problems, suggest = cf_signin.resource_advice({
            "mem_total_mb": 4096, "mem_available_mb": 3000, "swap_total_mb": 0,
            "disk_free_gb": 40})
        self.assertEqual((problems, suggest), ([], 0))

    def test_suggest_is_capped_and_sane(self):
        _, suggest = cf_signin.resource_advice({
            "mem_total_mb": 512, "mem_available_mb": 200, "swap_total_mb": 0,
            "disk_free_gb": 10})
        self.assertIn(suggest, (1, 2))

    def test_add_swap_rejects_bad_size(self):
        out = cf_signin.add_swap(3, lambda _m: None)
        self.assertFalse(out["ok"])

    def test_add_swap_needs_root_when_not_root(self):
        if hasattr(cf_signin.os, "geteuid") and cf_signin.os.geteuid() == 0:
            self.skipTest("root 环境下略过非 root 分支")
        out = cf_signin.add_swap(1, lambda _m: None)
        self.assertFalse(out["ok"])
        self.assertEqual(out["reason"], "need-root")


class Py38CompatTests(unittest.TestCase):
    def test_main_avoids_asyncio_to_thread(self):
        """线上 venv 是 Python 3.8，asyncio.to_thread 不存在，必须走兼容封装。"""
        src = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
        self.assertIn("def _to_thread(", src)
        self.assertNotIn("await asyncio.to_thread(", src)

    def test_to_thread_fallback_runs(self):
        import asyncio
        saved = getattr(asyncio, "to_thread", None)
        try:
            if hasattr(asyncio, "to_thread"):
                del asyncio.to_thread

            async def main():
                def fn(a, b=1):
                    return a + b
                loop = asyncio.get_event_loop()
                return await loop.run_in_executor(None, lambda: fn(2, b=3))
            self.assertEqual(asyncio.run(main()), 5)
        finally:
            if saved is not None:
                asyncio.to_thread = saved


class SwapAdjustTests(unittest.TestCase):
    ENTRIES = [{"path": "/swapfile", "size_mb": 1024, "used_mb": 800},
               {"path": "/swapfile2", "size_mb": 1024, "used_mb": 0}]

    def test_plan_none(self):
        self.assertEqual(cf_signin.plan_swap(self.ENTRIES, 2)["action"], "none")

    def test_plan_add(self):
        plan = cf_signin.plan_swap(self.ENTRIES, 4)
        self.assertEqual(plan["action"], "add")
        self.assertEqual(plan["add_mb"], 2048)

    def test_plan_remove_picks_panel_files(self):
        plan = cf_signin.plan_swap(self.ENTRIES, 1)
        self.assertEqual(plan["action"], "remove")
        self.assertEqual([e["path"] for e in plan["files"]], ["/swapfile2"])

    def test_plan_refuses_below_system_swap(self):
        plan = cf_signin.plan_swap(self.ENTRIES, 0)
        self.assertEqual(plan["action"], "refuse")

    def test_plan_keeps_system_file(self):
        for entry in cf_signin.plan_swap(self.ENTRIES, 1)["files"]:
            self.assertTrue(cf_signin._swap_ours(entry["path"]))
        self.assertFalse(cf_signin._swap_ours("/swapfile"))
        self.assertTrue(cf_signin._swap_ours("/swapfile12"))

    def test_set_swap_rejects_out_of_range(self):
        for gb in (-1, 33):
            out = cf_signin.set_swap(gb, lambda _m: None)
            self.assertFalse(out["ok"])

    def test_set_swap_needs_root(self):
        if hasattr(cf_signin.os, "geteuid") and cf_signin.os.geteuid() == 0:
            self.skipTest("root 环境下略过非 root 分支")
        out = cf_signin.set_swap(2, lambda _m: None)
        self.assertEqual(out["reason"], "need-root")

    def test_resources_expose_swap_min(self):
        res = cf_signin.system_resources()
        self.assertIn("swap_min_mb", res)


class SwapPlanTests(unittest.TestCase):
    def entries(self, *rows):
        return [{"path": p, "size_mb": s, "used_mb": u} for p, s, u in rows]

    def test_plan_add_when_target_bigger(self):
        got = cf_signin.plan_swap(self.entries(("/swapfile", 1024, 843)), 2)
        self.assertEqual((got["action"], got["add_mb"]), ("add", 1024))

    def test_plan_none_when_equal(self):
        got = cf_signin.plan_swap(self.entries(("/swapfile", 1024, 0), ("/swapfile2", 1024, 0)), 2)
        self.assertEqual(got["action"], "none")

    def test_plan_removes_our_file_first(self):
        got = cf_signin.plan_swap(
            self.entries(("/swapfile", 1024, 843), ("/swapfile2", 2048, 10)), 1)
        self.assertEqual(got["action"], "remove")
        self.assertEqual([f["path"] for f in got["files"]], ["/swapfile2"])

    def test_plan_refuses_below_system_swap(self):
        got = cf_signin.plan_swap(self.entries(("/swapfile", 1024, 10)), 0)
        self.assertEqual(got["action"], "refuse")

    def test_plan_ignores_system_swap_file(self):
        got = cf_signin.plan_swap(self.entries(("/swapfile", 2048, 0)), 1)
        self.assertEqual(got["action"], "refuse")

    def test_set_swap_rejects_out_of_range(self):
        self.assertFalse(cf_signin.set_swap(99, lambda _m: None)["ok"])
        self.assertFalse(cf_signin.set_swap(-1, lambda _m: None)["ok"])

    def test_swap_ours_only_panel_files(self):
        self.assertTrue(cf_signin._swap_ours("/swapfile2"))
        self.assertTrue(cf_signin._swap_ours("/swapfile12"))
        self.assertFalse(cf_signin._swap_ours("/swapfile"))
        self.assertFalse(cf_signin._swap_ours("/swapfile1"))
        self.assertFalse(cf_signin._swap_ours("/dev/sda5"))


class ButtonPickTests(unittest.TestCase):
    class Btn:
        def __init__(self, text, url=None, nested=None):
            self.text = text
            if url is not None:
                self.url = url
            if nested is not None:
                self.button = SimpleNamespace(url=nested)

    def test_url_from_plain_url(self):
        self.assertEqual(cf_signin._button_url(self.Btn("签到", "https://x.test/a")), "https://x.test/a")

    def test_url_from_nested_button(self):
        self.assertEqual(cf_signin._button_url(self.Btn("签到", None, "https://x.test/b")), "https://x.test/b")

    def test_callback_button_has_no_url(self):
        self.assertEqual(cf_signin._button_url(self.Btn("签到")), "")
    def test_url_from_layer229_type_webview(self):
        btn = SimpleNamespace(text="签到", type=SimpleNamespace(url="https://x.test/web"))
        self.assertEqual(cf_signin._button_url(btn), "https://x.test/web")

    def test_kind_shows_inner_type(self):
        btn = SimpleNamespace(text="签到", type=SimpleNamespace(url=""))
        self.assertTrue(cf_signin._button_kind(btn).endswith("SimpleNamespace"))


if __name__ == '__main__':
    unittest.main()


class TurnstileWaitTests(unittest.TestCase):
    """state=none 不等于通过：必须以按钮可用或拿到 token 为准。"""

    def _run(self, enabled_at, timeout=6, click_after=40, state='none', min_none=0):
        import asyncio
        import time
        from unittest import mock

        calls = {'click': [], 'enabled_checks': 0}
        start = time.monotonic()

        async def fake_enabled(page, text):
            calls['enabled_checks'] += 1
            return calls['enabled_checks'] >= enabled_at

        async def fake_click(page, log, attempt=0):
            calls['click'].append(time.monotonic() - start)
            return True

        async def fake_state(page):
            return state, ''

        async def fake_token(page):
            return ''

        async def fake_any(page, target):
            return '', None

        logs = []
        target = {'confirm': '立即签到'}
        with mock.patch.object(cf_signin, '_confirm_enabled', fake_enabled), \
                mock.patch.object(cf_signin, '_any_confirm_button', fake_any), \
                mock.patch.object(cf_signin, '_click_turnstile', fake_click), \
                mock.patch.object(cf_signin, '_turnstile_state', fake_state), \
                mock.patch.object(cf_signin, '_turnstile_token', fake_token):
            ready = asyncio.run(cf_signin._wait_confirm_ready(
                None, target, logs.append, timeout=timeout, click_after=click_after,
                min_none=min_none))
        return ready, calls, logs

    def test_none_state_without_enabled_button_is_not_ready(self):
        ready, calls, logs = self._run(enabled_at=999, timeout=4, click_after=99)
        self.assertFalse(ready)
        self.assertEqual(calls['click'], [])
        self.assertFalse([m for m in logs if '没有 Turnstile' in m])

    def test_ready_only_after_button_becomes_enabled(self):
        # 按钮变可用就算通过（min_none=0 模拟已经等够了最少时间）
        ready, calls, logs = self._run(enabled_at=3, timeout=10, click_after=99)
        self.assertTrue(ready)
        self.assertEqual(calls['click'], [])

    def test_no_clicking_before_click_after(self):
        ready, calls, logs = self._run(enabled_at=999, timeout=5, click_after=3)
        self.assertFalse(ready)
        self.assertTrue(calls['click'])
        self.assertGreaterEqual(min(calls['click']), 2.9)


class SuccessWordTests(unittest.TestCase):
    def test_configured_keyword_hits(self):
        self.assertTrue(cf_signin._hit_success('签到成功！获得 5 Coin', {'success_kw': '签到成功'}))

    def test_duplicate_signin_counts_as_success(self):
        text = '{"detail":"您今天已经签到过了，再签到剁掉你的小鸡鸡"}'
        self.assertTrue(cf_signin._hit_success(text, {'success_kw': '签到成功,今日已签到'}))

    def test_turnstile_hint_is_not_success(self):
        text = '每日签到 点击按钮完成签到 ，获取币子奖励！ 请先完成人机验证'
        self.assertFalse(cf_signin._hit_success(text, {'success_kw': '签到成功,今日已签到'}))

    def test_calendar_legend_does_not_hide_a_separate_real_status(self):
        text = '✓ 已签到 74 天连续；日历图例：已签到 补签 漏签'
        self.assertTrue(cf_signin._hit_success(text, {'success_kw': '已签到'}))

    def test_calendar_legend_only_remains_not_success(self):
        self.assertFalse(cf_signin._hit_success(
            '日历图例 已签到 补签 漏签', {'success_kw': '已签到'}))


class CfWindowTests(unittest.TestCase):
    def test_default_window_is_0830_0900(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot'})
        self.assertEqual(row['run_at'], '08:30')
        self.assertEqual(row['run_end'], '09:00')
        self.assertFalse(row['auto'])
        self.assertEqual(cf_signin.window_of(row), (8 * 60 + 30, 9 * 60))

    def test_time_is_normalized_and_invalid_falls_back(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'run_at': '7:05', 'run_end': '乱填'})
        self.assertEqual(row['run_at'], '07:05')
        self.assertEqual(row['run_end'], '09:00')

    def test_end_before_start_gets_30_minutes(self):
        self.assertEqual(cf_signin.window_of({'run_at': '10:00', 'run_end': '09:00'}),
                         (600, 630))

    def test_plan_minute_is_stable_and_inside_window(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'run_at': '08:30', 'run_end': '09:30'}, 'tid1')
        first = cf_signin.plan_minute(row, '2026-12-02')
        self.assertEqual(first, cf_signin.plan_minute(row, '2026-12-02'))
        self.assertTrue(8 * 60 + 30 <= first < 9 * 60 + 30)
        other = cf_signin.plan_minute(dict(row, id='tid2'), '2026-12-02')
        self.assertTrue(8 * 60 + 30 <= other < 9 * 60 + 30)

    def test_auto_flag_round_trips(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'auto': True}, 'tid1')
        self.assertTrue(row['auto'])
        again = cf_signin.normalize_target(row, existing_id='tid1')
        self.assertTrue(again['auto'])
        self.assertEqual(again['run_at'], row['run_at'])


class CfScheduleTickTests(unittest.TestCase):
    """自动签到只在该跑的时候跑：到点、没成功过、没超次数。"""

    def setUp(self):
        self.b = load_backend()
        self.addCleanup(self.b['conn'].close)
        self.tick = self.b['cf_schedule_tick']
        self.globals = self.tick.__globals__
        self.started = []
        self.owners = []

    class _Guard:
        def locked(self):
            return False

    class _Now:
        def __init__(self, hour, minute):
            self.hour = hour
            self.minute = minute

        def strftime(self, fmt):
            return '2026-12-02'

    def _run(self, targets, last, nowm, running=False, started=0, busy=False, queue=None,
             forced=None, secondary=None):
        self.queue = dict(queue or {})
        state = {'running': running, 'started': started, 'id': 'prev'}
        guard = self._Guard() if not busy else type('G', (), {'locked': lambda self: True})()
        default = self.b['get_runtime']()
        accounts = {'default': default}
        data = {'default': (targets, last)}
        if secondary is not None:
            accounts['secondary'] = SimpleNamespace(id='secondary', client=object(), tg_state={'phase': 'ready'},
                                                    closing=False, closed=False, stopping=False)
            data['secondary'] = secondary

        def start(target, dry, runtime):
            self.started.append(target['id'])
            self.owners.append((runtime.id, get_runtime().id))

        with patch.dict(self.globals, {
            'account_registry': SimpleNamespace(accounts=accounts),
            'use_runtime': use_runtime,
            '_cf_guard': (lambda: guard),
            '_cf_run_state': lambda: state,
            'now_local': lambda: self._Now(nowm // 60, nowm % 60),
            '_cf_targets': lambda: data[get_runtime().id][0],
            '_cf_last': lambda: data[get_runtime().id][1],
            'CF_QUEUE': self.queue,
            'CF_HARD_TIMEOUT': 300,
            '_cf_force_stop': lambda reason: forced.append(reason) if forced is not None else None,
            '_cf_start': start,
        }):
            self.tick()

    def test_auto_off_does_nothing(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'auto': False}, 't1')
        self._run([row], {}, 24 * 60 - 1)
        self.assertEqual(self.started, [])

    def test_before_slot_does_nothing(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'auto': True,
                                          'run_at': '20:00', 'run_end': '21:00'}, 't1')
        self._run([row], {}, 19 * 60)
        self.assertEqual(self.started, [])

    def test_at_slot_starts_once(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'auto': True,
                                          'run_at': '08:00', 'run_end': '23:00'}, 't1')
        self._run([row], {}, 12 * 60)
        self.assertEqual(self.started, ['t1'])

    def test_missed_window_still_runs_later_that_day(self):
        row = cf_signin.normalize_target({'bot': '@example_bot', 'auto': True,
                                          'run_at': '08:30', 'run_end': '09:00'}, 't1')
        self._run([row], {}, 9 * 60 + 30)
        self.assertEqual(self.started, ['t1'])

    def test_second_account_runs_even_if_same_target_already_signed_on_default(self):
        row = cf_signin.normalize_target({'bot': '@example_bot', 'auto': True}, 't1')
        last = {'t1': {'day': '2026-12-02', 'ok': True, 'tries': 1}}
        self._run([row], last, 12 * 60, secondary=([row], {}))
        self.assertEqual(self.started, ['t1'])
        self.assertEqual(self.owners, [('secondary', 'secondary')])

    def test_logged_out_account_does_not_block_ready_account(self):
        self.b['get_runtime']().client = None
        row = cf_signin.normalize_target({'bot': '@example_bot', 'auto': True}, 't1')
        self._run([row], {}, 12 * 60, secondary=([row], {}))
        self.assertEqual(self.owners, [('secondary', 'secondary')])

    def test_success_today_skips(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'auto': True,
                                          'run_at': '08:00', 'run_end': '23:00'}, 't1')
        self._run([row], {'t1': {'day': '2026-12-02', 'ok': True, 'ts': 1, 'tries': 1}}, 12 * 60)
        self.assertEqual(self.started, [])

    def test_failed_today_waits_for_gap(self):
        import time as _time
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'auto': True,
                                          'run_at': '08:00', 'run_end': '23:00'}, 't1')
        fresh = {'t1': {'day': '2026-12-02', 'ok': False, 'ts': int(_time.time()) - 60, 'tries': 1}}
        self._run([row], fresh, 12 * 60)
        self.assertEqual(self.started, [])

    def test_failed_today_retries_after_gap(self):
        import time as _time
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'auto': True,
                                          'run_at': '08:00', 'run_end': '23:00'}, 't1')
        old = {'t1': {'day': '2026-12-02', 'ok': False,
                      'ts': int(_time.time()) - 3600, 'tries': 1}}
        self._run([row], old, 12 * 60)
        self.assertEqual(self.started, ['t1'])

    def test_busy_target_queues_instead_of_starting(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'auto': True,
                                          'run_at': '08:00', 'run_end': '23:00'}, 't1')
        self._run([row], {}, 12 * 60, busy=True)
        self.assertEqual(self.started, [])
        self.assertIn(('default', 't1'), self.queue)

    def test_busy_queue_cleared_once_idle(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'auto': True,
                                          'run_at': '08:00', 'run_end': '23:00'}, 't1')
        self._run([row], {}, 12 * 60, busy=True, secondary=([row], {}))
        self.assertEqual(set(self.queue), {('default', 't1'), ('secondary', 't1')})
        waiting = self.queue[('secondary', 't1')]
        self._run([row], {}, 12 * 60 + 1, queue=self.queue, secondary=([row], {}))
        self.assertEqual(self.queue, {('secondary', 't1'): waiting})
        self.assertEqual(self.started, ['t1'])

    def test_stale_running_job_is_forced_stopped(self):
        import time as _time
        forced = []
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'auto': True,
                                          'run_at': '08:00', 'run_end': '23:00'}, 't1')
        self._run([row], {}, 12 * 60, running=True,
                  started=int(_time.time()) - 999, forced=forced)
        self.assertTrue(forced and '强制收尾' in forced[0])

    def test_budget_is_split_for_prepare_browser_and_grace(self):
        b = load_backend()
        self.assertEqual(b['CF_PREPARE_TIMEOUT'], 60)
        self.assertEqual(b['CF_RUN_TIMEOUT'], 360)
        self.assertEqual(b['CF_HARD_TIMEOUT'], 450)
        self.assertEqual(cf_signin.CF_NATIVE_TIMEOUT, 150)
        self.assertEqual(cf_signin.CF_FALLBACK_TIMEOUT, 180)
        self.assertNotIn('CF_QUEUE_WAIT', b)

    def test_two_failures_give_up_for_today(self):
        import time as _time
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'auto': True,
                                          'run_at': '08:00', 'run_end': '23:00'}, 't1')
        old = {'t1': {'day': '2026-12-02', 'ok': False,
                      'ts': int(_time.time()) - 3600, 'tries': 2}}
        self._run([row], old, 12 * 60)
        self.assertEqual(self.started, [])


class TurnstileCdpTests(unittest.TestCase):
    """closed shadow root 里的 Turnstile，page.frames 看不见，CDP pierce 要能拿到。"""

    def test_cdp_pierce_finds_iframe_inside_shadow_root(self):
        session = SimpleNamespace(
            send=AsyncMock(side_effect=[
                {"root": {"nodeName": "DOCUMENT", "children": [{"nodeName": "DIV", "shadowRoots": [
                    {"nodeName": "SHADOW_ROOT", "children": [{
                        "nodeName": "IFRAME", "nodeId": 7,
                        "attributes": ["src", "https://challenges.cloudflare.com/cdn-cgi/challenge-platform/x"],
                    }]},
                ]}]}},
                {},
                {"model": {"border": [100, 200, 300, 200, 300, 260, 100, 260]}},
            ]),
            detach=AsyncMock(),
        )
        context = SimpleNamespace(new_cdp_session=AsyncMock(return_value=session))
        page = SimpleNamespace(context=context)
        box = asyncio.run(cf_signin._turnstile_box_via_cdp(page))
        self.assertEqual(box, {"x": 100, "y": 200, "width": 200, "height": 60})
        session.detach.assert_awaited_once()

    def test_portal_button_is_clicked_before_waiting_for_widget(self):
        logs = []
        page = SimpleNamespace(
            evaluate=AsyncMock(side_effect=[
                {"labels": ["开始验证"], "hint": True},
                None,
                {"x": 300, "y": 400},
            ]),
            mouse=SimpleNamespace(move=AsyncMock(), click=AsyncMock()),
        )
        clicked = asyncio.run(cf_signin._click_verify_portal(page, logs.append))
        self.assertTrue(clicked)
        page.mouse.click.assert_awaited_once_with(300, 400)
        self.assertTrue(any("先点「开始验证」" in line for line in logs))

    def test_single_checkin_button_is_not_mistaken_for_verify_portal(self):
        page = SimpleNamespace(
            evaluate=AsyncMock(side_effect=[
                {"labels": ["立即签到"], "hint": True},
                False,
            ]),
            mouse=SimpleNamespace(move=AsyncMock(), click=AsyncMock()),
        )
        clicked = asyncio.run(cf_signin._click_verify_portal(page, lambda message: None))
        self.assertFalse(clicked)
        page.mouse.click.assert_not_awaited()


class TurnstileClickTests(unittest.TestCase):
    """Playwright 兜底必须说清为什么没点勾选框，并且不能无限重试。"""

    def test_no_iframe_logs_instead_of_silent(self):
        locator = SimpleNamespace(count=AsyncMock(return_value=0))
        page = SimpleNamespace(frames=[], locator=lambda selector: locator)
        logs = []
        clicked = asyncio.run(cf_signin._click_turnstile(page, logs.append))
        self.assertFalse(clicked)
        self.assertTrue(any('没找到 Turnstile iframe' in message for message in logs))

    def test_click_attempts_are_capped_at_three(self):
        page = object()
        click = AsyncMock(return_value=False)
        clock = {'now': 0.0}

        def fake_clock():
            clock['now'] += 0.4
            return clock['now']

        with patch.object(cf_signin, '_turnstile_state', AsyncMock(return_value=('wait', ''))), \
                patch.object(cf_signin, '_turnstile_token', AsyncMock(return_value='')), \
                patch.object(cf_signin, '_confirm_enabled', AsyncMock(return_value=False)), \
                patch.object(cf_signin, '_any_confirm_button', AsyncMock(return_value=('', None))), \
                patch.object(cf_signin, '_click_turnstile', click), \
                patch.object(cf_signin.time, 'monotonic', fake_clock), \
                patch.object(cf_signin.asyncio, 'sleep', AsyncMock()):
            ready = asyncio.run(cf_signin._wait_confirm_ready(
                page, {'confirm': '立即签到'}, lambda message: None,
                timeout=45, click_after=0, min_none=99, need_button=True))
        self.assertFalse(ready)
        # 不管跑多久最多点三次；节奏由 next_click 控制，不再每轮循环都戳一下。
        self.assertEqual(click.await_count, 3)

    def test_retry_gap_is_seconds_not_every_loop(self):
        page = object()
        click = AsyncMock(return_value=True)
        clock = {'now': 0.0}

        def fake_clock():
            clock['now'] += 0.2
            return clock['now']

        with patch.object(cf_signin, '_turnstile_state', AsyncMock(return_value=('wait', ''))), \
                patch.object(cf_signin, '_turnstile_token', AsyncMock(return_value='')), \
                patch.object(cf_signin, '_confirm_enabled', AsyncMock(return_value=False)), \
                patch.object(cf_signin, '_any_confirm_button', AsyncMock(return_value=('', None))), \
                patch.object(cf_signin, '_click_turnstile', click), \
                patch.object(cf_signin.time, 'monotonic', fake_clock), \
                patch.object(cf_signin.asyncio, 'sleep', AsyncMock()):
            asyncio.run(cf_signin._wait_confirm_ready(
                page, {'confirm': '立即签到'}, lambda message: None,
                timeout=8, click_after=0, min_none=99, need_button=True))
        # 8 秒窗口内按 3.4~6.2 秒间隔只可能点两次以内，绝不会每轮都点。
        self.assertLessEqual(click.await_count, 2)


class CfBudgetTests(unittest.TestCase):
    """阶段预算：原生已验证时跳过重复等待，预算耗尽时明确停在当前步骤。"""

    def test_budget_timeout_is_capped_by_deadline(self):
        deadline = time.monotonic() + 35
        self.assertLessEqual(cf_signin._budget_timeout(deadline, 90), 35)
        self.assertEqual(cf_signin._budget_timeout(None, 90), 90)

    def test_page_goto_is_capped_by_stage_budget(self):
        page = SimpleNamespace(goto=AsyncMock(), on=lambda *args: None,
                               wait_for_timeout=AsyncMock())
        target = {'flow': 'wait_result', 'steps': [{'type': 'wait_result'}],
                  'success_kw': '签到成功'}
        with patch.object(cf_signin, '_scroll_to_top', AsyncMock()),              patch.object(cf_signin, '_page_text', AsyncMock(return_value='签到成功')),              patch.object(cf_signin, '_hit_success', return_value=True):
            asyncio.run(cf_signin._drive_page(
                page, 'https://example.test/app', target, lambda message: None,
                None, [], navigate=True, deadline=time.monotonic() + 5))
        timeout = page.goto.call_args.kwargs['timeout']
        self.assertGreaterEqual(timeout, 1000)
        self.assertLessEqual(timeout, 5000)

    def test_drive_page_skips_first_wait_after_native_verification(self):
        page = SimpleNamespace(on=lambda *args: None, wait_for_timeout=AsyncMock())
        target = {'flow': 'wait_cf|wait_result',
                  'steps': [{'type': 'wait_cf'}, {'type': 'wait_result'}],
                  'success_kw': '签到成功'}
        wait_result = AsyncMock(return_value='签到成功')
        with patch.object(cf_signin, '_step_wait_cf', AsyncMock(side_effect=AssertionError('不应重复等验证'))),              patch.object(cf_signin, '_step_wait_result', wait_result),              patch.object(cf_signin, '_page_text', AsyncMock(return_value='页面')),              patch.object(cf_signin, '_hit_success', lambda text, row: text == '签到成功'):
            result = asyncio.run(cf_signin._drive_page(
                page, '', target, lambda message: None, None, [],
                navigate=False, deadline=time.monotonic() + 5, skip_first_wait_cf=True))
        self.assertTrue(result['ok'])
        self.assertEqual(wait_result.await_count, 1)

    def test_drive_page_does_not_skip_wait_cf_after_click(self):
        """乐队是 click → wait_cf → wait_result；点击后的人机验证不能跳。"""
        page = SimpleNamespace(on=lambda *args: None, wait_for_timeout=AsyncMock())
        target = {'flow': 'click:签到|wait_cf|wait_result',
                  'steps': [{'type': 'click', 'text': '签到'}, {'type': 'wait_cf'},
                            {'type': 'wait_result'}],
                  'success_kw': '签到成功'}
        wait_cf = AsyncMock(return_value='页面')
        wait_result = AsyncMock(return_value='签到成功')
        with patch.object(cf_signin, '_step_click', AsyncMock(return_value='页面')),              patch.object(cf_signin, '_step_wait_cf', wait_cf),              patch.object(cf_signin, '_step_wait_result', wait_result),              patch.object(cf_signin, '_page_text', AsyncMock(return_value='页面')),              patch.object(cf_signin, '_hit_success', lambda text, row: text == '签到成功'):
            result = asyncio.run(cf_signin._drive_page(
                page, '', target, lambda message: None, None, [],
                navigate=False, deadline=time.monotonic() + 5, skip_first_wait_cf=True))
        self.assertTrue(result['ok'])
        self.assertEqual(wait_cf.await_count, 1)
        self.assertEqual(wait_result.await_count, 1)

    def test_timeout_capture_keeps_one_shot(self):
        page = SimpleNamespace(screenshot=AsyncMock())
        state = {'page': page, 'shot_dir': tempfile.mkdtemp(), 'shots': []}
        name = asyncio.run(cf_signin.capture_timeout(state))
        self.assertTrue(name.endswith('-timeout.png'))
        self.assertEqual(state['timeout_shot'], name)
        self.assertEqual(state['shots'], [name])

    def test_timeout_capture_falls_back_to_x11_when_page_hung(self):
        page = SimpleNamespace(screenshot=AsyncMock(side_effect=RuntimeError('cdp hung')))
        state = {'page': page, 'shot_dir': tempfile.mkdtemp(), 'shots': [], 'display': ':99'}
        with patch.object(cf_signin, '_x11_shot', return_value='cf-x11.png') as x11:
            name = asyncio.run(cf_signin.capture_timeout(state))
        self.assertEqual(name, 'cf-x11.png')
        self.assertEqual(state['timeout_shot'], 'cf-x11.png')
        self.assertEqual(state['shots'], ['cf-x11.png'])
        x11.assert_called_once()

    def test_needs_cf_is_driven_by_the_flow(self):
        self.assertTrue(cf_signin.needs_cf({'flow': 'wait_cf|click:立即签到|wait_result'}))
        holivator = {item['key']: item['target'] for item in cf_signin.PRESETS}['holivator']
        self.assertFalse(cf_signin.needs_cf(holivator))

    def test_no_cf_flow_skips_native_turnstile_stage(self):
        """没有 wait_cf 的流程不能被原生 Chrome/Turnstile 前置劫持。"""
        context = SimpleNamespace(
            set_default_timeout=Mock(),
            add_init_script=AsyncMock(),
            new_page=AsyncMock(return_value=object()),
            close=AsyncMock(),
        )
        browser = SimpleNamespace(
            new_context=AsyncMock(return_value=context),
            close=AsyncMock(),
        )
        pw = SimpleNamespace(chromium=SimpleNamespace(launch=AsyncMock(return_value=browser)))
        target = {'flow': 'click:签到|wait_result',
                  'steps': [{'type': 'click', 'text': '签到'}, {'type': 'wait_result'}],
                  'success_kw': '签到成功'}
        native = AsyncMock(side_effect=AssertionError('不应启动原生 Turnstile 阶段'))
        drive = AsyncMock(return_value={'ok': True})
        with patch.object(cf_signin, '_run_native', native), \
             patch.object(cf_signin, '_drive_page', drive), \
             patch.object(cf_signin, '_refresh_address', AsyncMock(return_value='')):
            result = asyncio.run(cf_signin._run_browser_session(
                pw, '/usr/bin/google-chrome', ':99', False, 'https://example.test/app',
                target, None, False, lambda message: None, None, [], None, None))
        self.assertTrue(result['ok'])
        native.assert_not_awaited()
        drive.assert_awaited_once()

    def test_login_wall_fails_fast_instead_of_reloading(self):
        page = SimpleNamespace(goto=AsyncMock(), on=lambda *args: None,
                               wait_for_timeout=AsyncMock())
        target = {'flow': 'click:签到|wait_result',
                  'steps': [{'type': 'click', 'text': '签到'}, {'type': 'wait_result'}],
                  'confirm': '签到', 'success_kw': '签到成功'}
        with patch.object(cf_signin, '_page_text', AsyncMock(return_value='登录/注册 用户中心')), \
             patch.object(cf_signin, '_confirm_enabled', AsyncMock(return_value=False)), \
             patch.object(cf_signin, '_any_confirm_button', AsyncMock(return_value=('', None))):
            with self.assertRaises(cf_signin.LoginRequired):
                asyncio.run(cf_signin._drive_page(
                    page, 'https://example.test/app', target, lambda message: None,
                    None, [], navigate=True, deadline=time.monotonic() + 5))
        self.assertEqual(page.goto.await_count, 1)

    def test_default_template_skips_login_click_when_already_logged_in(self):
        """账号已绑定、页面直接有签到按钮时，默认模板不应因为找不到登录按钮而失败。"""
        page = SimpleNamespace(goto=AsyncMock(), on=lambda *args: None,
                               wait_for_timeout=AsyncMock())
        target = {'flow': 'click:登录/注册|click:签到|wait_result',
                  'steps': [{'type': 'click', 'text': '登录/注册'},
                            {'type': 'click', 'text': '签到'},
                            {'type': 'wait_result', 'text': ''}],
                  'confirm': '签到', 'success_kw': '签到成功'}
        click = AsyncMock(return_value='签到成功')
        with patch.object(cf_signin, '_page_text', AsyncMock(return_value='用户中心 签到')), \
             patch.object(cf_signin, '_confirm_enabled', AsyncMock(return_value=True)), \
             patch.object(cf_signin, '_any_confirm_button', AsyncMock(return_value=('签到', object()))), \
             patch.object(cf_signin, '_step_click', click):
            result = asyncio.run(cf_signin._drive_page(
                page, 'https://example.test/app', target, lambda message: None,
                None, [], navigate=True, deadline=time.monotonic() + 5))
        self.assertTrue(result['ok'])
        self.assertEqual([call.args[2] for call in click.await_args_list], ['签到'])

    def test_login_wall_allows_first_step_login_click(self):
        """登录/注册就是一键登录时，先让流程点它，不能提前判登录墙。"""
        page = SimpleNamespace(goto=AsyncMock(), on=lambda *args: None,
                               wait_for_timeout=AsyncMock())
        target = {'flow': 'click:登录/注册|click:签到|wait_result',
                  'steps': [{'type': 'click', 'text': '登录/注册'},
                            {'type': 'click', 'text': '签到'},
                            {'type': 'wait_result', 'text': ''}],
                  'confirm': '签到', 'success_kw': '签到成功'}
        click = AsyncMock(side_effect=['用户中心 签到', '签到成功'])
        with patch.object(cf_signin, '_page_text', AsyncMock(return_value='登录/注册 用户中心')), \
             patch.object(cf_signin, '_confirm_enabled', AsyncMock(return_value=False)), \
             patch.object(cf_signin, '_any_confirm_button', AsyncMock(return_value=('', None))), \
             patch.object(cf_signin, '_step_click', click):
            result = asyncio.run(cf_signin._drive_page(
                page, 'https://example.test/app', target, lambda message: None,
                None, [], navigate=True, deadline=time.monotonic() + 5))
        self.assertTrue(result['ok'])
        self.assertEqual([call.args[2] for call in click.await_args_list], ['登录/注册', '签到'])

    def test_login_wall_still_fails_after_login_click(self):
        """点了登录/注册还停在登录墙，仍然报 LoginRequired，不能误判成功。"""
        page = SimpleNamespace(goto=AsyncMock(), on=lambda *args: None,
                               wait_for_timeout=AsyncMock())
        target = {'flow': 'click:登录/注册|click:签到|wait_result',
                  'steps': [{'type': 'click', 'text': '登录/注册'},
                            {'type': 'click', 'text': '签到'},
                            {'type': 'wait_result', 'text': ''}],
                  'confirm': '签到', 'success_kw': '签到成功'}
        click = AsyncMock(return_value='登录/注册 请先登录')
        with patch.object(cf_signin, '_page_text', AsyncMock(return_value='登录/注册 用户中心')), \
             patch.object(cf_signin, '_confirm_enabled', AsyncMock(return_value=False)), \
             patch.object(cf_signin, '_any_confirm_button', AsyncMock(return_value=('', None))), \
             patch.object(cf_signin, '_step_click', click):
            with self.assertRaises(cf_signin.LoginRequired):
                asyncio.run(cf_signin._drive_page(
                    page, 'https://example.test/app', target, lambda message: None,
                    None, [], navigate=True, deadline=time.monotonic() + 5))
        self.assertEqual(click.await_count, 1)

    def test_auto_flow_does_not_scan_buttons_while_waiting_for_cf(self):
        """月饼是 wait_cf|wait_result 自动签到，没有按钮，不能在等待时反复扫按钮。"""
        page = object()
        with patch.object(cf_signin, '_turnstile_state', AsyncMock(return_value=('none', ''))),              patch.object(cf_signin, '_confirm_enabled', AsyncMock(side_effect=AssertionError('不应扫按钮'))),              patch.object(cf_signin, '_any_confirm_button', AsyncMock(side_effect=AssertionError('不应扫按钮'))):
            ready = asyncio.run(cf_signin._wait_confirm_ready(
                page, {'confirm': '立即签到'}, lambda message: None,
                timeout=0.2, min_none=0, need_button=False))
        self.assertTrue(ready)

    def test_drive_page_stops_before_step_when_budget_is_gone(self):
        page = SimpleNamespace(on=lambda *args: None, wait_for_timeout=AsyncMock())
        target = {'flow': 'wait_cf',
                  'steps': [{'type': 'wait_cf'}],
                  'success_kw': '签到成功'}
        with patch.object(cf_signin, '_page_text', AsyncMock(return_value='页面')):
            with self.assertRaises(TimeoutError):
                asyncio.run(cf_signin._drive_page(
                    page, '', target, lambda message: None, None, [],
                    navigate=False, deadline=time.monotonic() - 1))


class CfForceStopTests(unittest.TestCase):
    """被强制收尾也要留一条命中，标清阶段和已用秒数，不能只剩一条空白任务。"""

    def test_force_stop_writes_phase_and_elapsed_hit_once(self):
        b = load_backend()
        job = b['_cf_run_state']()
        job.update({'running': True, 'id': 't1', 'dry': False, 'started': int(time.time()) - 12,
                    'phase': '等签到结果', 'text': '', 'shots': ['cf-timeout.png'],
                    'url': 'https://example.test/mini', 'hit_written': False,
                    'target': {'id': 't1', 'name': '乐队', 'bot': '@Bocchi_the_Roc_bot'},
                    'runtime': None})
        calls = []
        with patch.dict(b, {'add_hit': lambda *args, **kwargs: calls.append((args, kwargs))}),              patch.object(cf_signin, 'sweep_stale_chrome', lambda: None):
            b['_cf_force_stop']('超过 300 秒没结束')
            b['_cf_force_stop']('再次调用')
        self.assertEqual(len(calls), 1)
        args, kwargs = calls[0]
        self.assertEqual(args[0], 'signin')
        self.assertEqual(args[1], False)
        self.assertIn('超时', kwargs['content'])
        self.assertEqual(kwargs['detail']['phase'], '等签到结果')
        self.assertGreaterEqual(kwargs['detail']['elapsed'], 12)
        self.assertEqual(kwargs['detail']['shots'], ['cf-timeout.png'])
        self.assertTrue(job['hit_written'])


class ScrollIntoViewTests(unittest.TestCase):
    """按钮可能在页面顶部也可能在底部，统一按按钮自身位置滚动，不能写死回顶部。"""

    def test_scrolls_target_button_into_view(self):
        button = SimpleNamespace(scroll_into_view_if_needed=AsyncMock())
        self.assertTrue(asyncio.run(cf_signin._scroll_into_view(button)))
        button.scroll_into_view_if_needed.assert_awaited_once()

    def test_falls_back_to_dom_scroll_into_view(self):
        button = SimpleNamespace(
            scroll_into_view_if_needed=AsyncMock(side_effect=RuntimeError('not scrollable')),
            evaluate=AsyncMock(return_value=None),
        )
        self.assertTrue(asyncio.run(cf_signin._scroll_into_view(button)))
        button.evaluate.assert_awaited_once()

    def test_scroll_failure_does_not_break_signin(self):
        button = SimpleNamespace(
            scroll_into_view_if_needed=AsyncMock(side_effect=RuntimeError('closed')),
            evaluate=AsyncMock(side_effect=RuntimeError('closed')),
        )
        self.assertFalse(asyncio.run(cf_signin._scroll_into_view(button)))


class Python38CompatTests(unittest.TestCase):
    """线上 venv 是 Python 3.8，不能用 asyncio.to_thread。"""

    def test_cf_signin_does_not_require_asyncio_to_thread(self):
        source = Path('app/cf_signin.py').read_text(encoding='utf-8')
        self.assertNotIn('asyncio.to_thread', source)


class GlArgsTests(unittest.TestCase):
    """启动参数默认不强制 SwiftShader；只有任务显式开了 WebGL 伪装才加。"""

    def test_gl_args_do_not_force_software_webgl(self):
        self.assertEqual(cf_signin.GL_ARGS, [])
        self.assertNotIn('--use-gl=angle', cf_signin.GL_ARGS)
        self.assertNotIn('--use-angle=swiftshader', cf_signin.GL_ARGS)
        self.assertNotIn('--enable-unsafe-swiftshader', cf_signin.GL_ARGS)

    def test_both_launch_paths_use_gl_args(self):
        source = Path('app/cf_signin.py').read_text(encoding='utf-8')
        self.assertIn('args.extend(GL_ARGS)', source)
        self.assertIn('] + LANG_ARGS + GL_ARGS', source)


class WidgetReadinessTests(unittest.TestCase):
    """AI 只能在 Turnstile 真的渲染出来之后点，控件没到位就别盲点。"""

    def test_wait_returns_true_once_widget_appears(self):
        page = SimpleNamespace()
        calls = [False, False, True]

        async def fake_ready(_page):
            return calls.pop(0) if calls else True

        with patch.object(cf_signin, '_turnstile_widget_ready', fake_ready):
            ok = asyncio.run(cf_signin._wait_turnstile_widget(page, lambda message: None,
                                                              timeout=5, poll=0.01))
        self.assertTrue(ok)

    def test_wait_gives_up_and_records_event(self):
        page = SimpleNamespace()
        diag = cf_diag.new({})
        cf_signin.set_diag(diag)
        try:
            with patch.object(cf_signin, '_turnstile_widget_ready',
                              AsyncMock(return_value=False)):
                ok = asyncio.run(cf_signin._wait_turnstile_widget(
                    page, lambda message: None, timeout=0.05, poll=0.01))
        finally:
            cf_signin.set_diag(None)
        self.assertFalse(ok)
        self.assertTrue(any(item.get('name') == 'widget_not_ready'
                            for item in diag['events']))

    def test_ai_click_is_skipped_while_widget_missing(self):
        logs = []
        page = SimpleNamespace(
            mouse=SimpleNamespace(move=AsyncMock(), down=AsyncMock(), up=AsyncMock(),
                                  click=AsyncMock()),
            wait_for_timeout=AsyncMock(),
            evaluate=AsyncMock(return_value={}),
            viewport_size={'width': 1280, 'height': 800},
        )
        diag = cf_diag.new({})
        cf_signin.set_diag(diag)
        decisions = [json.dumps({'action': 'click', 'x': 0.5, 'y': 0.6})]

        async def fake_ai(_content):
            return decisions.pop(0) if decisions else json.dumps({'action': 'done'})

        try:
            with patch.object(cf_signin, '_ai_scroll_to_cf', AsyncMock(return_value=None)), \
                    patch.object(cf_signin, '_wait_turnstile_widget',
                                 AsyncMock(return_value=False)), \
                    patch.object(cf_signin, '_turnstile_widget_ready',
                                 AsyncMock(return_value=False)), \
                    patch.object(cf_signin, '_ai_snapshot', AsyncMock(
                        return_value={'width': 1000, 'height': 800, 'items': []})), \
                    patch.object(cf_signin, '_ai_screenshot_b64', AsyncMock(return_value='')), \
                    patch.object(cf_signin, '_page_text', AsyncMock(return_value='请先完成验证')), \
                    patch.object(cf_signin, '_hit_success', Mock(return_value=False)):
                asyncio.run(cf_signin._step_ai_control(
                    page, {'name': '测试站'}, 'wait_cf', '', fake_ai, logs.append,
                    max_steps=2))
        finally:
            cf_signin.set_diag(None)
        page.mouse.down.assert_not_awaited()
        page.mouse.click.assert_not_awaited()
        self.assertTrue(any('先不盲点' in line for line in logs))
        self.assertTrue(any(item.get('name') == 'ai_click_skipped'
                            for item in diag['events']))

    def test_diag_says_widget_never_rendered(self):
        diag = cf_diag.new({})
        diag['expected'] = {'needs_cf': True}
        diag['facts'] = {'widgetIframes': 0, 'sitekey': '', 'ua': 'Mozilla/5.0',
                         'platform': 'Linux x86_64', 'plugins': 3}
        cf_diag.analyze(diag)
        self.assertTrue(any('始终没有 Turnstile 控件' in item['text'] for item in diag['notes']))

    def test_no_widget_note_when_target_has_no_turnstile(self):
        diag = cf_diag.new({})
        diag['expected'] = {'needs_cf': False}
        diag['facts'] = {'widgetIframes': 0, 'sitekey': '', 'ua': 'Mozilla/5.0',
                         'platform': 'Linux x86_64', 'plugins': 3}
        cf_diag.analyze(diag)
        self.assertFalse(any('始终没有 Turnstile 控件' in item['text'] for item in diag['notes']))


class StealthScriptTests(unittest.TestCase):
    """window.chrome 存在但没有 runtime 时也要补上，别让 hasChrome=false 留在指纹里。"""

    def test_stealth_script_fills_runtime_even_when_chrome_exists(self):
        js = cf_signin.STEALTH_JS
        self.assertIn("window.chrome=window.chrome||{}", js)
        self.assertIn('defineProperty(c,\'runtime\'', js)
        self.assertNotIn('window.chrome=window.chrome||{runtime:{}}', js)

    def test_runtime_looks_like_a_real_page_object(self):
        js = cf_signin.STEALTH_JS
        for key in ('getManifest', 'getURL', 'sendMessage', 'onMessage', 'onConnect'):
            self.assertIn(key, js)
        self.assertIn('id:undefined', js)

    def test_init_script_uses_stealth_constant(self):
        source = Path('app/cf_signin.py').read_text(encoding='utf-8')
        self.assertIn('+ STEALTH_JS + TG_WEBVIEW_BRIDGE_JS', source)


class WebglSpoofTests(unittest.TestCase):
    """WebGL 伪装：默认关（兼容老任务），按任务打开后才加参数和注入脚本。"""

    def test_default_is_off_and_adds_nothing(self):
        profile = cf_signin.browser_profile({'bot': '@demo_bot'})
        self.assertEqual(profile['webgl_spoof'], 'off')
        self.assertEqual(cf_signin.webgl_args(profile), [])
        self.assertEqual(cf_signin.native_extra_args(profile), [])

    def test_switching_on_adds_software_render_flags(self):
        profile = cf_signin.browser_profile({'bot': '@demo_bot', 'webgl_spoof': 'on'})
        self.assertEqual(profile['webgl_spoof'], 'on')
        args = cf_signin.webgl_args(profile)
        self.assertIn('--use-gl=angle', args)
        self.assertIn('--use-angle=swiftshader', args)
        self.assertIn('--enable-unsafe-swiftshader', args)
        self.assertIn('--use-angle=swiftshader', cf_signin.native_extra_args(profile))

    def test_unknown_value_falls_back_to_off(self):
        self.assertEqual(cf_signin.webgl_mode('maybe'), 'off')
        self.assertEqual(cf_signin.webgl_mode(None), 'off')
        self.assertEqual(cf_signin.webgl_mode('ON'), 'on')

    def test_identity_follows_ua_platform(self):
        windows = cf_signin.webgl_identity({'ua': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})
        self.assertIn('Intel', windows[1])
        self.assertIn('D3D11', windows[1])
        android = cf_signin.webgl_identity({'ua': 'Mozilla/5.0 (Linux; Android 14; Pixel 8)'})
        self.assertEqual(android[0], 'Qualcomm')
        apple = cf_signin.webgl_identity({'ua': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)'})
        self.assertIn('Apple', apple[1])
        linux = cf_signin.webgl_identity({'ua': 'Mozilla/5.0 (X11; Linux x86_64)'})
        self.assertIn('Mesa', linux[1])

    def test_spoof_script_overrides_renderer_params(self):
        js = cf_signin.webgl_spoof_js({'ua': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)'})
        self.assertIn('37445', js)
        self.assertIn('37446', js)
        self.assertIn('WebGL2RenderingContext', js)
        self.assertIn('Intel', js)
        self.assertNotIn('SwiftShader', js)

    def test_profile_round_trip_keeps_toggle(self):
        row = cf_signin.normalize_target({'bot': '@demo_bot', 'webgl_spoof': 'on'})
        self.assertEqual(row['webgl_spoof'], 'on')
        other = cf_signin.normalize_target({'bot': '@demo_bot'})
        self.assertEqual(other['webgl_spoof'], 'off')

    def test_diag_explains_missing_webgl_and_suggests_toggle(self):
        diag = cf_diag.new({})
        cf_diag._judge_fingerprint(diag, {'webglRenderer': 'none',
                                          'ua': 'Mozilla/5.0 (X11; Linux x86_64)',
                                          'platform': 'Linux x86_64', 'plugins': 3}, {})
        self.assertTrue(any('WebGL 伪装' in item['text'] for item in diag['notes']))

    def test_diag_says_spoof_active_when_software_render_is_spoofed(self):
        diag = cf_diag.new({})
        cf_diag._judge_fingerprint(diag, {'webglRenderer': 'Google SwiftShader',
                                          'ua': 'Mozilla/5.0 (X11; Linux x86_64)',
                                          'platform': 'Linux x86_64', 'plugins': 3},
                                  {'webgl_spoof': True})
        self.assertTrue(any('WebGL 伪装已开' in item['text'] for item in diag['notes']))


class CleanupTests(unittest.TestCase):
    """浏览器必须能连同子进程收掉，不然小内存机器会被残留进程耗干。"""

    def test_native_chrome_runs_in_own_process_group(self):
        source = Path('app/cf_signin.py').read_text(encoding='utf-8')
        self.assertIn('start_new_session=True', source)
        self.assertIn('os.killpg(os.getpgid(proc.pid), signal.SIGKILL)', source)

    def test_lang_args_cover_accept_language(self):
        self.assertIn('--lang=zh-CN', cf_signin.LANG_ARGS)
        self.assertIn('--accept-lang=zh-CN,zh;q=0.9', cf_signin.LANG_ARGS)


class StaleChromeTests(unittest.TestCase):
    """签到跑完/跑挂都不能把浏览器留在后台。"""

    def test_detects_only_our_chrome(self):
        import tempfile
        import os

        root = tempfile.mkdtemp(prefix="proc-")
        def make(pid, cmd):
            os.makedirs(os.path.join(root, pid))
            with open(os.path.join(root, pid, "cmdline"), "wb") as handle:
                handle.write(cmd.encode() + b"\x00")

        make("101", "/opt/google/chrome/chrome --user-data-dir=/tmp/cf-chrome-abc --app=https://x")
        make("102", "/opt/google/chrome/chrome --user-data-dir=/root/.config/chrome")
        make("103", "/usr/bin/python3 diag.py")
        make("self", "not-a-pid")
        open(os.path.join(root, "uptime"), "w").close()
        pids = cf_signin._stale_chrome_pids(root)
        self.assertEqual(pids, [101])

    def test_sweep_kills_found_pids(self):
        from unittest import mock
        with mock.patch.object(cf_signin, "_stale_chrome_pids", return_value=[4242, 4343]), \
                mock.patch.object(cf_signin.os, "kill") as killer:
            logs = []
            killed = cf_signin.sweep_stale_chrome(logs.append)
        self.assertEqual(killed, 2)
        self.assertEqual(killer.call_count, 2)
        self.assertTrue(any("残留" in item for item in logs))

    def test_sweep_is_wired_into_run(self):
        source = Path('app/cf_signin.py').read_text(encoding='utf-8')
        self.assertIn('sweep_stale_chrome(log)', source)


class ClearanceTests(unittest.TestCase):
    """Levilde 这类站：没有 cf_clearance，POST verify 一律 403。"""

    def test_picks_longest_clearance(self):
        cookies = [
            {"name": "cf_clearance", "value": "short", "domain": ".a.com"},
            {"name": "cf_clearance", "value": "x" * 80, "domain": ".liminalnet.us"},
            {"name": "server_name_session", "value": "zzz", "domain": ".a.com"},
        ]
        domain, value = cf_signin.pick_clearance(cookies)
        self.assertEqual(domain, ".liminalnet.us")
        self.assertEqual(value, "x" * 80)

    def test_no_clearance_returns_empty(self):
        self.assertEqual(cf_signin.pick_clearance([{"name": "cf_clearance", "value": ""}]), ("", ""))
        self.assertEqual(cf_signin.pick_clearance(None), ("", ""))

    def test_wait_clearance_stops_when_seen(self):
        import asyncio
        from unittest import mock

        async def go():
            logs = []
            page = object()
            values = iter(["", "", "v" * 50])

            async def fake_value(_):
                return next(values)

            async def fake_token(_):
                return ""

            with mock.patch.object(cf_signin, "_clearance_value", fake_value), \
                    mock.patch.object(cf_signin, "_turnstile_token", fake_token), \
                    mock.patch.object(cf_signin.asyncio, "sleep", mock.AsyncMock()):
                ok = await cf_signin._wait_clearance(page, logs.append, timeout=30)
            self.assertTrue(ok)
            self.assertTrue(any("cf_clearance" in item for item in logs))

        asyncio.run(go())

    def test_waits_before_clicking_confirm(self):
        source = Path('app/cf_signin.py').read_text(encoding='utf-8')
        self.assertIn('if not await _clearance_value(page):', source)
        self.assertIn('await _wait_clearance(page, log, timeout=wait)', source)
        self.assertIn('wait = 90 if target.get("_need_clearance") else 60', source)


class NoFakePassTests(unittest.TestCase):
    """没渲染出 Turnstile 不等于通过；要通行证的站不许抢跑。"""

    def test_none_state_needs_min_wait(self):
        import asyncio
        import time
        from unittest import mock

        async def go():
            calls = {"n": 0}

            async def fake_state(page):
                return "none", ""

            async def fake_token(page):
                return ""

            async def fake_enabled(page, text):
                return True

            async def fake_any(page, target):
                return "", None

            async def fake_click(page, log, attempt=0):
                calls["n"] += 1
                return False

            with mock.patch.object(cf_signin, "_turnstile_state", fake_state), \
                    mock.patch.object(cf_signin, "_turnstile_token", fake_token), \
                    mock.patch.object(cf_signin, "_confirm_enabled", fake_enabled), \
                    mock.patch.object(cf_signin, "_any_confirm_button", fake_any), \
                    mock.patch.object(cf_signin, "_click_turnstile", fake_click), \
                    mock.patch.object(cf_signin.asyncio, "sleep", mock.AsyncMock()):
                start = time.monotonic()
                ok = await cf_signin._wait_confirm_ready(object(), {"confirm": "立即签到"},
                                                       lambda *_: None, timeout=6, click_after=999,
                                                       min_none=30)
            self.assertFalse(ok)
            self.assertGreaterEqual(time.monotonic() - start, 0)

        asyncio.run(go())

    def test_clearance_target_refuses_to_click(self):
        source = Path('app/cf_signin.py').read_text(encoding='utf-8')
        self.assertIn('_needs_clearance_before_click', source)
        self.assertIn('先别点签到', source)


class AutoSignTests(unittest.TestCase):
    """验证完页面自己交卷的站（月饼推销员）：不点按钮，只等结果文字。"""

    def test_flag_round_trips_and_allows_blank_confirm(self):
        row = cf_signin.normalize_target({'bot': '@Moonkkbot', 'auto_sign': True, 'confirm': ''})
        self.assertTrue(row['auto_sign'])
        self.assertEqual(row['confirm'], '')
        plain = cf_signin.normalize_target({'bot': '@Levildebot'})
        self.assertFalse(plain['auto_sign'])
        self.assertEqual(plain['confirm'], '立即签到')

    def test_preset_exists(self):
        presets = {item['key']: item['target'] for item in cf_signin.PRESETS}
        self.assertIn('moonkk', presets)
        self.assertEqual(presets['moonkk']['bot'], '@Moonkkbot')
        self.assertTrue(presets['moonkk']['auto_sign'])

    def test_legacy_holivator_target_upgraded_on_load(self):
        """旧版已保存的默认流程在读取时补上登录步骤，老用户不用重套模板。"""
        rows = cf_signin.load_targets(json.dumps([{
            'name': '假日飞行中心', 'bot': '@holivator_bot',
            'flow': 'click:签到|wait_result',
            'steps': [{'type': 'click', 'text': '签到'},
                      {'type': 'wait_result', 'text': ''}],
            'confirm': '签到', 'success_kw': '签到成功'}]))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['flow'], 'click:登录/注册|click:签到|wait_result')
        self.assertEqual([step['text'] for step in rows[0]['steps'] if step['type'] == 'click'],
                         ['登录/注册', '签到'])

    def test_holivator_preset(self):
        presets = {item['key']: item['target'] for item in cf_signin.PRESETS}
        self.assertIn('holivator', presets)
        target = presets['holivator']
        self.assertEqual(target['bot'], '@holivator_bot')
        self.assertEqual(target['btn_kw'], '打开 Mini App')
        self.assertEqual(target['flow'], 'click:登录/注册|click:签到|wait_result')
        self.assertEqual([step['text'] for step in target['steps'] if step['type'] == 'click'],
                         ['登录/注册', '签到'])
        self.assertFalse(target['auto_sign'])
        self.assertNotIn('wait_cf', target['flow'])

    def test_api_post_filter(self):
        def req(method, url, kind='xhr'):
            return SimpleNamespace(method=method, url=url, resource_type=kind)

        self.assertTrue(cf_signin._is_api_post(req('POST', 'https://x.y/checkin/verify')))
        self.assertFalse(cf_signin._is_api_post(req('GET', 'https://x.y/checkin/verify')))
        self.assertFalse(cf_signin._is_api_post(req('POST', 'https://challenges.cloudflare.com/turnstile')))
        self.assertFalse(cf_signin._is_api_post(req('POST', 'https://x.y/a', 'image')))
        self.assertEqual(cf_signin._api_path('https://x.y/checkin/verify?a=1')[:40],
                         '/checkin/verify?a=1'[:40])

    def test_ready_without_button(self):
        import asyncio
        from unittest import mock

        async def go():
            async def fake_state(page):
                return 'none', ''

            async def fake_token(page):
                return ''

            async def fake_any(page, target):
                return '', None

            async def fake_click(page, log, attempt=0):
                return False

            async def fake_enabled(page, text):
                return False

            with mock.patch.object(cf_signin, '_turnstile_state', fake_state), \
                    mock.patch.object(cf_signin, '_turnstile_token', fake_token), \
                    mock.patch.object(cf_signin, '_confirm_enabled', fake_enabled), \
                    mock.patch.object(cf_signin, '_any_confirm_button', fake_any), \
                    mock.patch.object(cf_signin, '_click_turnstile', fake_click), \
                    mock.patch.object(cf_signin.asyncio, 'sleep', mock.AsyncMock()):
                ok = await cf_signin._wait_confirm_ready(
                    object(), {'confirm': '', 'auto_sign': True}, lambda *_: None,
                    timeout=6, click_after=999, min_none=0, need_button=False)
            self.assertTrue(ok)

        asyncio.run(go())

    def test_auto_result_returns_on_success_text(self):
        import asyncio
        from unittest import mock

        async def go():
            logs = []
            texts = iter(['正在验证', '今日已经签到 当前余额 665'])

            async def fake_text(page):
                return next(texts)

            async def fake_state(page):
                return 'ok', ''

            async def fake_token(page):
                return 't' * 700

            with mock.patch.object(cf_signin, '_page_text', fake_text), \
                    mock.patch.object(cf_signin, '_turnstile_state', fake_state), \
                    mock.patch.object(cf_signin, '_turnstile_token', fake_token), \
                    mock.patch.object(cf_signin.asyncio, 'sleep', mock.AsyncMock()):
                text = await cf_signin._wait_auto_result(object(), {}, logs.append, timeout=5)
            self.assertIn('今日已经签到', text)
            self.assertTrue(any('看到签到结果' in item for item in logs))

        asyncio.run(go())


class FlowTests(unittest.TestCase):
    """每个站按钮顺序不同：流程必须是可组合的步骤，不是同一套模板。"""

    def test_calendar_legend_does_not_count_as_checkin_success(self):
        text = "签到日历 已签到 补签 漏签"
        self.assertFalse(cf_signin._hit_success(text, {"success_kw": "已领取,已签到"}))
        self.assertTrue(cf_signin._hit_success("今日已领取", {"success_kw": "已领取"}))
        self.assertTrue(cf_signin._hit_success("提示：今日已签到", {"success_kw": "已领取"}))

    def test_element_text_step_round_trips_without_changing_keyword_fallback(self):
        target = cf_signin.normalize_target({
            'bot': '@Levildebot',
            'steps': [
                {'type': 'click', 'text': '登录/注册'},
                {'type': 'wait_element_text', 'selector': '#checkin-status',
                 'text': '✓ 已签到', 'match': 'contains'},
            ],
        })
        self.assertEqual(target['steps'][1], {
            'type': 'wait_element_text', 'selector': '#checkin-status',
            'text': '✓ 已签到', 'match': 'contains'})
        name, config = cf_signin.parse_flow(target)[1]
        self.assertEqual(name, 'wait_element_text')
        self.assertEqual(config['selector'], '#checkin-status')
        self.assertIn('wait_element_text:', target['flow'])
        self.assertIn('关键词', cf_signin.flow_text({'bot': '@Levildebot'}))

    def test_element_text_step_requires_complete_unique_configuration(self):
        with self.assertRaisesRegex(ValueError, '选择器和期望文本'):
            cf_signin.normalize_target({
                'bot': '@Levildebot',
                'steps': [{'type': 'wait_element_text', 'selector': '#result'}],
            })
        with self.assertRaisesRegex(ValueError, '最多配置一个'):
            cf_signin.normalize_steps([
                {'type': 'wait_element_text', 'selector': '#a', 'text': 'A'},
                {'type': 'wait_element_text', 'selector': '#b', 'text': 'B'},
            ], strict=True)

    def test_element_text_match_requires_one_visible_element(self):
        class Locator:
            def __init__(self, count=1, visible=True, text='✓ 已签到'):
                self._count, self._visible, self._text = count, visible, text
            async def count(self): return self._count
            def nth(self, _index): return self
            async def is_visible(self): return self._visible
            async def inner_text(self): return self._text

        async def check(locator, selector='#status', expected='已签到', match='contains'):
            page = SimpleNamespace(locator=lambda _selector: locator)
            return await cf_signin._element_text_matches(page, selector, expected, match)

        self.assertTrue(asyncio.run(check(Locator())))
        self.assertTrue(asyncio.run(check(Locator(text='✓ 已签到'), expected='✓ 已签到', match='exact')))
        self.assertFalse(asyncio.run(check(Locator(text='✓ 已签到'), expected='已签到', match='exact')))
        self.assertFalse(asyncio.run(check(Locator(count=2))))
        self.assertFalse(asyncio.run(check(Locator(visible=False))))

    def test_arithmetic_solution_is_restricted_to_simple_four_function_math(self):
        self.assertEqual(cf_signin.solve_arithmetic("7 + 4 = ?"), 11)
        self.assertEqual(cf_signin.solve_arithmetic("12 × 3 = ?"), 36)
        self.assertIsNone(cf_signin.solve_arithmetic("__import__('os').system('id')"))

    def test_solve_arithmetic_step_fills_input_then_uses_source_click(self):
        answer_input = SimpleNamespace(count=AsyncMock(return_value=1),
                                       is_visible=AsyncMock(return_value=True),
                                       fill=AsyncMock())
        page = SimpleNamespace(locator=lambda _selector: SimpleNamespace(first=answer_input))
        click = AsyncMock(return_value="签到成功")
        with patch.object(cf_signin, "_page_text", new=AsyncMock(return_value="7 + 4 = ?")), \
                patch.object(cf_signin, "_step_click", new=click):
            result = asyncio.run(cf_signin._step_solve_arithmetic(
                page, {"confirm": "签到"}, "签到", lambda _message: None))
        answer_input.fill.assert_awaited_once_with("11")
        click.assert_awaited_once()
        self.assertEqual(result, "签到成功")

    def test_solve_arithmetic_step_refuses_missing_question(self):
        click = AsyncMock(return_value="")
        with patch.object(cf_signin, "_page_text", new=AsyncMock(return_value="签到日历")), \
                patch.object(cf_signin, "_step_click", new=click):
            with self.assertRaisesRegex(RuntimeError, "未找到"):
                asyncio.run(cf_signin._step_solve_arithmetic(
                    object(), {}, "签到", lambda _message: None))
        click.assert_not_awaited()

    def test_one_time_api_response_body_is_never_logged(self):
        secret = "accessToken: very-secret-value"
        summary = cf_signin._response_summary(secret)
        self.assertNotIn("very-secret-value", summary)
        self.assertIn("正文已隐藏", summary)

    def test_levilde_waits_then_clicks(self):
        steps = cf_signin.parse_flow({'flow': 'wait_cf|click:今日打卡|solve_arithmetic:签到|wait_result'})
        self.assertEqual(steps, [('wait_cf', ''), ('click', '今日打卡'),
                                 ('solve_arithmetic', '签到'), ('wait_result', '')])

    def test_bocchi_clicks_before_challenge(self):
        steps = cf_signin.parse_flow({'flow': 'click:签到|wait_cf|wait_result'})
        self.assertEqual([name for name, _ in steps], ['click', 'wait_cf', 'wait_result'])
        self.assertEqual(steps[0][1], '签到')

    def test_moonkk_no_click(self):
        steps = cf_signin.parse_flow({'flow': 'wait_cf|wait_result'})
        self.assertEqual([name for name, _ in steps], ['wait_cf', 'wait_result'])

    def test_default_flow_keeps_old_behaviour(self):
        self.assertEqual([name for name, _ in cf_signin.default_flow({})],
                         ['wait_cf', 'click', 'wait_result'])
        self.assertEqual([name for name, _ in cf_signin.default_flow({'auto_sign': True})],
                         ['wait_cf', 'wait_result'])
        self.assertEqual(cf_signin.parse_flow({})[1][1], '立即签到')

    def test_garbage_tokens_fall_back(self):
        steps = cf_signin.parse_flow({'flow': '瞎写|xxx'})
        self.assertEqual([name for name, _ in steps], ['wait_cf', 'click', 'wait_result'])
        # 只写 click 没写文字：用目标的确认按钮兜底，不能凭空空点
        self.assertEqual(cf_signin.parse_flow({'flow': 'click|wait_result'}),
                         [('click', '立即签到'), ('wait_result', '')])

    def test_chinese_aliases(self):
        steps = cf_signin.parse_flow({'flow': '验证|点：立即签到|等结果'})
        self.assertEqual(steps, [('wait_cf', ''), ('click', '立即签到'), ('wait_result', '')])

    def test_follow_return_url_step(self):
        steps = cf_signin.parse_flow({'flow': 'wait_cf|click:完成验证|follow_return_url'})
        self.assertEqual([name for name, _ in steps],
                         ['wait_cf', 'click', 'follow_return_url'])
        self.assertEqual(cf_signin.flow_text({'flow': 'follow_return_url'}), '回机器人')

    def test_extract_return_url(self):
        body = '{"ok":true,"return_url":"https://t.me/XGFree_bot?start=tv_abc123"}'
        self.assertEqual(cf_signin._extract_return_url(body),
                         'https://t.me/XGFree_bot?start=tv_abc123')
        self.assertEqual(cf_signin._return_target(
            'https://t.me/XGFree_bot?start=tv_abc123'), ('@XGFree_bot', 'tv_abc123'))

    def test_follow_return_step_calls_telegram(self):
        import asyncio
        called = []

        async def follow(url):
            called.append(url)
            return '签到成功'

        async def go():
            return await cf_signin._step_follow_return_url(
                {'return_url': 'https://t.me/XGFree_bot?start=tv_abc123'},
                follow, {'success_kw': '签到成功'}, lambda _msg: None)

        self.assertEqual(asyncio.run(go()), '签到成功')
        self.assertEqual(called, ['https://t.me/XGFree_bot?start=tv_abc123'])

    def test_follow_return_sends_start_and_reads_new_reply(self):
        import asyncio

        class Msg:
            def __init__(self, mid, text, out=False):
                self.id, self.raw_text, self.out = mid, text, out

        class FakeClient:
            def __init__(self):
                self.sent = []
                self.polls = 0

            async def get_entity(self, name):
                self.entity = name
                return name

            async def get_messages(self, entity, limit=10):
                self.polls += 1
                if self.polls == 1:
                    return [Msg(1, '旧消息')]
                return [Msg(2, '✅ 签到成功，明天再来')]

            async def send_message(self, entity, text):
                self.sent.append((entity, text))

        client = FakeClient()
        target = {'bot': '@XGFree_bot', 'success_kw': '签到成功'}
        with patch.object(cf_signin.asyncio, 'sleep', AsyncMock()):
            text = asyncio.run(cf_signin._follow_return_url(
                client, target, 'https://t.me/XGFree_bot?start=tv_abc123',
                lambda _msg: None))
        self.assertEqual(client.entity, '@XGFree_bot')
        self.assertEqual(client.sent, [('@XGFree_bot', '/start tv_abc123')])
        self.assertIn('签到成功', text)

    def test_flow_text_is_readable(self):
        self.assertEqual(cf_signin.flow_text(cf_signin.PRESETS[1]['target']),
                         '点「签到」 → 等人机验证 → 等结果关键词')

    def test_every_preset_declares_flow(self):
        for item in cf_signin.PRESETS:
            self.assertTrue(item['target'].get('flow'), item['key'])


class StepListTests(unittest.TestCase):
    """步骤是结构化数组（前端卡片拖出来的），不是手写表达式。"""

    def test_steps_array_round_trips(self):
        row = cf_signin.normalize_target({'bot': '@Moonkkbot', 'steps': [
            {'type': 'wait_cf'}, {'type': 'wait_result'}]})
        self.assertEqual([s['type'] for s in row['steps']], ['wait_cf', 'wait_result'])
        self.assertEqual(row['flow'], 'wait_cf|wait_result')

    def test_follow_return_step_round_trips(self):
        row = cf_signin.normalize_target({'bot': '@XGFree_bot', 'steps': [
            {'type': 'wait_cf'}, {'type': 'click', 'text': '完成验证'},
            {'type': 'follow_return_url'}]})
        self.assertEqual([s['type'] for s in row['steps']],
                         ['wait_cf', 'click', 'follow_return_url'])
        self.assertEqual(row['flow'], 'wait_cf|click:完成验证|follow_return_url')

    def test_order_is_kept(self):
        row = cf_signin.normalize_target({'bot': '@Bocchi_the_Roc_bot', 'steps': [
            {'type': 'click', 'text': '签到'}, {'type': 'wait_cf'}, {'type': 'wait_result'}]})
        self.assertEqual([s['type'] for s in row['steps']], ['click', 'wait_cf', 'wait_result'])
        self.assertEqual(cf_signin.parse_flow(row)[0], ('click', '签到'))

    def test_click_without_text_is_dropped(self):
        row = cf_signin.normalize_target({'bot': '@Moonkkbot', 'steps': [
            {'type': 'wait_cf'}, {'type': 'click', 'text': '  '}, {'type': 'wait_result'}]})
        self.assertEqual([s['type'] for s in row['steps']], ['wait_cf', 'wait_result'])

    def test_unknown_types_dropped(self):
        row = cf_signin.normalize_target({'bot': '@Moonkkbot', 'steps': [
            {'type': 'jump'}, {'type': 'wait_cf'}]})
        self.assertEqual([s['type'] for s in row['steps']], ['wait_cf'])

    def test_legacy_flow_string_still_works(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'flow': 'wait_cf|click:立即签到|wait_result'})
        self.assertEqual([s['type'] for s in row['steps']], ['wait_cf', 'click', 'wait_result'])
        self.assertEqual(row['steps'][1]['text'], '立即签到')

    def test_steps_win_over_flow(self):
        row = cf_signin.normalize_target({'bot': '@Moonkkbot', 'flow': 'wait_cf|click:立即签到|wait_result',
                                          'steps': [{'type': 'wait_cf'}, {'type': 'wait_result'}]})
        self.assertEqual([s['type'] for s in row['steps']], ['wait_cf', 'wait_result'])

    def test_presets_have_steps(self):
        for item in cf_signin.PRESETS:
            self.assertTrue(item['target'].get('steps'), item['key'])
            self.assertIn(item['target']['steps'][-1]['type'],
                          ('wait_result', 'follow_return_url'), item['key'])


class ButtonChainTests(unittest.TestCase):
    """点完第一个面板按钮后，bot 又回一个新面板时的按钮链。"""

    def test_default_uses_single_btn_kw(self):
        self.assertEqual(cf_signin._button_stages({'btn_kw': '签到,小程序签到'}),
                         [['签到', '小程序签到']])
        self.assertEqual(cf_signin._button_stages({'btn_kw': '签到'}), [['签到']])

    def test_chain_is_ordered_and_supports_aliases(self):
        stages = cf_signin._button_stages({'btn_kw': '签到', 'btn_chain': '签到 > 开始验证|立即验证'})
        self.assertEqual(stages, [['签到'], ['开始验证', '立即验证']])

    def test_single_second_stage_prepends_btn_kw(self):
        self.assertEqual(cf_signin._button_stages({'btn_kw': '签到', 'btn_chain': '开始验证'}),
                         [['签到'], ['开始验证']])
        self.assertEqual(cf_signin._button_stages({'btn_kw': '签到', 'btn_chain': '签到|每日签到'}),
                         [['签到', '每日签到']])

    def test_chain_round_trips_in_target(self):
        row = cf_signin.normalize_target({'bot': '@XGFree_bot', 'btn_chain': '签到 > 开始验证'})
        self.assertEqual(row['btn_chain'], '签到 > 开始验证')

    def test_xgf_preset(self):
        presets = {item['key']: item['target'] for item in cf_signin.PRESETS}
        self.assertIn('xgf', presets)
        target = presets['xgf']
        self.assertEqual(target['name'], '常温西瓜')
        self.assertEqual(target['bot'], '@XGFree_bot')
        self.assertEqual(target['btn_chain'], '签到 > 开始验证')
        self.assertEqual([s['type'] for s in target['steps']],
                         ['wait_cf', 'click', 'follow_return_url'])
        self.assertEqual(target['steps'][1]['text'], '完成验证')

    def test_click_chain_uses_new_panel_button(self):
        import asyncio

        class FakeButton:
            def __init__(self, text):
                self.text = text
                self.type = 'callback'

        class FakeMessage:
            def __init__(self, mid, text, labels):
                self.id = mid
                self.raw_text = text
                self.reply_markup = SimpleNamespace(
                    rows=[SimpleNamespace(buttons=[FakeButton(label) for label in labels])])

        class FakeClient:
            def __init__(self):
                self.messages = [
                    FakeMessage(2, '用户功能 服务器 签到', ['签到']),
                    FakeMessage(3, '请点击下方按钮完成安全验证', ['开始验证']),
                ]

            async def get_entity(self, _bot):
                return object()

            async def send_message(self, _entity, _cmd):
                return FakeMessage(1, '面板', [])

            async def get_messages(self, _entity, limit=15):
                return self.messages

        clicked = []

        async def fake_click(_message, _button, label):
            clicked.append(label)
            if label == '签到':
                return SimpleNamespace(url='', message='请点击下方按钮完成安全验证')
            return SimpleNamespace(url='https://mini.example/x', message='')

        async def go():
            with patch.object(cf_signin, '_click_button', fake_click), \
                 patch.object(cf_signin.asyncio, 'sleep', AsyncMock()):
                return await cf_signin._find_webapp_button(
                    FakeClient(), {'bot': '@XGFree_bot', 'start_cmd': '/start',
                                   'btn_kw': '签到', 'btn_chain': '签到 > 开始验证',
                                   'success_kw': '签到成功'}, lambda *_: None)

        result = asyncio.run(go())
        self.assertEqual(clicked, ['签到', '开始验证'])
        self.assertEqual(result['url'], 'https://mini.example/x')


class CfShotRouteTests(unittest.TestCase):
    """截图文件名要能匹配带标签的命名（1-open / 3-result），同时挡住路径穿越。"""

    def test_tagged_names_match(self):
        regex = load_backend()['CF_SHOT_RE']
        for name in ('cf-20261201-093938-1-open.png', 'cf-20261201-094114-3-result.png'):
            self.assertTrue(regex.fullmatch(name), name)

    def test_bad_names_rejected(self):
        regex = load_backend()['CF_SHOT_RE']
        for name in ('../cf-20261201-093938-1-open.png', 'cf-2026-1-open.png', 'x.png', ''):
            self.assertFalse(regex.fullmatch(name), name)


class ShotPruneTests(unittest.TestCase):
    """截图只保留每个目标最近一次，避免目录无限增长。"""

    def test_keeps_latest_per_target_for_each_account(self):
        b = load_backend()
        self.addCleanup(b['conn'].close)
        accounts = {'default': b['get_runtime'](),
                    'secondary': SimpleNamespace(id='secondary', closed=False, db=object())}
        latest = {'default': 'cf-20261201-091500-1-open.png',
                  'secondary': 'cf-20261201-091600-3-result.png'}
        with tempfile.TemporaryDirectory() as tmp:
            for name in (*latest.values(), 'cf-20261201-090000-1-open.png'):
                Path(tmp, name).write_bytes(b'x')
            b.update(CF_SHOTS=Path(tmp), account_registry=SimpleNamespace(accounts=accounts),
                     use_runtime=use_runtime, _cf_last=lambda: {'a': {'shots': [latest[get_runtime().id]]}})
            removed = b['_cf_prune_shots']()
            left = {p.name for p in Path(tmp).glob('*.png')}
        self.assertEqual(removed, 1)
        self.assertEqual(left, set(latest.values()))



class CfAiSuggestionTests(unittest.TestCase):
    def test_only_safe_fields_can_be_written(self):
        self.assertTrue(cf_signin.ai_suggestion_ok('btn_kw', '签到'))
        self.assertTrue(cf_signin.ai_suggestion_ok('auto_sign', True))
        self.assertTrue(cf_signin.ai_suggestion_ok('run_at', '08:30'))
        self.assertFalse(cf_signin.ai_suggestion_ok('bot', '@other'))
        self.assertFalse(cf_signin.ai_suggestion_ok('steps', []))
        self.assertFalse(cf_signin.ai_suggestion_ok('run_at', '8:30'))
        self.assertFalse(cf_signin.ai_suggestion_ok('auto_sign', 'yes'))


class WebSigninBrowserTests(unittest.TestCase):
    """网页签到：真实浏览器 UA、步骤过滤、默认 HTTP 兼容和载荷归一化。"""

    def setUp(self):
        self.b = load_backend()
        self.b['web_signin_browser'] = web_signin_browser

    def test_web_presets_are_real_browser_uas(self):
        for preset in web_signin_browser.WEB_BROWSER_PRESETS:
            if preset['ua']:
                self.assertTrue(preset['ua'].startswith('Mozilla/5.0'), preset['key'])
            self.assertNotIn('Telegram', preset['ua'])
            self.assertNotIn('WebView', preset['ua'])
        ua = web_signin_browser.http_ua({'ua_preset': 'web_default', 'ua': ''})
        self.assertIn('Chrome/', ua)
        self.assertNotIn('Headless', ua)

    def test_custom_android_ua_gets_mobile_geometry(self):
        profile = web_signin_browser.web_browser_profile({
            'ua_preset': 'custom',
            'ua': 'Mozilla/5.0 (Linux; Android 15; Pixel 8) AppleWebKit/537.36 Chrome/146.0.0.0 Mobile Safari/537.36',
        })
        self.assertIn('Android 15', profile['ua'])
        self.assertTrue(profile['is_mobile'])
        self.assertTrue(profile['has_touch'])
        self.assertGreater(profile['device_scale_factor'], 1)

    def test_steps_keep_only_web_actions_and_require_click_text(self):
        steps = web_signin_browser.steps_of({
            'btn_kw': '签到',
            'steps': json.dumps([
                {'type': 'wait_cf'},
                {'type': 'click', 'text': ' 立即签到 '},
                {'type': 'solve_arithmetic', 'text': ' 签到 '},
                {'type': 'click', 'text': '  '},
                {'type': 'follow_return_url'},
                {'type': 'wait_result'},
            ], ensure_ascii=False),
        })
        self.assertEqual([step['type'] for step in steps], ['wait_cf', 'click', 'solve_arithmetic', 'click', 'wait_result'])
        self.assertEqual(steps[1]['text'], '立即签到')
        self.assertEqual(steps[3]['text'], '签到')

    def test_web_steps_preserve_element_text_check_and_reject_ambiguous_config(self):
        steps = web_signin_browser.steps_of({
            'steps': [{'type': 'wait_element_text', 'selector': '#status',
                      'text': '已签到', 'match': 'exact'}],
        }, strict=True)
        self.assertEqual(steps, [{'type': 'wait_element_text', 'selector': '#status',
                                  'text': '已签到', 'match': 'exact'}])
        with self.assertRaisesRegex(ValueError, '选择器和期望文本'):
            web_signin_browser.steps_of({
                'steps': [{'type': 'wait_element_text', 'selector': '#status'}],
            }, strict=True)

    def test_web_result_check_reuses_shared_keyword_fallback_when_unconfigured(self):
        self.assertTrue(asyncio.run(web_signin_browser._result_matches(
            object(), '今日已签到', {'success_kw': '已签到'})))

    def test_empty_steps_keep_legacy_http_flow(self):
        self.assertEqual(web_signin_browser.steps_of({'steps': ''}), [])
        self.assertEqual(web_signin_browser.steps_of({'steps': '[]'}), [])

    def test_web_arithmetic_step_reuses_the_shared_source_step(self):
        with patch.object(cf_signin, "_step_solve_arithmetic", new=AsyncMock(return_value="ok")) as run_step:
            result = asyncio.run(web_signin_browser._solve_arithmetic_step(
                object(), {"confirm": "签到"}, "签到", lambda _message: None))
        self.assertEqual(result, "ok")
        run_step.assert_awaited_once()

    def test_login_form_fallback_requires_both_visible_fields(self):
        page = SimpleNamespace()
        with patch.object(web_signin_browser, '_first_visible',
                          new=AsyncMock(side_effect=[object(), object()])):
            self.assertTrue(asyncio.run(web_signin_browser._login_form_visible(page, {})))
        with patch.object(web_signin_browser, '_first_visible',
                          new=AsyncMock(side_effect=[object(), None])):
            self.assertFalse(asyncio.run(web_signin_browser._login_form_visible(page, {})))

    def test_form_login_requires_auth_or_same_origin_navigation(self):
        page = SimpleNamespace(url='https://example.com/login')
        with patch.object(web_signin_browser, '_authenticated_session', new=AsyncMock(return_value=False)), \
                patch.object(web_signin_browser, '_login_form_visible', new=AsyncMock(return_value=False)):
            # 隐藏/移除密码框但仍停在登录页，不能冒充登录成功。
            self.assertFalse(asyncio.run(web_signin_browser._form_login_confirmed(
                page, 'https://example.com', 'https://example.com/login', {})))
        page.url = 'https://example.com/dashboard'
        with patch.object(web_signin_browser, '_authenticated_session', new=AsyncMock(return_value=False)), \
                patch.object(web_signin_browser, '_login_form_visible', new=AsyncMock(return_value=False)):
            self.assertTrue(asyncio.run(web_signin_browser._form_login_confirmed(
                page, 'https://example.com', 'https://example.com/login', {})))

    def test_form_login_refuses_cross_origin_even_if_auth_probe_would_pass(self):
        page = SimpleNamespace(url='https://attacker.example/login')
        probe = AsyncMock(return_value=True)
        with patch.object(web_signin_browser, '_authenticated_session', new=probe):
            self.assertFalse(asyncio.run(web_signin_browser._form_login_confirmed(
                page, 'https://example.com', 'https://example.com/login', {}, 'token')))
        probe.assert_not_awaited()

    def test_form_login_does_not_even_read_or_fill_fields_on_cross_origin_page(self):
        page = SimpleNamespace(url='https://attacker.example/login')
        fields = AsyncMock()
        with patch.object(web_signin_browser, '_first_visible', new=fields):
            with self.assertRaisesRegex(RuntimeError, '拒绝填写账号密码'):
                asyncio.run(web_signin_browser._form_login(
                    page, {'username': 'secret', 'password': 'secret'}, [],
                    lambda _message: None, site='https://example.com'))
        fields.assert_not_awaited()

    def test_form_login_stops_if_cf_wait_redirects_away_before_submit(self):
        for with_submit in (True, False):
            with self.subTest(with_submit=with_submit):
                page = SimpleNamespace(url='https://example.com/login',
                                       wait_for_timeout=AsyncMock())
                user = SimpleNamespace(fill=AsyncMock())
                password = SimpleNamespace(fill=AsyncMock(), press=AsyncMock())
                submit = SimpleNamespace(click=AsyncMock(), is_visible=AsyncMock(return_value=True)) \
                    if with_submit else None
                fields = AsyncMock(side_effect=[user, password, submit])

                async def redirect_during_cf(*_args):
                    page.url = 'https://attacker.example/login'

                with patch.object(web_signin_browser, '_first_visible', new=fields), \
                     patch.object(web_signin_browser, '_wait_cf_stage', new=AsyncMock(
                         side_effect=redirect_during_cf)):
                    with self.assertRaisesRegex(RuntimeError, '验证期间跳转到不同源'):
                        asyncio.run(web_signin_browser._form_login(
                            page, {'username': 'user', 'password': 'pass'}, ['login'],
                            lambda _message: None, site='https://example.com'))
                if submit is not None:
                    submit.click.assert_not_awaited()
                else:
                    password.press.assert_not_awaited()

    def test_form_login_does_not_confirm_when_auth_probe_is_unavailable(self):
        page = SimpleNamespace(url='https://example.com/dashboard')
        with patch.object(web_signin_browser, '_authenticated_session', new=AsyncMock(return_value=None)), \
                patch.object(web_signin_browser, '_login_form_visible', new=AsyncMock(return_value=False)):
            self.assertFalse(asyncio.run(web_signin_browser._form_login_confirmed(
                page, 'https://example.com', 'https://example.com/dashboard', {})))

    def test_form_login_accepts_same_dashboard_url_after_login_redirect(self):
        page = SimpleNamespace(url='https://example.com/dashboard')
        with patch.object(web_signin_browser, '_authenticated_session', new=AsyncMock(return_value=False)), \
                patch.object(web_signin_browser, '_login_form_visible', new=AsyncMock(return_value=False)):
            self.assertTrue(asyncio.run(web_signin_browser._form_login_confirmed(
                page, 'https://example.com', 'https://example.com/dashboard', {})))

    def test_form_login_rejects_same_origin_auth_path_without_auth_probe(self):
        page = SimpleNamespace(url='https://example.com/auth')
        with patch.object(web_signin_browser, '_authenticated_session', new=AsyncMock(return_value=False)), \
                patch.object(web_signin_browser, '_login_form_visible', new=AsyncMock(return_value=False)):
            self.assertFalse(asyncio.run(web_signin_browser._form_login_confirmed(
                page, 'https://example.com', 'https://example.com/auth', {})))

    def test_form_login_token_alone_does_not_confirm_fallback(self):
        page = SimpleNamespace(url='https://example.com/checkin')
        with patch.object(web_signin_browser, '_authenticated_session', new=AsyncMock(return_value=False)), \
                patch.object(web_signin_browser, '_login_form_visible', new=AsyncMock(return_value=False)):
            self.assertFalse(asyncio.run(web_signin_browser._form_login_confirmed(
                page, 'https://example.com', 'https://example.com/login', {}, 'fallback-token')))

    def test_relogin_navigation_is_stopped_when_destination_changes_origin(self):
        page = SimpleNamespace(
            url='https://attacker.example/checkin',
            goto=AsyncMock(), wait_for_timeout=AsyncMock())
        with self.assertRaisesRegex(RuntimeError, '不同源'):
            asyncio.run(web_signin_browser._goto_same_origin(
                page, 'https://example.com/checkin', 'https://example.com'))
        page.goto.assert_awaited_once()

    def test_api_returns_status_and_data_from_browser_response_object(self):
        page = SimpleNamespace(url='https://example.com/login', evaluate=AsyncMock(return_value={
            'status': 200, 'data': {'accessToken': 'test-token'}
        }))
        status, data = asyncio.run(web_signin_browser._api(
            page, 'https://example.com/', 'POST', '/api/auth/login',
            {'username': 'tester', 'password': 'test-password'}))
        self.assertEqual(status, 200)
        self.assertEqual(data, {'accessToken': 'test-token'})

    def test_api_reports_unexpected_browser_response_shape(self):
        page = SimpleNamespace(url='https://example.com/login', evaluate=AsyncMock(return_value=None))
        status, data = asyncio.run(web_signin_browser._api(
            page, 'https://example.com', 'GET', '/api/auth/me'))
        self.assertEqual(status, 0)
        self.assertIn('message', data)

    def test_browser_sessions_always_close_context_and_browser(self):
        """网页任务结束后不能把 Chrome 留在后台吃内存。"""
        import inspect

        for func in (web_signin_browser.run, cf_signin._run_browser_session):
            source = inspect.getsource(func)
            cleanup = source[source.rindex("finally:"):]
            self.assertIn("await context.close()", cleanup, func.__name__)
            self.assertIn("await browser.close()", cleanup, func.__name__)

    def test_cf_stages_parse_and_drive_browser_flow(self):
        self.assertEqual(web_signin_browser.cf_stages_of({'cf_stages': '["login","open","login","bogus"]'}),
                         ['open', 'login'])
        self.assertFalse(web_signin_browser.configured({'steps': '[]', 'cf_stages': '[]'}))
        self.assertTrue(web_signin_browser.configured({'steps': '[]', 'cf_stages': '["checkin"]'}))

    def test_payload_keeps_only_known_cf_stages_and_login_fields(self):
        body = self.b['WebSigninIn'](
            site='https://example.com/', username='u', password='p', run_at='08:30',
            cf_stages=['checkin', 'open', 'nope', 'open'],
            login_url=' https://example.com/login ', login_user_selector=' #user ',
            login_pass_selector=' #pass ', login_submit_selector=' #submit ',
        )
        data = self.b['_web_signin_payload'](body)
        self.assertEqual(json.loads(data['cf_stages']), ['open', 'checkin'])
        self.assertEqual(data['login_url'], 'https://example.com/login')
        self.assertEqual(data['login_user_selector'], '#user')
        self.assertEqual(data['login_pass_selector'], '#pass')
        self.assertEqual(data['login_submit_selector'], '#submit')

    def test_payload_strips_newlines_and_invalid_preset(self):
        body = self.b['WebSigninIn'](
            site='https://example.com/', username='u', password='p', run_at='08:30',
            ua_preset='not-a-preset', ua='Mozilla/5.0\r\nTelegram-WebView',
            steps=[{'type': 'wait_cf'}, {'type': 'solve_arithmetic', 'text': '签到'},
                   {'type': 'follow_return_url'}],
        )
        data = self.b['_web_signin_payload'](body)
        self.assertEqual(data['ua_preset'], 'web_default')
        self.assertNotIn('\n', data['ua'])
        self.assertNotIn('\r', data['ua'])
        self.assertEqual(json.loads(data['steps']), [
            {'type': 'wait_cf', 'text': ''}, {'type': 'solve_arithmetic', 'text': '签到'}])


class WebSigninWiringTests(unittest.TestCase):
    """网页签到必须把新字段、UA 和浏览器分支真正接到主程序。"""

    def setUp(self):
        self.source = (Path(__file__).resolve().parents[1] / 'main.py').read_text(encoding='utf-8')

    def test_create_and_update_persist_new_fields(self):
        for name in ('async def create_web_signin(', 'async def update_web_signin('):
            start = self.source.index(name)
            end = self.source.index('\n@app.', start + 10)
            block = self.source[start:end]
            for field in ('steps', 'cf_stages', 'login_url', 'login_user_selector',
                          'login_pass_selector', 'login_submit_selector', 'success_kw',
                          'browser_url', 'token_storage_key', 'ua_preset', 'ua'):
                self.assertIn(field, block, name + ' 缺少 ' + field)

    def test_run_core_uses_browser_when_steps_or_cf_stages_exist(self):
        start = self.source.index('async def _web_signin_run_core(')
        end = self.source.index('\n@app.', start + 10)
        block = self.source[start:end]
        self.assertIn('web_signin_browser.configured(data)', block)
        self.assertIn('_web_signin_browser_core(data)', block)
        self.assertIn('_web_signin_once', block)

    def test_http_flow_uses_configured_web_ua(self):
        start = self.source.index('def _web_signin_once(')
        end = self.source.index('\ndef _web_signin_record(', start)
        block = self.source[start:end]
        self.assertIn('web_signin_browser.http_ua(row)', block)
        self.assertNotIn('"User-Agent": WEB_SIGNIN_UA', block)


class FollowReturnWiringTests(unittest.TestCase):
    """Issue #12：主程序必须把「回机器人」回调真正传给浏览器流程。"""

    def setUp(self):
        self.source = (Path(__file__).resolve().parents[1] / 'main.py').read_text(encoding='utf-8')

    def test_run_browser_accepts_follow_return(self):
        import inspect
        self.assertIn('follow_return', inspect.signature(cf_signin.run_browser).parameters)

    def test_cf_worker_wires_callback_into_run_browser(self):
        start = self.source.index('async def _cf_run_worker')
        end = self.source.index('\ndef ', start + 10)
        block = self.source[start:end]
        self.assertIn('async def follow_return(return_url)', block)
        self.assertIn('cf_signin._follow_return_url(runtime.client, target, return_url, emit)', block)
        self.assertIn('follow_return=follow_return', block)

    def test_missing_callback_still_raises_actionable_error(self):
        import asyncio
        with self.assertRaises(RuntimeError) as cm:
            asyncio.run(cf_signin._step_follow_return_url({}, None, '@bot', lambda *_: None))
        self.assertIn('回调', str(cm.exception))


class HumanMouseTests(unittest.TestCase):
    """拟人轨迹的纯逻辑：不启浏览器，只验几何与时间是否合理。"""

    def test_path_ends_on_target_with_integer_coords(self):
        rng = random.Random(7)
        points = human_mouse.build_path((100, 100), (300, 220), rng=rng, viewport=(1366, 900))
        self.assertGreaterEqual(len(points), 16)
        for point in points:
            self.assertIsInstance(point['x'], int)
            self.assertIsInstance(point['y'], int)
            self.assertGreater(point['dt'], 0)
        self.assertLessEqual(abs(points[-1]['x'] - 300), 1)
        self.assertLessEqual(abs(points[-1]['y'] - 220), 1)

    def test_path_is_not_a_straight_line(self):
        rng = random.Random(11)
        points = human_mouse.build_path((60, 300), (360, 300), rng=rng, viewport=(1366, 900))
        # 直线的话所有点的 y 都等于 300；有弯度和抖动就一定会有偏离。
        self.assertTrue(any(abs(point['y'] - 300) >= 1 for point in points))

    def test_path_stays_inside_viewport(self):
        rng = random.Random(3)
        points = human_mouse.build_path((-40, 40), (1300, 860), rng=rng, viewport=(1366, 900))
        for point in points:
            self.assertGreaterEqual(point['x'], 1)
            self.assertLessEqual(point['x'], 1364)
            self.assertGreaterEqual(point['y'], 1)
            self.assertLessEqual(point['y'], 898)

    def test_total_duration_is_human_scale(self):
        rng = random.Random(5)
        points = human_mouse.build_path((100, 100), (600, 400), rng=rng, viewport=(1366, 900))
        total = sum(point['dt'] for point in points)
        self.assertGreater(total, 0.3)
        self.assertLess(total, 2.6)

    def test_short_distance_still_emits_one_point(self):
        rng = random.Random(2)
        points = human_mouse.build_path((200, 200), (200.5, 200.5), rng=rng)
        self.assertEqual(len(points), 1)
        self.assertEqual((points[0]['x'], points[0]['y']), (200, 200))

    def test_cursor_keeps_position_across_clicks(self):
        class FakeMouse:
            def __init__(self):
                self.events = []

            async def move(self, x, y):
                self.events.append((x, y))

            async def down(self):
                self.events.append('down')

            async def up(self):
                self.events.append('up')

        class FakePage:
            def __init__(self):
                self.mouse = FakeMouse()

        async def run():
            page = FakePage()
            cursor = human_mouse.Cursor(random.Random(9)).reset()
            await cursor.click(page, 400, 300, viewport=(1366, 900))
            first_end = (cursor.x, cursor.y)
            before = len(page.mouse.events)
            await cursor.click(page, 160, 220, viewport=(1366, 900))
            return page, first_end, before

        page, first_end, before = asyncio.run(run())
        self.assertIn('down', page.mouse.events)
        self.assertIn('up', page.mouse.events)
        # 第二次点击的第一跳必须接着上次的位置走，不能直接落到目标。
        second_start = page.mouse.events[before]
        self.assertNotEqual(second_start, (160, 220))
        self.assertLess(abs(second_start[0] - first_end[0]), 80)
        self.assertLess(abs(second_start[1] - first_end[1]), 80)


class CfDiagTests(unittest.TestCase):
    """诊断：确定性的人话结论 + 可导出的报告。"""

    def _collect(self, facts, expected=None):
        diag = cf_diag.new({'name': '测试站', 'bot': '@bot'})

        class FakePage:
            async def evaluate(self, *_args, **_kwargs):
                return facts

        asyncio.run(cf_diag.collect(FakePage(), diag, expected or {}))
        return diag

    def test_webdriver_flag_is_reported_as_bad(self):
        diag = self._collect({'webdriver': True, 'ua': 'Mozilla/5.0 (X11; Linux)',
                              'platform': 'Linux x86_64', 'plugins': 3})
        levels = [item['level'] for item in diag['notes']]
        self.assertIn('bad', levels)
        self.assertTrue(any('webdriver' in item['text'] for item in diag['notes']))

    def test_ua_platform_mismatch_is_flagged(self):
        diag = self._collect({'ua': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64)',
                              'platform': 'Linux x86_64', 'plugins': 3, 'webdriver': False})
        self.assertTrue(any('系统' in item['text'] and item['level'] == 'bad'
                            for item in diag['notes']))

    def test_interactive_challenge_is_flagged(self):
        diag = self._collect({'ua': 'Mozilla/5.0 (X11; Linux)', 'platform': 'Linux x86_64',
                              'plugins': 3, 'challengeStage': True, 'widgetIframes': 0})
        self.assertTrue(diag['turnstile']['interactive'])
        self.assertTrue(any('交互式' in item['text'] for item in diag['notes']))

    def test_clicks_without_token_reads_like_a_person(self):
        diag = self._collect({'ua': 'Mozilla/5.0 (X11; Linux)', 'platform': 'Linux x86_64',
                              'plugins': 3, 'widgetIframes': 1})
        cf_diag.click(diag, {'x': 300, 'y': 200, 'press_ms': 90}, attempt=1)
        cf_diag.click(diag, {'x': 301, 'y': 201, 'press_ms': 96}, attempt=2)
        cf_diag.analyze(diag)
        self.assertIn('点了 2 次', ' '.join(item['text'] for item in diag['notes']))
        self.assertIn('没通过', diag['line'])
        self.assertTrue(diag['line'])

    def test_clearance_and_token_become_ok_notes(self):
        diag = cf_diag.new({})
        cf_diag.token(diag, 900, True)
        cf_diag.analyze(diag)
        levels = [item['level'] for item in diag['notes']]
        self.assertIn('ok', levels)

    def test_compact_drops_heavy_state_but_keeps_notes(self):
        diag = self._collect({'ua': 'x' * 400, 'platform': 'Linux', 'plugins': 3})
        cf_diag.analyze(diag)
        small = cf_diag.compact(diag)
        self.assertLessEqual(len(small['facts'].get('ua', '')), 160)
        self.assertIn('notes', small)
        self.assertEqual(small.get('states'), [])

    def test_export_zip_contains_report_and_json(self):
        import io
        import zipfile
        diag = self._collect({'ua': 'Mozilla/5.0', 'platform': 'Linux', 'plugins': 3})
        cf_diag.analyze(diag)
        payload = cf_diag.build_zip(diag, {'name': '测试站', 'bot': '@bot'},
                                    [{'t': '10:00:00', 'msg': '开始'}], [], None,
                                    {'最近一次结果': '失败'})
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            names = archive.namelist()
            self.assertIn('诊断报告.md', names)
            self.assertIn('diagnostics.json', names)
            report = archive.read('诊断报告.md').decode('utf-8')
        self.assertIn('一句话结论', report)
        self.assertIn('执行步骤', report)

    def test_evidence_for_ai_is_trimmed(self):
        diag = self._collect({'ua': 'x' * 400, 'platform': 'Linux', 'webdriver': False,
                              'plugins': 3, 'widgetIframes': 1})
        cf_diag.click(diag, {'x': 10, 'y': 20}, attempt=1)
        cf_diag.analyze(diag)
        evidence = cf_diag.evidence(cf_diag.compact(diag), lambda text: str(text)[:120])
        self.assertLessEqual(len(evidence['facts']['ua']), 120)
        self.assertIn('notes', evidence)
        self.assertIn('turnstile', evidence)

class AiControlMouseTests(unittest.TestCase):
    """AI 操控模式：点哪里由 AI 定，但这一下必须还是人手的轨迹，并且记进诊断。"""

    def _page(self, viewport=True):
        page = SimpleNamespace(
            mouse=SimpleNamespace(move=AsyncMock(), down=AsyncMock(), up=AsyncMock(),
                                  click=AsyncMock()),
            wait_for_timeout=AsyncMock(),
            evaluate=AsyncMock(return_value=[]),
        )
        if viewport:
            page.viewport_size = {'width': 1280, 'height': 800}
        return page

    def test_ai_click_goes_through_human_trajectory(self):
        page = self._page()
        diag = cf_diag.new({'name': '测试站', 'bot': '@bot'})
        cf_signin.set_diag(diag)
        snapshot = {'width': 1000, 'height': 800,
                    'items': [{'index': 0, 'kind': 'cf', 'text': '验证', 'x': 0.5, 'y': 0.5}]}
        decisions = [json.dumps({'action': 'click', 'index': 0, 'reason': '先点验证框'})]

        async def fake_ai(_content):
            return decisions.pop(0) if decisions else json.dumps({'action': 'done'})

        try:
            with patch.object(cf_signin, '_ai_scroll_to_cf', AsyncMock(return_value=None)), \
                    patch.object(cf_signin, '_wait_turnstile_widget',
                                 AsyncMock(return_value=True)), \
                    patch.object(cf_signin, '_turnstile_widget_ready',
                                 AsyncMock(return_value=True)), \
                    patch.object(cf_signin, '_ai_snapshot', AsyncMock(return_value=snapshot)), \
                    patch.object(cf_signin, '_ai_screenshot_b64', AsyncMock(return_value='')), \
                    patch.object(cf_signin, '_page_text', AsyncMock(return_value='签到成功')), \
                    patch.object(cf_signin, '_hit_success', Mock(return_value=True)):
                text = asyncio.run(cf_signin._step_ai_control(
                    page, {'name': '测试站'}, 'wait_cf', '', fake_ai,
                    lambda message: None))
        finally:
            cf_signin.set_diag(None)
        self.assertEqual(text, '签到成功')
        page.mouse.down.assert_awaited()
        page.mouse.up.assert_awaited()
        page.mouse.click.assert_not_awaited()
        clicked = diag['clicks'][0]
        self.assertEqual(clicked['source'], 'ai')
        self.assertGreater(int(clicked.get('press_ms') or 0), 0)
        self.assertEqual(clicked['label'], '验证')

    def test_ai_failure_falls_back_to_plain_click(self):
        page = self._page(viewport=False)
        page.mouse.down.side_effect = RuntimeError('boom')
        page.evaluate = AsyncMock(return_value=[])
        diag = cf_diag.new({})
        cf_signin.set_diag(diag)
        decisions = [json.dumps({'action': 'click', 'x': 0.4, 'y': 0.6})]

        async def fake_ai(_content):
            return decisions.pop(0) if decisions else json.dumps({'action': 'done'})

        try:
            with patch.object(cf_signin, '_ai_scroll_to_cf', AsyncMock(return_value=None)), \
                    patch.object(cf_signin, '_wait_turnstile_widget',
                                 AsyncMock(return_value=True)), \
                    patch.object(cf_signin, '_turnstile_widget_ready',
                                 AsyncMock(return_value=True)), \
                    patch.object(cf_signin, '_ai_snapshot', AsyncMock(
                        return_value={'width': 1000, 'height': 800, 'items': []})), \
                    patch.object(cf_signin, '_ai_screenshot_b64', AsyncMock(return_value='')), \
                    patch.object(cf_signin, '_page_text', AsyncMock(return_value='签到成功')), \
                    patch.object(cf_signin, '_hit_success', Mock(return_value=True)):
                asyncio.run(cf_signin._step_ai_control(
                    page, {'name': '测试站'}, 'wait_cf', '', fake_ai, lambda message: None))
        finally:
            cf_signin.set_diag(None)
        page.mouse.click.assert_awaited_once_with(400, 480)
        self.assertTrue(any(item.get('name') == 'ai_click_error'
                            for item in diag['events']))

    def test_portal_button_uses_human_trajectory(self):
        logs = []
        page = SimpleNamespace(
            evaluate=AsyncMock(side_effect=[
                {'labels': ['开始验证'], 'hint': True},
                None,
                {'x': 300, 'y': 400},
            ]),
            mouse=SimpleNamespace(move=AsyncMock(), down=AsyncMock(), up=AsyncMock(),
                                  click=AsyncMock()),
            viewport_size={'width': 1280, 'height': 800},
        )
        diag = cf_diag.new({})
        cf_signin.set_diag(diag)
        try:
            clicked = asyncio.run(cf_signin._click_verify_portal(page, logs.append))
        finally:
            cf_signin.set_diag(None)
        self.assertTrue(clicked)
        page.mouse.down.assert_awaited()
        page.mouse.click.assert_not_awaited()
        self.assertEqual(diag['clicks'][0]['source'], 'portal')


class AiModeDiagTests(unittest.TestCase):
    """AI 模式的说法要和脚本模式区分开，不能把“AI 没点到”说成“没出现控件”。"""

    def test_ai_mode_clicks_without_token_read_like_ai(self):
        diag = cf_diag.new({})
        cf_diag.set_mode(diag, 'ai')
        cf_diag.click(diag, {'x': 300, 'y': 200, 'press_ms': 90}, attempt=1, source='ai')
        cf_diag.analyze(diag)
        texts = ' '.join(item['text'] for item in diag['notes'])
        self.assertIn('AI 自己点了 1 次', texts)
        self.assertTrue(diag['line'].startswith('AI 点了 1 次'))
        self.assertEqual(cf_diag.compact(diag)['mode'], 'ai')
        self.assertEqual(cf_diag.evidence(diag)['mode'], 'ai')

    def test_ai_mode_without_clicks_says_ai_missed_widget(self):
        diag = cf_diag.new({})
        cf_diag.set_mode(diag, 'ai')
        diag['facts'] = {'widgetIframes': 1}
        cf_diag.analyze(diag)
        self.assertIn('AI 没点到', diag['line'])
        self.assertTrue(any('AI 这一轮一次都没点成验证框' in item['text']
                            for item in diag['notes']))

    def test_script_mode_keeps_original_wording(self):
        diag = cf_diag.new({})
        cf_diag.set_mode(diag, 'script')
        cf_diag.click(diag, {'x': 1, 'y': 2}, attempt=1)
        cf_diag.analyze(diag)
        self.assertIn('点了 1 次', diag['line'])
        self.assertNotIn('AI', diag['line'])
