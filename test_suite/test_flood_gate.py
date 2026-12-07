"""账号级发送闸门与通知降噪（静默/汇总）的纯逻辑回归。"""
import ast, asyncio, json
from datetime import datetime
from pathlib import Path
import unittest
from unittest.mock import Mock

from test_backend import SOURCE, load_backend


class FloodGateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()
        self.b['flood_clear']('default')

    def tearDown(self):
        self.b['flood_clear']('default')

    def test_note_sets_cooldown(self):
        self.b['flood_note'](30, '签到发送', 'default')
        st = self.b['flood_status']('default')
        self.assertTrue(st['active'])
        self.assertGreater(st['remaining'], 20)
        self.assertEqual(st['label'], '签到发送')

    def test_longer_cooldown_not_shortened(self):
        self.b['flood_note'](60, 'A', 'default')
        self.b['flood_note'](5, 'B', 'default')
        st = self.b['flood_status']('default')
        self.assertGreater(st['remaining'], 40)

    def test_gate_waits_then_clears(self):
        self.b['flood_note'](1, '短冷却', 'default')
        async def go():
            await self.b['flood_gate_wait']('default')
        asyncio.get_event_loop().run_until_complete(go())
        self.assertFalse(self.b['flood_status']('default')['active'])

    def test_gated_records_flood_and_reraises(self):
        FloodWait = self.b['errors'].FloodWaitError
        async def boom():
            raise FloodWait(7)
        async def go():
            with self.assertRaises(FloodWait):
                await self.b['gated']('点击按钮', boom, 'default')
        asyncio.get_event_loop().run_until_complete(go())
        self.assertTrue(self.b['flood_status']('default')['active'])


class NotifyQuietTests(unittest.TestCase):
    """通知降噪：静默只作用于走全局开关的自动化通知，任务级策略(force)与直发一律穿透。"""

    def setUp(self):
        self.b = load_backend()
        self.b['send_notify'] = Mock()
        # load_backend 把 notify_event 换成了 Mock，这里按源码装回真实实现（同一命名空间）
        src = Path(SOURCE).read_text(encoding='utf-8')
        tree = ast.parse(src)
        node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'notify_event')
        exec(compile(ast.fix_missing_locations(ast.Module(body=[node], type_ignores=[])), str(SOURCE), 'exec'), self.b)

    def _quiet_on(self):
        self.b['set_setting']('notify_quiet', '1')
        self.b['set_setting']('notify_quiet_start', '00:00')
        self.b['set_setting']('notify_quiet_end', '23:59')

    def test_quiet_disabled_by_default(self):
        self.assertEqual(self.b['get_setting']('notify_quiet', '0'), '0')
        self.assertEqual(self.b['notify_quiet_active'](datetime(2026, 11, 30, 23, 45)), 0)

    def test_quiet_spans_midnight(self):
        self.b['set_setting']('notify_quiet', '1')
        self.b['set_setting']('notify_quiet_start', '23:30')
        self.b['set_setting']('notify_quiet_end', '07:30')
        self.assertGreater(self.b['notify_quiet_active'](datetime(2026, 11, 30, 23, 45)), 0)
        self.assertGreater(self.b['notify_quiet_active'](datetime(2026, 12, 1, 3, 0)), 0)
        self.assertEqual(self.b['notify_quiet_active'](datetime(2026, 12, 1, 9, 0)), 0)

    def test_quiet_blocks_global_success_push(self):
        self.b['set_setting']('notify_on_success', '1')
        self._quiet_on()
        self.b['notify_event']('success', '签到A', '')
        self.assertEqual(self.b['send_notify'].call_count, 0)

    def test_task_level_send_notify_not_filtered(self):
        self._quiet_on()
        # 任务内直发（抢注命中、会话失效）不走 notify_event，应照旧发送
        self.b['send_notify']('✅ 抢注成功', '目标')
        self.assertEqual(self.b['send_notify'].call_count, 1)

    def test_task_force_notify_bypasses_switches_quiet_digest(self):
        self.b['set_setting']('notify_on_success', '0')
        self.b['set_setting']('notify_digest', '1')
        self._quiet_on()
        # 任务自己选了「成功和失败都通知 / 仅失败通知」，按任务设置发，不受系统开关与静默影响
        self.b['notify_event']('success', '观看保号', '', force=True)
        self.assertEqual(self.b['send_notify'].call_count, 1)
        self.assertIn('观看保号', self.b['send_notify'].call_args[0][0])

    def test_digest_counts_success_without_push(self):
        self.b['set_setting']('notify_on_success', '0')
        self.b['set_setting']('notify_digest', '1')
        # 每日汇总按真实任务结果记账，成功即时推送关闭也要计数。
        self.b['add_hit']('signin', True, grp_name='签到A', content='签到成功')
        self.assertEqual(self.b['_notify_digest_state']()['success'], 1)
        self.b['notify_event']('success', '签到A', '')
        self.assertEqual(self.b['send_notify'].call_count, 0)
        self.assertEqual(self.b['_notify_digest_state']()['success'], 1)

    def test_digest_counts_failure_without_push(self):
        self.b['set_setting']('notify_on_fail', '0')
        self.b['set_setting']('notify_digest', '1')
        self.b['add_hit']('signin', False, grp_name='签到B', reply='按钮没找到')
        st = self.b['_notify_digest_state']()
        self.assertEqual(st['fail'], 1)
        self.b['notify_event']('fail', '签到B', '按钮没找到')
        self.assertEqual(self.b['send_notify'].call_count, 0)
        self.assertEqual(self.b['_notify_digest_state']()['fail'], 1)

    def test_digest_counts_during_quiet_hours(self):
        self.b['set_setting']('notify_digest', '1')
        self._quiet_on()
        self.b['add_hit']('signin', True, grp_name='签到C', content='签到成功')
        self.assertEqual(self.b['_notify_digest_state']()['success'], 1)

    def test_digest_text_and_due(self):
        self.b['notify_digest_record']('fail', '签到B', '按钮没找到')
        text = self.b['notify_digest_text']()
        self.assertIn('失败 1 条', text)
        self.assertIn('签到B', text)
        self.b['set_setting']('notify_digest_time', '00:00')
        self.assertTrue(self.b['notify_digest_due'](datetime(2026, 11, 30, 12, 0)))
        st = self.b['_notify_digest_state']()
        st['sent_day'] = st['day']
        self.b['set_setting']('notify_digest_state', json.dumps(st))
        self.assertFalse(self.b['notify_digest_due'](datetime(2026, 11, 30, 13, 0)))


if __name__ == '__main__':
    unittest.main()
