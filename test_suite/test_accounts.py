"""Multi-account regression: real main in a temporary root, fake Telegram factory.
No production data, phone, session, AI, OCR or network is used.
Run: python3 -m unittest discover -s test_suite -p test_accounts.py -v
"""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import httpx
from telethon import errors
from app.account_runtime import AccountError, MAX_ACCOUNTS, use_runtime


class FakeTelegramClient:
    instances = []
    authorized = set()
    simultaneous = 0
    max_simultaneous = 0

    def __init__(self, session, api_id, api_hash, proxy=None, **kwargs):
        self.session = session
        self.api_id, self.api_hash = api_id, api_hash
        self.proxy = proxy
        self.connected = False
        self.handlers = []
        self.codes, self.signins, self.sent = [], [], []
        self.disconnected = asyncio.Event()
        self.need_password = False
        self.logout_calls = 0
        self.__class__.instances.append(self)

    async def connect(self):
        cls = self.__class__
        cls.simultaneous += 1
        cls.max_simultaneous = max(cls.max_simultaneous, cls.simultaneous)
        try:
            await asyncio.sleep(0)
            Path(self.session + '.session').write_bytes(b'NOT A TELEGRAM SESSION')
            self.connected = True
        finally:
            cls.simultaneous -= 1

    async def disconnect(self):
        self.connected = False
        self.disconnected.set()

    async def run_until_disconnected(self):
        await self.disconnected.wait()

    async def is_user_authorized(self):
        return self.session in self.authorized

    async def send_code_request(self, phone):
        await asyncio.sleep(0)
        self.codes.append(phone)
        return SimpleNamespace(phone_code_hash='fake-' + phone)

    async def qr_login(self):
        await asyncio.sleep(0)
        class FakeQr:
            url = 'tg://login?token=fake-offline'
            def __init__(self, client): self.client = client
            async def wait(self, timeout=55):
                await asyncio.sleep(0)
                if self.client.need_password:
                    raise errors.SessionPasswordNeededError(request=None)
                self.client.authorized.add(self.client.session)
                return await self.client.get_me()
        return FakeQr(self)

    async def sign_in(self, phone=None, code=None, password=None):
        await asyncio.sleep(0)
        self.signins.append((phone, code, password))
        if self.need_password and password is None:
            raise errors.SessionPasswordNeededError(request=None)
        self.authorized.add(self.session)
        return await self.get_me()

    async def get_me(self):
        return SimpleNamespace(id=self.instances.index(self) + 1, first_name='Fake', last_name=None,
                               username='', phone='')

    async def get_dialogs(self, limit=200):
        return []

    async def iter_dialogs(self, limit=500):
        for name in ('fake-group',):
            yield SimpleNamespace(id=self.instances.index(self) + 1, name=name, is_group=True,
                                  entity=SimpleNamespace(participants_count=3))

    async def download_profile_photo(self, entity, file):
        Path(file).write_bytes(b'FAKE AVATAR ' + str(self.api_id).encode())

    def add_event_handler(self, callback, event):
        self.handlers.append(callback)

    async def get_entity(self, peer):
        return peer

    async def send_message(self, entity, text, **kwargs):
        await asyncio.sleep(0)
        self.sent.append((entity, text))
        return SimpleNamespace(id=len(self.sent) + 100, out=True)

    async def get_messages(self, entity, limit=10):
        return []

    async def delete_messages(self, entity, ids):
        return None

    async def log_out(self):
        self.logout_calls += 1
        self.authorized.discard(self.session)
        Path(self.session + '.session').unlink(missing_ok=True)
        return True


class AccountsTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='persona-accounts-')
        self.base = Path(self.temp.name)
        (self.base / 'data').mkdir(mode=0o700)
        FakeTelegramClient.instances = []
        FakeTelegramClient.authorized = set()
        FakeTelegramClient.simultaneous = FakeTelegramClient.max_simultaneous = 0
        self.guards = [patch.object(socket.socket, 'connect', side_effect=AssertionError('NO NETWORK')),
                       patch.object(socket, 'create_connection', side_effect=AssertionError('NO NETWORK')),
                       patch.object(urllib.request, 'urlopen', side_effect=AssertionError('NO NETWORK')),
                       patch.dict(os.environ, {'PANEL_PASSWORD': 'offline-panel-test', 'TRUSTED_PROXIES': ''}),
                       patch.dict(sys.modules, {'updater': SimpleNamespace(current_version=lambda: 'test', snapshot=Mock(return_value={'ok': True}),
                            fetch_latest=Mock(), start_update=Mock(return_value={'ok': True}),
                            list_backups=Mock(return_value={'backups': []}), cleanup_backups=Mock(return_value={'ok': True}))})]
        for guard in self.guards:
            guard.start()
        self.main = self.load_main()
        self.token = self.main.create_session('offline', 'test')
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.main.app), base_url='http://offline',
                                     cookies={'panel_token': self.token})

    def load_main(self):
        # Import a physical temporary copy: main's BASE/DATA are never real paths.
        destination = self.base / 'main.py'
        shutil.copyfile(ROOT / 'main.py', destination)
        shutil.copyfile(ROOT / 'knowledge.md', self.base / 'knowledge.md')
        spec = importlib.util.spec_from_file_location('persona_offline_main', destination)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        # Explicit public factory injection; any accidental real network is blocked.
        module.TelegramClient = FakeTelegramClient
        module._call_ai = AsyncMock(side_effect=AssertionError('NO AI'))
        module.recognize_image_text = AsyncMock(side_effect=AssertionError('NO CHALLENGE'))
        return module

    async def asyncTearDown(self):
        await self.http.aclose()
        if not self.main.account_registry.shutting_down:
            await self.main.account_registry.shutdown()
        for guard in reversed(self.guards):
            guard.stop()
        self.temp.cleanup()

    def rt(self, aid='default'):
        return self.main.account_registry.select(aid)

    async def req(self, method, path, aid=None, **kwargs):
        headers = kwargs.pop('headers', {})
        if aid is not None:
            headers['X-Account-ID'] = aid
        return await self.http.request(method, path, headers=headers, **kwargs)

    async def create(self, label='second'):
        response = await self.req('POST', '/api/accounts', json={'label': label})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['id']

    async def login(self, aid, api_id=123, phone='00000000001', code='00001'):
        self.assertEqual((await self.req('POST', '/api/tg/init', aid, json={'api_id': api_id, 'api_hash': 'offline-fake-hash'})).status_code, 200)
        self.assertEqual((await self.req('POST', '/api/tg/send_code', aid, json={'phone': phone})).status_code, 200)
        self.assertEqual((await self.req('POST', '/api/tg/verify_code', aid, json={'code': code})).status_code, 200)

    async def auto(self, aid, text='hello', **changes):
        body = dict(type='custom', name='offline task', target='@fake', chain_retry=1,
                    custom_steps=json.dumps([{'t': 'send', 'to': 'target', 'text': text}, {'t': 'wait', 'ms': 0}]))
        body.update(changes)
        response = await self.req('POST', '/api/autos', aid, json=body)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()['id']

    async def test_ai_bulk_plan_and_undo_belong_to_the_account_that_created_them(self):
        other = await self.create()
        aid = await self.auto('default', name='Account A')
        self.assertEqual(await self.auto(other, name='Account B'), aid)

        def name(account):
            return self.rt(account).db.execute('SELECT name FROM automations WHERE id=?', (aid,)).fetchone()[0]

        changes = [{'task_id': aid, 'fields': {'name': 'AI renamed A'}}]
        with patch.object(self.main, '_ai_control_call', AsyncMock(return_value=({'changes': changes}, []))):
            preview = await self.req('POST', '/api/ai/bulk-preview', 'default', json={'text': 'Rename A'})
        self.assertEqual(preview.status_code, 200, preview.text)
        plan = preview.json()
        self.assertEqual(plan['account_id'], 'default')
        body = dict(changes=plan['changes'], account_id=plan['account_id'], confirm=True)
        bounced = await self.req('POST', '/api/ai/bulk-apply', other, json=body, headers={'X-Background-Job': '1'})
        self.assertEqual(bounced.status_code, 409, bounced.text)
        self.assertEqual((name('default'), name(other)), ('Account A', 'Account B'))

        applied = await self.req('POST', '/api/ai/bulk-apply', 'default', json=body)
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(name('default'), 'AI renamed A')
        undo = {'token': applied.json()['undo_token']}
        self.assertTrue(undo['token'])
        rejected = await self.req('POST', '/api/ai/bulk-undo', other, json=undo)
        self.assertEqual(rejected.status_code, 410, rejected.text)
        self.assertEqual(name(other), 'Account B')
        restored = await self.req('POST', '/api/ai/bulk-undo', 'default', json=undo)
        self.assertEqual(restored.json()['restored'], [aid])
        self.assertEqual((name('default'), name(other)), ('Account A', 'Account B'))

    async def test_signin_replies_read_only_the_selected_accounts_bot_messages(self):
        other = await self.create()
        path = '/api/autos/signin-replies'
        params = {'bot': 'sample_bot'}
        self.assertEqual((await self.req('GET', path, params=params)).status_code, 409)
        bot = SimpleNamespace(id=101, bot=True)
        button = SimpleNamespace(text='签到', url='https://example.invalid/secret', data=b'not-exported')
        markup = SimpleNamespace(rows=[SimpleNamespace(buttons=[button])])

        def ready(account, rows):
            runtime = self.rt(account)
            client = FakeTelegramClient(str(runtime.directory / 'tg'), 1, 'offline-fixture')
            client.get_entity = AsyncMock(return_value=bot)
            client.get_messages = AsyncMock(return_value=rows)
            runtime.client = client
            runtime.tg_state['phase'] = 'ready'
            return client

        first = ready('default', [
            SimpleNamespace(sender_id=101, out=False, raw_text='当前账号的回复', reply_markup=markup),
            SimpleNamespace(sender_id=101, out=True, raw_text='自己发出的消息'),
            SimpleNamespace(sender_id=999, out=False, raw_text='其他发送者的消息'),
        ])
        second = ready(other, [SimpleNamespace(sender_id=101, out=False, raw_text='另一个账号的回复')])

        a = await self.req('GET', path, 'default', params=params)
        self.assertEqual(a.status_code, 200, a.text)
        self.assertEqual(a.headers['cache-control'], 'no-store')
        self.assertEqual(a.json(), {'target': '@sample_bot', 'messages': [{'text': '当前账号的回复', 'buttons': ['签到']}]})
        b = await self.req('GET', path, other, params=params)
        self.assertEqual(b.json()['messages'], [{'text': '另一个账号的回复', 'buttons': []}])
        first.get_messages.assert_awaited_once_with(bot, limit=12)
        second.get_messages.assert_awaited_once_with(bot, limit=12)
        self.assertEqual(first.sent + second.sent, [])

        first.get_entity.return_value = SimpleNamespace(id=102, bot=False)
        self.assertEqual((await self.req('GET', path, 'default', params=params)).status_code, 400)
        self.assertEqual(first.get_messages.await_count, 1)

    async def test_profiles_contract_and_permissions(self):
        aid = await self.create('  新账号  ')
        self.assertRegex(aid, r'^[0-9a-f]{32}$')
        result = (await self.req('GET', '/api/accounts')).json()
        self.assertEqual(result['default_id'], 'default')
        profile = next(x for x in result['accounts'] if x['id'] == aid)
        self.assertEqual(profile['label'], '新账号')
        self.assertEqual(profile['phase'], 'idle')
        self.assertFalse(profile['logged_in'])
        self.assertEqual(FakeTelegramClient.instances, [])
        directory = self.base / 'data' / 'accounts' / aid
        self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.assertEqual((directory / 'config.db').stat().st_mode & 0o777, 0o600)
        self.assertEqual((await self.req('PUT', '/api/accounts/' + aid, json={'label': 'renamed'})).status_code, 200)
        self.assertEqual(self.rt(aid).label, 'renamed')

    async def test_default_account_can_be_hidden_after_other_profile_exists(self):
        # The legacy root account must not be physically deleted, but can be
        # detached and hidden once another profile exists.
        self.assertEqual((await self.req('POST', '/api/accounts/default/detach')).status_code, 400)
        aid = await self.create('keep')
        session = Path(str(self.rt().session_path) + '.session')
        session.write_text('offline session')
        response = await self.req('POST', '/api/accounts/default/detach')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['hidden'])
        self.assertFalse(session.exists())
        accounts = (await self.req('GET', '/api/accounts')).json()
        self.assertEqual([x['id'] for x in accounts['accounts']], [aid])
        self.assertEqual(accounts['default_id'], aid)
        self.assertEqual(self.main.get_setting('default_account_hidden'), '1')
        self.assertEqual((await self.req('DELETE', '/api/accounts/' + aid)).status_code, 200)
        # Never leave an empty account list: the hidden root returns only when
        # every other profile has been removed.
        accounts = (await self.req('GET', '/api/accounts')).json()
        self.assertEqual([x['id'] for x in accounts['accounts']], ['default'])
        self.assertEqual(accounts['default_id'], 'default')

    async def test_selector_rejects_invalid_unknown_after_root_auth(self):
        for aid, status in [('../default', 400), ('', 400), ('DEFAULT', 400), ('f'*32, 404)]:
            response = await self.req('GET', '/api/state', aid)
            self.assertEqual(response.status_code, status, response.text)
        self.http.cookies.clear()
        self.assertEqual((await self.req('GET', '/api/state', '../bad')).status_code, 401)
        self.assertEqual((await self.req('GET', '/api/accounts')).status_code, 401)

    async def test_knowledge_routes_are_authenticated_and_account_isolated(self):
        aid = await self.create()
        self.assertIsNot(self.rt().knowledge_lock, self.rt(aid).knowledge_lock)
        for owner, content in [('default', '# 根账号知识'), (aid, '# 第二账号知识')]:
            response = await self.req('PUT', '/api/ai/flock/knowledge', owner, json={'content': content})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual((await self.req('GET', '/api/ai/flock/knowledge', owner)).json()['content'], content)
            exported = await self.req('GET', '/api/ai/flock/knowledge/export', owner)
            self.assertEqual(exported.text, content)
            self.assertIn('knowledge.md', exported.headers['content-disposition'])
            self.assertEqual(self.rt(owner).knowledge_file.stat().st_mode & 0o777, 0o600)
        response = await self.req('POST', '/api/ai/flock/knowledge/import', aid, content='# 导入知识'.encode())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((await self.req('GET', '/api/ai/flock/knowledge', 'default')).json()['content'], '# 根账号知识')
        self.assertEqual((await self.req('POST', '/api/ai/flock/knowledge/import', aid, content=b'\xff')).status_code, 400)
        self.http.cookies.clear()
        for method, route in [('GET', ''), ('PUT', ''), ('POST', '/import'), ('GET', '/export'), ('POST', '/upload-now')]:
            self.assertEqual((await self.req(method, '/api/ai/flock/knowledge' + route, aid, json={'content': 'x'})).status_code, 401)

    async def test_study_routes_are_authenticated_and_account_isolated(self):
        aid = await self.create()
        for owner, content in [('default', '# 根账号群氛围'), (aid, '# 第二账号群知识')]:
            response = await self.req('PUT', '/api/ai/flock/study', owner, json={'content': content})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual((await self.req('GET', '/api/ai/flock/study', owner)).json()['content'], content)
            exported = await self.req('GET', '/api/ai/flock/study/export', owner)
            self.assertEqual(exported.text, content)
            self.assertIn('study.md', exported.headers['content-disposition'])
            self.assertEqual(self.rt(owner).study_file.stat().st_mode & 0o777, 0o600)
        response = await self.req('POST', '/api/ai/flock/study/import', aid, content='# 导入群知识'.encode())
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((await self.req('GET', '/api/ai/flock/study', 'default')).json()['content'], '# 根账号群氛围')
        self.http.cookies.clear()
        for method, route in [('GET', ''), ('PUT', ''), ('POST', '/import'), ('GET', '/export')]:
            self.assertEqual((await self.req(method, '/api/ai/flock/study' + route, aid, json={'content': 'x'})).status_code, 401)

    async def test_owner_settings_memory_and_traces_are_account_scoped(self):
        aid = await self.create()
        root_settings = {'flock_correction_enabled': 1, 'flock_correction_keywords': '改正',
                         'flock_owner_pause_enabled': 1, 'flock_daily_total_tokens': 1234,
                         'flock_summary_unlimited': 1}
        response = await self.req('PUT', '/api/ai/flock/owner-settings', 'default', json=root_settings)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual((await self.req('GET', '/api/ai/flock/owner-settings', aid)).json()['settings']['flock_correction_enabled'], '0')
        self.assertEqual((await self.req('GET', '/api/ai/flock/owner-settings', aid)).json()['settings']['flock_summary_unlimited'], '0')
        self.assertEqual((await self.req('GET', '/api/ai/flock/owner-settings', 'default')).json()['settings']['flock_summary_unlimited'], '1')
        self.assertEqual((await self.req('PUT', '/api/ai/flock/owner-settings', 'default', json={'flock_owner_pause_minutes': 5})).status_code, 200)
        self.assertEqual((await self.req('GET', '/api/ai/flock/owner-settings', 'default')).json()['settings']['flock_summary_unlimited'], '1')
        self.assertEqual((await self.req('PUT', '/api/ai/flock/owner-settings', 'default', json={'flock_summary_unlimited': 2})).status_code, 422)
        self.assertEqual((await self.req('PUT', '/api/ai/flock/owner-settings', 'default', json={'flock_summary_unlimited': 0})).status_code, 200)
        self.assertEqual((await self.req('GET', '/api/ai/flock/owner-settings', 'default')).json()['settings']['flock_summary_unlimited'], '0')
        for owner, content in [('default', '根账号记忆'), (aid, '小号记忆')]:
            self.assertEqual((await self.req('PUT', '/api/ai/flock/study', owner, json={'content': content})).status_code, 200)
            listed = (await self.req('GET', '/api/ai/flock/memory?file=study', owner)).json()
            self.assertEqual(listed['items'][0]['body'], content)
        self.rt().db.execute("INSERT INTO ai_flock_traces VALUES(77,?)", ('{"references":{"study":"private"}}',))
        self.rt().db.commit()
        self.assertEqual((await self.req('GET', '/api/ai/flock/traces/77', aid)).status_code, 404)
        self.assertEqual((await self.req('GET', '/api/ai/flock/traces/77', 'default')).status_code, 200)
        self.http.cookies.clear()
        for route in ('/api/ai/flock/owner-settings', '/api/ai/flock/memory', '/api/ai/flock/traces/77'):
            self.assertEqual((await self.req('GET', route, aid)).status_code, 401)

    async def test_manual_flock_test_route_is_authenticated_and_account_scoped(self):
        aid = await self.create()
        provider = await self.req('POST', '/api/ai/providers', 'default', json={
            'note': '测试', 'base': 'https://example.invalid/v1', 'key': 'offline-test-key', 'model': 'm'})
        provider_id = provider.json()['provider']['id']
        for owner, group in [('default', '-1001'), (aid, '-1002')]:
            await self.req('POST', '/api/groups', owner, json={'chat_id': group, 'name': '测试群'})
            created = await self.req('POST', '/api/ai/flock/jobs', owner, json={
                'name': '测试', 'enabled': 0, 'groups': group, 'prompt': '口语', 'provider_ids': provider_id})
            self.assertEqual(created.status_code, 200, created.text)
            self.assertEqual(created.json()['id'], 1)
            self.rt(owner).client = SimpleNamespace(get_messages=AsyncMock(return_value=[]),
                send_message=AsyncMock(return_value=SimpleNamespace(id=300, chat_id=int(group))),
                disconnect=AsyncMock())
            self.rt(owner).tg_state.update(phase='ready')
        self.main._call_ai_any = AsyncMock(return_value='这是模型生成的问候')
        route = '/api/ai/flock/jobs/1/test'
        for body in ({'chat_id': '-1001', 'text': '测试'}, {'chat_id': '@someone', 'text': '测试'},
                     {'chat_id': '-1002', 'text': ' '}, {'chat_id': '-1002', 'text': 'x' * 2001}):
            response = await self.req('POST', route, aid, json=body)
            self.assertIn(response.status_code, (400, 422), response.text)
        self.main._call_ai_any.assert_not_awaited()
        response = await self.req('POST', route, aid, json={'chat_id': '-1002', 'text': '打个招呼'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()['queued'])
        await self.rt(aid).ai_flock_tests['1']['_task']
        status = await self.req('GET', '/api/ai/flock/jobs/1/test-status', aid)
        self.assertTrue(status.json()['sent'])
        self.assertFalse((await self.req('GET', '/api/ai/flock/jobs/1/test-status', 'default')).json()['running'])
        self.rt(aid).client.send_message.assert_awaited_once_with(-1002, '这是模型生成的问候', parse_mode=None)
        self.rt().client.send_message.assert_not_awaited()
        self.http.cookies.clear()
        self.assertEqual((await self.req('POST', route, 'default', json={'chat_id': '-1001', 'text': '打招呼'})).status_code, 401)

    async def test_delete_shared_ai_provider_cleans_references_in_every_account(self):
        aid = await self.create()
        provider = await self.req('POST', '/api/ai/providers', 'default', json={
            'note': '待删除', 'base': 'https://example.invalid/v1', 'key': 'offline-test-key', 'model': 'm'})
        provider_id = provider.json()['provider']['id']
        for owner, group in [('default', '-1001'), (aid, '-1002')]:
            await self.req('POST', '/api/groups', owner, json={'chat_id': group, 'name': '测试群'})
            created = await self.req('POST', '/api/ai/flock/jobs', owner, json={
                'name': '引用任务', 'enabled': 1, 'groups': group, 'prompt': '聊天', 'provider_ids': provider_id})
            self.assertEqual(created.status_code, 200, created.text)
        deleted = await self.req('DELETE', '/api/ai/providers/' + provider_id, aid)
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(deleted.json()['affected_references'], 2)
        for owner in ('default', aid):
            row = self.rt(owner).db.execute('SELECT provider_ids,enabled FROM ai_flock_jobs').fetchone()
            self.assertEqual(tuple(row), ('', 0))
        self.assertEqual((await self.req('GET', '/api/ai/providers', 'default')).json()['providers'], [])

    async def test_parallel_clients_login_codes_and_two_factor(self):
        aid = await self.create()
        await asyncio.gather(self.login('default', 123, '00000000001', '00001'),
                             self.login(aid, 123, '00000000002', '00002'))
        first, second = self.rt(), self.rt(aid)
        self.assertIsNot(first.client, second.client)
        self.assertEqual(first.client.signins, [('00000000001', '00001', None)])
        self.assertEqual(second.client.signins, [('00000000002', '00002', None)])
        self.assertNotEqual(first.client.session, second.client.session)
        self.assertGreaterEqual(FakeTelegramClient.max_simultaneous, 2)
        self.assertEqual(len(first.client.handlers), 7)
        self.assertEqual(len(second.client.handlers), 7)
        self.assertTrue(first.watcher_task is not second.watcher_task)
        self.assertTrue(first.health_task is not second.health_task)
        self.assertEqual((Path(second.session_path + '.session')).stat().st_mode & 0o777, 0o600)
        self.assertEqual(second.avatar_file.stat().st_mode & 0o777, 0o600)
        # A separate new profile can enter 2FA without changing either ready client.
        third = await self.create('2fa')
        await self.req('POST', '/api/tg/init', third, json={'api_id': 123, 'api_hash': 'offline-fake-hash'})
        self.rt(third).client.need_password = True
        await self.req('POST', '/api/tg/send_code', third, json={'phone': '00000000003'})
        result = await self.req('POST', '/api/tg/verify_code', third, json={'code': '00003'})
        self.assertTrue(result.json()['need_password'])
        self.assertEqual((await self.req('POST', '/api/tg/verify_password', third, json={'password': 'offline-2fa'})).status_code, 200)
        self.assertEqual(first.tg_state['phase'], 'ready')
        self.assertEqual(second.tg_state['phase'], 'ready')

    async def test_tasks_logs_rules_groups_and_pause_isolated(self):
        aid = await self.create()
        await asyncio.gather(self.login('default', 123), self.login(aid, 123, '00000000002'))
        one, two = await self.auto('default', 'one'), await self.auto(aid, 'two')
        self.assertEqual((one, two), (1, 1))  # same DB IDs must not share runtime locks
        for selected, word in [('default', 'first'), (aid, 'second')]:
            await self.req('POST', '/api/groups', selected, json={'chat_id': word, 'name': word})
            response = await self.req('POST', '/api/rules', selected, json={'keywords': word, 'action': 'reply', 'value': word})
            self.assertEqual(response.status_code, 200, response.text)
            with use_runtime(self.rt(selected)):
                watched, rules = self.main.cache_snapshot()
                self.assertEqual(watched, {word})
                self.assertEqual(rules[0]['keywords'], word)
        responses = await asyncio.gather(self.req('POST', '/api/autos/1/run', 'default'), self.req('POST', '/api/autos/1/run', aid))
        self.assertTrue(all(x.status_code == 200 for x in responses))
        tasks = [task for runtime in (self.rt(), self.rt(aid)) for task in runtime.auto_tasks.values() if task]
        await asyncio.gather(*tasks)
        self.assertEqual(self.rt().client.sent, [('@fake', 'one')])
        self.assertEqual(self.rt(aid).client.sent, [('@fake', 'two')])
        first_logs = (await self.req('GET', '/api/logs', 'default')).json()['hits']
        second_logs = (await self.req('GET', '/api/logs', aid)).json()['hits']
        self.assertEqual((len(first_logs),len(second_logs)),(1,1))
        self.assertNotIn('one',json.dumps(first_logs));self.assertNotIn('two',json.dumps(second_logs))
        await self.req('POST', '/api/toggle', aid, json={'paused': True})
        self.assertTrue(self.rt(aid).running['paused'])
        self.assertFalse(self.rt().running['paused'])
        await self.req('POST', '/api/logs/clear', aid, json={})
        self.assertTrue((await self.req('GET', '/api/logs', 'default')).json()['hits'])
        self.assertFalse((await self.req('GET', '/api/logs', aid)).json()['hits'])

    async def test_emby_notify_force_bypasses_global_switches(self):
        with use_runtime(self.rt()):
            self.main.set_setting("notify_on_success", "0")
            self.main.set_setting("notify_on_fail", "0")
        with patch.object(self.main, "send_notify") as send:
            self.main._emby_ka_notify("success", "观看保活 · 略略略", "观看完成")
            self.main._emby_ka_notify("fail", "观看保活 · 略略略", "文件不可播")
        self.assertEqual(send.call_count, 2)

    async def test_emby_runs_are_visible_in_logs_tab(self):
        db = self.rt().db
        db.execute("INSERT INTO emby_accounts(name,base_url,username,password) "
                   "VALUES('略略略','https://emby.example.com','u','p')")
        aid = db.execute("SELECT id FROM emby_accounts ORDER BY id DESC LIMIT 1").fetchone()["id"]
        db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
                   "VALUES(?,?,?,?,?,?,?,?)",
                   (aid, 1, "观看完成（390s，39 条心跳，拉流 400.0MB）", "小黄人与大怪兽", 390,
                    419430400, json.dumps([{"name": "开始观看", "ok": True}], ensure_ascii=False), 1795705944))
        db.commit()
        payload = (await self.req('GET', '/api/logs?kind=emby')).json()
        self.assertEqual(len(payload["hits"]), 1)
        hit = payload["hits"][0]
        self.assertEqual(hit["action"], "emby")
        self.assertEqual(hit["grp_name"], "略略略")
        self.assertEqual(hit["detail"]["item"], "小黄人与大怪兽")
        self.assertTrue(hit["detail"]["steps"])
        self.assertEqual((await self.req('GET', '/api/logs?kind=emby&q=怪兽')).json()["hits"][0]["id"], hit["id"])
        self.assertEqual((await self.req('GET', '/api/logs')).json()["counts"]["emby"], 1)
        self.assertEqual((await self.req('POST', '/api/logs/clear', json={})).json()["deleted"], 1)
        self.assertFalse((await self.req('GET', '/api/logs?kind=emby')).json()["hits"])

    async def test_logs_pagination_export_and_ai_usage_are_account_scoped(self):
        aid = await self.create()
        with use_runtime(self.rt(aid)):
            for i in range(3):
                self.main.add_hit('signin', True, chat_id='@x', content='hit-'+str(i), detail={'task': 't'})
            self.main._record_ai_usage('0123456789abcdef', {'prompt_tokens': 5, 'completion_tokens': 2}, 'ai_flock')
        page = (await self.req('GET', '/api/logs?n=2', aid)).json()
        self.assertEqual((len(page['hits']), page['has_more']), (2, True))
        older = (await self.req('GET', '/api/logs?n=2&before=' + str(page['hits'][-1]['id']), aid)).json()
        self.assertEqual((len(older['hits']), older['has_more']), (1, False))
        exported = await self.req('GET', '/api/logs/export?kind=signin', aid)
        self.assertEqual(exported.status_code, 200)
        self.assertIn('text/csv', exported.headers['content-type'])
        self.assertIn('hit-0', exported.text)
        usage = (await self.req('GET', '/api/ai/usage?days=14', aid)).json()
        self.assertEqual(usage['features'][0]['input_tokens'], 5)
        empty = (await self.req('GET', '/api/ai/usage?days=14', 'default')).json()
        self.assertEqual(empty['features'], [])

    async def test_logs_group_register_actions_into_grab(self):
        aid = await self.create()
        acts = ('scheduled_register', 'link_register', 'button_register', 'code_register', 'cc_register', 'grabcodes')
        with use_runtime(self.rt(aid)):
            for act in acts:
                self.main.add_hit(act, True, chat_id='@x', content='hit-' + act)
            self.main.add_hit('signin', True, chat_id='@x', content='hit-signin')
        page = (await self.req('GET', '/api/logs?kind=grab', aid)).json()
        self.assertEqual({h['action'] for h in page['hits']}, set(acts))
        self.assertEqual(page['counts']['grab'], 6)
        self.assertEqual(page['counts']['signin'], 1)
        self.assertNotIn('scheduled_register', page['counts'])
        legacy = (await self.req('GET', '/api/logs?kind=scheduled_register', aid)).json()
        self.assertEqual({h['action'] for h in legacy['hits']}, set(acts))
        exported = await self.req('GET', '/api/logs/export?kind=grab', aid)
        self.assertIn('hit-grabcodes', exported.text)

    async def test_learning_status_is_account_local(self):
        aid=await self.create()
        with use_runtime(self.rt()):
            self.main.set_setting('flock_learning_last_status','error');self.main.set_setting('flock_learning_last_error','default-error')
        with use_runtime(self.rt(aid)):
            self.main.set_setting('flock_learning_last_status','success');self.main.set_setting('flock_learning_last_error','')
        first=(await self.req('GET','/api/ai/flock/skill','default')).json();second=(await self.req('GET','/api/ai/flock/skill',aid)).json()
        self.assertEqual((first['learning_state'],first['flock_learning_last_error']),('error','default-error'));self.assertEqual((second['learning_state'],second['flock_learning_last_error']),('disabled',''))

    async def test_event_callbacks_bind_explicit_owner(self):
        aid = await self.create()
        first, second = self.rt(), self.rt(aid)
        first.client, second.client = object(), object()
        seen = []
        async def event_callback(event):
            await asyncio.sleep(0)
            seen.append((self.main.get_current_account_id(), self.main.get_account_db()))
            self.main.add_hit('reply', True, content=event)
        callback_a = first.bind_event(event_callback, first.client)
        callback_b = second.bind_event(event_callback, second.client)
        # Dispatch A's callback while B is selected and vice versa.
        with use_runtime(second):
            task_a = asyncio.create_task(callback_a('first'))
        with use_runtime(first):
            task_b = asyncio.create_task(callback_b('second'))
        await asyncio.gather(task_a, task_b)
        self.assertEqual({aid for aid, _ in seen}, {'default', aid})
        self.assertEqual(first.db.execute('SELECT content FROM hits').fetchone()[0], 'first')
        self.assertEqual(second.db.execute('SELECT content FROM hits').fetchone()[0], 'second')
        first.client = None
        await callback_a('stale')
        self.assertEqual(first.db.execute('SELECT COUNT(*) FROM hits').fetchone()[0], 1)
        second.client = None

    async def test_logout_cancels_owned_work_not_other_account(self):
        aid = await self.create()
        await asyncio.gather(self.login('default'), self.login(aid, 123, '00000000002'))
        other_client = self.rt().client
        deleted_client = self.rt(aid).client
        owned = self.rt(aid).spawn(asyncio.Event().wait())
        other = self.rt().spawn(asyncio.Event().wait())
        await asyncio.sleep(0)
        self.assertEqual((await self.req('POST', '/api/tg/logout', aid)).status_code, 200)
        self.assertTrue(owned.cancelled())
        self.assertFalse(other.done())
        self.assertEqual(deleted_client.logout_calls, 1)
        self.assertIs(self.rt().client, other_client)
        self.assertTrue(other_client.connected)
        self.assertEqual(self.rt(aid).tg_phone, '')
        self.assertEqual(self.rt(aid).tg_state['phase'], 'idle')
        self.assertTrue(self.main.session_ok(self.token))

    async def test_global_settings_and_panel_sessions_always_root(self):
        aid = await self.create()
        response = await self.req('POST', '/api/settings', aid, json={'api_id': '45678', 'api_hash': 'fake-private',
                       'avatar': 'fake-avatar', 'cooldown': '77', 'ai_model': 'fake-model', 'notify_on_fail': '0'})
        self.assertEqual(response.status_code, 200)
        root, profile = self.rt().db, self.rt(aid).db
        self.assertEqual(root.execute("SELECT value FROM settings WHERE key='api_id'").fetchone()[0], '45678')
        self.assertEqual(root.execute("SELECT value FROM settings WHERE key='api_hash'").fetchone()[0], 'fake-private')
        self.assertIsNone(profile.execute("SELECT value FROM settings WHERE key='api_id'").fetchone())
        self.assertEqual(root.execute("SELECT value FROM settings WHERE key='ai_model'").fetchone()[0], 'fake-model')
        self.assertIsNone(profile.execute("SELECT value FROM settings WHERE key='ai_model'").fetchone())
        self.assertIsNone(profile.execute("SELECT value FROM settings WHERE key='panel_pw_hash'").fetchone())
        self.assertEqual(profile.execute('SELECT COUNT(*) FROM panel_sessions').fetchone()[0], 0)
        with use_runtime(self.rt(aid)):
            self.assertTrue(self.main.verify_password('offline-panel-test'))
            token = self.main.create_session('second', 'second')
            self.assertTrue(self.main.session_ok(token))
        sessions = await self.req('GET', '/api/panel/sessions', '../invalid')
        self.assertEqual(sessions.status_code, 200)
        self.assertEqual(sessions.json()['count'], 2)
        self.assertEqual((await self.req('GET', '/api/state', aid)).json()['sessions'], 2)
        self.assertEqual((await self.req('GET', '/api/version', '../invalid')).status_code, 200)
        self.assertEqual((await self.req('GET', '/api/backups', aid)).status_code, 200)
        self.assertEqual((await self.req('POST', '/api/update', aid, json={})).status_code, 200)
        response = await self.req('POST', '/api/panel/password', aid,
                                  json={'old': 'offline-panel-test', 'password': 'offline-new-password'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(self.main.verify_password('offline-new-password'))
        self.assertFalse(self.main.session_ok(token))
        self.assertIsNone(profile.execute("SELECT value FROM settings WHERE key='panel_pw_hash'").fetchone())

    async def test_default_legacy_migration_and_restart_persistence(self):
        # Seed a legacy root after closing the initial temporary application.
        await self.http.aclose()
        await self.main.account_registry.shutdown()
        root_path = self.base / 'data' / 'config.db'
        with sqlite3.connect(root_path) as db:
            db.execute("INSERT INTO watched_groups VALUES ('old', 'legacy group', 1)")
            db.execute("INSERT INTO rules(keywords,value,created_at) VALUES ('old', 'legacy value', 1)")
            db.execute("INSERT INTO settings(key,value) VALUES ('api_id','123')")
            db.execute("INSERT INTO settings(key,value) VALUES ('api_hash','offline-fake-hash')")
            stored_hash = db.execute("SELECT value FROM settings WHERE key='panel_pw_hash'").fetchone()[0]
        legacy_session = self.base / 'data' / 'tg.session'
        legacy_session.write_bytes(b'LEGACY FAKE SESSION')
        FakeTelegramClient.authorized.add(str(legacy_session.with_suffix('')))
        self.main = self.load_main()
        self.token = self.main.create_session('offline', 'test')
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.main.app), base_url='http://offline', cookies={'panel_token': self.token})
        aid = await self.create('persistent')
        task_id = await self.auto(aid, 'persisted')
        with use_runtime(self.rt(aid)):
            self.main.set_setting('api_id', '123')
            self.main.set_setting('api_hash', 'offline-fake-hash')
            self.main.add_hit('custom', True, content='persistent-log')
            self.main.get_account_db().execute("UPDATE automations SET next_run_at=9876543210,last_status='running' WHERE id=?", (task_id,))
            self.main.get_account_db().commit()
        (self.rt(aid).directory / 'tg.session').write_bytes(b'SECOND FAKE SESSION')
        FakeTelegramClient.authorized.add(self.rt(aid).session_path)
        # A third profile has credentials but no session: startup must not connect.
        no_session = await self.create('no session')
        with use_runtime(self.rt(no_session)):
            self.main.set_setting('api_id', '123')
            self.main.set_setting('api_hash', 'offline-fake-hash')
        await self.http.aclose()
        await self.main.account_registry.shutdown()
        self.main = self.load_main()
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.main.app), base_url='http://offline', cookies={'panel_token': self.token})
        self.assertEqual(self.rt().db.execute("SELECT value FROM settings WHERE key='panel_pw_hash'").fetchone()[0], stored_hash)
        self.assertEqual(self.rt().db.execute('SELECT value FROM rules').fetchone()[0], 'legacy value')
        row = self.rt(aid).db.execute('SELECT * FROM automations').fetchone()
        self.assertEqual(row['last_status'], 'interrupted')
        self.assertEqual(row['next_run_at'], 9876543210)
        self.assertIn('persisted', row['custom_steps'])
        self.assertEqual(self.rt(aid).label, 'persistent')
        self.assertEqual(self.rt(aid).db.execute('SELECT content FROM hits').fetchone()[0], 'persistent-log')
        async with self.main.lifespan(self.main.app):
            self.assertEqual(self.rt().tg_state['phase'], 'ready')
            self.assertEqual(self.rt(aid).tg_state['phase'], 'ready')
            self.assertIsNone(self.rt(no_session).client)
            self.assertEqual(self.rt(no_session).tg_state['phase'], 'error')
            self.assertIn('未找到登录会话', self.rt(no_session).tg_state['err'])
            self.assertNotEqual(self.rt().client.session, self.rt(aid).client.session)
        self.assertTrue(all(runtime.closed for runtime in self.main.account_registry.accounts.values()))

    async def test_delete_waits_request_and_cancels_executing_task(self):
        aid = await self.create()
        await self.login(aid)
        task_id = await self.auto(aid)
        runtime = self.rt(aid)
        started, hold = asyncio.Event(), asyncio.Event()
        async def long_task(row, trigger_context=None):
            started.set()
            await hold.wait()
        self.main.run_custom = long_task
        with use_runtime(runtime):
            self.assertTrue(self.main._queue_auto(task_id, manual=True))
            task = runtime.auto_tasks[task_id]
            self.assertEqual(self.main.get_running_task_ids(), frozenset({task_id}))
        await started.wait()
        root = self.rt().db
        async with runtime.request_lease():
            deleting = asyncio.create_task(self.main.account_registry.delete(aid))
            await asyncio.sleep(0)
            self.assertFalse(deleting.done())
            with self.assertRaises(AccountError) as error:
                self.main.account_registry.select(aid)
            self.assertEqual(error.exception.status, 409)
        await deleting
        self.assertTrue(task.cancelled())
        self.assertFalse(runtime.directory.exists())
        self.assertTrue(runtime.closed)
        self.assertTrue(self.main.session_ok(self.token))
        self.assertEqual(root.execute('SELECT COUNT(*) FROM accounts').fetchone()[0], 1)
        self.assertEqual((await self.req('DELETE', '/api/accounts/default')).status_code, 400)
        self.assertEqual((await self.req('GET', '/api/state', aid)).status_code, 404)

    async def test_symlinks_rejected_without_touching_target(self):
        aid = await self.create()
        runtime = self.rt(aid)
        target = self.base / 'outside'
        target.mkdir()
        marker = target / 'marker'
        marker.write_text('preserve')
        runtime.avatar_file.symlink_to(marker)
        self.assertEqual((await self.req('GET', '/api/state', aid)).status_code, 400)
        self.assertEqual((await self.req('DELETE', '/api/accounts/' + aid)).status_code, 200)
        self.assertEqual(marker.read_text(), 'preserve')
        aid = await self.create('directory link')
        runtime = self.rt(aid)
        original = runtime.directory.with_name('saved')
        runtime.directory.rename(original)
        runtime.directory.symlink_to(target, target_is_directory=True)
        self.assertEqual((await self.req('GET', '/api/state', aid)).status_code, 400)
        self.assertEqual((await self.req('DELETE', '/api/accounts/' + aid)).status_code, 200)
        self.assertFalse(runtime.directory.exists())
        self.assertTrue(original.exists())
        self.assertEqual(marker.read_text(), 'preserve')

    async def test_limit_and_invalid_labels_and_login_stage(self):
        self.assertEqual((await self.req('POST', '/api/accounts', json={'label': '   '})).status_code, 400)
        self.assertEqual((await self.req('POST', '/api/tg/verify_code', json={'code': '00000'})).status_code, 409)
        self.assertEqual((await self.req('POST', '/api/tg/verify_password', json={'password': 'fake'})).status_code, 409)
        for index in range(MAX_ACCOUNTS - 1):
            await self.create('profile-' + str(index))
        self.assertEqual((await self.req('POST', '/api/accounts', json={'label': 'overflow'})).status_code, 400)
        self.assertEqual(len(FakeTelegramClient.instances), 0)


    async def test_custom_zero_wait_and_until_needs_actual_reply(self):
        runtime = self.rt()
        runtime.client = SimpleNamespace(get_entity=AsyncMock(return_value='entity'),
            get_messages=AsyncMock(return_value=[]), send_message=AsyncMock(return_value=SimpleNamespace(id=100)))
        def config(steps):
            return {'id': 1, 'type': 'custom', 'name': 'offline semantics', 'target': '@fake',
                    'chain_retry': 1, 'custom_steps': json.dumps(steps)}
        with patch.object(asyncio, 'sleep', new=AsyncMock()) as sleep:
            self.assertTrue(await self.main.run_custom(config([{'t': 'wait', 'ms': 0}])))
            sleep.assert_awaited_once_with(0)
        # No success/fail words still require an actual fresh reply, including a
        # media-only message. No Telegram/client network operation is performed.
        for replies, expected in [([], False), ([SimpleNamespace(id=90, out=False, raw_text='old')], False),
                                  ([SimpleNamespace(id=101, out=False, raw_text='')], True)]:
            runtime.db.execute("DELETE FROM workflow_checkpoints WHERE task_id=1")
            runtime.db.commit()
            runtime.client.get_messages = AsyncMock(side_effect=[[], replies])
            with patch.object(self.main.time, 'monotonic', side_effect=[0, 0, 0, 0, 2]), \
                 patch.object(asyncio, 'sleep', new=AsyncMock()):
                ok = await self.main.run_custom(config([
                    {'t': 'send', 'to': 'target', 'text': 'fake'},
                    {'t': 'wait_reply', 'from': 'target', 'timeout_ms': 1}]))
            self.assertEqual(ok, expected)
        runtime.client = None

    async def test_click_until_excludes_menu_but_accepts_current_edit(self):
        runtime = self.rt()
        for edit, expected in [(False, False), (True, True)]:
            # Each case starts a new execution; recovery is covered separately.
            runtime.db.execute("DELETE FROM workflow_checkpoints WHERE task_id=1")
            runtime.db.commit()
            button = SimpleNamespace(text='continue', click=AsyncMock())
            menu = SimpleNamespace(id=110, out=False, raw_text='welcome', edit_date=None, photo=None,
                                   get_buttons=AsyncMock(return_value=[[button]]))
            updated = SimpleNamespace(id=110, out=False, raw_text='completed', edit_date='edited', photo=None)
            runtime.client = SimpleNamespace(get_entity=AsyncMock(return_value='entity'),
                get_messages=AsyncMock(side_effect=[[], [menu], [menu], [updated if edit else menu]]))
            steps = [{'t': 'click', 'to': 'target', 'text': 'continue', 'fresh': False, 'timeout_ms': 1},
                     {'t': 'wait_reply', 'from': 'target', 'timeout_ms': 1}]
            a = {'id': 1, 'type': 'custom', 'name': 'offline click', 'target': '@fake', 'chain_retry': 1,
                 'custom_steps': json.dumps(steps)}
            with patch.object(self.main.time, 'monotonic', side_effect=[0, 0, 0, 0, 2]), \
                 patch.object(asyncio, 'sleep', new=AsyncMock()):
                result=await self.main.run_custom(a)
                detail=self.main.get_account_db().execute("SELECT reply FROM hits ORDER BY id DESC LIMIT 1").fetchone()
                self.assertEqual(result,expected,detail["reply"] if detail else "no log")
            button.click.assert_awaited_once()
        runtime.client = None

    async def test_shutdown_stages_all_writers_before_any_disconnect(self):
        aid = await self.create()
        runtimes = [self.rt(), self.rt(aid)]
        stages = []
        async def writer(runtime):
            try:
                await asyncio.Event().wait()
            finally:
                # Every cancelled task can still access its own DB AND root.
                self.main.get_account_db().execute('SELECT COUNT(*) FROM hits').fetchone()
                self.main.get_setting('tz', 'shared-root')
                stages.append('cancel-' + runtime.id)
        async def disconnected(runtime):
            self.assertEqual(len([x for x in stages if x.startswith('cancel-')]), 2)
            for other in runtimes:
                other.db.execute('SELECT COUNT(*) FROM hits').fetchone()
            stages.append('disconnect-' + runtime.id)
        for runtime in runtimes:
            self.assertIsNone(runtime._lifecycle_lock)
            async def on_disconnect(runtime=runtime):
                await disconnected(runtime)
            runtime.client = SimpleNamespace(disconnect=AsyncMock(side_effect=on_disconnect))
            runtime.spawn(writer(runtime))
        await asyncio.sleep(0)
        await self.main.account_registry.shutdown()
        self.assertEqual(len(stages), 4)
        self.assertTrue(all(runtime.closed for runtime in runtimes))
        with self.assertRaises(sqlite3.ProgrammingError):
            self.main.conn.execute('SELECT 1')


    async def test_broken_profiles_restart_and_cleanup_failure_is_orphan_only(self):
        missing, broken, healthy = await self.create('missing'), await self.create('broken'), await self.create('healthy')
        missing_path, broken_path = self.rt(missing).directory, self.rt(broken).directory
        await self.http.aclose()
        await self.main.account_registry.shutdown()
        shutil.rmtree(missing_path)
        (broken_path / 'config.db').write_bytes(b'NOT SQLITE')
        self.main = self.load_main()
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.main.app), base_url='http://offline', cookies={'panel_token': self.token})
        accounts = (await self.req('GET', '/api/accounts')).json()['accounts']
        self.assertEqual({x['id'] for x in accounts if x['phase'] == 'error'}, {missing, broken})
        for aid in ('default', healthy):
            self.assertEqual((await self.req('GET', '/api/state', aid)).status_code, 200)
        for aid in (missing, broken):
            self.assertEqual((await self.req('GET', '/api/state', aid)).status_code, 409)
        self.assertEqual((await self.req('DELETE', '/api/accounts/' + missing)).status_code, 200)
        with patch('app.account_runtime.shutil.rmtree', side_effect=OSError('offline simulated cleanup failure')):
            response = await self.req('DELETE', '/api/accounts/' + broken)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['residual'])
        self.assertIn('账号已注销', response.json()['warning'])
        self.assertTrue(broken_path.exists())
        self.assertEqual((await self.req('GET', '/api/state', broken)).status_code, 404)
        await self.http.aclose()
        await self.main.account_registry.shutdown()
        self.main = self.load_main()
        self.http = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.main.app), base_url='http://offline', cookies={'panel_token': self.token})
        self.assertEqual(set(self.main.account_registry.accounts), {'default', healthy})
        self.assertTrue(self.main.session_ok(self.token))
        self.assertEqual((await self.req('GET', '/api/state', healthy)).status_code, 200)

    async def test_account_api_mode_builtin_and_custom(self):
        builtin = (await self.req('POST', '/api/accounts', json={
            'label': 'builtin-api', 'api_mode': 'builtin'})).json()['id']
        await self.req('POST', '/api/tg/send_code', builtin, json={'phone': '00000000001'})
        client = next(c for c in FakeTelegramClient.instances
                      if c.session == str(self.rt(builtin).directory / 'tg'))
        self.assertEqual(client.api_id, self.main.BUILTIN_API_ID)
        self.assertEqual(client.api_hash, self.main.BUILTIN_API_HASH)

        custom = (await self.req('POST', '/api/accounts', json={
            'label': 'custom-api', 'pending_login': True})).json()['id']
        self.assertEqual((await self.req('POST', '/api/tg/api', custom, json={
            'mode': 'custom', 'api_id': '12345', 'api_hash': 'custom-offline-hash'})).status_code, 200)
        await self.req('POST', '/api/tg/send_code', custom, json={'phone': '00000000002'})
        client = next(c for c in FakeTelegramClient.instances
                      if c.session == str(self.rt(custom).directory / 'tg'))
        self.assertEqual(client.api_id, 12345)
        self.assertEqual(client.api_hash, 'custom-offline-hash')
        row = self.rt().db.execute("SELECT value FROM settings WHERE key='api_id'").fetchone()
        self.assertNotEqual(row['value'] if row else None, '12345')

    async def test_pending_login_account_is_removed_after_five_minutes(self):
        aid = (await self.req('POST', '/api/accounts', json={
            'label': 'abandoned', 'pending_login': True})).json()['id']
        now = int(self.main.time.time())
        with use_runtime(self.rt(aid)):
            self.main.set_setting('login_pending_at', str(now - 301))
        await self.main.cleanup_pending_once(now)
        self.assertNotIn(aid, self.main.account_registry.accounts)

    async def test_qr_login_creates_account_only_after_authorization(self):
        module = self.main
        original = module.TelegramClient
        class QrFake(FakeTelegramClient):
            async def is_user_authorized(self):
                if '/accounts/' in self.session and Path(self.session + '.session').exists():
                    return True
                return await super().is_user_authorized()
        module.TelegramClient = QrFake
        try:
            start = await self.req('POST', '/api/tg/qr/start', json={
                'new_account': True, 'label': '扫码小号', 'api_mode': 'builtin'})
            self.assertEqual(start.status_code, 200, start.text)
            data = start.json()
            self.assertTrue(data['image'].startswith('data:image/png;base64,'))
            status = {}
            for _ in range(8):
                await asyncio.sleep(0)
                response = await self.req('POST', '/api/tg/qr/check', json={'qr_id': data['qr_id']})
                self.assertEqual(response.status_code, 200, response.text)
                status = response.json()
                if status['status'] not in ('waiting', 'finalizing'):
                    break
            self.assertEqual(status.get('status'), 'success', status)
            self.assertIn(status['account_id'], self.main.account_registry.accounts)
            self.assertEqual(self.main.account_registry.select(status['account_id']).label, '扫码小号')
            self.assertEqual(self.main.account_registry.select(status['account_id']).tg_state['phase'], 'ready')
        finally:
            module.TelegramClient = original

    async def test_legacy_profile_api_is_promoted_to_shared_settings(self):
        aid = await self.create('legacy api')
        root, profile = self.rt().db, self.rt(aid).db
        root.execute("DELETE FROM settings WHERE key IN ('api_id','api_hash')")
        profile.execute("INSERT INTO settings(key,value) VALUES ('api_id','456'),('api_hash','legacy-offline-hash')")
        root.commit();profile.commit()
        self.main.migrate_shared_tg_api()
        self.assertEqual(root.execute("SELECT value FROM settings WHERE key='api_id'").fetchone()[0], '456')
        self.assertEqual(root.execute("SELECT value FROM settings WHERE key='api_hash'").fetchone()[0], 'legacy-offline-hash')

    async def test_avatar_query_only_and_root_auth_before_selector(self):
        aid = await self.create()
        self.rt().avatar_file.write_bytes(b'default-avatar')
        self.rt(aid).avatar_file.write_bytes(b'second-avatar')
        response = await self.req('GET', '/avatar?account_id=' + aid)
        self.assertEqual(response.content, b'second-avatar')
        self.assertEqual((await self.req('GET', '/avatar')).content, b'default-avatar')
        self.assertEqual((await self.req('GET', '/avatar?account_id=../bad')).status_code, 400)
        self.assertEqual((await self.req('GET', '/avatar?account_id=' + 'f'*32)).status_code, 404)
        # API query parameters must never select another account.
        self.assertFalse((await self.req('GET', '/api/state?account_id=' + aid)).json()['paused'])
        await self.req('POST', '/api/toggle', aid, json={'paused': True})
        self.assertFalse((await self.req('GET', '/api/state?account_id=' + aid)).json()['paused'])
        self.http.cookies.clear()
        self.assertEqual((await self.req('GET', '/avatar?account_id=../bad')).status_code, 401)


if __name__ == '__main__':
    unittest.main()
