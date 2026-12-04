"""总览驾驶舱与任务健康聚合的离线回归。"""
from datetime import datetime, timezone
import json
import time
import unittest
from unittest.mock import patch

from test_backend import load_backend


class DashboardTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()
        self.now = datetime(2026, 11, 29, 9, 0, tzinfo=timezone.utc)
        self.b['now_local'] = lambda: self.now
        self.now_ts = int(self.now.timestamp())
        self.clock = patch.object(time, 'time', return_value=self.now.timestamp())
        self.clock.start()
        self.addCleanup(self.clock.stop)

    async def asyncTearDown(self):
        self.b['conn'].close()

    async def create(self, **changes):
        values = dict(name='测试任务', type='signin', target='@dummy', command='/sign',
                      win_start='08:00', win_end='10:00')
        values.update(changes)
        return (await self.b['create_auto'](self.b['AutoIn'](**values)))['id']

    def update(self, aid, **values):
        fields = ','.join(key + '=?' for key in values)
        self.b['conn'].execute('UPDATE automations SET ' + fields + ' WHERE id=?',
                               (*values.values(), aid))
        self.b['conn'].commit()

    def hit(self, aid, ok, action='signin', ts=None, reply='', detail=None):
        self.b['conn'].execute(
            'INSERT INTO hits(ts,chat_id,rule_id,msg_id,action,content,reply,grp_name,ok,sender,detail) '
            'VALUES(?,?,?,?,?,?,?,?,?,?,?)',
            (ts or self.now_ts, '', -aid, 0, action, 'mock', reply, '测试群', ok, 'tester',
             json.dumps(detail or {}, ensure_ascii=False)))
        self.b['conn'].commit()

    async def test_ui_order_is_stored_on_server(self):
        empty = await self.b['get_ui_order']()
        self.assertEqual(empty['autos'], [])
        order = ['registerHubCard', 'redpacketCard', 'gameCard', 'waterAiCard', 'signinCard',
                 'aiTestCard', 'keepaliveCard', 'embyKaCard', 'customCard', 'aiAssistantCard']
        saved = await self.b['put_ui_order']({'section': 'autos', 'order': order})
        self.assertTrue(saved['ok'])
        loaded = await self.b['get_ui_order']()
        self.assertEqual(loaded['autos'], order)
        settings = ['configIoCard', 'sysHubCard']
        await self.b['put_ui_order']({'section': 'settings', 'order': settings})
        self.assertEqual((await self.b['get_ui_order']())['settings'], settings)

    async def test_overview_hits_are_persistent_rule_hits(self):
        for ts, rule_id, ok in ((self.now_ts, 7, 1), (self.now_ts, 8, 0),
                                (self.now_ts, -1, 1), (self.now_ts, 0, 1)):
            self.b['conn'].execute(
                'INSERT INTO hits(ts,chat_id,rule_id,msg_id,action,content,reply,grp_name,ok,sender,detail) '
                'VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                (ts, '', rule_id, 0, 'reply', 'mock', '', '测试群', ok, 'tester', '{}'))
        self.b['conn'].commit()
        data = await self.b['get_state']()
        self.assertEqual(data['stats']['hits'], 1)

    async def test_health_groups_tasks_and_classifies_errors(self):
        signin = await self.create(name='主号签到')
        custom = await self.create(name='自定义等待', type='custom',
                                   custom_steps='[{"t":"wait","ms":0}]')
        scheduled = await self.create(name='定时抢注', type='scheduled_register', enabled=0,
                                      target='@reg', command='/start', btn_text='注册',
                                      keywords='开注', reply_text='注册 {{code}}', success_kw='成功',
                                      scheduled_at='2026-11-29T10:00:00')
        disabled = await self.create(name='已停用任务')
        self.update(signin, last_status='failed', retry_count=2, last_attempt=self.now_ts,
                    next_run_at=self.now_ts + 3600)
        self.update(custom, last_status='unconfirmed', retry_count=0, last_attempt=self.now_ts - 120)
        self.update(scheduled, enabled=1, last_status='failed', retry_count=1,
                    last_attempt=self.now_ts - 300, next_run_at=self.now_ts + 7200)
        self.update(disabled, enabled=0, last_status='failed', retry_count=3)
        self.hit(signin, 0, reply='按钮未找到', detail={'error': '按钮未找到：签到'})
        self.hit(custom, None, action='custom', reply='等待红包按钮超时',
                 detail={'status': 'unconfirmed', 'error': '等待红包按钮超时'})
        self.hit(scheduled, 0, action='scheduled_register', reply='按钮未找到',
                 detail={'error': '按钮未找到'})

        data = await self.b['dashboard']()
        health = data['health']
        self.assertEqual(health['open'], 3)
        self.assertEqual({item['key']: item['count'] for item in health['categories']},
                         {'button': 2, 'pending': 1})
        issues = {item['id']: item for item in health['issues']}
        self.assertEqual(issues[signin]['category'], 'button')
        self.assertTrue(issues[signin]['can_retry'])
        self.assertTrue(issues[signin]['can_confirm'])
        self.assertEqual(issues[custom]['status'], 'unconfirmed')
        self.assertEqual(issues[custom]['category'], 'pending')
        self.assertFalse(issues[custom]['can_confirm'])
        self.assertFalse(issues[scheduled]['can_retry'])
        self.assertNotIn(disabled, issues)
        self.assertEqual(data['today']['failed'], 2)
        self.assertEqual(data['today']['pending'], 1)
        self.assertEqual(data['today']['last_failure']['name'], '定时抢注')
        self.assertIn(signin, [item['id'] for item in data['upcoming']])
        self.assertIn(scheduled, [item['id'] for item in data['upcoming']])

    async def test_upcoming_includes_scheduled_emby_keepalive(self):
        cur = self.b['conn'].execute(
            "INSERT INTO emby_accounts(name,base_url,username,enabled,interval_days,next_run_at) "
            "VALUES(?,?,?,1,3,?)",
            ('Emby 小号', 'https://emby.example', 'demo', self.now_ts + 1800))
        emby_id = int(cur.lastrowid)
        self.b['conn'].execute(
            "INSERT INTO emby_jobs(account_id,kind,status,updated_at) VALUES(?,?,?,?)",
            (emby_id, 'manual', 'waiting', self.now_ts))
        self.b['conn'].commit()
        data = await self.b['dashboard']()
        item = next(x for x in data['upcoming'] if x['type'] == 'emby')
        self.assertEqual(item['id'], emby_id)
        self.assertEqual(item['name'], 'Emby 小号')
        self.assertEqual(item['type_label'], '观看保号')
        self.assertEqual(item['next_run_at'], self.now_ts + 1800)
        self.assertTrue(item['queued'])
        self.assertFalse(item['running'])
        cur = self.b['conn'].execute(
            "INSERT INTO emby_accounts(name,base_url,username,enabled,last_run_at) VALUES(?,?,?,1,?)",
            ('Emby 手动', 'https://emby2.example', 'demo2', self.now_ts - 120))
        manual_id = int(cur.lastrowid)
        self.b['conn'].execute(
            "INSERT INTO emby_jobs(account_id,kind,status,updated_at) VALUES(?,?,?,?)",
            (manual_id, 'manual', 'running', self.now_ts))
        self.b['conn'].commit()
        data = await self.b['dashboard']()
        manual = next(x for x in data['upcoming'] if x['type'] == 'emby' and x['id'] == manual_id)
        self.assertEqual(manual['next_run_at'], self.now_ts)
        self.assertTrue(manual['running'])

    async def test_ack_hides_until_new_attempt_and_marks_pending_failed(self):
        signin = await self.create(name='已阅签到')
        self.update(signin, last_status='failed', retry_count=2, last_attempt=self.now_ts - 600)
        self.hit(signin, 0, reply='按钮未找到', detail={'error': '按钮未找到'})
        first = await self.b['dashboard']()
        self.assertIn(signin, [item['id'] for item in first['health']['issues']])

        await self.b['resolve_anomaly'](signin, {'action': 'ack'})
        hidden = await self.b['dashboard']()
        self.assertNotIn(signin, [item['id'] for item in hidden['health']['issues']])
        same = await self.b['dashboard']()
        self.assertNotIn(signin, [item['id'] for item in same['health']['issues']])

        self.update(signin, retry_count=3, last_attempt=self.now_ts)
        again = await self.b['dashboard']()
        item = next(x for x in again['health']['issues'] if x['id'] == signin)
        self.assertEqual(item['status'], 'failed')

        pending = await self.create(name='待确认任务', type='custom', custom_steps='[{"t":"wait","ms":0}]')
        self.update(pending, last_status='unconfirmed', retry_count=0, last_attempt=self.now_ts - 120)
        self.hit(pending, None, action='custom', reply='等待最终回复超时',
                 detail={'status': 'unconfirmed', 'error': '等待最终回复超时'})
        before = await self.b['dashboard']()
        pending_item = next(x for x in before['health']['issues'] if x['id'] == pending)
        self.assertTrue(pending_item['can_mark_failed'])
        await self.b['resolve_anomaly'](pending, {'action': 'mark_failed'})
        after = await self.b['dashboard']()
        failed_item = next(x for x in after['health']['issues'] if x['id'] == pending)
        self.assertEqual(failed_item['status'], 'failed')
        self.assertFalse(failed_item['can_mark_failed'])

    async def test_ack_all_hides_all_current_issues_and_is_idempotent(self):
        first = await self.create(name='批量已阅一')
        second = await self.create(name='批量已阅二')
        self.update(first, last_status='failed', retry_count=1, last_attempt=self.now_ts - 60)
        self.update(second, last_status='failed', retry_count=2, last_attempt=self.now_ts - 30)
        before = await self.b['dashboard']()
        self.assertEqual(before['health']['open'], 2)

        result = await self.b['ack_all_anomalies']()
        self.assertEqual(result['acked'], 2)
        hidden = await self.b['dashboard']()
        self.assertEqual(hidden['health']['open'], 0)
        self.assertEqual(hidden['health']['issues'], [])

        again = await self.b['ack_all_anomalies']()
        self.assertEqual(again['acked'], 0)

    async def test_today_counts_task_actions_only_and_skips_old_rows(self):
        signin = await self.create(name='今日签到')
        self.hit(signin, 1, ts=self.now_ts)
        self.hit(signin, 0, action='redpacket', ts=self.now_ts - 60, reply='等待机器人回复超时',
                 detail={'error': '等待机器人回复超时'})
        self.hit(signin, 1, action='ai_flock', ts=self.now_ts - 30, reply='水群成功')
        self.hit(signin, 1, action='reply', ts=self.now_ts - 20, reply='关键词回复')
        self.hit(signin, 0, ts=self.now_ts - 86400, reply='昨天的失败')
        self.hit(signin, None, ts=self.now_ts - 10, reply='等待确认')

        data = await self.b['dashboard']()
        today = data['today']
        self.assertEqual((today['success'], today['failed'], today['pending'], today['total']),
                         (2, 1, 1, 4))
        self.assertEqual(today['success_rate'], 66.7)
        self.assertEqual(today['last_failure']['category'], 'timeout')
        self.assertEqual(today['last_failure']['name'], '今日签到')

    async def test_ai_budget_and_backup_status(self):
        day = self.b['_beijing_now']().strftime('%Y-%m-%d')
        self.b['conn'].execute("INSERT INTO ai_usage(day,feature,provider_id,input_tokens,output_tokens) "
                               "VALUES(?,?,?,?,?)", (day, 'ai_flock', 'a' * 16, 700, 200))
        self.b['conn'].commit()
        self.b['set_setting']('flock_daily_total_tokens', '1000')
        self.b['set_setting']('unified_backup_enabled', '1')
        self.b['set_setting']('unified_backup_time', '03:30')
        self.b['set_setting']('unified_last_run', '2026-11-29 03:30')
        self.b['set_setting']('unified_last_error', '')

        data = await self.b['dashboard']()
        self.assertEqual(data['ai']['used'], 900)
        self.assertEqual(data['ai']['limit'], 1000)
        self.assertTrue(data['ai']['warning'])
        self.assertFalse(data['ai']['paused'])
        self.assertEqual(data['backup']['mode'], '统一上传')
        self.assertEqual(data['backup']['last_run'], '2026-11-29 03:30')
        self.assertTrue(data['session']['logged_in'])

    async def test_error_text_and_category_mapping_are_stable(self):
        self.assertEqual(self.b['_dashboard_category']('按钮未找到')[0], 'button')
        self.assertEqual(self.b['_dashboard_category']('AI 模型额度不足')[0], 'ai')
        self.assertEqual(self.b['_dashboard_category']('验证码识别失败')[0], 'captcha')
        self.assertEqual(self.b['_dashboard_category']('等待红包按钮超时')[0], 'button')
        self.assertEqual(self.b['_dashboard_category']('机器人回复超时')[0], 'timeout')
        self.assertEqual(self.b['_dashboard_category']('', 'unconfirmed')[0], 'pending')
        self.assertEqual(self.b['_dashboard_text']({'error': '  a\n b  '}), 'a b')
        self.assertEqual(len(self.b['_dashboard_text']('x' * 500)), 220)
