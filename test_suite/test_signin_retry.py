"""批量补签：只挑今天失败/待确认且今天还没成功过的签到任务。"""
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest

from test_backend import load_backend


class SigninRetryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()
        self.now = datetime(2026, 10, 30, 9, 0, tzinfo=timezone.utc)
        self.b['now_local'] = lambda: self.now
        self.today = self.now.strftime('%Y-%m-%d')
        self.start = int(self.now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())

    def tearDown(self):
        self.b['conn'].close()

    async def create(self, name, enabled=1):
        body = self.b['AutoIn'](name=name, target='@dummy', command='/start', enabled=enabled,
                                signin_captcha=0, signin_recognition_mode='none')
        return (await self.b['create_auto'](body))['id']

    def task(self, aid, **values):
        cols = ','.join(f'{key}=?' for key in values)
        self.b['conn'].execute(f'UPDATE automations SET {cols} WHERE id=?', (*values.values(), aid))
        self.b['conn'].commit()

    def hit(self, aid, ok, status, ts=None):
        self.b['add_hit']('signin', ok, rule_id=-aid, grp_name='bot', content='/start',
                          detail={'status': status, 'task': 't'}, )
        if ts is not None:
            self.b['conn'].execute('UPDATE hits SET ts=? WHERE id=(SELECT MAX(id) FROM hits)', (ts,))
            self.b['conn'].commit()

    async def test_candidates_only_today_failed_and_unconfirmed(self):
        a = await self.create('待确认')
        b = await self.create('失败')
        c = await self.create('今天成功')
        d = await self.create('先成功后失败')
        e = await self.create('昨天失败')
        f = await self.create('被手动停止')
        g = await self.create('已停用', enabled=0)
        self.hit(a, False, 'unconfirmed')
        self.hit(b, False, '')
        self.hit(c, True, '', ts=self.start + 60)
        self.task(c, last_at=self.today, last_status='success', last_attempt=self.start + 60)
        self.hit(d, True, '', ts=self.start + 60)
        self.hit(d, False, '')
        self.task(d, last_status='failed', last_attempt=self.start + 120)
        self.hit(e, False, 'unconfirmed', ts=self.start - 3600)
        self.task(e, last_status='failed', last_attempt=self.start - 3600)
        self.hit(f, False, 'stopped')
        self.task(f, last_status='stopped', last_attempt=self.start + 60)
        self.hit(g, False, '')
        ids = [int(row['id']) for row in self.b['_signin_retry_candidates'](self.b['conn'])]
        self.assertEqual(ids, [a, b])

    async def test_missing_hits_fall_back_to_last_attempt(self):
        a = await self.create('日志被清理')
        self.task(a, last_status='unconfirmed', last_attempt=self.start + 30)
        old = await self.create('昨天尝试')
        self.task(old, last_status='failed', last_attempt=self.start - 30)
        ids = [int(row['id']) for row in self.b['_signin_retry_candidates'](self.b['conn'])]
        self.assertEqual(ids, [a])

    async def test_endpoint_queues_candidates_and_skips_running(self):
        a = await self.create('可补签')
        b = await self.create('执行中')
        busy = await self.create('被占用')
        self.hit(a, False, 'unconfirmed')
        self.hit(b, False, 'failed')
        self.hit(busy, False, 'failed')
        self.b['get_runtime'] = lambda: SimpleNamespace(client=object(), tg_state={'phase': 'ready'}, db=self.b['conn'])
        queued = []
        def queue(aid, manual=False):
            if aid == busy:
                return False
            queued.append(aid)
            return True
        self.b['_queue_auto'] = queue
        result = await self.b['retry_failed_signins']()
        self.assertEqual(result['eligible'], 3)
        self.assertEqual(result['queued'], 2)
        self.assertEqual(result['busy'], 1)
        self.assertEqual(sorted(queued), sorted([a, b]))


if __name__ == '__main__':
    unittest.main()
