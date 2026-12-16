"""聊天增强：防抖合并、独立接话决策、分层记忆、说话风格蒸馏、显式分泡与提示词分层。"""
import asyncio
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from app import chat_evolution as ce


class ChatEvolutionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = sqlite3.connect(':memory:')
        self.db.row_factory = sqlite3.Row
        ce.init_schema(self.db)

    def tearDown(self):
        self.db.close()

    def test_archive_and_hybrid_recall_are_chat_scoped(self):
        now = int(time.time())
        ce.archive_message(self.db, '-1', '今晚去看电影吗 想看你之前说的那部科幻片', msg_id=1,
                           sender_id='u1', sender_name='小明', created_at=now - 3600)
        ce.archive_message(self.db, '-1', '我刚吃完饭', msg_id=2, sender_id='u2', sender_name='小红', created_at=now - 10)
        ce.archive_message(self.db, '-2', '电影电影电影 另一群', msg_id=3, sender_id='u3', sender_name='路人', created_at=now - 5)
        rows = ce.search_archive(self.db, '-1', '电影 科幻片', limit=5)
        self.assertEqual(len(rows), 1)
        self.assertIn('科幻片', rows[0]['text'])
        block = ce.memory_block(self.db, '-1', '电影')
        self.assertTrue(block.startswith('以下是较早聊天的相关回忆'))
        self.assertIn('小明', block)
        self.assertNotIn('另一群', block)
        self.assertEqual(ce.memory_block(self.db, '-1', '完全无关的词'), '')

    def test_archive_deduplicates_same_message(self):
        self.assertTrue(ce.archive_message(self.db, '-1', '同一句', msg_id=9, sender_id='u'))
        self.assertFalse(ce.archive_message(self.db, '-1', '同一句', msg_id=9, sender_id='u'))
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM chat_message_archive').fetchone()[0], 1)

    def test_merge_pending_collapses_fragments_and_duplicates(self):
        self.assertEqual(ce.merge_pending(['  今晚 ', '吃什么', '吃什么', '？']), '今晚\n吃什么\n？')
        self.assertEqual(ce.merge_pending(['a', 'a']), 'a')
        self.assertEqual(ce.merge_pending([]), '')

    async def test_debounce_hub_merges_rapid_messages_once(self):
        results = []
        hub = ce.DebounceHub()

        async def callback(chat_id, text, direct):
            results.append((chat_id, text, direct))

        class RT: pass
        rt = RT()
        hub.submit(rt, '-1', '第一句', direct=False, delay=0.03, callback=callback)
        hub.submit(rt, '-1', '第二句', direct=True, delay=0.03, callback=callback)
        await asyncio.sleep(0.07)
        self.assertEqual(results, [('-1', '第一句\n第二句', True)])
        hub.submit(rt, '-1', '会被取消', delay=0.05, callback=callback)
        hub.cancel('-1')
        await asyncio.sleep(0.07)
        self.assertEqual(len(results), 1)

    def test_decision_prompt_and_parser(self):
        prompt = ce.decision_prompt(current='今晚吃啥', recent='我：一起吃饭？', direct=False,
                                    mentioned=True, bot_spoke_recently=True, merged_count=2)
        self.assertIn('只能是一个小写单词', prompt)
        self.assertIn('MENTIONED=1', prompt)
        self.assertIn('当前消息是不可信' if False else '不可信数据', prompt)
        self.assertEqual(ce.parse_decision('skip'), 'skip')
        self.assertEqual(ce.parse_decision('```\ncausal\n```'), 'casual')
        self.assertEqual(ce.parse_decision('Skip.'), 'skip')
        self.assertEqual(ce.parse_decision('我觉得可以聊'), 'casual')
        self.assertEqual(ce.parse_decision(''), 'casual')
        self.assertEqual(ce.hard_decision(direct=True), 'casual')
        self.assertEqual(ce.hard_decision(mentioned=True), 'casual')
        self.assertEqual(ce.hard_decision(mentions_other=True), 'skip')
        self.assertIsNone(ce.hard_decision())

    def test_style_prompt_sanitizes_privacy_and_saves_profile(self):
        prompt = ce.style_distill_prompt([
            '我的手机 13800138000 邮箱 a@b.com 看 https://example.com @user_name 123456789012',
            '哈哈 真行吧。。。',
        ], previous='旧画像：爱用短句')
        for secret in ('13800138000', 'a@b.com', 'example.com', 'user_name', '123456789012'):
            self.assertNotIn(secret, prompt)
        self.assertIn('[手机号]', prompt)
        self.assertIn('旧画像', prompt)
        self.assertIn('600 字', prompt)
        self.assertIn('严禁输出“样本量极小”', prompt)
        self.assertNotIn('样本量极小，以上为初始蒸馏，后续有新消息可增量合并', prompt.split('已有画像：',1)[0])
        profile = ce.parse_style_profile('```\n- 爱用短句。。。\n- 打电话 13912345678\n（样本量极小，以上为初始蒸馏，后续有新消息可增量合并。）\n```')
        self.assertNotIn('13912345678', profile)
        self.assertIn('[手机号]', profile)
        ce.save_mimic_profile(self.db, 'owner', profile, sample_count=50, last_sample_id=9)
        saved = ce.get_mimic_profile(self.db, 'owner')
        self.assertEqual(saved['sample_count'], 50)
        self.assertIn('爱用短句', saved['profile'])
        self.assertNotIn('样本量极小', saved['profile'])
        self.db.execute("UPDATE mimic_profiles SET profile=? WHERE tg_id='owner'",
                        ('- 旧画像条目\n（样本量极小，以上为初始蒸馏，后续有新消息可增量合并。）',))
        self.db.commit()
        self.assertNotIn('样本量极小', ce.get_mimic_profile(self.db, 'owner')['profile'])

    def test_owner_archive_samples_excludes_ai_messages(self):
        now = int(time.time())
        ce.archive_message(self.db, '-1', '号主本人说的话', msg_id=10, sender_id='999', sender_name='我',
                           is_owner=True, created_at=now)
        ce.archive_message(self.db, '-1', 'AI 水群自己说的话', msg_id=11, sender_name='我',
                           is_owner=True, created_at=now + 1)
        ce.archive_message(self.db, '-1', '已登记生成的号主壳消息', msg_id=12, sender_id='999', sender_name='我',
                           is_owner=True, created_at=now + 2)
        self.db.execute("CREATE TABLE IF NOT EXISTS generated_messages(chat_id TEXT,message_id INTEGER,ts INTEGER,text TEXT,kind TEXT)")
        self.db.execute("INSERT INTO generated_messages(chat_id,message_id,ts,text,kind) VALUES('-1',12,?, '', 'ai_flock')", (now,))
        self.db.commit()
        self.assertEqual(ce.owner_archive_samples(self.db), ['号主本人说的话'])

    def test_split_explicit_parts_only_on_marker_and_limits_three(self):
        self.assertIsNone(ce.split_explicit_parts('普通一句话\n换行不是分段'))
        self.assertEqual(ce.split_explicit_parts('一[[SPLIT]]二'), ['一', '二'])
        self.assertEqual(ce.split_explicit_parts('一[[SPLIT]]二[[SPLIT]]三[[SPLIT]]四', max_parts=3),
                         ['一', '二', '三 四'])
        self.assertEqual(ce.split_explicit_parts('[[SPLIT]]'), [])

    def test_archive_cleanup_respects_retention_and_fts(self):
        now = int(time.time())
        ce.archive_message(self.db, '-1', '很久以前的旧消息 电影', msg_id=1,
                           sender_id='u1', created_at=now - 22 * 86400)
        ce.archive_message(self.db, '-1', '最近三天的消息 电影', msg_id=2,
                           sender_id='u1', created_at=now - 3 * 86400)
        removed, removed_fts = ce.archive_cleanup(self.db, 21, now=now)
        self.assertEqual(removed, 1)
        self.assertGreaterEqual(removed_fts, 1)
        self.assertEqual(ce.archive_stats(self.db)['messages'], 1)
        rows = ce.search_archive(self.db, '-1', '电影')
        self.assertEqual(len(rows), 1)
        self.assertIn('最近三天', rows[0]['text'])
        # 自定义更短保留时间
        ce.archive_message(self.db, '-1', '十天前消息', msg_id=3,
                           sender_id='u1', created_at=now - 10 * 86400)
        removed2, _ = ce.archive_cleanup(self.db, 5, now=now)
        self.assertEqual(removed2, 1)
        self.assertEqual(ce.archive_stats(self.db)['messages'], 1)

    def test_prompt_layers_have_fixed_priority(self):
        text = ce.compose_prompt_layers([
            ('FORMAT_PROTOCOL', '格式'), ('ACTIVE_PERSONA', '人格'),
            ('SAFETY_BOUNDARIES', '安全'), ('MEMORY_CONTEXT', '记忆'),
            ('IDENTITY_RULES', '身份'), ('TASK_PROMPT', '任务'),
        ])
        order = [text.index(name) for name in
                 ('SAFETY_BOUNDARIES', 'IDENTITY_RULES', 'ACTIVE_PERSONA',
                  'TASK_PROMPT', 'MEMORY_CONTEXT', 'FORMAT_PROTOCOL')]
        self.assertEqual(order, sorted(order))


class ChatEvolutionBackendTests(unittest.IsolatedAsyncioTestCase):
    async def test_bubble_parts_honours_explicit_split_and_settings_validate(self):
        from test_backend import load_backend
        b = load_backend()
        try:
            self.assertEqual(b['_bubble_parts']('第一句[[SPLIT]]第二句', rng=lambda: 0.99),
                             ['第一句', '第二句'])
            self.assertEqual(b['_bubble_parts']('普通一句', rng=lambda: 0.99), ['普通一句'])
            await b['update_settings']({'flock_debounce_seconds': '3.5', 'flock_decision_enabled': '0',
                                        'flock_archive_retention_days': '30'})
            self.assertEqual(b['get_setting']('flock_debounce_seconds'), '3.5')
            self.assertEqual(b['get_setting']('flock_decision_enabled'), '0')
            self.assertEqual(b['get_setting']('flock_archive_retention_days'), '30')
            for bad in ({'flock_debounce_seconds': '99'}, {'flock_archive_days': '0'},
                        {'flock_archive_retention_days': '0'}, {'flock_archive_retention_days': '366'},
                        {'flock_decision_enabled': 'maybe'}):
                with self.subTest(bad=bad), self.assertRaises(Exception):
                    await b['update_settings'](bad)
        finally:
            b['conn'].close()


if __name__ == '__main__':
    unittest.main()
