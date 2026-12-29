"""BOT 签到周期随机跳过：内存数据库与假运行时。"""
import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from test_backend import load_backend, HTTPException


class SigninSkipTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b=load_backend()
        self.now=datetime(2026,10,30,9,0,tzinfo=timezone.utc)
        self.b['now_local']=lambda:self.now
        self.other_plans={}
        self.b['account_registry']=SimpleNamespace(accounts={
            'default':SimpleNamespace(id='default',signin_plans=self.b['signin_plans'])})
        @contextmanager
        def _use_runtime(runtime): yield runtime
        self.b['use_runtime']=_use_runtime
        self.b['DEFAULTS']={'signin_global_enabled':'0','signin_global_start':'00:05','signin_global_end':'00:41',
            'signin_global_second_enabled':'0','signin_global_second_start':'12:00','signin_global_second_end':'12:30',
            'signin_global_window_mode':'all','signin_global_skip_enabled':'0',
            'signin_global_skip_min_days':'7','signin_global_skip_max_days':'11'}
        self.b['SETTING_KEYS']=list(self.b['DEFAULTS'])+['tz']
        self.queued=[]
        self.b['_queue_auto']=lambda aid: self.queued.append(aid) or True
    def tearDown(self): self.b['conn'].close()
    def row(self, aid):
        row=self.b['conn'].execute('SELECT * FROM automations WHERE id=?',(aid,)).fetchone()
        self.assertIsNotNone(row)
        return row
    async def create(self, **extra):
        values={'name':'fixture','target':'@dummy','command':'/sign'}
        values.update(extra)
        return (await self.b['create_auto'](self.b['AutoIn'](**values)))['id']
    def day(self, date): self.now=date.replace(hour=9,minute=0,second=0,microsecond=0)
    async def test_task_skip_validates_range_and_defaults_off(self):
        aid=await self.create()
        row=self.row(aid)
        self.assertEqual((row['signin_skip_enabled'],row['signin_skip_min_days'],row['signin_skip_max_days']),(0,7,11))
        for bad in ({'signin_skip_enabled':2},{'signin_skip_min_days':0},{'signin_skip_max_days':366},
                    {'signin_skip_min_days':12,'signin_skip_max_days':7}):
            with self.subTest(bad=bad), self.assertRaises(HTTPException):
                await self.create(**bad)
    async def test_skip_day_is_random_between_min_plus_one_and_max_plus_one(self):
        aid=await self.create(signin_skip_enabled=1,signin_skip_min_days=7,signin_skip_max_days=11)
        today=self.now.strftime('%Y-%m-%d')
        with patch.object(self.b['random'],'randint',return_value=11) as pick:
            skipped,_=self.b['_signin_skip_state'](self.row(aid),today)
        self.assertFalse(skipped)
        pick.assert_any_call(7,11)
        row=self.row(aid)
        self.assertEqual((row['signin_skip_key'],row['signin_skip_next'],row['signin_skip_last']),
                         ('t:7:11',(self.now.date()+timedelta(days=12)).strftime('%Y-%m-%d'),''))
        # 到第 12 天（7-11 的下一档最大值 +1）跳过，并排好下一轮。
        self.day(self.now+timedelta(days=12))
        day=self.now.strftime('%Y-%m-%d')
        with patch.object(self.b['random'],'randint',return_value=7):
            skipped,_=self.b['_signin_skip_state'](self.row(aid),day)
        self.assertTrue(skipped)
        row=self.row(aid)
        self.assertEqual(row['signin_skip_last'],day)
        self.assertEqual(row['signin_skip_next'],(self.now.date()+timedelta(days=8)).strftime('%Y-%m-%d'))
    async def test_skip_day_does_not_queue_and_clears_scheduled_slot(self):
        aid=await self.create(signin_skip_enabled=1,win_start='08:00',win_end='12:00')
        today=self.now.strftime('%Y-%m-%d')
        self.b['conn'].execute("UPDATE automations SET signin_skip_key='t:7:11',signin_skip_next=?,signin_schedule_day=?,signin_schedule_slot=0 WHERE id=?",
                               (today,today,aid)); self.b['conn'].commit()
        self.b['signin_plans'][(aid,today,0)]=480
        with patch.object(self.b['random'],'randint',return_value=7):
            self.b['_signin_tick']()
        self.assertEqual(self.queued,[])
        row=self.row(aid)
        self.assertEqual(row['signin_skip_last'],today)
        self.assertEqual((row['signin_schedule_day'],row['signin_schedule_slot']),('',-1))
        self.assertNotIn((aid,today,0),self.b['signin_plans'])
    async def test_manual_execution_is_not_blocked_by_skip_day(self):
        aid=await self.create(signin_skip_enabled=1,win_start='08:00',win_end='12:00')
        today=self.now.strftime('%Y-%m-%d')
        self.b['conn'].execute("UPDATE automations SET signin_skip_key='t:7:11',signin_skip_next=? WHERE id=?",(today,aid)); self.b['conn'].commit()
        run=AsyncMock(return_value=True)
        self.b['run_signin']=run
        with patch.object(self.b['time'],'time',return_value=int(self.now.timestamp())):
            await self.b['_execute_auto_body'](aid, manual=True)
        self.assertTrue(run.await_count==1)
    async def test_execution_guard_blocks_non_manual_on_skip_day(self):
        aid=await self.create(signin_skip_enabled=1,win_start='08:00',win_end='12:00')
        today=self.now.strftime('%Y-%m-%d')
        self.b['conn'].execute("UPDATE automations SET signin_skip_key='t:7:11',signin_skip_next=?,signin_schedule_day=?,signin_schedule_slot=0 WHERE id=?",
                               (today,today,aid)); self.b['conn'].commit()
        run=AsyncMock(return_value=True); self.b['run_signin']=run
        with patch.object(self.b['time'],'time',return_value=int(self.now.timestamp())):
            result=await self.b['_execute_auto_body'](aid, manual=False)
        self.assertEqual(result,{'retry':False,'next_at':0})
        self.assertEqual(run.await_count,0)
    async def test_global_skip_only_applies_to_following_bot_signin(self):
        await self.b['update_settings']({'signin_global_enabled':'1','signin_global_start':'00:05','signin_global_end':'00:41',
            'signin_global_skip_enabled':'1','signin_global_skip_min_days':'7','signin_global_skip_max_days':'11'})
        follow=await self.create()
        independent=await self.create(signin_independent=1,win_start='00:00',win_end='01:00')
        poem=await self.create(type='signin_poem',keywords='就位',target='-1001',win_start='08:00',win_end='12:00')
        f=self.b['_effective_signin_skip'](self.row(follow))
        i=self.b['_effective_signin_skip'](self.row(independent))
        p=self.b['_effective_signin_skip'](self.row(poem))
        self.assertEqual((f['enabled'],f['scope'],f['key']),(True,'global','g:7:11'))
        self.assertFalse(i['enabled'])
        self.assertFalse(p['enabled'])
        today=self.now.strftime('%Y-%m-%d')
        self.b['conn'].execute("UPDATE automations SET signin_skip_key='g:7:11',signin_skip_next=?,signin_skip_last='' WHERE id=?",(today,follow)); self.b['conn'].commit()
        self.now=self.now.replace(hour=0,minute=10)
        with patch.object(self.b['random'],'randint',return_value=5):
            self.b['_signin_tick']()
        self.assertNotIn(follow,self.queued)
        self.assertIn(independent,self.queued)
        self.assertIn(poem,self.queued)
        self.assertEqual(self.row(follow)['signin_skip_last'],today)
    async def test_global_skip_inactive_when_unified_time_disabled_or_task_independent(self):
        await self.b['update_settings']({'signin_global_skip_enabled':'1'})
        aid=await self.create()
        self.assertFalse(self.b['_effective_signin_skip'](self.row(aid))['enabled'])
        await self.b['update_settings']({'signin_global_enabled':'1','signin_global_start':'00:05','signin_global_end':'00:41'})
        independent=await self.create(signin_independent=1,signin_skip_enabled=1,signin_skip_min_days=3,signin_skip_max_days=5)
        self.assertTrue(self.b['_effective_signin_skip'](self.row(independent))['enabled'])
        self.assertEqual(self.b['_effective_signin_skip'](self.row(independent))['scope'],'task')
    async def test_task_skip_config_change_resets_plan_and_settings_validation(self):
        aid=await self.create(signin_skip_enabled=1,signin_skip_min_days=7,signin_skip_max_days=11)
        today=self.now.strftime('%Y-%m-%d')
        self.b['conn'].execute("UPDATE automations SET signin_skip_key='t:7:11',signin_skip_next='2026-11-10',signin_skip_last=? WHERE id=?",(today,aid)); self.b['conn'].commit()
        await self.b['update_auto'](aid,self.b['AutoIn'](name='fixture',target='@dummy',command='/sign',
            signin_skip_enabled=1,signin_skip_min_days=3,signin_skip_max_days=5))
        row=self.row(aid)
        self.assertEqual((row['signin_skip_key'],row['signin_skip_next'],row['signin_skip_last']),('','',''))
        with self.assertRaises(HTTPException):
            await self.b['update_settings']({'signin_global_skip_min_days':'12','signin_global_skip_max_days':'7'})
        self.assertEqual(self.b['get_setting']('signin_global_skip_min_days','7'),'7')
        await self.b['update_settings']({'signin_global_skip_enabled':'1','signin_global_skip_min_days':'8','signin_global_skip_max_days':'12'})
        self.assertEqual((self.b['get_setting']('signin_global_skip_enabled'),self.b['get_setting']('signin_global_skip_min_days'),self.b['get_setting']('signin_global_skip_max_days')),('1','8','12'))
    async def test_global_settings_change_clears_follower_skip_state(self):
        aid=await self.create()
        self.b['conn'].execute("UPDATE automations SET signin_skip_key='g:7:11',signin_skip_next='2026-11-10',signin_skip_last='' WHERE id=?",(aid,)); self.b['conn'].commit()
        await self.b['update_settings']({'signin_global_skip_enabled':'1','signin_global_skip_min_days':'7','signin_global_skip_max_days':'11'})
        row=self.row(aid)
        self.assertEqual((row['signin_skip_key'],row['signin_skip_next'],row['signin_skip_last']),('','',''))
    async def test_list_exposes_effective_skip_and_skip_today(self):
        aid=await self.create(signin_skip_enabled=1,signin_skip_min_days=7,signin_skip_max_days=11)
        today=self.now.strftime('%Y-%m-%d')
        self.b['conn'].execute("UPDATE automations SET signin_skip_key='t:7:11',signin_skip_next=?,signin_skip_last=? WHERE id=?",('2026-11-08',today,aid)); self.b['conn'].commit()
        item=(await self.b['list_autos']())['autos'][0]
        self.assertTrue(item['effective_skip_enabled'])
        self.assertEqual((item['effective_skip_min_days'],item['effective_skip_max_days'],item['skip_scope'],item['skip_today'],item['skip_next_day']),
                         (7,11,'task',True,'2026-11-08'))
    async def test_summary_reports_skipped_without_failed_notification(self):
        aid=await self.create(signin_skip_enabled=1)
        other=await self.create()
        await self.b['update_settings']({'signin_global_enabled':'1','signin_global_start':'00:05','signin_global_end':'00:41',
            'signin_global_skip_enabled':'1'})
        today=self.now.strftime('%Y-%m-%d')
        self.b['conn'].execute("UPDATE automations SET signin_skip_key='g:7:11',signin_skip_next=?,signin_skip_last=? WHERE id=?",('2026-11-08',today,aid))
        self.b['conn'].execute("UPDATE automations SET last_at=?,signin_success_mask=1 WHERE id=?",(today,other))
        self.b['conn'].commit()
        self.assertTrue(self.b['_maybe_notify_global_signin_summary']())
        args=self.b['notify_event'].call_args.args
        self.assertEqual(args[0],'success')
        self.assertIn('周期跳过 1',args[2])
        self.assertIn('周期跳过：fixture',args[2])
        self.assertNotIn('未执行：fixture',args[2])


if __name__=='__main__': unittest.main()
