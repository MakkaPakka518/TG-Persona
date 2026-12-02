"""防群验证回归：只点机器人回复自己的回调按钮，去重，诗词签到内联处理。"""
import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from test_backend import load_backend, message
from test_poem_signin import reply_message


def verify_button(text='✅ 点击验证', data=b'verify'):
    return SimpleNamespace(text=text, data=data, click=AsyncMock(return_value=SimpleNamespace(message='验证成功')))


def with_sender(item, username='luckyhammer_bot', uid=42):
    item.get_sender = AsyncMock(return_value=SimpleNamespace(username=username, id=uid))
    return item


class SigninGuardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()
        self.b['send_notify'] = self.b['notify_event'] = Mock()
        self.b['get_runtime']().running['paused'] = False
        self.b['client'] = SimpleNamespace(send_message=AsyncMock(), get_messages=AsyncMock(return_value=[]))
        self.spawned = []
        runtime_cls = type(self.b['get_runtime']())
        self.spawn_patch = patch.object(runtime_cls, 'spawn', lambda _self, coro: self.spawned.append(coro) or SimpleNamespace())
        self.spawn_patch.start()
        self.b['resolve_entity'] = AsyncMock(return_value='entity')
        self.b['_pick_library_poem_pair'] = lambda: ('床前明月光', '疑是地上霜')

    def tearDown(self):
        self.spawn_patch.stop()
        for coro in self.spawned:
            coro.close()
        self.b['conn'].close()

    async def create_guard(self, **changes):
        values = dict(name='防群验证', type='signin_guard', groups='-1001234567890',
                      target='@luckyhammer_bot', btn_text='验证', enabled=1)
        values.update(changes)
        return (await self.b['create_auto'](self.b['AutoIn'](**values)))['id']

    def event(self, mid=500, reply_to=102, reply_out=True, username='luckyhammer_bot',
              buttons=None, is_group=True, out=False):
        item = message(mid, '请点击下方按钮完成验证，否则将被永久禁言', out=out, buttons=buttons or [[verify_button()]])
        item.reply_to_msg_id = reply_to
        item.chat_id = -1001234567890
        item.is_group = is_group
        item.out = out
        item.sender = SimpleNamespace(username=username, id=42)
        item.get_reply_message = AsyncMock(return_value=SimpleNamespace(out=reply_out))
        return item

    async def test_clicks_only_bot_reply_to_self_and_dedupes(self):
        aid = await self.create_guard()
        button = verify_button()
        event = self.event(buttons=[[button]])
        await self.b['on_guard_event'](event)
        self.assertEqual(len(self.spawned), 1)
        await self.spawned[0]

        button.click.assert_awaited_once()
        row = self.b['conn'].execute('SELECT * FROM guard_clicks WHERE chat_id=? AND message_id=?',
                                     ('-1001234567890', 500)).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row['result'], 'success')
        hits = self.b['conn'].execute("SELECT detail FROM hits WHERE rule_id=?", (-aid,)).fetchall()
        self.assertEqual(len(hits), 1)
        self.assertIn('"kind": "signin_guard"', hits[0]['detail'])

        # 同一消息被诗词任务或重复事件再次发现时，不能点第二次。
        await self.b['on_guard_event'](self.event(buttons=[[button]]))
        self.assertEqual(len(self.spawned), 1)
        button.click.assert_awaited_once()

    async def test_ignores_other_bot_other_reply_and_url_button(self):
        await self.create_guard()
        await self.b['on_guard_event'](self.event(username='other_bot'))
        await self.b['on_guard_event'](self.event(reply_to=None))
        await self.b['on_guard_event'](self.event(reply_out=False))
        url = SimpleNamespace(text='点击验证', data=None, click=AsyncMock())
        await self.b['on_guard_event'](self.event(buttons=[[url]]))
        self.assertEqual(self.spawned, [])
        url.click.assert_not_awaited()

    async def test_validation_requires_one_group_and_valid_bot(self):
        with self.assertRaises(Exception):
            await self.b['create_auto'](self.b['AutoIn'](name='缺群', type='signin_guard',
                                                          groups='', target='@luckyhammer_bot', btn_text='验证'))
        with self.assertRaises(Exception):
            await self.b['create_auto'](self.b['AutoIn'](name='坏机器人', type='signin_guard',
                                                          groups='-1001234567890', target='lucky', btn_text='验证'))

    async def test_poem_inline_guard_clicks_and_records_detail(self):
        aid = (await self.b['create_auto'](self.b['AutoIn'](
            name='诗词签到', type='signin_poem', target='-1001234567890', command='', reply_text='',
            keywords='就位', signin_poem_mode=1, click_btn=0, command_delay=0, result_timeout=1,
            poem_box_wait=0, poem_guard_enabled=1, poem_guard_bot='@luckyhammer_bot',
            poem_guard_btn_text='验证', poem_guard_wait=0)))['id']
        sent = [message(100 + i, text, out=True) for i, text in enumerate(('床前明月光', '疑是地上霜', '就位'))]
        self.b['client'].send_message = AsyncMock(side_effect=sent)
        button = verify_button()
        guard_msg = with_sender(reply_message(201, '请点击验证，否则永久禁言', 102, [[button]]))
        self.b['client'].get_messages = AsyncMock(return_value=[
            guard_msg,
            reply_message(202, '签到成功，获得积分 3', 102),
        ])
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            await self.b['_execute_auto'](aid, manual=True)
        button.click.assert_awaited_once()
        detail = self.b['conn'].execute('SELECT detail FROM hits ORDER BY id DESC').fetchone()[0]
        self.assertIn('"guard": "success"', detail)
        self.assertIn('"guard_button": "✅ 点击验证"', detail)
        self.assertIn('"kind": "signin"', detail)

    async def test_guard_fields_round_trip_through_api_columns(self):
        aid = await self.b['create_auto'](self.b['AutoIn'](
            name='诗词签到', type='signin_poem', target='-1001234567890', command='', reply_text='',
            keywords='就位', signin_poem_mode=1, poem_guard_enabled=1,
            poem_guard_bot='@luckyhammer_bot', poem_guard_btn_text='点击验证',
            poem_guard_btn_emoji='✅', poem_guard_wait=9))
        row = self.b['conn'].execute('SELECT * FROM automations WHERE id=?', (aid['id'],)).fetchone()
        self.assertEqual(row['poem_guard_enabled'], 1)
        self.assertEqual(row['poem_guard_bot'], '@luckyhammer_bot')
        self.assertEqual(row['poem_guard_btn_text'], '点击验证')
        self.assertEqual(row['poem_guard_btn_emoji'], '✅')
        self.assertEqual(row['poem_guard_wait'], 9)


if __name__ == '__main__':
    unittest.main()
