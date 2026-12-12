"""白名单抢注：整行提取、无账号硬停止、失效接力和事件路由。"""
import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_backend import load_backend, message, HTTPException


class WhitelistRegisterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()
        self.b['_running']['paused'] = False
        self.b['set_setting']('ignore_bots', '1')

    async def asyncTearDown(self):
        workers = list(self.b['_auto_runtime_state']().auto_workers.values())
        for worker in workers:
            worker.cancel()
        await asyncio.gather(*workers, return_exceptions=True)
        self.b['conn'].close()

    async def create(self, **changes):
        values = dict(type='whitelist_register', name='白名单', target='@fixed_bot', groups='-100123',
                      btn_text='白名单码', keywords='白名单激活码', success_kw='签出的白名单',
                      existing_kw='需要您先拥有 Emby 账户', result_timeout=1, link_mode=1, link_limit=4,
                      link_wait=2)
        values.update(changes)
        return (await self.b['create_auto'](self.b['AutoIn'](**values)))['id']

    def row(self, aid):
        return self.b['conn'].execute('SELECT * FROM automations WHERE id=?', (aid,)).fetchone()

    def codes(self, text):
        return self.b['_message_whitelist_codes'](message(1, text), '@fixed_bot')

    def test_extracts_full_server_name_and_ignores_notices(self):
        text = ('Example Server-Whitelist_AAAA1111\n'
                'Another Server-Whitelist_AbC123\n'
                '`Example Server-Whitelist_AAAA1111`')
        extracted = self.codes(text)
        self.assertEqual([x['payload'] for x in extracted], [
            'Example Server-Whitelist_AAAA1111',
            'Another Server-Whitelist_AbC123'])
        self.assertTrue(all(x['bot'] == 'fixed_bot' for x in extracted))
        self.assertTrue(self.b['_is_whitelist_payload'](extracted[0]['payload']))

        used = ('· 🔑 白名单码激活 - ExampleUser [1234567890] 使用了 '
                'Example Server-Whitelist_0Lc██████████')
        self.assertEqual(self.codes(used), [])
        self.assertEqual(self.codes('🎉 恭喜 ExampleUser 获得 Demo ai 🔴 签出的白名单。'), [])
        self.assertEqual(self.codes('请在120s内发送白名单激活码，形如 Example Server-Whitelist_xxxx'), [])
        self.assertEqual(self.codes('Example Server-Whitelist_0Lc██████████'), [])
        self.assertEqual(self.codes('TEST-30-Register_abc'), [])

    async def test_no_account_stops_without_trying_next_code(self):
        aid = await self.create()
        ent = SimpleNamespace(bot=True, id=123)
        phase = {'value': 'start', 'code_sends': 0}
        actions = []

        async def send(peer, text, **kwargs):
            actions.append(('send', peer, text))
            if text == '/start':
                phase['value'] = 'card'
                return message(3, out=True)
            phase['code_sends'] += 1
            phase['value'] = 'noaccount'
            return message(8, out=True)

        async def click():
            actions.append(('click',))
            phase['value'] = 'ready'

        button = SimpleNamespace(text='白名单码', click=AsyncMock(side_effect=click))

        async def history(peer, **kwargs):
            return {
                'start': [message(1, '旧消息')],
                'card': [message(4, '请兑换', buttons=[[button]])],
                'ready': [message(5, '【使用白名单激活码】请在120s内发送')],
                'noaccount': [message(9, '🔔 白名单码需要您先拥有 Emby 账户，请先注册后再使用。')],
            }[phase['value']]

        self.b['resolve_entity'] = AsyncMock(return_value=ent)
        self.b['client'] = SimpleNamespace(send_message=AsyncMock(side_effect=send), get_messages=AsyncMock(side_effect=history))
        candidates = self.codes('Example Server-Whitelist_AAAA1111\nAnother Server-Whitelist_BBBB2222')
        ok = await self.b['run_whitelist_register'](self.row(aid), candidates)
        self.assertFalse(ok)
        self.assertEqual(phase['code_sends'], 1)
        self.assertEqual([x[2] for x in actions if x[0] == 'send'], ['/start', 'Example Server-Whitelist_AAAA1111'])
        self.b['send_notify'].assert_not_called()
        hit = (await self.b['get_logs'](kind='whitelist_register'))['hits'][0]
        self.assertEqual(hit['detail']['status'], 'no_account')
        self.assertIn('需要先拥有', hit['detail']['error'])
        self.assertNotIn('Example Server', json.dumps(hit))

    async def test_success_sends_full_code_and_does_not_need_credentials(self):
        aid = await self.create(success_reply_enabled=1, success_reply_text='拿下', success_reply_delay=0)
        ent = SimpleNamespace(bot=True, id=123)
        phase = {'value': 'start'}
        actions = []

        async def send(peer, text, **kwargs):
            actions.append(('send', peer, text, kwargs.get('parse_mode')))
            if text == '/start':
                phase['value'] = 'card'
                return message(3, out=True)
            phase['value'] = 'result'
            return message(8, out=True)

        async def click():
            actions.append(('click',))
            phase['value'] = 'ready'

        button = SimpleNamespace(text='白名单码', click=AsyncMock(side_effect=click))

        async def history(peer, **kwargs):
            return {
                'start': [message(1, '旧消息')],
                'card': [message(4, '请兑换', buttons=[[button]])],
                'ready': [message(5, '请在120s内发送白名单激活码')],
                'result': [message(9, '🎉 恭喜 ExampleUser 获得 Demo ai 🔴 签出的白名单。白名单码：Example Server-Whitelist_AAAA1111')],
            }[phase['value']]

        self.b['resolve_entity'] = AsyncMock(return_value=ent)
        self.b['client'] = SimpleNamespace(send_message=AsyncMock(side_effect=send), get_messages=AsyncMock(side_effect=history))
        payload = 'Example Server-Whitelist_AAAA1111'
        ok = await self.b['run_whitelist_register'](self.row(aid), self.codes(payload), source_chat=-100123)
        self.assertTrue(ok)
        self.assertEqual(actions, [
            ('send', ent, '/start', None),
            ('click',),
            ('send', ent, payload, None),
            ('send', -100123, '拿下', None),
        ])
        self.b['send_notify'].assert_called_once()
        hit = (await self.b['get_logs'](kind='whitelist_register'))['hits'][0]
        self.assertTrue(hit['content'].startswith('***-Whitelist_#'))
        self.assertNotIn(payload, json.dumps(hit))
        self.assertNotIn('secret', json.dumps(hit).lower())

    async def test_invalid_code_relays_to_next(self):
        aid = await self.create()
        ent = SimpleNamespace(bot=True, id=123)
        phase = {'value': 'start', 'codes': 0}
        actions = []

        async def send(peer, text, **kwargs):
            actions.append(('send', peer, text))
            if text == '/start':
                phase['value'] = 'card'
                return message(3, out=True)
            phase['codes'] += 1
            phase['value'] = 'invalid' if phase['codes'] == 1 else 'result'
            return message(8, out=True)

        async def click():
            actions.append(('click',))
            phase['value'] = 'ready'

        button = SimpleNamespace(text='白名单码', click=AsyncMock(side_effect=click))

        async def history(peer, **kwargs):
            return {
                'start': [message(1, '旧消息')],
                'card': [message(4, '请兑换', buttons=[[button]])],
                'ready': [message(5, '请在120s内发送白名单激活码')],
                'invalid': [message(9, '白名单码已被使用')],
                'result': [message(10, '🎉 恭喜 获得 签出的白名单。')],
            }[phase['value']]

        self.b['resolve_entity'] = AsyncMock(return_value=ent)
        self.b['client'] = SimpleNamespace(send_message=AsyncMock(side_effect=send), get_messages=AsyncMock(side_effect=history))
        candidates = self.codes('Example Server-Whitelist_AAAA1111\nAnother Server-Whitelist_BBBB2222')
        ok = await self.b['run_whitelist_register'](self.row(aid), candidates)
        self.assertTrue(ok)
        self.assertEqual(phase['codes'], 2)
        self.assertEqual(len([x for x in actions if x[0] == 'click']), 2)
        self.b['send_notify'].assert_called_once()
        hits = (await self.b['get_logs'](kind='whitelist_register'))['hits']
        self.assertTrue(any(hit['ok'] for hit in hits))
        self.assertTrue(any(hit['detail'].get('status') == 'invalid' for hit in hits))

    async def test_only_bound_group_triggers_and_used_notice_is_ignored(self):
        aid = await self.create()
        self.b['run_whitelist_register'] = AsyncMock(return_value=True)
        event = SimpleNamespace(message=message(10, 'Example Server-Whitelist_AAAA1111'), id=10,
                                chat_id=-100456, is_group=True, out=False,
                                sender=SimpleNamespace(bot=True))
        await self.b['on_link_event'](event)
        self.b['run_whitelist_register'].assert_not_awaited()
        event.chat_id = -100123
        await self.b['on_link_event'](event)
        await asyncio.gather(*list(self.b['_auto_runtime_state']().auto_workers.values()))
        call = self.b['run_whitelist_register'].await_args
        self.assertEqual(call.args[0]['id'], aid)
        self.assertEqual(call.args[1], [{'bot': 'fixed_bot', 'payload': 'Example Server-Whitelist_AAAA1111'}])
        self.assertEqual(call.kwargs['source_chat'], -100123)
        self.b['run_whitelist_register'].reset_mock()
        event.message = message(11, '· 白名单码激活 - someone 使用了 Example Server-Whitelist_AAAA1111')
        event.id = 11
        await self.b['on_link_event'](event)
        self.b['run_whitelist_register'].assert_not_awaited()

    async def test_whitelist_task_does_not_require_credential(self):
        aid = await self.create()
        config = self.b['_auto_test_config'](aid)
        self.assertNotIn('credential', config)
        self.assertEqual(self.row(aid)['type'], 'whitelist_register')
        with self.assertRaises(HTTPException):
            await self.create(groups='-100123,-100456')
        with self.assertRaises(HTTPException):
            await self.create(target='https://t.me/fixed_bot')


if __name__ == '__main__':
    unittest.main()
