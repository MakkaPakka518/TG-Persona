"""已排期签到跨窗口继续执行：并发仍受限，但任务不会在窗口结束后被静默丢掉。"""
import asyncio
from datetime import datetime, timezone
import time
import unittest
from unittest.mock import AsyncMock, patch

from test_backend import load_backend


class SigninCarryoverTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()
        self.now = datetime(2026, 10, 30, 9, 0, tzinfo=timezone.utc)
        self.clock = patch.object(time, 'time', return_value=self.now.timestamp())
        self.clock_value = self.clock.start()
        self.b['now_local'] = lambda: datetime.fromtimestamp(time.time(), timezone.utc)

    async def asyncTearDown(self):
        runtime = self.b['_auto_runtime_state']()
        tasks = list(getattr(runtime, 'auto_workers', {}).values())
        dispatcher = getattr(runtime, 'auto_queue_task', None)
        if dispatcher is not None and not dispatcher.done():
            tasks.append(dispatcher)
        for task in tasks:
            if not task.done():
                task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.clock.stop()
        self.b['conn'].close()

    def advance(self, seconds):
        self.clock_value.return_value += seconds

    async def create(self, **changes):
        values = dict(name='签到跨窗口', type='signin', target='@dummy', command='/sign',
                      win_start='09:00', win_end='10:00')
        values.update(changes)
        return (await self.b['create_auto'](self.b['AutoIn'](**values)))['id']

    def row(self, aid):
        return self.b['conn'].execute('SELECT * FROM automations WHERE id=?', (aid,)).fetchone()

    async def schedule_at(self, minute=599):
        with patch.object(self.b['random'], 'randint', return_value=minute):
            self.b['_signin_tick']()

    async def wait_auto(self, aid):
        completion = self.b['_auto_runtime_state']().auto_tasks.get(aid)
        self.assertIsNotNone(completion)
        await asyncio.wait_for(completion, timeout=3)

    async def settle_dispatcher(self):
        runtime = self.b['_auto_runtime_state']()
        for _ in range(20):
            dispatcher = getattr(runtime, 'auto_queue_task', None)
            if dispatcher is None or dispatcher.done():
                return
            await asyncio.sleep(0.01)

    async def test_scheduled_task_keeps_plan_after_window_and_runs(self):
        aid = await self.create()
        self.b['run_signin'] = AsyncMock(return_value=True)
        await self.schedule_at(599)  # 09:59
        today = self.now.strftime('%Y-%m-%d')
        row = self.row(aid)
        self.assertEqual((row['signin_schedule_day'], row['signin_schedule_slot']), (today, 0))
        self.assertNotIn(aid, self.b['_auto_runtime_state']().auto_tasks)

        self.advance(65 * 60)  # 10:05，已过窗口
        self.b['_signin_tick']()
        await self.wait_auto(aid)
        row = self.row(aid)
        self.assertEqual(row['last_status'], 'success')
        self.assertEqual(row['last_at'], today)
        self.assertEqual(row['signin_success_mask'], 1)
        self.b['run_signin'].assert_awaited_once()

    async def test_unscheduled_task_does_not_start_after_window_without_marker(self):
        aid = await self.create()
        self.advance(65 * 60)
        self.b['_signin_tick']()
        self.assertNotIn(aid, self.b['_auto_runtime_state']().auto_tasks)
        self.assertEqual(self.row(aid)['signin_schedule_day'], '')

    async def test_offline_during_window_still_schedules_and_runs_after_reconnect(self):
        aid = await self.create()
        self.b['run_signin'] = AsyncMock(return_value=True)
        runtime = self.b['get_runtime']()
        runtime.tg_state['phase'] = 'waiting'
        await self.schedule_at(599)
        self.assertEqual(self.row(aid)['signin_schedule_day'], self.now.strftime('%Y-%m-%d'))
        self.assertNotIn(aid, self.b['_auto_runtime_state']().auto_tasks)

        self.advance(65 * 60)
        runtime.tg_state['phase'] = 'ready'
        self.b['_signin_tick']()
        await self.wait_auto(aid)
        row = self.row(aid)
        self.assertEqual(row['last_status'], 'success')
        self.assertEqual(row['signin_success_mask'], 1)

    async def test_summary_waits_for_carried_schedule_then_reports_success(self):
        self.b['set_setting']('signin_global_enabled', '1')
        self.b['set_setting']('signin_global_start', '09:00')
        self.b['set_setting']('signin_global_end', '10:00')
        aid = await self.create(win_start='08:00', win_end='12:00')
        self.b['run_signin'] = AsyncMock(return_value=True)
        await self.schedule_at(599)
        self.advance(65 * 60)
        self.b['notify_event'].reset_mock()
        self.assertFalse(self.b['_maybe_notify_global_signin_summary'](),
                         '已排期任务还没执行，汇总不能提前报未执行')
        self.b['notify_event'].assert_not_called()

        self.b['_signin_tick']()
        await self.wait_auto(aid)
        await self.settle_dispatcher()
        self.b['notify_event'].assert_called_once()
        kind, title, detail = self.b['notify_event'].call_args.args
        self.assertEqual(kind, 'success')
        self.assertIn('统一签到汇总', title)
        self.assertIn('成功 1', detail)
        self.assertIn('未执行 0', detail)

    async def test_failed_scheduled_task_retries_after_window_until_success(self):
        aid = await self.create(retries=1)
        self.b['run_signin'] = AsyncMock(side_effect=[False, True])
        await self.schedule_at(599)
        self.advance(65 * 60)  # 10:05

        result = await self.b['_execute_auto_body'](aid, False)
        self.assertTrue(result['retry'])
        row = self.row(aid)
        self.assertEqual(row['last_status'], 'failed')
        self.assertEqual(row['retry_count'], 1)

        # 还在退避冷却中，不提前重试。
        self.b['_signin_tick']()
        self.assertNotIn(aid, self.b['_auto_runtime_state']().auto_tasks)
        self.advance(61)
        self.b['_signin_tick']()
        await self.wait_auto(aid)
        row = self.row(aid)
        self.assertEqual(row['last_status'], 'success')
        self.assertEqual(row['signin_success_mask'], 1)
        self.assertEqual(self.b['run_signin'].await_count, 2)

    async def test_twenty_eight_scheduled_tasks_drain_after_window_with_concurrency_cap(self):
        self.b['set_setting']('signin_global_enabled', '1')
        self.b['set_setting']('signin_global_start', '09:00')
        self.b['set_setting']('signin_global_end', '10:00')
        self.b['set_setting']('task_concurrency', '2')
        ids = [await self.create(win_start='08:00', win_end='12:00') for _ in range(28)]
        active = peak = 0

        async def fake_signin(_task):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.005)
            active -= 1
            return True

        self.b['run_signin'] = fake_signin
        await self.schedule_at(599)
        self.advance(65 * 60)  # 10:05，窗口已结束
        self.b['notify_event'].reset_mock()
        self.b['_signin_tick']()
        pending = list(self.b['_auto_runtime_state']().auto_tasks.values())
        self.assertTrue(pending, '窗口结束后已排期的 28 个任务应全部入队')
        await asyncio.wait_for(asyncio.gather(*pending), timeout=5)
        await self.settle_dispatcher()
        self.assertEqual(peak, 2, '并发上限仍为设置值，不能因为不设窗口上限就突破并发')
        rows = self.b['conn'].execute(
            'SELECT last_status,signin_success_mask FROM automations WHERE id IN (%s)' % ','.join('?' * len(ids)),
            ids).fetchall()
        self.assertEqual(len(rows), 28)
        self.assertTrue(all(row['last_status'] == 'success' and row['signin_success_mask'] == 1 for row in rows))
        self.b['notify_event'].assert_called_once()
        detail = self.b['notify_event'].call_args.args[2]
        self.assertIn('成功 28', detail)
        self.assertIn('未执行 0', detail)


if __name__ == '__main__':
    unittest.main()