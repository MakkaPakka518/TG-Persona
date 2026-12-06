"""统一时间/任务图标/上次结果：只用内存数据库与假运行时。"""
import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
from test_backend import load_backend, HTTPException


class GlobalWindowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b=load_backend()
        self.now=datetime(2026,10,30,9,0,tzinfo=timezone.utc)
        self.b['now_local']=lambda:self.now
        self.other_plans={(99,'2026-10-30'):1}
        self.b['account_registry']=SimpleNamespace(accounts={
            'default':SimpleNamespace(signin_plans=self.b['signin_plans']),
            'other':SimpleNamespace(signin_plans=self.other_plans)})
        self.b['DEFAULTS']={'signin_global_enabled':'0','signin_global_start':'00:05','signin_global_end':'00:41',
            'signin_global_second_enabled':'0','signin_global_second_start':'12:00','signin_global_second_end':'12:30',
            'signin_global_window_mode':'all'}
        self.b['SETTING_KEYS']=list(self.b['DEFAULTS'])+['tz']
    def tearDown(self):self.b['conn'].close()
    async def create(self,**extra):
        return (await self.b['create_auto'](self.b['AutoIn'](name='fixture',target='@dummy',command='/sign',**extra)))['id']
    def row(self,aid):return self.b['conn'].execute('SELECT * FROM automations WHERE id=?',(aid,)).fetchone()
    async def window(self,start='09:00',end='10:00',enabled='1'):
        await self.b['update_settings']({'signin_global_enabled':enabled,'signin_global_start':start,'signin_global_end':end})
    async def test_default_off_preserves_individual_window(self):
        aid=await self.create(win_start='08:00',win_end='12:00')
        self.assertEqual(self.b['_effective_signin_window'](self.row(aid)),('08:00','12:00'))
    async def test_global_overrides_start_and_deadline_but_not_saved_fields(self):
        aid=await self.create(win_start='08:00',win_end='12:00')
        await self.window('09:15','10:30')
        a=self.row(aid)
        self.assertEqual(self.b['_effective_signin_window'](a),('09:15','10:30'))
        self.assertEqual(a['win_start'],'08:00')
        deadline=self.b['_signin_deadline'](a,self.now)
        self.assertEqual(datetime.fromtimestamp(deadline,timezone.utc).strftime('%H:%M'),'10:30')
    async def test_global_outside_window_prevents_old_individual_schedule(self):
        aid=await self.create(win_start='08:00',win_end='12:00')
        await self.window('00:05','00:41')
        self.b['_signin_tick']()
        self.assertNotIn(aid,self.b['_auto_running'])
    async def test_global_window_clears_all_plans_without_cancelling_task(self):
        aid=await self.create()
        self.b['signin_plans'][(aid,'2026-10-30')]=500
        sentinel=object();self.b['_auto_running'][aid]=sentinel
        await self.window()
        self.assertEqual(self.b['signin_plans'],{})
        self.assertEqual(self.other_plans,{})
        self.assertIs(self.b['_auto_running'][aid],sentinel)
        self.b['_auto_running'].clear()
    async def test_invalid_window_does_not_partially_change_settings(self):
        await self.window()
        for data in ({'signin_global_start':'11:00','signin_global_end':'10:00'},{'signin_global_enabled':'2'},{'signin_global_end':'24:00'}):
            with self.subTest(data=data),self.assertRaises(HTTPException):await self.b['update_settings'](data)
        self.assertEqual(self.b['get_setting']('signin_global_start'),'09:00')
        self.assertEqual(self.b['get_setting']('signin_global_enabled'),'1')
    async def test_task_icon_persists_and_copies(self):
        aid=await self.create(icon_url='https://example.invalid/icon.png')
        copied=(await self.b['duplicate_auto'](aid))['id']
        self.assertEqual(self.row(copied)['icon_url'],'https://example.invalid/icon.png')
        for bad in ('javascript:alert(1)','data:image/png;base64,aaa','https://user:password@example.invalid/icon.png','https://[bad'):
            with self.subTest(bad=bad),self.assertRaises(HTTPException):await self.create(icon_url=bad)
    async def test_list_has_effective_window_and_last_result(self):
        aid=await self.create()
        self.b['add_hit']('signin',False,rule_id=-aid,reply='fixture rejection',detail={'error':'rejected'})
        await self.window()
        item=(await self.b['list_autos']())['autos'][0]
        self.assertTrue(item['uses_global_window'])
        self.assertEqual(item['effective_win_start'],'09:00')
        self.assertEqual(item['effective_window_mode'],'all')
        self.assertEqual(item['signin_window_count'],1)
        self.assertEqual(item['last_result']['reply'],'fixture rejection')
        self.assertEqual(item['last_result']['ok'],0)
    async def test_global_window_not_applied_to_other_task_types(self):
        aid=await self.create(type='keepalive',reply_text='hi',poll_interval=60)
        await self.window()
        item=(await self.b['list_autos']())['autos'][0]
        self.assertFalse(item['uses_global_window'])
        self.assertEqual(item['effective_win_start'],'08:00')

    async def test_follow_global_plus_second_window_runs_each_slot(self):
        aid=await self.create(signin_second_enabled=1,signin_second_start='12:10',signin_second_end='12:20')
        await self.window('00:05','00:41')
        row=self.row(aid)
        self.assertEqual(self.b['_signin_windows'](row),[('00:05','00:41'),('12:10','12:20')])
        queued=[]
        self.b['_queue_auto']=lambda task_id:queued.append(task_id) or True
        self.now=self.now.replace(hour=0,minute=10)
        with patch.object(self.b['random'],'randint',return_value=10):
            self.b['_signin_tick']()
        self.assertEqual(queued,[aid])
        today=self.now.strftime('%Y-%m-%d')
        self.b['conn'].execute("UPDATE automations SET last_at=?,signin_success_mask=1,retry_count=0,retry_day='',last_status='success' WHERE id=?",(today,aid));self.b['conn'].commit()
        self.now=self.now.replace(hour=12,minute=15)
        with patch.object(self.b['random'],'randint',return_value=735):
            self.b['_signin_tick']()
        self.assertEqual(queued,[aid,aid])

    async def test_independent_task_never_uses_global_window(self):
        aid=await self.create(win_start='08:00',win_end='09:00',signin_independent=1,
                              signin_second_enabled=1,signin_second_start='13:00',signin_second_end='14:00',
                              signin_window_mode='all')
        await self.window('00:05','00:41')
        row=self.row(aid)
        self.assertEqual(self.b['_signin_windows'](row),[('08:00','09:00'),('13:00','14:00')])
        listed=(await self.b['list_autos']())['autos'][0]
        self.assertFalse(listed['uses_global_window'])
        self.assertEqual(listed['effective_windows'],[('08:00','09:00'),('13:00','14:00')])

    async def test_adding_second_window_preserves_first_success_and_reopens_summary(self):
        aid=await self.create()
        today=self.now.strftime('%Y-%m-%d')
        self.b['conn'].execute("UPDATE automations SET last_at=?,signin_success_mask=1 WHERE id=?",(today,aid));self.b['conn'].commit()
        self.b['set_setting']('signin_summary_day',today)
        await self.b['update_auto'](aid,self.b['AutoIn'](name='fixture',target='@dummy',command='/sign',
            signin_second_enabled=1,signin_second_start='12:09',signin_second_end='12:28'))
        row=self.row(aid)
        self.assertEqual((row['last_at'],row['signin_success_mask']),(today,1))
        self.assertEqual(self.b['get_setting']('signin_summary_day'),'')

    async def test_custom_windows_replace_legacy_and_validate(self):
        aid=await self.create(win_start='08:00',win_end='09:00',
            signin_windows='[["08:00","09:00"],["12:00","13:00"],["18:00","19:00"]]',
            signin_window_mode='all',signin_second_enabled=0)
        row=self.row(aid)
        self.assertEqual(self.b['_signin_windows'](row),
                         [('08:00','09:00'),('12:00','13:00'),('18:00','19:00')])
        for bad in ('not-json','{"a":1}','[["12:00","11:00"]]','[["bad","10:00"]]'):
            with self.subTest(bad=bad),self.assertRaises(HTTPException):
                await self.b['update_auto'](aid,self.b['AutoIn'](name='fixture',target='@dummy',
                    command='/sign',signin_windows=bad))

    async def test_new_task_defaults_to_random_single_window(self):
        aid=await self.create(win_start='08:00',win_end='09:00',signin_second_enabled=1,
            signin_second_start='12:00',signin_second_end='13:00')
        row=self.row(aid)
        self.assertEqual(row['signin_window_mode'],'random')
        self.assertEqual(len(self.b['_signin_windows'](row)),1)
        self.assertEqual(self.b['_signin_required_mask'](row),1)

    async def test_global_all_rule_overrides_task_random(self):
        aid=await self.create(win_start='08:00',win_end='09:00',
            signin_windows='[["08:00","09:00"],["12:00","13:00"],["18:00","19:00"]]',
            signin_window_mode='random')
        await self.b['update_settings']({'signin_global_enabled':'1','signin_global_start':'00:05',
            'signin_global_end':'00:41','signin_global_window_mode':'all'})
        row=self.row(aid)
        self.assertEqual(self.b['_signin_window_mode'](row),'all')
        self.assertEqual(self.b['_signin_windows'](row),
                         [('00:05','00:41'),('12:00','13:00'),('18:00','19:00')])
        self.assertEqual(self.b['_signin_required_mask'](row),7)

    async def test_global_random_rule_picks_one_from_all_effective_windows(self):
        aid=await self.create(win_start='08:00',win_end='09:00',
            signin_windows='[["08:00","09:00"],["12:00","13:00"],["18:00","19:00"]]',
            signin_window_mode='all')
        await self.b['update_settings']({'signin_global_enabled':'1','signin_global_start':'00:05',
            'signin_global_end':'00:41','signin_global_second_enabled':'1',
            'signin_global_second_start':'12:00','signin_global_second_end':'12:30',
            'signin_global_window_mode':'random'})
        row=self.row(aid)
        self.assertEqual(self.b['_signin_window_mode'](row),'random')
        self.assertEqual(self.b['_signin_required_mask'](row),1)
        windows=self.b['_signin_windows'](row)
        self.assertEqual(len(windows),1)
        self.assertIn(windows[0],[('00:05','00:41'),('12:00','12:30'),
                                  ('12:00','13:00'),('18:00','19:00')])
        self.assertEqual(self.b['_signin_windows'](row),windows)

    async def test_global_task_rule_follows_each_task_mode(self):
        all_id=await self.create(win_start='08:00',win_end='09:00',
            signin_windows='[["08:00","09:00"],["12:00","13:00"]]',signin_window_mode='all')
        random_id=await self.create(win_start='08:00',win_end='09:00',
            signin_windows='[["08:00","09:00"],["12:00","13:00"]]',signin_window_mode='random')
        await self.b['update_settings']({'signin_global_enabled':'1','signin_global_start':'00:05',
            'signin_global_end':'00:41','signin_global_window_mode':'task'})
        self.assertEqual(self.b['_signin_windows'](self.row(all_id)),
                         [('00:05','00:41'),('12:00','13:00')])
        self.assertEqual(len(self.b['_signin_windows'](self.row(random_id))),1)

    async def test_global_mode_validation_and_default(self):
        self.assertEqual(self.b['get_setting']('signin_global_window_mode','all'),'all')
        with self.assertRaises(HTTPException):
            await self.b['update_settings']({'signin_global_window_mode':'bad'})
        self.assertEqual(self.b['get_setting']('signin_global_window_mode','all'),'all')

    async def test_random_mode_picks_one_window_per_day(self):
        aid=await self.create(win_start='08:00',win_end='09:00',
            signin_windows='[["08:00","09:00"],["12:00","13:00"],["18:00","19:00"]]',
            signin_window_mode='random')
        row=self.row(aid)
        windows=self.b['_signin_windows'](row)
        self.assertEqual(len(windows),1)
        self.assertIn(windows[0],[('08:00','09:00'),('12:00','13:00'),('18:00','19:00')])
        # 同一天多次查询必须稳定，避免重复签到或漂移。
        self.assertEqual(self.b['_signin_windows'](row),windows)
        self.assertEqual(self.b['_signin_required_mask'](row),1)

    async def test_all_mode_requires_every_window(self):
        aid=await self.create(win_start='08:00',win_end='09:00',
            signin_windows='[["08:00","09:00"],["12:00","13:00"]]',signin_window_mode='all')
        row=self.row(aid)
        self.assertEqual(self.b['_signin_windows'](row),[('08:00','09:00'),('12:00','13:00')])
        self.assertEqual(self.b['_signin_required_mask'](row),3)

    async def test_global_second_window_followers_inherit_both_windows(self):
        aid=await self.create(win_start='08:00',win_end='09:00')
        await self.b['update_settings']({'signin_global_enabled':'1','signin_global_start':'00:05',
            'signin_global_end':'00:41','signin_global_second_enabled':'1',
            'signin_global_second_start':'12:00','signin_global_second_end':'12:30'})
        row=self.row(aid)
        self.assertEqual(self.b['_signin_windows'](row),[('00:05','00:41'),('12:00','12:30')])
        self.assertEqual(self.b['_signin_required_mask'](row),3)

    async def test_global_second_window_validation_rejects_bad_range(self):
        with self.assertRaises(HTTPException):
            await self.b['update_settings']({'signin_global_second_enabled':'1',
                'signin_global_second_start':'12:30','signin_global_second_end':'12:00'})
        with self.assertRaises(HTTPException):
            await self.b['update_settings']({'signin_global_second_enabled':'1',
                'signin_global_second_start':'bad','signin_global_second_end':'12:30'})

    async def test_random_mode_only_fires_in_picked_window(self):
        aid=await self.create(win_start='08:00',win_end='09:00',
            signin_windows='[["08:00","09:00"],["12:00","13:00"],["18:00","19:00"]]',
            signin_window_mode='random')
        row=self.row(aid)
        picked=self.b['_signin_windows'](row)[0]
        queued=[]
        self.b['_queue_auto']=lambda task_id:queued.append(task_id) or True
        # 换到非选中窗口的时刻不应入队。
        other=('12:00','13:00') if picked!=('12:00','13:00') else ('08:00','09:00')
        self.now=self.now.replace(hour=int(other[0][:2]),minute=int(other[0][3:])+1)
        with patch.object(self.b['random'],'randint',return_value=0):
            self.b['_signin_tick']()
        self.assertEqual(queued,[])
        # 换到选中窗口内应计划并入队。
        self.now=self.now.replace(hour=int(picked[0][:2]),minute=int(picked[0][3:])+1)
        with patch.object(self.b['random'],'randint',return_value=self.now.hour*60+self.now.minute):
            self.b['_signin_tick']()
        self.assertEqual(queued,[aid])


if __name__=='__main__':unittest.main()
