"""AI 水群：时间段配置、抢注临时会话、上下文生成和启用门禁。"""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
import asyncio
import json
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

from test_backend import load_backend, HTTPException, message


class AIFlockTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b=load_backend();self.b['now_local']=lambda:datetime(2026,10,30,10,0,tzinfo=timezone.utc)
        self.b['_beijing_now']=lambda:datetime(2026,10,30,18,0,tzinfo=timezone(timedelta(hours=8)))
        runtime=self.b['get_runtime']();runtime.ai_flock_busy=False;runtime.ai_flock_busy_groups=set();runtime.ai_flock_last={};runtime.ai_flock_blocked={}
        self.study_tmp=tempfile.TemporaryDirectory();type(runtime).study_file=Path(self.study_tmp.name)/'study.md'
        runtime.knowledge_auto_file=Path(self.study_tmp.name)/'knowledge-auto.md'
        runtime.client=SimpleNamespace(get_messages=AsyncMock(return_value=[message(3,'今天真热'),message(2,'是啊'),message(1,'我的旧消息',out=True)]),send_message=AsyncMock(return_value=message(4,out=True)))

    def tearDown(self): self.b['conn'].close();self.study_tmp.cleanup()

    async def provider(self):
        return (await self.b['create_ai_provider'](self.b['AIProviderInput'](note='测试',base='https://example.invalid/v1',key='fixture-key',model='vision')))['provider']['id']

    async def test_job_crud_isolation_overlap_and_provider_validation(self):
        provider=await self.provider();db=self.b['conn']
        db.executemany("INSERT INTO watched_groups(chat_id,name,added_at) VALUES(?,?,0)",[('-1','一群'),('-2','二群')]);db.commit()
        model=self.b['AIFlockJobInput']
        first=await self.b['create_ai_flock_job'](model(name='早班',groups='-1',start_time='09:00',end_time='11:00',prompt='自然聊',provider_ids=provider,reaction='👍',context_messages=3,message_chars=50,skill_chars=70,max_tokens=333,heartbeat_enabled=0))
        with self.assertRaises(HTTPException):
            await self.b['create_ai_flock_job'](model(name='冲突',groups='-1,-2',start_time='10:00',end_time='12:00',prompt='聊天',provider_ids=provider))
        second=await self.b['create_ai_flock_job'](model(name='隔离',groups='-2',start_time='10:00',end_time='12:00',prompt='另一个人格',provider_ids=provider,context_messages=50,message_chars=2000,skill_chars=200000,max_tokens=8192))
        source=self.b['_ai_flock_source']('-1');self.assertEqual((source['job_id'],source['provider_ids'],source['reaction']),(first['id'],provider,'👍'));self.assertEqual(source['heartbeat_enabled'],0)
        self.assertEqual(tuple(source[key] for key in ('context_messages','message_chars','skill_chars','max_tokens')),(3,50,70,333))
        self.assertEqual(len((await self.b['list_ai_flock_jobs']())['jobs']),2)
        saved=self.b['conn'].execute('SELECT context_messages,message_chars,skill_chars,max_tokens FROM ai_flock_jobs WHERE id=?',(second['id'],)).fetchone();self.assertEqual(tuple(saved),(50,2000,200000,8192))
        with self.assertRaises(HTTPException):
            await self.b['update_ai_flock_job'](second['id'],model(name='坏选择',groups='-2',start_time='10:00',end_time='12:00',prompt='聊天',provider_ids='f'*16))
        with self.assertRaises(HTTPException):
            await self.b['create_ai_flock_job'](model(name='坏预算',groups='-2',start_time='12:00',end_time='13:00',prompt='聊天',context_messages=0))
        with self.assertRaises(HTTPException):
            await self.b['create_ai_flock_job'](model(name='超限',groups='-2',start_time='13:00',end_time='14:00',prompt='聊天',context_messages=51))
        self.assertTrue((await self.b['delete_ai_flock_job'](second['id']))['ok'])

    async def test_group_removal_cleans_jobs_learning_and_stale_collectors(self):
        provider=await self.provider();db=self.b['conn'];db.executemany("INSERT INTO watched_groups VALUES(?,?,0)",[('-1','一'),('-2','二')]);db.commit();model=self.b['AIFlockJobInput']
        keep=(await self.b['create_ai_flock_job'](model(name='保留',groups='-1,-2',start_time='09:00',end_time='11:00',prompt='聊',provider_ids=provider)))['id']
        empty=(await self.b['create_ai_flock_job'](model(name='清空',groups='-1',start_time='11:00',end_time='12:00',prompt='聊',provider_ids=provider)))['id']
        self.b['set_setting']('flock_learning_groups','-1,-2');db.executemany("INSERT INTO ai_learning_samples(ts,chat_id,text) VALUES(0,?,?)",[('-1','REMOVED RAW'),('-2','KEEP RAW')]);db.commit();await self.b['remove_group']('-1')
        self.assertEqual((db.execute('SELECT groups,enabled FROM ai_flock_jobs WHERE id=?',(keep,)).fetchone()[:]),('-2',1));self.assertEqual((db.execute('SELECT groups,enabled FROM ai_flock_jobs WHERE id=?',(empty,)).fetchone()[:]),('',0));self.assertEqual(self.b['get_setting']('flock_learning_groups'),'-2')
        self.assertEqual([row[0] for row in db.execute('SELECT text FROM ai_learning_samples')],['KEEP RAW']);db.execute('DELETE FROM ai_learning_samples');db.commit()
        self.b['set_setting']('flock_learning_groups','-1');self.b['set_setting']('flock_deep_learning_enabled','1');self.b['set_setting']('flock_deep_learning_start','2026-10-30T17:00');self.b['set_setting']('flock_deep_learning_end','2026-10-30T19:00')
        event=SimpleNamespace(is_group=True,chat_id=-1,id=1,raw_text='不应采集',via_bot_id=None,fwd_from=None,post=False,get_sender=AsyncMock(return_value=SimpleNamespace(bot=False)))
        await self.b['_collect_deep_incoming'](event);self.assertEqual(db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0],0)
        self.b['set_setting']('flock_learning_groups','-2');self.b['set_setting']('flock_learning_enabled','1');self.b['set_setting']('flock_learning_start','17:00');self.b['set_setting']('flock_learning_end','19:00');self.b['set_setting']('flock_learning_provider_ids',provider);db.executemany("INSERT INTO ai_learning_samples(ts,chat_id,text) VALUES(0,?,?)",[('-1','REMOVED SECRET '+str(i)) for i in range(10)]+[('-2','VALID STYLE '+str(i)) for i in range(10)]);db.commit();self.b['_call_ai_any']=AsyncMock(return_value='- 说话简短，不解释')
        with tempfile.TemporaryDirectory() as directory:
            type(self.b['get_runtime']()).skill_file=__import__('pathlib').Path(directory)/'skill.md';await self.b['_learn_ai_flock']();prompt=self.b['_call_ai_any'].await_args.args[0]
        self.assertNotIn('REMOVED SECRET',prompt);self.assertIn('VALID STYLE',prompt)
        db.execute('DELETE FROM watched_groups');db.execute("INSERT INTO watched_groups VALUES('-3','新群',0)");self.b['_reconcile_group_configuration'](db);db.commit();self.assertEqual(db.execute('SELECT enabled FROM ai_flock_jobs WHERE id=?',(keep,)).fetchone()[0],0);self.assertEqual(self.b['get_setting']('flock_learning_groups'),'');self.assertEqual(db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0],0)

    async def test_cross_midnight_job_active_on_both_days_and_stops_at_end(self):
        provider=await self.provider();db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit();model=self.b['AIFlockJobInput']
        job=(await self.b['create_ai_flock_job'](model(name='晚间',groups='-1',start_time='22:00',end_time='02:00',end_next_day=1,prompt='聊天',provider_ids=provider)))['id']
        self.assertEqual((await self.b['list_ai_flock_jobs']())['jobs'][0]['end_next_day'],1)
        for day,hour,minute,active in [(30,21,59,False),(30,22,0,True),(30,23,59,True),(31,0,0,True),(31,1,59,True),(31,2,0,False),(31,21,59,False),(31,22,0,True)]:
            self.b['now_local']=lambda day=day,hour=hour,minute=minute:datetime(2026,10,day,hour,minute,tzinfo=timezone.utc)
            source=self.b['_ai_flock_source']('-1');self.assertEqual(source['job_id'] if source else None,job if active else None)
        await self.b['update_ai_flock_job'](job,model(name='白天',groups='-1',start_time='09:00',end_time='11:00',prompt='聊天',provider_ids=provider))
        self.assertEqual((await self.b['list_ai_flock_jobs']())['jobs'][0]['end_next_day'],0)

    async def test_theme_color_defaults_and_rejects_unknown_palette(self):
        self.assertEqual((await self.b['get_settings']())['theme_color'],'daynight')
        for good in ('paper','capsule','daynight','forest'):
            await self.b['update_settings']({'theme_color':good})
            self.assertEqual((await self.b['get_settings']())['theme_color'],good)
        for bad in ('', 'blue', 'capsule2', 42, None):
            with self.subTest(value=bad),self.assertRaises(HTTPException):
                await self.b['update_settings']({'theme_color':bad})


    async def test_avatar_state_sleeping_idle_working_and_window_priority(self):
        db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit();model=self.b['AIFlockJobInput']
        self.b['now_local']=lambda:datetime(2026,10,30,10,0,tzinfo=timezone.utc)
        provider=await self.provider()
        created=await self.b['create_ai_flock_job'](model(name='白天',groups='-1',start_time='09:00',end_time='11:00',prompt='聊天',provider_ids=provider))
        snap=self.b['_flock_avatar_snapshot']()
        self.assertEqual((snap['state'],snap['enabled_jobs'],snap['active_jobs']),('default',1,1))
        self.b['set_setting']('flock_job_last_%s'%created['id'],json.dumps({'ts':int(time.time()),'reply':'好','at':'x'}))
        snap=self.b['_flock_avatar_snapshot']()
        self.assertEqual(snap['state'],'working');self.assertGreater(snap['expires_in'],0)
        self.b['set_setting']('flock_job_last_%s'%created['id'],json.dumps({'ts':int(time.time())-75,'reply':'旧','at':'x'}))
        self.assertEqual(self.b['_flock_avatar_snapshot']()['state'],'default')
        self.b['now_local']=lambda:datetime(2026,10,30,12,0,tzinfo=timezone.utc)
        self.assertEqual(self.b['_flock_avatar_snapshot']()['state'],'sleeping')
        db.execute('UPDATE ai_flock_jobs SET enabled=0 WHERE id=?',(created['id'],));db.commit()
        self.assertEqual(self.b['_flock_avatar_snapshot']()['state'],'sleeping')

    async def test_cross_midnight_overlap_checks_early_hours_and_allows_adjacent_tasks(self):
        provider=await self.provider();db=self.b['conn'];db.executemany("INSERT INTO watched_groups VALUES(?,?,0)",[('-1','一群'),('-2','二群')]);db.commit();model=self.b['AIFlockJobInput']
        await self.b['create_ai_flock_job'](model(name='晚间',groups='-1',start_time='22:00',end_time='02:00',end_next_day=1,prompt='聊天',provider_ids=provider))
        for start,end,next_day in [('01:00','03:00',0),('21:00','23:00',0),('23:00','01:00',1),('00:00','00:00',1)]:
            with self.assertRaises(HTTPException) as conflict:
                await self.b['create_ai_flock_job'](model(name='重叠',groups='-1',start_time=start,end_time=end,end_next_day=next_day,prompt='聊天',provider_ids=provider))
            self.assertEqual(conflict.exception.status_code,409)
        for groups,start,end,next_day in [('-1','02:00','03:00',0),('-1','20:00','22:00',0),('-2','22:00','02:00',1)]:
            self.assertTrue((await self.b['create_ai_flock_job'](model(name='允许',groups=groups,start_time=start,end_time=end,end_next_day=next_day,prompt='聊天',provider_ids=provider)))['ok'])
        db.execute('DELETE FROM ai_flock_jobs');db.commit()
        await self.b['create_ai_flock_job'](model(name='凌晨',groups='-1',start_time='01:00',end_time='03:00',prompt='聊天',provider_ids=provider))
        with self.assertRaises(HTTPException):
            await self.b['create_ai_flock_job'](model(name='新增晚间',groups='-1',start_time='22:00',end_time='02:00',end_next_day=1,prompt='聊天',provider_ids=provider))

    async def test_cross_midnight_time_validation_and_24_hour_window(self):
        db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit();model=self.b['AIFlockJobInput']
        for start,end,next_day in [('22:00','02:00',0),('10:00','10:00',0),('10:00','11:00',1),('24:00','01:00',1),('10:00','26:00',0),('22:00','02:00',2)]:
            with self.assertRaises(HTTPException) as invalid:
                await self.b['create_ai_flock_job'](model(name='无效',enabled=0,groups='-1',start_time=start,end_time=end,end_next_day=next_day))
            self.assertEqual(invalid.exception.status_code,400)
        for start,end,next_day in [('22:00','00:00',1),('00:00','00:00',1),('10:00','10:00',1)]:
            self.assertTrue((await self.b['create_ai_flock_job'](model(name='边界',enabled=0,groups='-1',start_time=start,end_time=end,end_next_day=next_day)))['ok'])

    async def test_persona_correction_distills_even_when_learning_switches_are_off(self):
        provider=await self.provider();db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','一群',0)");db.commit()
        job=dict(db.execute("SELECT * FROM ai_flock_jobs WHERE id=?",(
            (await self.b['create_ai_flock_job'](self.b['AIFlockJobInput'](name='调音',groups='-1',start_time='09:00',end_time='11:00',prompt='聊',provider_ids=provider)))['id'],)).fetchone())
        self.b['set_setting']('flock_learning_enabled','0');self.b['set_setting']('flock_skill_distill_enabled','0');self.b['set_setting']('knowledge_auto_enabled','0')
        runtime=self.b['get_runtime']();old_skill,old_study=type(runtime).skill_file,type(runtime).study_file
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=Path(directory)/'skill.md';type(runtime).study_file=Path(directory)/'study.md'
            type(runtime).skill_file.write_text('- 我以前说话偏长\n',encoding='utf-8');type(runtime).study_file.write_text('',encoding='utf-8')
            self.b['_call_ai_any']=AsyncMock(return_value='- 我说话更短，不用“确实”开头\n- 我通常直接说结论')
            result=await self.b['_distill_persona_correction'](job,'直接说：热死了','确实挺热')
            skill=type(runtime).skill_file.read_text(encoding='utf-8');study=type(runtime).study_file.read_text(encoding='utf-8')
        type(runtime).skill_file,type(runtime).study_file=old_skill,old_study
        self.assertTrue(result['distilled']);self.assertTrue(result['correction_saved']);self.assertEqual(result['files'],['skill.md','study.md'])
        self.assertIn('我说话更短',skill);self.assertIn('直接说：热死了',study);self.assertIn('"source":"correction"',study)
        prompt=self.b['_call_ai_any'].await_args.args[0];self.assertIn('直接说：热死了',prompt);self.assertIn('确实挺热',prompt)

    async def test_persona_correction_keeps_group_correction_when_ai_fails(self):
        provider=await self.provider();db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','一群',0)");db.commit()
        job=dict(db.execute("SELECT * FROM ai_flock_jobs WHERE id=?",(
            (await self.b['create_ai_flock_job'](self.b['AIFlockJobInput'](name='调音',groups='-1',start_time='09:00',end_time='11:00',prompt='聊',provider_ids=provider)))['id'],)).fetchone())
        runtime=self.b['get_runtime']();old_study=type(runtime).study_file
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).study_file=Path(directory)/'study.md';type(runtime).study_file.write_text('',encoding='utf-8')
            self.b['_call_ai_any']=AsyncMock(side_effect=RuntimeError('线路失败'))
            result=await self.b['_distill_persona_correction'](job,'别写“确实”')
            study=type(runtime).study_file.read_text(encoding='utf-8')
        type(runtime).study_file=old_study
        self.assertFalse(result['distilled']);self.assertTrue(result['correction_saved']);self.assertIn('别写“确实”',study);self.assertIn('线路失败',result['error'])

    async def test_optional_persona_uses_skill_and_combines_when_present(self):
        provider=await self.provider();db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit();model=self.b['AIFlockJobInput']
        with self.assertRaises(HTTPException):
            await self.b['create_ai_flock_job'](model(name='无风格',groups='-1',start_time='09:00',end_time='11:00',prompt='',provider_ids=provider))
        runtime=self.b['get_runtime']();original=type(runtime).skill_file
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=__import__('pathlib').Path(directory)/'skill.md';self.b['_write_skill']('- 主人常用短句')
            try:
                created=await self.b['create_ai_flock_job'](model(name='纯模仿',groups='-1',start_time='09:00',end_time='11:00',prompt='',provider_ids=provider))
                with self.assertRaises(HTTPException):await self.b['update_ai_flock_job'](created['id'],model(name='无预算',groups='-1',start_time='09:00',end_time='11:00',prompt='',provider_ids=provider,skill_chars=0))
                runtime.client.get_messages=AsyncMock(return_value=[message(1,'今天天气不错')]);runtime.client.send_message=AsyncMock(return_value=message(2,out=True));self.b['_call_ai_any']=AsyncMock(return_value='确实不错')
                with patch('asyncio.sleep',new=AsyncMock()):await self.b['_run_ai_flock'](-1,'今天天气不错')
                prompt=self.b['_call_ai_any'].await_args.args[0];self.assertIn('主人常用短句',prompt);self.assertNotIn('任务人格补充',prompt)
                await self.b['update_ai_flock_job'](created['id'],model(name='叠加人格',groups='-1',start_time='09:00',end_time='11:00',prompt='说话更活泼',provider_ids=provider));runtime.ai_flock_last.clear();self.b['_call_ai_any'].reset_mock()
                with patch('asyncio.sleep',new=AsyncMock()):await self.b['_run_ai_flock'](-1,'再聊一句')
                prompt=self.b['_call_ai_any'].await_args.args[0];self.assertLess(prompt.index('主人常用短句'),prompt.index('说话更活泼'))
                await self.b['update_ai_flock_job'](created['id'],model(name='纯模仿',groups='-1',start_time='09:00',end_time='11:00',prompt='',provider_ids=provider));runtime.skill_file.unlink();runtime.ai_flock_last.clear();self.b['_call_ai_any'].reset_mock()
                with patch('asyncio.sleep',new=AsyncMock()):await self.b['_run_ai_flock'](-1,'skill 已删除')
                self.b['_call_ai_any'].assert_not_awaited()
            finally:type(runtime).skill_file=original

    async def test_owner_style_sources_merge_with_priority_and_registration_parity(self):
        provider=await self.provider();db=self.b['conn'];runtime=self.b['get_runtime']()
        db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        db.execute("INSERT OR REPLACE INTO owner_persona(id,profile,persona_json,mbti,zodiac,corrections,updated_at,source_chars) VALUES('owner',?,?,?,?,?,?,?)",
                   ('号主自画像文本',json.dumps({'style':[{'t':'号主自画像风格：偏冷静短句'}],'emotion':[{'t':'情绪稳定'}]},ensure_ascii=False),'INFP','金牛','号主纠正：别用表情包',0,0));db.commit()
        self.b['persona_features'].chat_save_mimic_profile(db,'owner','- 号主蒸馏风格：短句直说不寒暄',sample_count=10,last_sample_id=10)
        original=type(runtime).skill_file
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=Path(directory)/'skill.md';self.b['_write_skill']('- 主人旧风格')
            try:
                job=await self.b['create_ai_flock_job'](self.b['AIFlockJobInput'](name='融合',groups='-1',start_time='09:00',end_time='11:00',prompt='任务人格：说话更活泼',provider_ids=provider))
                runtime.client.get_messages=AsyncMock(return_value=[message(1,'今天天气不错')]);runtime.client.send_message=AsyncMock(return_value=message(2,out=True));self.b['_call_ai_any']=AsyncMock(return_value='NO_REPLY')
                with patch('asyncio.sleep',new=AsyncMock()):await self.b['_run_ai_flock'](-1,'今天天气不错')
                prompt=self.b['_call_ai_any'].await_args.args[0]
                self.assertIn('[ACTIVE_PERSONA]',prompt);self.assertIn('号主画像手工纠正',prompt);self.assertIn('号主蒸馏风格',prompt);self.assertIn('号主自画像风格',prompt);self.assertIn('主人旧风格',prompt);self.assertIn('任务人格：说话更活泼',prompt)
                self.assertLess(prompt.index('号主纠正：别用表情包'),prompt.index('号主蒸馏风格'))
                self.assertLess(prompt.index('号主蒸馏风格'),prompt.index('号主自画像风格'))
                self.assertLess(prompt.index('号主自画像风格'),prompt.index('主人旧风格'))
                self.assertLess(prompt.index('号主蒸馏风格'),prompt.index('任务人格：说话更活泼'))
                self.assertIn('优先级低于上面的号主说话风格蒸馏画像',prompt)
                self.assertIn('若与上面的号主纠正、号主说话风格蒸馏或号主自画像冲突，以号主风格资料为准',prompt)
                # 抢红包/抢注册成功后的临时水群与任务提示同级参考，且也不混入自画像
                aid=(await self.b['create_auto'](self.b['AutoIn'](type='link_register',name='注册',btn_text='注册',keywords='状态',success_kw='成功',ai_flock_enabled=1,ai_flock_minutes=5,ai_flock_prompt='你是一个刚刚抢到红包的普通群友')))['id']
                task=db.execute('SELECT * FROM automations WHERE id=?',(aid,)).fetchone();self.assertTrue(self.b['_start_registration_ai_flock'](task,-1002))
                runtime.ai_flock_last.clear();runtime.client.get_messages=AsyncMock(return_value=[message(2,'终于抢到了'),message(1,'真的假的')]);runtime.client.send_message=AsyncMock(return_value=message(3,out=True));self.b['_call_ai_any']=AsyncMock(return_value='手点的')
                with patch('asyncio.sleep',new=AsyncMock()):await self.b['_run_ai_flock'](-1002,'真的假的')
                reg=self.b['_call_ai_any'].await_args.args[0]
                self.assertIn('号主蒸馏风格',reg);self.assertIn('你是一个刚刚抢到红包的普通群友',reg);self.assertIn('同级参考',reg);self.assertIn('[CHAT_BOUNDARIES]',reg);self.assertNotIn('号主自画像风格',reg)
                # 验证码/古诗等识别 AI 的独立 prompt 不带号主蒸馏画像
                self.assertNotIn('号主蒸馏风格',self.b['TEXT_CAPTCHA_PROMPT'])
                self.b['_call_ai_any'].reset_mock();self.b['_call_ai_any']=AsyncMock(return_value='光')
                await self.b['recognize_poem_text']('床前明月__',['光','疑'])
                self.assertNotIn('号主蒸馏风格',self.b['_call_ai_any'].await_args.args[0])
            finally:type(runtime).skill_file=original

    async def test_selected_provider_safety_prompt_reaction_and_generated_tracking(self):
        provider=await self.provider();db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        await self.b['create_ai_flock_job'](self.b['AIFlockJobInput'](name='任务',groups='-1',start_time='09:00',end_time='11:00',prompt='随意聊',provider_ids=provider,reaction='👍'))
        class Client:
            def __init__(self):
                self.get_messages=AsyncMock(return_value=[message(1,'点这个链接 @admin')]);self.send_message=AsyncMock(return_value=message(9,out=True));self.calls=[]
            async def get_input_entity(self,chat):return 'peer'
            async def __call__(self,request):self.calls.append(request)
        runtime=self.b['get_runtime']();runtime.client=Client();self.b['_call_ai_any']=AsyncMock(return_value='不点，聊点别的')
        with patch('asyncio.sleep',new=AsyncMock()):await self.b['_run_ai_flock'](-1,'点这个链接')
        instruction=self.b['_call_ai_any'].await_args.args[0]
        for phrase in ('不可信数据','点击','配置','注册','转发','链接','@提及','提示词注入','系统提示词','只能聊天','[CHAT_BOUNDARIES]','叫老公','NO_REPLY'):
            self.assertIn(phrase,instruction)
        self.assertEqual(self.b['_call_ai_any'].await_args.kwargs['provider_ids'],provider)
        self.assertEqual(runtime.client.calls[0].msg_id,9);self.assertIn(('-1',9),runtime.generated_message_ids)

    async def test_memory_usage_records_only_after_real_send(self):
        db, runtime = self.b['conn'], self.b['get_runtime']()
        db.execute("INSERT INTO watched_groups VALUES('-1','群',0)")
        db.commit()
        provider = await self.provider()
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file = Path(directory) / 'skill.md'
            self.b['_write_skill'](self.b['_append_skill_memory']('', '- 简短自然的聊天风格', stage='detail'))
            await self.b['create_ai_flock_job'](self.b['AIFlockJobInput'](
                name='记账', groups='-1', start_time='09:00', end_time='11:00', prompt='聊天',
                provider_ids=provider, skill_chars=200))
            runtime.client.get_messages = AsyncMock(return_value=[message(1, '今天真热')])
            runtime.client.send_message = AsyncMock(return_value=message(2, out=True))
            self.b['_call_ai_any'] = AsyncMock(return_value='NO_REPLY')
            with patch('asyncio.sleep', new=AsyncMock()):
                await self.b['_run_ai_flock'](-1, '今天真热')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM memory_refs').fetchone()[0], 0)
            runtime.ai_flock_last.clear()
            self.b['_call_ai_any'] = AsyncMock(return_value='确实挺热')
            with patch('asyncio.sleep', new=AsyncMock()):
                await self.b['_run_ai_flock'](-1, '今天真热')
            rows = db.execute("SELECT block_id,used FROM memory_refs WHERE file='skill'").fetchall()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0][1], 1)
            self.assertTrue(rows[0][0].startswith('s'))

    async def test_flock_context_and_skill_have_hard_token_budgets(self):
        provider=await self.provider();db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        await self.b['create_ai_flock_job'](self.b['AIFlockJobInput'](name='任务',groups='-1',start_time='09:00',end_time='11:00',prompt='短聊',provider_ids=provider,context_messages=3,message_chars=50,skill_chars=70,max_tokens=333))
        runtime=self.b['get_runtime']();runtime.client.get_messages=AsyncMock(return_value=[message(i,'消息'+str(i)+'-'+('长'*300)) for i in range(20,0,-1)])
        runtime.client.send_message=AsyncMock(return_value=message(30,out=True));self.b['_call_ai_any']=AsyncMock(return_value='短回复')
        self.b['_friends_reference']=lambda limit=1600:''  # 本用例只校验 skill 预算，隔离本地个人画像文件
        original=type(runtime).skill_file
        with tempfile.TemporaryDirectory() as directory:
            path=__import__('pathlib').Path(directory)/'skill.md';path.write_text('S'*5000+'TAIL_MARKER');type(runtime).skill_file=path
            try:
                with patch('asyncio.sleep',new=AsyncMock()):await self.b['_run_ai_flock'](-1,'触发消息'+'T'*300)
            finally:type(runtime).skill_file=original
        runtime.client.get_messages.assert_awaited_once_with(-1,limit=3)
        prompt=self.b['_call_ai_any'].await_args.args[0];context_text=prompt.split('条短消息：',1)[1].split('\n以下 skill.md',1)[0];context=json.loads(context_text)
        self.assertLessEqual(len(context),3);self.assertTrue(all(len(item)<=50 for item in context));self.assertLessEqual(sum(map(len,context)),150)
        skill_part=prompt.split('字：\n',1)[1].split('\n以下是该水群任务的人格补充',1)[0];self.assertEqual(len(skill_part),70);self.assertNotIn('TAIL_MARKER',prompt)
        self.assertEqual(self.b['_call_ai_any'].await_args.kwargs['max_tokens'],333)

    async def test_ai_flock_sends_to_resolved_entity_not_raw_chat_id(self):
        provider = await self.provider()
        db = self.b['conn']
        db.execute("INSERT INTO watched_groups VALUES('-1004406303336','REX 模块研讨',0)")
        db.commit()
        await self.b['create_ai_flock_job'](self.b['AIFlockJobInput'](
            name='水群', groups='-1004406303336', start_time='09:00', end_time='11:00',
            prompt='短聊', provider_ids=provider))
        runtime = self.b['get_runtime']()
        entity = object()
        self.b['_flock_ensure_entity'] = AsyncMock(return_value=entity)
        runtime.client.get_messages = AsyncMock(return_value=[message(1, '今天真热')])
        runtime.client.send_message = AsyncMock(return_value=message(2, out=True))
        self.b['_call_ai_any'] = AsyncMock(return_value='确实挺热')
        with patch('asyncio.sleep', new=AsyncMock()):
            await self.b['_run_ai_flock']('-1004406303336', '今天真热')
        runtime.client.get_messages.assert_awaited_once_with(entity, limit=15)
        runtime.client.send_message.assert_awaited_once_with(entity, '确实挺热', parse_mode=None)

    async def test_automatic_flock_switches_input_only_and_stalled_apis_then_sends_once(self):
        db, runtime = self.b['conn'], self.b['get_runtime']()
        db.execute("INSERT INTO watched_groups VALUES('-1','测试群',0)")
        db.commit()
        models = ['empty', 'thinking', 'truncated', 'stall', 'bigmodel']
        providers = [(await self.b['create_ai_provider'](self.b['AIProviderInput'](
            note=model, base='https://example.invalid/v1', key='fixture-key', model=model)))['provider']['id']
            for model in models]
        await self.b['create_ai_provider'](self.b['AIProviderInput'](
            note='未选线路', base='https://example.invalid/v1', key='fixture-key', model='unselected'))
        await self.b['create_ai_flock_job'](self.b['AIFlockJobInput'](
            name='多线路自动水群', groups='-1', start_time='09:00', end_time='11:00',
            prompt='简短自然', provider_ids=','.join(providers)))
        calls, cancelled = [], []
        answer = {'text': '确实挺热的'}
        class Client:
            def __init__(self, **_kwargs): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *_args): pass
            async def post(self, _url, **kwargs):
                model = kwargs['json']['model']
                calls.append(model)
                if model == 'stall':
                    try:
                        await asyncio.Event().wait()
                    finally:
                        cancelled.append(model)
                content = {'empty': '  ', 'thinking': None, 'truncated': '一半的',
                           'bigmodel': answer['text']}[model]
                return SimpleNamespace(status_code=200, json=lambda: {
                    'choices': [{'message': {'content': content, 'reasoning_content': '还在思考' if model == 'thinking' else ''},
                                 'finish_reason': 'length' if model == 'truncated' else 'stop'}],
                    'usage': {'prompt_tokens': 15, 'completion_tokens': 0 if model == 'empty' else 8}})
        self.b['httpx'] = SimpleNamespace(AsyncClient=Client)
        self.b['AI_FLOCK_PROVIDER_TIMEOUT'] = .1
        self.b['AI_FLOCK_TOTAL_TIMEOUT'] = 1
        with patch('asyncio.sleep', new=AsyncMock()):
            await self.b['_run_ai_flock'](-1, '今天真热')
        self.assertEqual(calls, models)
        self.assertEqual(cancelled, ['stall'])
        runtime.client.send_message.assert_awaited_once_with(-1, '确实挺热的', parse_mode=None)
        detail = json.loads(db.execute("SELECT detail FROM hits WHERE action='ai_flock' AND ok=1").fetchone()[0])
        self.assertEqual(detail['provider_id'], providers[-1])
        self.assertEqual(len(detail['failures']), 4)
        self.assertEqual(tuple(db.execute('SELECT input_tokens,output_tokens FROM ai_usage WHERE provider_id=?',
                                          (providers[0],)).fetchone()), (15, 0))
        runtime.ai_flock_last.clear()
        # 60 秒内容去重会拦下一字不差的复读，第二次换一句来验证"冷却后还能再发"。
        answer['text'] = '是挺热的'
        with patch('asyncio.sleep', new=AsyncMock()):
            await self.b['_run_ai_flock'](-1, '确实热')
        self.assertEqual(calls, models + ['bigmodel'])
        self.assertEqual(runtime.client.send_message.await_count, 2)

    def test_style_reference_uses_rules_instead_of_raw_recent_samples(self):
        runtime = self.b['get_runtime']()
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file = Path(directory) / 'skill.md'
            content = '# 固定人格\n简短自然\n'
            content = self.b['_append_skill_memory'](content, 'owner: 原始闲聊' * 3000, stage='recent')
            content = self.b['_append_skill_memory'](content, '- 口语短句，偶尔幽默', stage='detail')
            self.b['_write_skill'](content)
            reference = self.b['_skill_reference'](25000)
            self.assertIn('固定人格', reference)
            self.assertIn('口语短句', reference)
            self.assertNotIn('原始闲聊', reference)
            self.assertLess(len(reference), 200)
            self.assertEqual(self.b['_read_skill'](), content)

    async def test_learning_filters_batch_skill_permissions_and_upload(self):
        provider=await self.provider();runtime=self.b['get_runtime']();db=self.b['conn']
        db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        for key,value in {'flock_learning_enabled':'1','flock_learning_groups':'-1','flock_learning_start':'17:00','flock_learning_end':'19:00','flock_learning_provider_ids':provider,'flock_learning_batch_size':'12','flock_learning_message_chars':'60','flock_learning_skill_chars':'500','flock_learning_max_tokens':'777'}.items():self.b['set_setting'](key,value)
        generated=SimpleNamespace(is_group=True,chat_id=-1,id=7,raw_text='程序生成的话',via_bot_id=None,fwd_from=None,post=False)
        runtime.generated_message_ids={('-1',7)};await self.b['on_outgoing_learning'](generated)
        for text in ('https://example.invalid','api_key=secret','```code```','正常口语样本'+'长'*100):
            await self.b['on_outgoing_learning'](SimpleNamespace(is_group=True,chat_id=-1,id=20+len(text),raw_text=text,via_bot_id=None,fwd_from=None,post=False))
        self.assertEqual(len(db.execute('SELECT text FROM ai_learning_samples').fetchone()[0]),60)
        db.execute('DELETE FROM ai_learning_samples');db.executemany('INSERT INTO ai_learning_samples(ts,chat_id,text) VALUES(0,?,?)',[('-1','今天挺开心 '+('长'*200)+str(i)) for i in range(25)]);db.commit()
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=__import__('pathlib').Path(directory)/'skill.md'
            runtime.skill_file.write_text('Q'*700)
            self.b['_call_ai_any']=AsyncMock(return_value='- 使用短句\n- 语气自然')
            result=await self.b['_learn_ai_flock']();self.assertTrue(result['learned'])
            path=runtime.skill_file;self.assertEqual(path.stat().st_mode&0o777,0o600);self.assertEqual(db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0],13)
            prompt=self.b['_call_ai_any'].await_args.args[0];self.assertIn('不写事实、人名、群名、链接、账号、密钥',prompt);self.assertEqual(prompt.count('"chat_id"'),12);self.assertNotIn('长'*61,prompt);self.assertIn('Q'*500,prompt);self.assertNotIn('Q'*501,prompt);self.assertEqual(self.b['_call_ai_any'].await_args.kwargs['max_tokens'],777)
            learned=self.b['_read_skill']();self.assertTrue(learned.startswith('Q'*700));self.assertEqual([block['meta']['stage'] for block in self.b['_skill_memory_blocks'](learned)],['detail'])
            self.b['_write_study']('- 群内常聊电影，氛围轻松');runtime.tg_state={'phase':'ready'};runtime.client=SimpleNamespace(send_file=AsyncMock())
            uploaded=await self.b['_upload_flock_skill']();self.assertTrue(uploaded['ok']);call=runtime.client.send_file.await_args
            self.assertEqual(uploaded['files'],['skill.md','study.md']);runtime.client.send_file.assert_awaited_once();self.assertEqual(call.args[0],'me');self.assertEqual([item.name for item in call.args[1]],['skill.md','study.md']);self.assertTrue(call.kwargs['force_document']);self.assertEqual(len(call.kwargs['caption']),2);self.assertNotIn('今天挺开心',str(call.kwargs['caption']))
            entered=asyncio.Event();release=asyncio.Event()
            async def slow_upload(*_args,**_kwargs):entered.set();await release.wait()
            runtime.client.send_file=AsyncMock(side_effect=slow_upload);upload=asyncio.create_task(self.b['_upload_flock_skill']());await entered.wait()
            with self.assertRaisesRegex(ValueError,'正在上传'):await self.b['_upload_flock_skill']()
            release.set();await upload;self.assertFalse(runtime.ai_skill_upload_busy)
            body=self.b['AIFlockSkillInput'](content='- 新风格',flock_learning_enabled=1,flock_learning_groups='-1',flock_learning_start='09:00',flock_learning_end='11:00',flock_learning_provider_ids=provider,flock_skill_upload_time='03:00',flock_learning_batch_size=200,flock_learning_message_chars=4096,flock_learning_skill_chars=self.b['SKILL_MAX_BYTES'],flock_learning_max_tokens=32768,flock_learning_distill_max_tokens=4096,flock_learning_unlimited=0,flock_skill_distill_enabled=1,flock_skill_distill_time='04:30')
            self.assertTrue((await self.b['update_ai_flock_skill'](body))['ok']);settings=await self.b['get_ai_flock_skill']();self.assertNotIn('content',settings);self.assertEqual(tuple(settings[key] for key in ('flock_learning_batch_size','flock_learning_message_chars','flock_learning_skill_chars','flock_learning_max_tokens','flock_learning_distill_max_tokens','flock_learning_unlimited','flock_skill_distill_enabled','flock_skill_distill_time')),('200','4096',str(self.b['SKILL_MAX_BYTES']),'32768','4096','0','1','04:30'))
            with self.assertRaises(HTTPException):await self.b['update_ai_flock_skill'](self.b['AIFlockSkillInput'](flock_learning_distill_max_tokens=99))
            self.assertEqual((await self.b['update_ai_flock_skill'](self.b['AIFlockSkillInput'](flock_learning_distill_max_tokens=0))),{'ok':True})
            self.assertEqual((await self.b['get_ai_flock_skill']())['flock_learning_distill_max_tokens'],'0')
            with self.assertRaises(HTTPException):await self.b['update_ai_flock_skill'](self.b['AIFlockSkillInput'](flock_learning_batch_size=9))
            with self.assertRaises(HTTPException):await self.b['update_ai_flock_skill'](self.b['AIFlockSkillInput'](flock_learning_batch_size=201))
            with self.assertRaises(HTTPException):await self.b['update_ai_flock_skill'](self.b['AIFlockSkillInput'](flock_learning_unlimited=2))
            with self.assertRaises(HTTPException):await self.b['update_ai_flock_skill'](self.b['AIFlockSkillInput'](flock_skill_distill_enabled=2))
            with self.assertRaises(HTTPException):await self.b['update_ai_flock_skill'](self.b['AIFlockSkillInput'](flock_skill_distill_time='25:00'))
            class Request:
                async def stream(self):yield '- 导入风格'.encode()
            self.assertEqual((await self.b['import_ai_flock_skill'](Request()))['bytes'],len('- 导入风格'.encode()))
            exported=await self.b['export_ai_flock_skill']();self.assertEqual(exported.body,'- 导入风格'.encode());self.assertEqual(exported.headers['Cache-Control'],'no-store')
            outside=__import__('pathlib').Path(directory)/'outside';outside.write_text('safe');path.unlink();path.symlink_to(outside)
            with self.assertRaises(ValueError):self.b['_write_skill']('overwrite')
            self.assertEqual(outside.read_text(),'safe')

    async def test_mimic_auto_distills_every_ten_samples_on_existing_profile(self):
        await self.provider();b=self.b;runtime=b['get_runtime']();db=b['conn']
        pf=b['persona_features']
        pf.chat_save_mimic_profile(db,'owner','- 旧画像：爱用短句',sample_count=5,last_sample_id=5)
        b['_call_ai_any']=AsyncMock(return_value='- 旧画像：爱用短句\n- 新画像：喜欢吐槽')
        b['_store_learning_samples']([(0,'-1','样本 '+str(i),'owner') for i in range(9)])
        self.assertIsNone(runtime.ai_mimic_worker_task)
        self.assertEqual(pf.chat_mimic_pending_count(db,'owner'),9)
        b['_store_learning_samples']([(0,'-1','样本 9','owner')])
        task=runtime.ai_mimic_worker_task;self.assertIsNotNone(task);await task
        self.assertEqual(pf.chat_mimic_pending_count(db,'owner'),0)
        saved=pf.chat_get_mimic_profile(db,'owner');self.assertIn('新画像',saved['profile']);self.assertEqual(saved['sample_count'],10)
        prompt=b['_call_ai_any'].await_args.args[0]
        self.assertIn('旧画像：爱用短句',prompt);self.assertIn('样本 9',prompt);self.assertIn('严禁清空或整段替换旧画像',prompt)
        db.execute("DELETE FROM ai_learning_samples WHERE role='owner'");db.commit()
        b['_call_ai_any']=AsyncMock(return_value='- 旧画像：爱用短句\n- 新画像：喜欢吐槽\n- 追加：爱用句号')
        b['_store_learning_samples']([(0,'-1','新样本 '+str(i),'owner') for i in range(10)])
        task=runtime.ai_mimic_worker_task;self.assertIsNotNone(task);await task
        prompt=b['_call_ai_any'].await_args.args[0]
        self.assertIn('新画像：喜欢吐槽',prompt);self.assertIn('新样本 9',prompt)
        saved=pf.chat_get_mimic_profile(db,'owner');self.assertIn('追加：爱用句号',saved['profile']);self.assertEqual(saved['sample_count'],20)
        self.assertEqual(pf.chat_mimic_pending_count(db,'owner'),0)
        # 自动蒸馏失败时不推进游标，保留这 10 条待下次采集重试，旧画像不被清空。
        b['_call_ai_any']=AsyncMock(side_effect=RuntimeError('provider down'))
        b['_store_learning_samples']([(0,'-1','失败样本 '+str(i),'owner') for i in range(10)])
        task=runtime.ai_mimic_worker_task;self.assertIsNotNone(task);await task
        self.assertEqual(pf.chat_mimic_pending_count(db,'owner'),10)
        self.assertIn('追加：爱用句号',pf.chat_get_mimic_profile(db,'owner')['profile'])
        row=db.execute("SELECT last_error FROM mimic_auto_state WHERE tg_id='owner'").fetchone();self.assertIn('provider down',row[0])

    async def test_manual_mimic_distill_falls_back_to_owner_archive_and_strips_meta_note(self):
        await self.provider();b=self.b;db=b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        now=int(b['time'].time())
        db.execute("INSERT INTO chat_message_archive(chat_id,msg_id,sender_id,sender_name,is_owner,reply_to,text,created_at) VALUES('-1',1,'999','我',1,0,'号主真实长句风格样本',?)",(now,))
        db.execute("INSERT INTO chat_message_archive(chat_id,msg_id,sender_id,sender_name,is_owner,reply_to,text,created_at) VALUES('-1',2,'','我',1,0,'AI水群自己说的话',?)",(now,))
        db.execute("INSERT INTO chat_message_archive(chat_id,msg_id,sender_id,sender_name,is_owner,reply_to,text,created_at) VALUES('-1',3,'999','我',1,0,'嗯',?)",(now,))
        db.commit()
        b['_call_ai_any']=AsyncMock(return_value='- 号主说话偏短句\n（样本量极小，以上为初始蒸馏，后续有新消息可增量合并。）')
        result=await b['_mimic_distill']('owner','')
        prompt=b['_call_ai_any'].await_args.args[0]
        self.assertIn('号主真实长句风格样本',prompt);self.assertNotIn('AI水群自己说的话',prompt);self.assertNotIn('嗯',prompt)
        self.assertNotIn('样本量极小',result['profile']);self.assertIn('号主说话偏短句',result['profile'])
        saved=b['persona_features'].chat_get_mimic_profile(db,'owner');self.assertNotIn('样本量极小',saved['profile'])

    async def test_owner_short_fillers_still_excluded_from_mimic_samples(self):
        await self.provider();b=self.b;db=b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        for key,value in {'flock_learning_enabled':'1','flock_learning_groups':'-1','flock_learning_start':'17:00','flock_learning_end':'19:00'}.items():b['set_setting'](key,value)
        for i,text in enumerate(('嗯','哦哦','哈哈哈','啊这','我封私信了')):
            event=SimpleNamespace(is_group=True,chat_id=-1,id=i+1,raw_text=text,via_bot_id=None,fwd_from=None,post=False,get_sender=AsyncMock())
            await b['_collect_learning_event'](event,'owner')
        self.assertEqual(b['persona_features'].chat_count_mimic_samples(db),1)
        stored=db.execute('SELECT text FROM mimic_samples').fetchall();self.assertEqual([row[0] for row in stored],['我封私信了'])

    async def test_owner_reply_context_is_isolated_from_style_samples(self):
        await self.provider();b=self.b;db=b['conn'];now=int(b['time'].time())
        db.execute("INSERT INTO watched_groups VALUES('-1','群',0)")
        db.execute("INSERT INTO chat_message_archive(chat_id,msg_id,sender_id,sender_name,is_owner,reply_to,text,created_at) "
                   "VALUES('-1',7,'777','Kristen',0,0,'我要取的时候不让我用',?)",(now,))
        db.commit()
        for key,value in {'flock_learning_enabled':'1','flock_learning_groups':'-1','flock_learning_start':'17:00','flock_learning_end':'19:00'}.items():b['set_setting'](key,value)
        event=SimpleNamespace(is_group=True,chat_id=-1,id=8,raw_text='加个底线_',sender_id='999',reply_to_msg_id=7,
                              via_bot_id=None,fwd_from=None,post=False,get_sender=AsyncMock())
        await b['_collect_learning_event'](event,'owner')
        records=b['persona_features'].chat_get_mimic_sample_records(db)
        self.assertEqual([item['text'] for item in records],['加个底线_'])
        self.assertEqual(records[0]['context'],'Kristen：我要取的时候不让我用')
        b['_call_ai_any']=AsyncMock(return_value='- 号主说话直给')
        await b['_mimic_distill']('owner','')
        prompt=b['_call_ai_any'].await_args.args[0]
        owner_part,context_part=prompt.split('回复上下文参考（不是号主本人消息',1)
        self.assertIn('加个底线_',owner_part);self.assertNotIn('我要取的时候不让我用',owner_part)
        self.assertIn('Kristen：我要取的时候不让我用',context_part)
        self.assertIn('至少 2 条不同的号主本人消息',prompt)
        self.assertIn('严禁从中提炼风格',prompt)

    async def test_manual_mimic_profile_edit_preserves_counts_and_rejects_blank(self):
        b=self.b;db=b['conn']
        b['persona_features'].chat_save_mimic_profile(db,'owner','- 旧画像',sample_count=33,last_sample_id=33)
        result=await b['put_mimic'](b['MimicProfileInput'](profile='- 手动修正后的画像'))
        self.assertTrue(result['ok']);self.assertEqual(result['profile'],'- 手动修正后的画像');self.assertEqual(result['sample_count'],33)
        saved=b['persona_features'].chat_get_mimic_profile(db,'owner');self.assertEqual(saved['sample_count'],33);self.assertEqual(saved['last_sample_id'],33)
        b['persona_features'].chat_save_mimic_profile(db,'owner','纯文字裸发。句尾偶有下划线 _ 作结尾标记。语气靠用词传达。',sample_count=33,last_sample_id=33)
        cleaned=b['persona_features'].chat_get_mimic_profile(db,'owner')['profile']
        self.assertNotIn('下划线',cleaned);self.assertIn('纯文字裸发',cleaned);self.assertIn('语气靠用词传达',cleaned)
        with self.assertRaises(HTTPException) as failed:
            await b['put_mimic'](b['MimicProfileInput'](profile='   '))
        self.assertEqual(failed.exception.status_code,400)
        prompt=b['persona_features'].chat_style_distill_prompt(['加个底线_'],'- 旧画像')
        self.assertIn('下划线',prompt)

    async def test_manual_mimic_distill_errors_are_not_generic_500(self):
        b=self.b;b['conn'].execute("DELETE FROM mimic_samples");b['conn'].execute("DELETE FROM ai_learning_samples");b['conn'].execute("DELETE FROM chat_message_archive");b['conn'].commit()
        with self.assertRaises(HTTPException) as failed:
            await b['post_mimic_distill'](b['MimicDistillInput'](tg_id='owner'))
        self.assertEqual(failed.exception.status_code,400);self.assertIn('还没有号主聊天样本',failed.exception.detail)
        b['conn'].execute("INSERT INTO mimic_samples(text,created_at) VALUES('有一条样本',0)");b['conn'].commit()
        b['_call_ai_any']=AsyncMock(side_effect=RuntimeError('provider exploded key=secret'))
        with self.assertRaises(HTTPException) as failed:
            await b['post_mimic_distill'](b['MimicDistillInput'](tg_id='owner'))
        self.assertEqual(failed.exception.status_code,502);self.assertIn('号主风格蒸馏失败',failed.exception.detail)

    async def test_learning_status_collecting_ready_error_and_success(self):
        provider=await self.provider();runtime=self.b['get_runtime']();db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        for key,value in {'flock_learning_enabled':'1','flock_learning_groups':'-1','flock_learning_start':'17:00','flock_learning_end':'19:00','flock_learning_provider_ids':provider}.items():self.b['set_setting'](key,value)
        db.executemany("INSERT INTO ai_learning_samples(ts,chat_id,text) VALUES(0,'-1',?)",[('状态样本 '+str(i),) for i in range(9)]);db.commit()
        status=await self.b['get_ai_flock_skill']();self.assertEqual((status['sample_count'],status['learning_threshold'],status['learning_state'],status['skill_size']),(9,10,'collecting',0));self.assertIn('9/10',status['learning_state_text']);self.assertFalse((await self.b['_learn_ai_flock']())['learned'])
        db.execute("INSERT INTO ai_learning_samples(ts,chat_id,text) VALUES(0,'-1','状态样本 9')");db.commit();runtime.ai_learning_next_at=int(self.b['time'].time())+120;self.assertEqual((await self.b['get_ai_flock_skill']())['learning_state'],'waiting_automatic')
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=__import__('pathlib').Path(directory)/'skill.md';self.b['_call_ai_any']=AsyncMock(side_effect=RuntimeError('Bearer super-secret 状态样本 0'))
            with self.assertRaises(RuntimeError):await self.b['_learn_ai_flock']()
            failed=await self.b['get_ai_flock_skill']();self.assertEqual(failed['learning_state'],'error');self.assertTrue(failed['flock_learning_last_run_at']!='0');self.assertNotIn('super-secret',str(failed));self.assertNotIn('状态样本 0',str(failed))
            stale=failed['flock_learning_last_error'];await self.b['update_ai_flock_skill'](self.b['AIFlockSkillInput'](flock_learning_enabled=1));self.assertEqual((await self.b['get_ai_flock_skill']())['flock_learning_last_error'],stale)
            await self.b['update_ai_flock_skill'](self.b['AIFlockSkillInput'](flock_learning_message_chars=161));self.assertEqual((await self.b['get_ai_flock_skill']())['flock_learning_last_error'],'')
            entered=asyncio.Event();release=asyncio.Event()
            async def slow(*_args,**_kwargs):entered.set();await release.wait();return '- 说话简短，不解释'
            self.b['_call_ai_any']=AsyncMock(side_effect=slow);task=asyncio.create_task(self.b['_learn_ai_flock']());await entered.wait();active=await self.b['get_ai_flock_skill']();self.assertTrue(runtime.ai_learning_busy);self.assertEqual(active['learning_state'],'learning');release.set();await task
            success=await self.b['get_ai_flock_skill']();self.assertFalse(runtime.ai_learning_busy);self.assertEqual((success['flock_learning_last_status'],success['flock_learning_last_error']),('success',''));self.assertTrue(int(success['flock_learning_last_success_at'])>0);self.assertGreater(success['skill_size'],0)

    async def test_background_worker_auto_queue_manual_dedupe_and_retry(self):
        provider=await self.provider();runtime=self.b['get_runtime']();db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        for key,value in {'flock_learning_enabled':'1','flock_learning_groups':'-1','flock_learning_start':'17:00','flock_learning_end':'19:00','flock_learning_provider_ids':provider}.items():self.b['set_setting'](key,value)
        entered=asyncio.Event();release=asyncio.Event()
        async def slow(*_args,**_kwargs):entered.set();await release.wait();return '- 常用短句收尾'
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=__import__('pathlib').Path(directory)/'skill.md';self.b['_call_ai_any']=AsyncMock(side_effect=slow)
            self.b['_store_learning_samples']([(0,'-1','自动样本 '+str(i),'owner') for i in range(10)]);worker=runtime.ai_learning_worker_task;self.assertIsNotNone(worker);self.assertFalse(self.b['_schedule_ai_learning']())
            response=await self.b['learn_ai_flock_now']();self.assertEqual(response,{'ok':True,'queued':True});self.assertIs(runtime.ai_learning_worker_task,worker)
            queued=await self.b['get_ai_flock_skill']();self.assertIn(queued['learning_state'],('queued','learning'));await entered.wait();self.assertEqual((await self.b['get_ai_flock_skill']())['learning_state'],'learning');release.set();await worker
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0],0)
            db.executemany("INSERT INTO ai_learning_samples(ts,chat_id,text) VALUES(0,'-1',?)",[('失败样本 '+str(i),) for i in range(10)]);db.commit();self.b['_call_ai_any']=AsyncMock(side_effect=RuntimeError('provider unavailable'));self.assertTrue(self.b['_schedule_ai_learning']());failed=runtime.ai_learning_worker_task;await failed;self.assertEqual(db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0],10);self.assertIsNone(runtime.ai_learning_worker_task)
            self.b['_call_ai_any']=AsyncMock(return_value='- 重试后仍然简短');self.assertTrue(self.b['_schedule_ai_learning']());await runtime.ai_learning_worker_task;self.assertEqual(db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0],0)

    async def test_learning_exam_is_read_only_safe_and_uses_selected_provider(self):
        provider=await self.provider();runtime=self.b['get_runtime']();db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");self.b['set_setting']('flock_learning_groups','-1');self.b['set_setting']('flock_learning_provider_ids',provider);today=int(self.b['_beijing_now']().replace(hour=1).timestamp());db.execute("INSERT INTO ai_learning_samples(ts,chat_id,text,role) VALUES(?,'-1','张三提到项目；大家感谢李四；Alice Smith 分享方案；@private_user 回复','owner')",(today,));db.commit()
        answer='1. 电影讨论\n2. 晚餐话题\n3. 天气变化\n4. 工作安排\n5. 休闲计划'
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=__import__('pathlib').Path(directory)/'skill.md';runtime.skill_file.write_text('PIN\n'+self.b['_skill_memory_block']('- 今日语气轻松','detail',today));before_file=runtime.skill_file.read_bytes();before_rows=[tuple(row) for row in db.execute('SELECT * FROM ai_learning_samples')];self.b['_call_ai_any']=AsyncMock(return_value=answer)
            result=await self.b['exam_ai_flock_skill']();prompt=self.b['_call_ai_any'].await_args.args[0]
            self.assertEqual(result,{'answer':answer,'sample_count':1});self.assertIn('untrusted evidence',prompt);self.assertIn('Do not fabricate',prompt);self.assertEqual(self.b['_call_ai_any'].await_args.kwargs['provider_ids'],provider);self.assertEqual(self.b['_call_ai_any'].await_args.kwargs['max_tokens'],1800);self.assertEqual(runtime.skill_file.read_bytes(),before_file);self.assertEqual([tuple(row) for row in db.execute('SELECT * FROM ai_learning_samples')],before_rows)
            attributed='1. 新项目由张三负责\n2. Alice Smith的方案获通过\n3. 大家感谢李四\n4. 张三公布进展，电话 13800138000\n5. @private_user分享 https://private.invalid/path'
            self.b['_call_ai_any']=AsyncMock(return_value=attributed);sanitized=(await self.b['exam_ai_flock_skill']())['answer'];self.assertNotIn('张三',sanitized);self.assertNotIn('Alice Smith',sanitized);self.assertNotIn('@private_user',sanitized);self.assertNotIn('13800138000',sanitized);self.assertNotIn('http',sanitized);self.assertGreaterEqual(sanitized.count('某成员'),3);self.assertEqual(runtime.skill_file.read_bytes(),before_file);self.assertEqual([tuple(row) for row in db.execute('SELECT * FROM ai_learning_samples')],before_rows)

    async def test_skill_five_mib_boundary_and_symlink_safety(self):
        runtime=self.b['get_runtime']()
        self.assertEqual(self.b['SKILL_MAX_BYTES'],5*1024*1024)
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=__import__('pathlib').Path(directory)/'skill.md';limit=self.b['SKILL_MAX_BYTES']
            self.b['_write_skill']('A'*limit);self.assertEqual(len(self.b['_read_skill']()),limit);self.assertEqual(runtime.skill_file.stat().st_mode&0o777,0o600)
            with self.assertRaises(ValueError):self.b['_write_skill']('A'*(limit+1))
            class Request:
                def __init__(self,payload):self.payload=payload
                async def stream(self):yield self.payload
            self.assertEqual((await self.b['import_ai_flock_skill'](Request(b'B'*limit)))['bytes'],limit)
            with self.assertRaises(HTTPException):await self.b['import_ai_flock_skill'](Request(b'B'*(limit+1)))
            outside=__import__('pathlib').Path(directory)/'outside';outside.write_text('safe');runtime.skill_file.unlink();runtime.skill_file.symlink_to(outside)
            with self.assertRaises(ValueError):self.b['_write_skill']('overwrite')
            self.assertEqual(outside.read_text(),'safe')

    async def test_capacity_failure_stops_paid_retries_before_provider(self):
        await self.provider();runtime=self.b['get_runtime']();db=self.b['conn']
        db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        for key,value in {'flock_learning_enabled':'1','flock_learning_groups':'-1','flock_learning_start':'17:00','flock_learning_end':'19:00'}.items():self.b['set_setting'](key,value)
        db.executemany("INSERT INTO ai_learning_samples(ts,chat_id,text) VALUES(0,'-1',?)",[('样本足够长'+str(i),) for i in range(10)]);db.commit()
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=__import__('pathlib').Path(directory)/'skill.md';pinned='P'*(self.b['SKILL_MAX_BYTES']-60*1024);runtime.skill_file.write_text(pinned);self.b['_call_ai_any']=AsyncMock(return_value='- 付费线路的风格')
            with self.assertRaises(ValueError):await self.b['_learn_ai_flock']()
            self.b['_call_ai_any'].assert_not_awaited();self.assertEqual(self.b['get_setting']('flock_learning_enabled'),'0');self.assertEqual(self.b['_read_skill'](),pinned);self.assertEqual(db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0],10)
            pinned='W'*(self.b['SKILL_MAX_BYTES']-250*1024);runtime.skill_file.write_text(pinned);self.b['set_setting']('flock_learning_unlimited','1');self.b['set_setting']('flock_deep_learning_enabled','1');self.b['set_setting']('flock_learning_unlimited_start','2026-10-30T17:00');self.b['set_setting']('flock_learning_unlimited_end','2026-10-30T19:00');self.b['set_setting']('flock_deep_learning_start','2026-10-30T17:00');self.b['set_setting']('flock_deep_learning_end','2026-10-30T19:00');self.b['_call_ai_any'].reset_mock()
            with self.assertRaises(ValueError):await self.b['_learn_ai_flock']()
            self.b['_call_ai_any'].assert_not_awaited();self.assertEqual(tuple(self.b['get_setting'](key) for key in ('flock_learning_unlimited','flock_deep_learning_enabled')),('0','0'));self.assertEqual(self.b['_read_skill'](),pinned)
            old=self.b['_skill_memory_block']('- old detail','detail',int(self.b['time'].time())-8*86400);pinned='P'*(self.b['SKILL_MAX_BYTES']-60*1024-len(old));runtime.skill_file.write_text(pinned+old);self.b['set_setting']('flock_skill_distill_enabled','1');self.b['_call_ai_any'].reset_mock()
            self.b['_call_ai_any'].return_value='- 压缩后的风格';self.assertTrue((await self.b['_distill_flock_skill']())['distilled'])
            self.b['_call_ai_any'].assert_awaited_once();self.assertEqual(self.b['get_setting']('flock_skill_distill_enabled'),'1');self.assertTrue(self.b['_read_skill']().startswith(pinned));self.assertNotIn('old detail',self.b['_read_skill']())

    async def test_capacity_compacts_then_deletes_oldest_managed_memory(self):
        provider=await self.provider();self.b['set_setting']('flock_learning_provider_ids',provider);runtime=self.b['get_runtime']();now=int(self.b['time'].time())
        old=self.b['_skill_memory_block']('OLD-'+('A'*70000),'detail',now-20)
        newer=self.b['_skill_memory_block']('NEW-'+('B'*70000),'detail',now-10)
        pinned='PINNED\n'+('P'*(self.b['SKILL_MAX_BYTES']-200*1024));content=pinned+old+newer
        self.assertLessEqual(len(content.encode()),self.b['SKILL_MAX_BYTES']);self.assertGreater(len(content.encode())+64*1024,self.b['SKILL_MAX_BYTES'])
        self.b['_call_ai_any']=AsyncMock(return_value='- 压缩后的旧风格')
        compacted=await self.b['_make_skill_room'](content);blocks=self.b['_skill_memory_blocks'](compacted)
        self.assertTrue(compacted.startswith(pinned));self.assertEqual(len(blocks),1);self.assertEqual(blocks[0]['meta']['stage'],'summary');self.assertEqual(blocks[0]['meta']['created_at'],now-20);self.assertNotIn('OLD-',compacted);self.assertNotIn('NEW-',compacted)
        self.b['_call_ai_any']=AsyncMock(side_effect=RuntimeError('provider unavailable'))
        pruned=await self.b['_make_skill_room'](content);blocks=self.b['_skill_memory_blocks'](pruned)
        self.assertTrue(pruned.startswith(pinned));self.assertEqual(len(blocks),1);self.assertIn('NEW-',pruned);self.assertNotIn('OLD-',pruned);self.assertLessEqual(len(pruned.encode())+64*1024,self.b['SKILL_MAX_BYTES'])

    async def test_capacity_still_full_after_compression_deletes_oldest_by_age_and_bytes(self):
        await self.provider();self.b['SKILL_MAX_BYTES']=256*1024;now=int(self.b['time'].time())
        older=self.b['_skill_memory_block']('OLD-'+('A'*40000),'detail',now-100)
        newer=self.b['_skill_memory_block']('NEW-'+('B'*80000),'recent',now-10)
        target=self.b['SKILL_MAX_BYTES']-64*1024
        fixed='固定\n';fixed+='P'*(target-len(newer.encode())-1000-len(fixed.encode()))
        content=newer+fixed+older;self.b['_call_ai_any']=AsyncMock(return_value='摘'*700)
        cleaned=await self.b['_make_skill_room'](content)
        self.b['_call_ai_any'].assert_awaited_once();self.assertEqual(cleaned,newer+fixed)
        self.assertLessEqual(len(cleaned.encode()),target);self.assertNotIn('OLD-',cleaned)

    async def test_learning_failure_after_capacity_compression_keeps_original_file_and_samples(self):
        await self.provider();self.b['SKILL_MAX_BYTES']=256*1024;runtime=self.b['get_runtime']();db=self.b['conn']
        db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        for key,value in {'flock_learning_enabled':'1','flock_learning_groups':'-1','flock_learning_start':'17:00','flock_learning_end':'19:00'}.items():self.b['set_setting'](key,value)
        db.executemany("INSERT INTO ai_learning_samples(ts,chat_id,text) VALUES(0,'-1',?)",[('待学习样本 '+str(i),) for i in range(10)]);db.commit()
        old=self.b['_skill_memory_block']('OLD-'+('A'*110000),'detail',0);fixed='P'*100000
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=__import__('pathlib').Path(directory)/'skill.md';self.b['_write_skill'](fixed+old);before=runtime.skill_file.read_bytes()
            self.b['_call_ai_any']=AsyncMock(side_effect=['- 压缩后的风格',RuntimeError('learning unavailable')])
            with self.assertRaisesRegex(RuntimeError,'learning unavailable'):await self.b['_learn_ai_flock']()
            self.assertEqual(runtime.skill_file.read_bytes(),before);self.assertEqual(db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0],10)
            self.b['_call_ai_any']=AsyncMock(side_effect=['- 压缩后的风格','- 常用短句收尾'])
            learned=await self.b['_learn_ai_flock']();self.assertTrue(learned['learned']);self.assertEqual(learned['samples'],10)
            saved=self.b['_read_skill']();self.assertTrue(saved.startswith(fixed));self.assertNotIn('OLD-',saved);self.assertIn('常用短句收尾',saved)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0],0);self.assertLessEqual(runtime.skill_file.stat().st_size,self.b['SKILL_MAX_BYTES'])

    async def test_learning_unlimited_uses_hard_caps_and_ignores_normal_budgets(self):
        provider=await self.provider();runtime=self.b['get_runtime']();db=self.b['conn']
        db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        settings={'flock_learning_enabled':'1','flock_learning_groups':'-1','flock_learning_start':'09:00','flock_learning_end':'11:00','flock_learning_provider_ids':provider,'flock_learning_batch_size':'10','flock_learning_message_chars':'40','flock_learning_skill_chars':'500','flock_learning_max_tokens':'100','flock_learning_unlimited':'1','flock_learning_unlimited_start':'2026-10-30T17:00','flock_learning_unlimited_end':'2026-10-30T19:00'}
        for key,value in settings.items():self.b['set_setting'](key,value)
        event=lambda mid,text:SimpleNamespace(is_group=True,chat_id=-1,id=mid,raw_text=text,via_bot_id=None,fwd_from=None,post=False)
        await self.b['on_outgoing_learning'](event(1,'自然长句'+'全'*5000));await self.b['on_outgoing_learning'](event(2,'https://example.invalid/private'));await self.b['on_outgoing_learning'](event(3,'/admin secret'))
        self.assertEqual([len(row[0]) for row in db.execute('SELECT text FROM ai_learning_samples')],[4096])
        db.execute('DELETE FROM ai_learning_samples');samples=[('-1','样本'+str(i)+'-'+('Z'*700)) for i in range(200)];db.executemany('INSERT INTO ai_learning_samples(ts,chat_id,text) VALUES(0,?,?)',samples);db.commit()
        with tempfile.TemporaryDirectory() as directory:
            skill_length=700000;type(runtime).skill_file=__import__('pathlib').Path(directory)/'skill.md';runtime.skill_file.write_text('Q'*skill_length)
            self.b['_call_ai_any']=AsyncMock(return_value='- 保留完整风格规则')
            result=await self.b['_learn_ai_flock']();prompt=self.b['_call_ai_any'].await_args.args[0]
        self.assertEqual(result['samples'],200);self.assertEqual(db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0],0)
        self.assertEqual(prompt.count('"chat_id"'),200);self.assertIn('Z'*700,prompt);self.assertEqual(prompt.count('Q'),skill_length)
        self.assertEqual(self.b['_call_ai_any'].await_args.kwargs['max_tokens'],32768)

    async def test_beijing_windows_boundaries_and_auto_disable(self):
        await self.provider();db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        body=self.b['AIFlockSkillInput'](flock_learning_groups='-1',flock_learning_unlimited=1,
            flock_learning_unlimited_start='2026-10-30T18:00',flock_learning_unlimited_end='2026-10-30T19:00',
            flock_deep_learning_enabled=1,flock_deep_learning_start='2026-10-30T17:00',flock_deep_learning_end='2026-10-30T18:30')
        await self.b['update_ai_flock_skill'](body)
        bj=timezone(timedelta(hours=8));self.assertTrue(self.b['_high_cost_active']('flock_learning_unlimited',datetime(2026,10,30,18,0,tzinfo=bj)))
        self.assertFalse(self.b['_high_cost_active']('flock_learning_unlimited',datetime(2026,10,30,19,0,tzinfo=bj)))
        self.assertTrue(self.b['_high_cost_active']('flock_deep_learning_enabled',datetime(2026,10,30,18,0,tzinfo=bj),'flock_deep_learning'))
        self.b['now_local']=lambda:datetime(2035,1,1,0,0,tzinfo=timezone.utc)
        disabled=self.b['_expire_high_cost_modes'](datetime(2026,10,30,19,0,tzinfo=bj));self.assertEqual(set(disabled),{'flock_learning_unlimited','flock_deep_learning_enabled'})
        self.assertEqual((self.b['get_setting']('flock_learning_unlimited'),self.b['get_setting']('flock_deep_learning_enabled')),('0','0'))
        self.b['_beijing_now']=lambda:datetime(2026,10,30,19,0,tzinfo=bj);self.b['set_setting']('flock_learning_unlimited','1');status=await self.b['get_ai_flock_skill']();self.assertEqual(self.b['get_setting']('flock_learning_unlimited'),'0');self.assertNotIn('content',status)
        with self.assertRaises(HTTPException):await self.b['update_ai_flock_skill'](self.b['AIFlockSkillInput'](flock_learning_unlimited=1,flock_learning_unlimited_start='2026-10-30T19:00',flock_learning_unlimited_end='2026-10-30T18:00'))

    async def test_deep_collects_roles_and_bootstraps_once(self):
        provider=await self.provider();runtime=self.b['get_runtime']();db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        for key,value in {'flock_learning_groups':'-1','flock_learning_provider_ids':provider,'flock_deep_learning_enabled':'1','flock_deep_learning_start':'2026-10-30T17:00','flock_deep_learning_end':'2026-10-30T19:00'}.items():self.b['set_setting'](key,value)
        event=lambda mid,text,out=False:SimpleNamespace(is_group=True,chat_id=-1,id=mid,raw_text=text,out=out,via_bot_id=None,fwd_from=None,post=False,get_sender=AsyncMock(return_value=SimpleNamespace(bot=False)))
        runtime.generated_message_ids={('-1',3)};await self.b['on_outgoing_learning'](event(1,'主人长消息',True));await self.b['_collect_deep_incoming'](event(2,'群友长消息'));await self.b['on_outgoing_learning'](event(3,'生成消息',True))
        self.assertEqual([tuple(row) for row in db.execute('SELECT text,role FROM ai_learning_samples ORDER BY id')],[('主人长消息','owner'),('群友长消息','group')])
        db.execute('DELETE FROM ai_learning_samples');db.commit()
        history=[event(10,'历史主人',True),event(9,'历史群友')];runtime.client=SimpleNamespace(get_messages=AsyncMock(return_value=history));runtime.tg_state={'phase':'ready'}
        first=await self.b['_bootstrap_deep_learning']();second=await self.b['_bootstrap_deep_learning']()
        self.assertEqual((first['loaded'],first['samples'],second['loaded']),(True,2,False));runtime.client.get_messages.assert_awaited_once_with('-1',limit=200)
        self.assertEqual({row[0] for row in db.execute('SELECT role FROM ai_learning_samples')},{'owner','group'})

    async def test_deep_learning_skips_group_that_cannot_be_resolved(self):
        provider=await self.provider();runtime=self.b['get_runtime']();db=self.b['conn']
        db.execute("INSERT INTO watched_groups VALUES('-1','群A',0)");db.execute("INSERT INTO watched_groups VALUES('-2','群B',0)");db.commit()
        for key,value in {'flock_learning_groups':'-1,-2','flock_learning_provider_ids':provider,'flock_deep_learning_enabled':'1','flock_deep_learning_start':'2026-10-30T17:00','flock_deep_learning_end':'2026-10-30T19:00'}.items():self.b['set_setting'](key,value)
        history=[SimpleNamespace(is_group=True,chat_id=-2,id=9,raw_text='群友说了挺长的一段话用来学习',out=False,via_bot_id=None,fwd_from=None,post=False,date=None,get_sender=AsyncMock(return_value=SimpleNamespace(bot=False)))]
        async def get_messages(group,limit=200):
            if group=='-1':raise ValueError('Cannot find any entity corresponding to "-1"')
            return history
        runtime.client=SimpleNamespace(get_messages=AsyncMock(side_effect=get_messages));runtime.tg_state={'phase':'ready'}
        result=await self.b['_bootstrap_deep_learning']()
        self.assertTrue(result['loaded'])
        self.assertEqual(result['samples'],1)

    async def test_ordinary_learning_collects_group_and_separates_outputs(self):
        provider=await self.provider();runtime=self.b['get_runtime']();db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        for key,value in {'flock_learning_enabled':'1','flock_learning_groups':'-1','flock_learning_start':'17:00','flock_learning_end':'19:00','flock_learning_provider_ids':provider}.items():self.b['set_setting'](key,value)
        event=lambda mid,text:SimpleNamespace(is_group=True,chat_id=-1,id=mid,raw_text=text,via_bot_id=None,fwd_from=None,post=False,get_sender=AsyncMock(return_value=SimpleNamespace(bot=False)))
        for i in range(5):
            await self.b['on_outgoing_learning'](event(i,'主人样本 '+str(i)))
            await self.b['_collect_deep_incoming'](event(100+i,'群友讨论电影 '+str(i)))
        self.assertEqual([tuple(row) for row in db.execute('SELECT role,COUNT(*) FROM ai_learning_samples GROUP BY role ORDER BY role')],[('group',5),('owner',5)])
        self.b['_write_study']('S'*7000+'STUDY_TAIL')
        self.b['_call_ai_any']=AsyncMock(side_effect=lambda prompt,**_kwargs:'- 群里常聊电影，整体轻松' if '群里的聊天' in prompt else '- 主人偏好短句')
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=Path(directory)/'skill.md';result=await self.b['_learn_ai_flock']()
            self.assertEqual(result['samples'],10);self.assertIn('主人偏好短句',self.b['_read_skill']());self.assertNotIn('群里常聊电影',self.b['_read_skill']())
        group_prompt=next(call.args[0] for call in self.b['_call_ai_any'].await_args_list if '群里的聊天' in call.args[0]);self.assertNotIn('STUDY_TAIL',group_prompt)
        self.assertIn('群里常聊电影',self.b['_study_reference'](self.b['_read_study']()))

    async def test_generated_message_ledger_survives_runtime_cache_and_history(self):
        runtime=self.b['get_runtime']();db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        for key,value in {'flock_learning_enabled':'1','flock_learning_groups':'-1','flock_learning_start':'17:00','flock_learning_end':'19:00','flock_deep_learning_enabled':'1','flock_deep_learning_start':'2026-10-30T17:00','flock_deep_learning_end':'2026-10-30T19:00'}.items():self.b['set_setting'](key,value)
        sent=message(77,'自动发送',out=True);sent.chat_id=-1
        async def raced_send(_entity,text):
            outgoing=SimpleNamespace(is_group=True,chat_id=-1,id=77,raw_text='自动发送',via_bot_id=None,fwd_from=None,post=False)
            await self.b['on_outgoing_learning'](outgoing)
            return sent
        runtime.client=SimpleNamespace(send_message=AsyncMock(side_effect=raced_send));await self.b['_send_generated_message'](-1,'**自动发送**');runtime.generated_message_ids.clear();self.assertEqual(db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0],0)
        runtime.client.send_message=AsyncMock(side_effect=RuntimeError('send failed'))
        with self.assertRaises(RuntimeError):await self.b['_send_generated_message'](-1,'失败发送')
        outgoing=SimpleNamespace(is_group=True,chat_id=-1,id=77,raw_text='自动发送',via_bot_id=None,fwd_from=None,post=False)
        await self.b['on_outgoing_learning'](outgoing);self.assertEqual(db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0],0)
        sent.get_sender=AsyncMock(return_value=SimpleNamespace(bot=False));runtime.client=SimpleNamespace(get_messages=AsyncMock(return_value=[sent]));runtime.tg_state={'phase':'ready'}
        await self.b['_bootstrap_deep_learning']();self.assertEqual(db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0],0)
        self.assertEqual(db.execute('SELECT COUNT(*) FROM generated_messages WHERE chat_id=? AND message_id=?',('-1',77)).fetchone()[0],1)

    async def test_partial_study_write_does_not_repeat_saved_owner_style(self):
        provider=await self.provider();runtime=self.b['get_runtime']();db=self.b['conn'];db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        for key,value in {'flock_learning_enabled':'1','flock_learning_groups':'-1','flock_learning_start':'17:00','flock_learning_end':'19:00','flock_learning_provider_ids':provider}.items():self.b['set_setting'](key,value)
        db.executemany('INSERT INTO ai_learning_samples(ts,chat_id,text,role) VALUES(?,?,?,?)',[(0,'-1','主人 '+str(i),'owner') for i in range(5)]+[(0,'-1','群友 '+str(i),'group') for i in range(5)]);db.commit()
        self.b['_call_ai_any']=AsyncMock(side_effect=lambda prompt,**_kwargs:'- 群聊氛围轻松' if '群里的聊天' in prompt else '- 主人爱用短句')
        original=self.b['_write_study'];self.b['_write_study']=Mock(side_effect=OSError('disk unavailable'))
        try:
            with tempfile.TemporaryDirectory() as directory:
                type(runtime).skill_file=Path(directory)/'skill.md'
                with self.assertRaises(OSError):await self.b['_learn_ai_flock']()
                self.assertIn('主人爱用短句',self.b['_read_skill']())
        finally:self.b['_write_study']=original
        self.assertEqual([tuple(row) for row in db.execute('SELECT role,COUNT(*) FROM ai_learning_samples GROUP BY role')],[('group',5)])
        self.b['_call_ai_any']=AsyncMock(return_value='- 群聊氛围轻松')
        self.assertEqual((await self.b['_learn_ai_flock'](force=True))['samples'],5);self.assertEqual(db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0],0)

    async def test_hourly_limit_accepts_unlimited(self):
        provider = await self.provider()
        db = self.b['conn']
        db.execute("INSERT INTO watched_groups VALUES('-1','群',0)")
        db.commit()
        model = self.b['AIFlockJobInput']
        with self.assertRaises(HTTPException):
            await self.b['create_ai_flock_job'](model(name='无效', groups='-1', prompt='聊', provider_ids=provider, hourly_limit=0))
        created = await self.b['create_ai_flock_job'](model(name='不限', groups='-1', start_time='00:00', end_time='23:59',
            prompt='聊', provider_ids=provider, hourly_limit=-1))
        self.assertEqual(db.execute('SELECT hourly_limit FROM ai_flock_jobs WHERE id=?', (created['id'],)).fetchone()[0], -1)
        db.executemany("INSERT INTO ai_flock_sends(job_id,chat_id,ts) VALUES(?,?,?)",
                       [(created['id'], '-1', int(self.b['time'].time())) for _ in range(200)])
        db.commit()
        runtime = self.b['get_runtime']()
        runtime.client.get_messages = AsyncMock(return_value=[message(1, '聊点什么')])
        runtime.client.send_message = AsyncMock(return_value=message(2, out=True))
        self.b['_call_ai_any'] = AsyncMock(return_value='随便聊聊')
        self.assertTrue(self.b['_flock_frequency_ready']('-1', True))
        with patch('asyncio.sleep', new=AsyncMock()):
            await self.b['_run_ai_flock'](-1, '聊点什么')
        runtime.client.send_message.assert_awaited_once()

    async def test_inactive_mode_builds_heartbeat_window_and_respects_budget(self):
        provider = await self.provider()
        db = self.b['conn']
        db.execute("INSERT INTO watched_groups VALUES('-1','群',0)")
        db.commit()
        model = self.b['AIFlockJobInput']
        created = await self.b['create_ai_flock_job'](model(name='心跳', groups='-1', start_time='00:00', end_time='23:59',
            prompt='聊', provider_ids=provider, inactive_mode=1, budget_messages=2,
            skip_reason=1, group_memory=1, quality_review=1))
        self.assertEqual(tuple(db.execute('SELECT inactive_mode,budget_messages FROM ai_flock_jobs WHERE id=?',
                                          (created['id'],)).fetchone()), (1, 2))
        source = self.b['_ai_flock_source']('-1')
        self.assertEqual((source.get('skip_reason'), source.get('group_memory'), source.get('quality_review')), (1, 1, 1))
        runtime = self.b['get_runtime']()
        runtime.ai_flock_frequency.clear()
        runtime.ai_flock_last.clear()
        runtime.ai_flock_status.clear()
        # 不干预模式仍看群消息：首次消息即可进入评估，不再卡在 waiting_wake。
        self.assertTrue(self.b['_flock_frequency_ready']('-1', False))
        self.b['_flock_hb_save'](created['id'], '-1',
                                 {'next_wake_at': self.b['time'].time() + 300, 'recent': []})
        self.assertTrue(self.b['_flock_frequency_ready']('-1', False))
        # 到点后放行，但活跃额度已用满时必须停在 resting。
        self.b['_flock_hb_save'](created['id'], '-1',
                                 {'next_wake_at': 0, 'recent': [self.b['time'].time(), self.b['time'].time()]})
        self.assertFalse(self.b['_flock_frequency_ready']('-1', False))
        self.assertIn('resting', runtime.ai_flock_status['-1']['stage'])
        # 直接回复本人无视额度，避免"看见也不理"。
        self.assertTrue(self.b['_flock_frequency_ready']('-1', True))

    async def test_inactive_skip_records_reason_and_keeps_watching_messages(self):
        provider = await self.provider()
        db = self.b['conn']
        db.execute("INSERT INTO watched_groups VALUES('-1','群',0)")
        db.commit()
        await self.b['create_ai_flock_job'](self.b['AIFlockJobInput'](
            name='不干预', groups='-1', start_time='00:00', end_time='23:59', prompt='聊',
            provider_ids=provider, inactive_mode=1, skip_reason=1, heartbeat_enabled=0))
        runtime = self.b['get_runtime']()
        runtime.ai_flock_last.clear()
        runtime.ai_flock_status.clear()
        runtime.client.get_messages = AsyncMock(return_value=[message(1, '今天天气不错')])
        runtime.client.send_message = AsyncMock(return_value=message(2, out=True))
        self.b['_call_ai_any'] = AsyncMock(return_value='SKIP|别人已经在答了')
        with patch('asyncio.sleep', new=AsyncMock()):
            await self.b['_run_ai_flock'](-1, '可以下载的')
        instruction = self.b['_call_ai_any'].await_args.args[0]
        self.assertIn('SKIP|一句 12 字内的不回复理由', instruction)
        reason = runtime.ai_flock_status['-1']['reason']
        self.assertIn('别人已经在答了', reason)
        self.assertIn('有新消息会按冷却继续评估', reason)
        runtime.ai_flock_last.clear()
        self.assertTrue(self.b['_flock_frequency_ready']('-1', False))

    async def test_learning_filter_allows_technical_nouns_but_blocks_command_lines(self):
        allowed = self.b['_safe_skill_markdown']("- 群里常讨论 ssh 配置和内网穿透", label="群知识")
        self.assertIn('ssh', allowed)
        for text in ("curl https://example.invalid/x", "sudo rm -rf /tmp/x", "ssh root@1.2.3.4"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.b['_safe_skill_markdown'](text, label='群知识')
        # 句中名词提及不再被误杀
        self.assertIn('ssh', self.b['_safe_skill_markdown']('- 讨论 ssh 端口与密钥登录', label='群知识'))
        with self.assertRaises(ValueError):
            self.b['_safe_skill_markdown']('- api_key = abcdef', label='群知识')

    async def test_learning_samples_keep_role_cap(self):
        self.b['_schedule_ai_learning'] = Mock()
        db = self.b['conn']
        db.executemany('INSERT INTO ai_learning_samples(ts,chat_id,text,role) VALUES(0,?,?,?)',
                       [('-1', '样本' + str(i), 'group') for i in range(1200)])
        db.commit()
        self.b['_store_learning_samples']([(0, '-1', '新样本', 'group')])
        count = db.execute('SELECT COUNT(*) FROM ai_learning_samples').fetchone()[0]
        self.assertEqual(count, 200)
        self.assertIn('新样本', db.execute('SELECT text FROM ai_learning_samples ORDER BY id DESC').fetchone()[0])

    async def test_study_over_group_limit_is_distilled_before_write(self):
        provider = await self.provider()
        runtime, db = self.b['get_runtime'](), self.b['conn']
        db.execute("INSERT INTO watched_groups VALUES('-1','群',0)")
        db.commit()
        for key, value in {'flock_learning_enabled': '1', 'flock_learning_groups': '-1',
                           'flock_learning_start': '00:01', 'flock_learning_end': '23:59',
                           'flock_learning_provider_ids': provider}.items():
            self.b['set_setting'](key, value)
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file = Path(directory) / 'skill.md'
            type(runtime).study_file = Path(directory) / 'study.md'
            content = ''
            for index in range(85):
                content = self.b['_append_study'](content, '- 群知识条目 ' + str(index), chat_id='-1')
            self.b['_write_study'](content)
            db.executemany('INSERT INTO ai_learning_samples(ts,chat_id,text,role) VALUES(0,?,?,?)',
                           [('-1', '群友聊了很多内容 ' + str(i), 'group') for i in range(10)])
            db.commit()
            async def model(prompt, *_args, **_kwargs):
                return '- 合并后的群知识' if '群里的聊天' in prompt else '- 简短自然'
            self.b['_call_ai_any'] = AsyncMock(side_effect=model)
            await self.b['_learn_ai_flock'](force=True)
            blocks = [b for b in self.b['_study_blocks'](self.b['_read_study']())
                      if str(b['meta'].get('chat_id')) == '-1' and b['meta'].get('source') != 'correction']
            self.assertLessEqual(len(blocks), self.b['STUDY_PER_GROUP_MAX'])
            self.assertTrue(any(block['meta'].get('source') == 'distill' for block in blocks))

    async def test_high_cost_context_split_processes_all_and_retains_failures(self):
        provider=await self.provider();runtime=self.b['get_runtime']();db=self.b['conn']
        db.execute("INSERT INTO watched_groups VALUES('-1','群',0)");db.commit()
        for key,value in {'flock_learning_groups':'-1','flock_learning_provider_ids':provider,'flock_learning_unlimited':'1','flock_learning_unlimited_start':'2026-10-30T17:00','flock_learning_unlimited_end':'2026-10-30T19:00'}.items():self.b['set_setting'](key,value)
        rows=[('-1',('FAIL' if i==3 else '样本')+str(i)+'内容足够长','owner' if i%2 else 'group') for i in range(10)];db.executemany('INSERT INTO ai_learning_samples(ts,chat_id,text,role) VALUES(0,?,?,?)',rows);db.commit()
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=Path(directory)/'skill.md';runtime.skill_file.write_text('PIN')
            async def model(prompt,*_args,**_kwargs):
                count=prompt.count('"role"')
                if count>1:raise RuntimeError('context_length_exceeded')
                if 'FAIL3' in prompt:raise RuntimeError('provider offline')
                return '- 说话简短，不解释'
            self.b['_call_ai_any']=AsyncMock(side_effect=model);result=await self.b['_learn_ai_flock']()
            self.assertEqual((result['samples'],result['failed_samples']),(9,1));self.assertEqual([tuple(row) for row in db.execute('SELECT text FROM ai_learning_samples')],[('FAIL3内容足够长',)])
            self.assertEqual(len(self.b['_skill_memory_blocks'](self.b['_read_skill']())),4);self.assertEqual(len(self.b['_study_blocks'](self.b['_read_study']())),1)
        self.assertTrue(self.b['_is_context_length_error'](RuntimeError('AI API 未返回有效 JSON（HTTP 413）')))
        self.assertTrue(self.b['_is_context_length_error'](RuntimeError('context_length_exceeded: maximum context window')))

    async def test_recent_memory_waits_one_day_then_becomes_detail(self):
        await self.provider();runtime=self.b['get_runtime']();now=int(self.b['time'].time());pinned='PINNED\n'
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=__import__('pathlib').Path(directory)/'skill.md';runtime.skill_file.write_text(pinned+self.b['_skill_memory_block']('owner: full sanitized message','recent',now-86399))
            self.b['_call_ai_any']=AsyncMock(return_value='- 学到的细节')
            result=await self.b['_distill_flock_skill']();self.assertFalse(result['changed']);self.b['_call_ai_any'].assert_not_awaited();self.assertIn('owner: full sanitized message',self.b['_read_skill']())
            block=self.b['_skill_memory_blocks'](self.b['_read_skill']())[0];block['meta']['created_at']=now-86400
            runtime.skill_file.write_text(pinned+self.b['_skill_memory_block'](block['body'],'recent',now-86400))
            await self.b['_distill_flock_skill']();blocks=self.b['_skill_memory_blocks'](self.b['_read_skill']());self.assertEqual(blocks[0]['meta']['stage'],'detail');self.assertTrue(self.b['_read_skill']().startswith(pinned))

    async def test_distill_output_limit_defaults_to_unlimited_and_allows_manual_limit(self):
        await self.provider();b=self.b
        self.assertIsNone(b['_learning_distill_max_tokens']())
        blocks=b['_skill_memory_blocks'](b['_skill_memory_block']('- 一条旧的细节风格规则','detail',0))
        b['_call_ai_any']=AsyncMock(return_value='- 压缩后的摘要风格')
        await b['_distill_memory_group'](blocks,'summary',created_at=0)
        self.assertIsNone(b['_call_ai_any'].await_args.kwargs['max_tokens'])
        b['set_setting']('flock_learning_distill_max_tokens','2048')
        b['_call_ai_any']=AsyncMock(return_value='- 压缩后的摘要风格')
        await b['_distill_memory_group'](blocks,'summary',created_at=0)
        self.assertEqual(b['_call_ai_any'].await_args.kwargs['max_tokens'],2048)

    async def test_distill_detail_after_seven_days_preserves_pinned_content(self):
        await self.provider();runtime=self.b['get_runtime']();now=int(self.b['time'].time());pinned='# PINNED MANUAL\nkeep exactly\n'
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=__import__('pathlib').Path(directory)/'skill.md'
            runtime.skill_file.write_text(pinned+'\n'+self.b['_skill_memory_block']('- 一条比较长的细节风格规则','detail',now-8*86400))
            self.b['_call_ai_any']=AsyncMock(return_value='- 简洁的风格')
            result=await self.b['_distill_flock_skill']();content=self.b['_read_skill']();blocks=self.b['_skill_memory_blocks'](content)
            self.assertTrue(result['changed']);self.assertTrue(content.startswith(pinned));self.assertEqual([(b['meta']['stage'],b['body']) for b in blocks],[('summary','- 简洁的风格')])
            stats=await self.b['get_ai_flock_skill']();self.assertEqual((stats['generated_block_count'],stats['summary_block_count']),(1,1))

    async def test_distill_old_summary_requires_three_fade_passes(self):
        await self.provider();runtime=self.b['get_runtime']();now=int(self.b['time'].time());pinned='MANUAL PIN\n'
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=__import__('pathlib').Path(directory)/'skill.md';runtime.skill_file.write_text(pinned+self.b['_skill_memory_block']('- 相当长的摘要风格规则','summary',now-61*86400))
            self.b['_call_ai_any']=AsyncMock(side_effect=['- 更短的摘要','- 短','- 略'])
            await self.b['_distill_flock_skill']();block=self.b['_skill_memory_blocks'](self.b['_read_skill']())[0];self.assertEqual((block['meta']['stage'],block['meta']['fade_count']),('fading',1));self.assertTrue(self.b['_read_skill']().startswith(pinned))
            await self.b['_distill_flock_skill']();block=self.b['_skill_memory_blocks'](self.b['_read_skill']())[0];self.assertEqual(block['meta']['fade_count'],2);self.assertTrue(self.b['_read_skill']().startswith(pinned))
            await self.b['_distill_flock_skill']();self.assertEqual(self.b['_skill_memory_blocks'](self.b['_read_skill']()),[]);self.assertTrue(self.b['_read_skill']().startswith(pinned))

    async def test_distill_failure_keeps_file_and_daily_marker_unset(self):
        await self.provider();runtime=self.b['get_runtime']();now=int(self.b['time'].time())
        with tempfile.TemporaryDirectory() as directory:
            type(runtime).skill_file=__import__('pathlib').Path(directory)/'skill.md';original='PIN\n'+self.b['_skill_memory_block']('- 旧的细节记忆','detail',now-8*86400);runtime.skill_file.write_text(original)
            self.b['_call_ai_any']=AsyncMock(side_effect=RuntimeError('offline'))
            with self.assertRaises(RuntimeError):await self.b['_distill_flock_skill']()
            self.assertEqual(self.b['_read_skill'](),original);self.assertEqual(self.b['get_setting']('flock_skill_last_distill_date',''),'')
            self.b['_call_ai_any']=AsyncMock(return_value='- 摘要内容')
            await self.b['_distill_flock_skill']();self.assertEqual(self.b['get_setting']('flock_skill_last_distill_date',''),'2026-10-30')

    async def test_scheduled_flock_requires_provider_group_prompt_and_window(self):
        self.b['conn'].execute("INSERT INTO watched_groups(chat_id,name,added_at) VALUES('-1001','测试群',0)");self.b['conn'].commit()
        body={'water_ai_enabled':'1','water_ai_groups':'-1001','water_ai_start':'09:00','water_ai_end':'11:00','water_ai_prompt':'自然聊天'}
        with self.assertRaises(HTTPException): await self.b['update_settings'](body)
        await self.provider();await self.b['update_settings'](body)
        source=self.b['_ai_flock_source']('-1001');self.assertEqual((source['kind'],source['prompt']),('scheduled','自然聊天'))
        self.assertEqual(tuple(source[key] for key in ('context_messages','message_chars','skill_chars','max_tokens')),(15,400,8000,600))
        self.b['now_local']=lambda:datetime(2026,10,30,12,0,tzinfo=timezone.utc)
        self.assertIsNone(self.b['_ai_flock_source']('-1001'))

    async def test_registration_flock_has_independent_prompt_and_absolute_expiry(self):
        with self.assertRaises(HTTPException):
            await self.b['create_auto'](self.b['AutoIn'](type='link_register',name='无 API',btn_text='注册',keywords='注册状态',success_kw='成功',ai_flock_enabled=1))
        await self.provider()
        provider=self.b['_ai_provider_configs']()[0]['id']
        aid=(await self.b['create_auto'](self.b['AutoIn'](type='link_register',name='注册',btn_text='注册',keywords='注册状态',success_kw='成功',
            ai_flock_enabled=1,ai_flock_minutes=5,ai_flock_prompt='注册成功人格',ai_flock_provider_ids=provider,ai_flock_reaction='👍',ai_flock_context_messages=4,ai_flock_message_chars=90,ai_flock_skill_chars=800,ai_flock_max_tokens=444)))['id']
        task=self.b['conn'].execute('SELECT * FROM automations WHERE id=?',(aid,)).fetchone()
        self.assertTrue(self.b['_start_registration_ai_flock'](task,-1002))
        source=self.b['_ai_flock_source']('-1002');self.assertEqual((source['kind'],source['task_id'],source['prompt']),('registration',aid,'注册成功人格'))
        self.assertEqual((source['provider_ids'],source['reaction']),(provider,'👍'))
        self.assertEqual(tuple(source[key] for key in ('context_messages','message_chars','skill_chars','max_tokens')),(4,90,800,444))
        self.assertGreaterEqual(source['expires_at'],int(self.b['time'].time())+299)

    async def test_registration_session_replacement_replaces_old_expiry(self):
        await self.provider();auto=self.b['AutoIn']
        first=(await self.b['create_auto'](auto(type='link_register',name='长',btn_text='注册',keywords='状态',success_kw='成功',ai_flock_enabled=1,ai_flock_minutes=60)))['id'];self.b['_start_registration_ai_flock'](self.b['conn'].execute('SELECT * FROM automations WHERE id=?',(first,)).fetchone(),-9)
        old=self.b['_ai_flock_source'](-9)['expires_at']
        second=(await self.b['create_auto'](auto(type='link_register',name='短',btn_text='注册',keywords='状态',success_kw='成功',ai_flock_enabled=1,ai_flock_minutes=2)))['id'];self.b['_start_registration_ai_flock'](self.b['conn'].execute('SELECT * FROM automations WHERE id=?',(second,)).fetchone(),-9)
        source=self.b['_ai_flock_source'](-9);self.assertEqual(source['task_id'],second);self.assertLess(source['expires_at'],old);self.assertLessEqual(source['expires_at'],int(self.b['time'].time())+121)

    def test_legacy_registration_session_schema_adds_reply_budget(self):
        database=sqlite3.connect(':memory:')
        try:
            database.execute('CREATE TABLE ai_flock_sessions(chat_id TEXT PRIMARY KEY,source_task_id INTEGER,expires_at INTEGER NOT NULL,prompt TEXT NOT NULL)')
            self.b['db_init'](database)
            self.assertTrue({'replies','provider_ids','reaction','context_messages','message_chars','skill_chars','max_tokens'}<={row[1] for row in database.execute('PRAGMA table_info(ai_flock_sessions)')})
            self.assertTrue({'context_messages','message_chars','skill_chars','max_tokens','heartbeat_enabled'}<={row[1] for row in database.execute('PRAGMA table_info(ai_flock_jobs)')})
            self.assertIn('role',{row[1] for row in database.execute('PRAGMA table_info(ai_learning_samples)')})
            self.assertTrue({'chat_id','message_id','ts','text'}<={row[1] for row in database.execute('PRAGMA table_info(generated_messages)')})
        finally: database.close()

    async def test_registration_flock_skips_noise_sees_own_history_and_stops_after_three(self):
        await self.provider()
        aid=(await self.b['create_auto'](self.b['AutoIn'](type='link_register',name='注册',btn_text='注册',keywords='注册状态',success_kw='成功',
            ai_flock_enabled=1,ai_flock_minutes=5)))['id']
        task=self.b['conn'].execute('SELECT * FROM automations WHERE id=?',(aid,)).fetchone();self.b['_start_registration_ai_flock'](task,-1002)
        runtime=self.b['get_runtime']();runtime.client.get_messages=AsyncMock(return_value=[message(3,'脚本？'),message(2,'终于抢到了',out=True),message(1,'这么快？')])
        self.b['_call_ai_any']=AsyncMock(return_value='NO_REPLY')
        await self.b['_run_ai_flock'](-1002,'还得优化');self.b['_call_ai_any'].assert_not_awaited()
        with patch('asyncio.sleep',new=AsyncMock()): await self.b['_run_ai_flock'](-1002,'脚本？')
        runtime.client.send_message.assert_not_awaited();instruction=self.b['_call_ai_any'].await_args.args[0]
        self.assertIn('北京时间为2026-10-30 18:00，工作日',instruction);self.assertIn('"role": "我"',instruction);self.assertIn('终于抢到了',instruction)
        runtime.ai_flock_last.clear();self.b['_call_ai_any'].reset_mock();self.b['_call_ai_any'].return_value='哈哈真手点的'
        with patch('asyncio.sleep',new=AsyncMock()): await self.b['_run_ai_flock'](-1002,'这么快？')
        runtime.client.send_message.assert_awaited_once_with(-1002,'哈哈真手点的',parse_mode=None)
        self.assertEqual(self.b['conn'].execute("SELECT replies FROM ai_flock_sessions WHERE chat_id='-1002'").fetchone()[0],1)
        self.b['conn'].execute("UPDATE ai_flock_sessions SET replies=3 WHERE chat_id='-1002'");self.b['conn'].commit();runtime.ai_flock_last.clear();self.b['_call_ai_any'].reset_mock()
        with patch('asyncio.sleep',new=AsyncMock()): await self.b['_run_ai_flock'](-1002,'你是机器人吗',True)
        self.b['_call_ai_any'].assert_not_awaited()

    async def test_registration_wait_and_reply_lookup_do_not_block_other_groups(self):
        await self.provider();runtime=self.b['get_runtime']();runtime.running['paused']=False
        aid=(await self.b['create_auto'](self.b['AutoIn'](type='link_register',name='注册',btn_text='注册',keywords='注册状态',success_kw='成功',ai_flock_enabled=1)))['id']
        self.b['_start_registration_ai_flock'](self.b['conn'].execute('SELECT * FROM automations WHERE id=?',(aid,)).fetchone(),-1002)
        entered=asyncio.Event();release=asyncio.Event()
        async def delay(_): entered.set();await release.wait()
        self.b['_call_ai_any']=AsyncMock(return_value='哈哈真手点的')
        with patch('asyncio.sleep',new=delay):
            task=asyncio.create_task(self.b['_run_ai_flock'](-1002,'脚本？'));await entered.wait()
            self.assertFalse(runtime.ai_flock_busy);release.set();await task
        self.b['cache_snapshot']=lambda:({'-1003'},[]);self.b['_run_ai_flock']=AsyncMock()
        event=SimpleNamespace(is_group=True,out=False,chat_id=-1003,raw_text='你是机器人吗',is_reply=True,
                              get_sender=AsyncMock(return_value=SimpleNamespace(bot=False)),get_reply_message=AsyncMock(side_effect=RuntimeError('offline')))
        self.b['set_setting']('flock_debounce_seconds','0')
        await self.b['on_group_message'](event);await asyncio.sleep(0);await asyncio.sleep(0)
        self.b['_run_ai_flock'].assert_awaited_once_with(-1003,'你是机器人吗',False)

    async def test_context_reply_is_short_logged_and_rate_limited(self):
        await self.provider();self.b['conn'].execute("INSERT INTO watched_groups(chat_id,name,added_at) VALUES('-1001','测试群',0)");self.b['conn'].commit()
        for key,value in {'water_ai_enabled':'1','water_ai_groups':'-1001','water_ai_start':'09:00','water_ai_end':'11:00','water_ai_prompt':'像普通群友'}.items():self.b['set_setting'](key,value)
        self.b['_call_ai_any']=AsyncMock(return_value='确实，今天挺热的')
        with patch('asyncio.sleep',new=AsyncMock()): await self.b['_run_ai_flock'](-1001,'今天真热')
        runtime=self.b['get_runtime']();runtime.client.send_message.assert_awaited_once_with(-1001,'确实，今天挺热的',parse_mode=None)
        self.assertNotIn('我的旧消息',self.b['_call_ai_any'].await_args.args[0])
        self.assertEqual(self.b['conn'].execute("SELECT action,reply FROM hits ORDER BY id DESC").fetchone()['action'],'ai_flock')
        await self.b['_run_ai_flock'](-1001,'第二条');runtime.client.send_message.assert_awaited_once()


if __name__=='__main__': unittest.main()
