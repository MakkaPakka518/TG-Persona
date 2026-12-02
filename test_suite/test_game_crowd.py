import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from test_backend import load_backend


def make_message(mid, text, sender_id):
    return SimpleNamespace(id=mid, raw_text=text, out=False, sender_id=sender_id)


class FakeClient:
    def __init__(self, batches):
        self.batches = list(batches)
        self.calls = []

    async def get_permissions(self, *args, **kwargs):
        return SimpleNamespace(can_send_messages=True)

    async def get_messages(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.batches.pop(0) if self.batches else []


class GameCrowdTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()

    async def test_single_char_only_accepts_one_hanzi(self):
        single = self.b['_game_single_char']
        self.assertEqual(single('城'), '城')
        self.assertEqual(single(' 城 '), '城')
        for text in ('城市', '城！', 'A', '1', '🙂', '', None):
            self.assertEqual(single(text), '', text)

    async def test_crowd_vote_requires_three_distinct_senders(self):
        vote = self.b['_game_crowd_vote']
        votes = {}
        self.assertEqual(vote(votes, '城市', 'a'), '')
        self.assertEqual(vote(votes, '城', 'a'), '')
        self.assertEqual(vote(votes, '城', 'a'), '')
        self.assertEqual(vote(votes, '城', 'b'), '')
        self.assertEqual(vote(votes, '城', 'c'), '城')

    async def test_crowd_handler_ignores_multi_char_and_waits_for_three_people(self):
        client = FakeClient([
            [make_message(11, '城', 1), make_message(12, '城市', 2), make_message(13, '城', 3)],
            [make_message(14, '城', 4)],
        ])
        runtime = self.b['get_runtime']()
        runtime.client = client
        task = {'id': 1, 'chat': '-100123', 'answer_mode': 'crowd',
                'wait_timeout': 5, 'reply_delay': 0, 'defend_ai': 0}
        event = SimpleNamespace(id=10, chat_id=-100123, out=False, raw_text='猜字游戏开始')
        send = AsyncMock()
        failed = Mock()
        with patch.dict(self.b, {'_game_send_answer': send, '_game_mark_failed': failed}), \
                patch('asyncio.sleep', new=AsyncMock()):
            await self.b['_game_crowd_handle'](task, event, '-100123')
        send.assert_awaited_once()
        args = send.await_args.args
        self.assertEqual(args[2], '城')
        self.assertEqual(args[3], 'crowd')
        failed.assert_not_called()
        self.assertEqual(len(client.calls), 2)
        self.assertNotIn(('-100123', 1), self.b['_game_crowd_jobs'])

    async def test_on_game_event_starts_crowd_without_poem_handler(self):
        self.b['_game_recent'].clear()
        self.b['_game_crowd_jobs'].clear()
        db = self.b['conn']
        db.execute("INSERT INTO game_tasks(subtype,answer_mode,chat,trigger_kw,sender_filter,prompt,reply_delay,"
                   "defend_ai,enabled,wait_others,wait_timeout,created_at) VALUES('poem','crowd','-100','开始','',"
                   "'',0,0,1,0,30,0)")
        db.commit()
        runtime = self.b['get_runtime']()
        runtime.running['paused'] = False
        event = SimpleNamespace(id=50, chat_id=-100, out=False, raw_text='猜字游戏开始')
        crowd = AsyncMock()
        poem = AsyncMock()
        with patch.dict(self.b, {'_game_crowd_handle': crowd, '_game_poem_handle': poem,
                                 '_game_sender_labels': lambda e: ['tester'],
                                 '_game_sender_allowed': lambda t, labels: True}):
            await self.b['on_game_event'](event)
            await asyncio.sleep(0.01)
        crowd.assert_awaited_once()
        poem.assert_not_called()
        self.b['_game_crowd_jobs'].clear()

    async def test_answer_mode_defaults_to_poem_and_api_accepts_crowd(self):
        body = self.b['GameTaskIn'](chat='-100123', answer_mode='crowd')
        self.b['_game_validate'](body)
        created = await self.b['create_game_task'](body)
        row = self.b['conn'].execute(
            'SELECT answer_mode FROM game_tasks WHERE id=?', (created['id'],)).fetchone()
        self.assertEqual(row[0], 'crowd')
        default = self.b['GameTaskIn'](chat='-100123')
        self.assertEqual(default.answer_mode, 'poem')
        with self.assertRaises(self.b['HTTPException']):
            self.b['_game_validate'](self.b['GameTaskIn'](chat='-1', answer_mode='other'))

    async def test_existing_database_gets_answer_mode_column(self):
        cols = {row[1] for row in self.b['conn'].execute('PRAGMA table_info(game_tasks)').fetchall()}
        self.assertIn('answer_mode', cols)


if __name__ == '__main__':
    unittest.main()
