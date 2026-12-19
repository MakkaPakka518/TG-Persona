"""文本验证 / 验证来源 / 保号随机时间段的离线回归（不联网、不读真实数据）。"""
import asyncio
import time
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_backend import load_backend, message, HTTPException


class TextCaptchaTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()

    def test_math_answer(self):
        answer = self.b['_text_math_answer']
        self.assertEqual(answer('请计算：9 × 7 = ?'), '63')
        self.assertEqual(answer('９×７＝？'), '63')
        self.assertEqual(answer('12 + 8 = ?'), '20')
        self.assertEqual(answer('100 ÷ 4 = ?'), '25')
        self.assertEqual(answer('3 - 5 = ?'), '-2')
        self.assertEqual(answer('4 − 1 = ?'), '3')
        self.assertEqual(answer('8 − 5 = ?'), '3')
        self.assertEqual(answer('7 − 7 = ?'), '0')
        self.assertEqual(answer('请问 6×6 等于多少？'), '36')

    def test_math_rejects_non_questions(self):
        answer = self.b['_text_math_answer']
        self.assertEqual(answer('签到成功，积分 +5'), '')
        self.assertEqual(answer('欢迎使用 2024-11 月会员'), '')
        self.assertEqual(answer(''), '')

    def test_math_image_recognition_cross_check(self):
        parse = self.b['_parse_math_recognition']
        self.assertEqual(parse('8+5=13'), ('13', '8+5'))
        self.assertEqual(parse('8+5=14'), ('13', '8+5'))   # AI 算错时本地重算纠正
        self.assertEqual(parse('8+5＝１３'), ('13', '8+5'))
        self.assertEqual(parse('13'), ('13', '13'))
        self.assertEqual(parse('8*7'), ('56', '8*7'))
        self.assertEqual(parse(''), ('', ''))

    def test_answer_button_tolerant_match(self):
        match = self.b['_match_answer_button']
        self.assertEqual(match('13', ['13', '18']), '13')
        self.assertEqual(match('13', ['13 分', '18']), '13 分')
        self.assertEqual(match('13', ['１３', '18']), '１３')
        self.assertEqual(match('13.0', ['13', '18']), '13')
        self.assertEqual(match('13', ['12', '18']), '')
        self.assertEqual(match('', ['13']), '')

    def test_prompt_detection(self):
        prompt = self.b['_text_captcha_prompt']
        self.assertTrue(prompt('请计算：9 × 7 = ?\n直接回复数字答案即可完成签到（2分钟内有效）'))
        self.assertTrue(prompt('验证：十二生肖里的第三个是什么？直接回复答案'))
        self.assertTrue(prompt('🧮 签到验证\n\n4 − 1 = ?\n\n请选择正确答案，答对后完成签到。\n题目 2 分钟有效'))
        self.assertTrue(prompt('签到验证：请选择正确答案'))
        self.assertFalse(prompt('签到成功'))
        self.assertFalse(prompt(''))

    async def test_solve_local_first(self):
        solve = self.b['solve_text_captcha']
        self.assertEqual(await solve('请计算：9 × 7 = ?'), ('63', 'local'))

    async def test_solve_without_provider_fails(self):
        solve = self.b['solve_text_captcha']
        self.b['_ordered_ai_providers'] = lambda ids=None: []
        with self.assertRaises(ValueError):
            await solve('请把“春天”的拼音发我')

    async def test_solve_uses_ai_and_strips_prefix(self):
        solve = self.b['solve_text_captcha']
        self.b['_ordered_ai_providers'] = lambda ids=None: [{'id': 'a' * 16, 'key': 'k'}]
        self.b['_call_ai'] = AsyncMock(return_value='答案: chuntian')
        self.assertEqual(await solve('请把“春天”的拼音发我'), ('chuntian', 'ai'))


class AnswerActionTests(unittest.TestCase):
    """数学/文字验证也能选择「点按钮」，旧任务默认仍是回复。"""

    def setUp(self):
        self.b = load_backend()

    def test_defaults_to_reply(self):
        action = self.b['_signin_answer_action']
        self.assertEqual(action({}, 'text', has_text=True), 'reply')
        self.assertEqual(action({'signin_image_action': ''}, 'captcha', has_image=True), 'reply')
        self.assertEqual(action({'signin_image_action': 'reply'}, 'image', has_image=True), 'reply')

    def test_math_and_text_can_click(self):
        action = self.b['_signin_answer_action']
        self.assertEqual(action({'signin_image_action': 'click'}, 'text', has_text=True), 'click')
        self.assertEqual(action({'signin_image_action': 'click'}, 'captcha', has_image=True), 'click')

    def test_poem_always_clicks(self):
        self.assertEqual(self.b['_signin_answer_action']({}, 'poem'), 'click')

    def test_math_always_clicks(self):
        action = self.b['_signin_answer_action']
        self.assertEqual(action({}, 'math'), 'click')
        self.assertEqual(action({'signin_image_action': 'reply'}, 'math', has_image=True), 'click')

    def test_no_content_stays_reply(self):
        action = self.b['_signin_answer_action']
        self.assertEqual(action({'signin_image_action': 'click'}, 'text', has_text=False), 'reply')


class SourceFieldTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()

    def test_source_defaults_to_image(self):
        source = self.b['_signin_captcha_source']
        self.assertEqual(source({'signin_captcha_source': ''}), {'image'})
        self.assertEqual(source({}), {'image'})
        self.assertEqual(source({'signin_captcha_source': 'image,text'}), {'image', 'text'})
        self.assertEqual(source({'signin_captcha_source': 'text'}), {'text'})
        # 文本验证没填来源时按文本处理（旧任务跟升级前一致），验证码识别才默认图片
        self.assertEqual(source({'signin_captcha_source': '', 'signin_recognition_mode': 'text'}), {'text'})
        self.assertEqual(source({'signin_recognition_mode': 'text'}), {'text'})
        self.assertEqual(source({'signin_recognition_mode': 'captcha'}), {'image'})
        self.assertEqual(source({'signin_recognition_mode': 'text', 'signin_captcha_source': 'image,text'}), {'image', 'text'})

    def test_text_mode_accepted(self):
        mode = self.b['_signin_recognition_mode']
        self.assertEqual(mode({'signin_recognition_mode': 'text'}), 'text')
        self.assertEqual(mode({'signin_recognition_mode': 'math'}), 'math')

    def test_validation(self):
        AutoIn = self.b['AutoIn']; valid = self.b['_valid_auto']
        base = dict(name='文本验证', target='@dummy', command='/checkin', click_btn=1)
        valid(AutoIn(signin_recognition_mode='text', signin_captcha_source='text', **base))
        valid(AutoIn(signin_recognition_mode='captcha', signin_captcha=1,
                     signin_captcha_source='image,text', **base))
        with self.assertRaises(HTTPException):
            valid(AutoIn(signin_recognition_mode='captcha', signin_captcha=1,
                         signin_captcha_source='video', **base))
        with self.assertRaises(HTTPException):
            valid(AutoIn(signin_recognition_mode='image', signin_captcha_source='image', **base))
        valid(AutoIn(signin_recognition_mode='emoji', **base))
        with self.assertRaises(HTTPException):
            valid(AutoIn(signin_recognition_mode='emoji', signin_captcha_source='image', **base))
        # 图片数学题固定点按钮：不需要验证来源，也不能与旧验证码开关同时开
        valid(AutoIn(signin_recognition_mode='math', **base))
        with self.assertRaises(HTTPException):
            valid(AutoIn(signin_recognition_mode='math', signin_captcha_source='image', **base))
        with self.assertRaises(HTTPException):
            valid(AutoIn(signin_recognition_mode='math', signin_captcha=1, **base))

    async def test_custom_captcha_lookup_text(self):
        lookup = self.b['_custom_captcha_lookup']
        self.b['_await_signin_text_captcha'] = AsyncMock(return_value=(message(9, '请计算：9 × 7 = ?'), '请计算：9 × 7 = ?'))
        self.b['_await_signin_image'] = AsyncMock(return_value=(None, None, ''))
        self.b['_ordered_ai_providers'] = lambda ids=None: []
        found, answer = await lookup({'t': 'captcha', 'source': 'text'}, 'entity', 0, {})
        self.assertEqual(found.id, 9)
        self.assertEqual(answer, '63')

    async def test_custom_captcha_lookup_defaults_to_image(self):
        lookup = self.b['_custom_captcha_lookup']
        image = AsyncMock(return_value=(message(5, '验证码'), b'img', '请输入验证码'))
        self.b['_await_signin_image'] = image
        self.b['recognize_image_text'] = AsyncMock(return_value='AB12')
        found, answer = await lookup({'t': 'captcha', 'length': 4}, 'entity', 0, {})
        self.assertEqual((found.id, answer), (5, 'AB12'))
        self.assertEqual(image.await_count, 1)

    async def test_custom_captcha_lookup_both_falls_back(self):
        lookup = self.b['_custom_captcha_lookup']
        self.b['_await_signin_image'] = AsyncMock(return_value=(None, None, ''))
        self.b['_await_signin_text_captcha'] = AsyncMock(return_value=(message(7, '8+9=?'), '8+9=?'))
        self.b['_ordered_ai_providers'] = lambda ids=None: []
        found, answer = await lookup({'t': 'captcha', 'source': 'both'}, 'entity', 0, {})
        self.assertEqual((found.id, answer), (7, '17'))

    async def test_custom_captcha_lookup_reports_missing(self):
        lookup = self.b['_custom_captcha_lookup']
        self.b['_await_signin_image'] = AsyncMock(return_value=(None, None, ''))
        self.b['_await_signin_text_captcha'] = AsyncMock(return_value=(None, ''))
        with self.assertRaises(ValueError):
            await lookup({'t': 'captcha', 'source': 'both'}, 'entity', 0, {})


class EmojiOrderTests(unittest.IsolatedAsyncioTestCase):
    """表情顺序验证：解析顺序、匹配表情按钮、按步点击。"""

    def setUp(self):
        self.b = load_backend()

    def test_sequence_and_step_number(self):
        text = ('🛡 签到安全验证\n\n请在 60 秒内按顺序点击：🐙 → 🦊\n\n'
                '第 1 步：点击下方的 🐙。\n等提示更新后，再点击 🦊，请勿连续快点。')
        self.assertEqual(self.b['_emoji_sequence'](text), ['🐙', '🦊'])
        self.assertEqual(self.b['_emoji_step_no'](text), 1)
        self.assertEqual(self.b['_emoji_sequence']('签到成功，积分 +5'), [])
        self.assertEqual(self.b['_emoji_step_no']('已签到'), 0)

    def test_button_matching_handles_variation_selector(self):
        octopus = SimpleNamespace(text='🐙\ufe0f')
        flow = SimpleNamespace(text='📒 查看签到流水')
        find = self.b['_emoji_find_button']
        self.assertIs(find([[octopus, flow]], '🐙'), octopus)
        self.assertIsNone(find([[flow]], '🦊'))

    async def test_await_finds_prompt_with_matching_buttons(self):
        buttons = [[SimpleNamespace(text='🦊'), SimpleNamespace(text='🐼')],
                   [SimpleNamespace(text='🐙'), SimpleNamespace(text='🐸')]]
        text = '请在 60 秒内按顺序点击：🐙 → 🦊\n第 1 步：点击下方的 🐙。'
        self.b['client'].get_messages = AsyncMock(return_value=[message(30, text, buttons=buttons)])
        found, sequence, prompt = await self.b['_await_signin_emoji']('entity', timeout=1, min_id=1)
        self.assertEqual(found.id, 30)
        self.assertEqual(sequence, ['🐙', '🦊'])
        self.assertIn('按顺序点击', prompt)

    async def test_await_skips_prompt_without_buttons(self):
        text = '请在 60 秒内按顺序点击：🐙 → 🦊'
        self.b['client'].get_messages = AsyncMock(return_value=[message(31, text, buttons=[])])
        found, sequence, _ = await self.b['_await_signin_emoji']('entity', timeout=0)
        self.assertIsNone(found)
        self.assertEqual(sequence, [])

    async def test_click_sequence_waits_for_step_update(self):
        clicks = []

        def make_button(label):
            async def click():
                clicks.append(label)
                return SimpleNamespace(message='')
            return SimpleNamespace(text=label, click=click)

        octopus, fox = make_button('🐙'), make_button('🦊')
        first = message(40, '请在 60 秒内按顺序点击：🐙 → 🦊\n第 1 步：点击下方的 🐙。',
                        buttons=[[SimpleNamespace(text='🐼'), octopus], [fox]])
        second = message(40, '请在 60 秒内按顺序点击：🐙 → 🦊\n第 2 步：点击下方的 🦊。',
                         buttons=[[SimpleNamespace(text='🐼'), octopus], [fox]])
        self.b['client'].get_messages = AsyncMock(return_value=second)
        with patch.object(asyncio, 'sleep', new=AsyncMock()):
            result = await self.b['_click_emoji_sequence']('entity', first, ['🐙', '🦊'], 1.6)
        self.assertEqual(clicks, ['🐙', '🦊'])
        self.assertEqual(result, '🐙→🦊')

    async def test_click_sequence_reports_missing_button(self):
        first = message(41, '请在 60 秒内按顺序点击：🐙 → 🦊', buttons=[[SimpleNamespace(text='🐼')]])
        with self.assertRaises(ValueError):
            await self.b['_click_emoji_sequence']('entity', first, ['🐙', '🦊'], 1.6)

    async def test_custom_step_emoji_click_and_returns_sequence(self):
        lookup = self.b['_custom_captcha_lookup']
        prompt = message(42, '请在 60 秒内按顺序点击：🐙 → 🦊')
        self.b['_await_signin_emoji'] = AsyncMock(return_value=(prompt, ['🐙', '🦊'], '请在 60 秒内按顺序点击：🐙 → 🦊'))
        self.b['_click_emoji_sequence'] = AsyncMock(return_value='🐙→🦊')
        found, answer = await lookup({'t': 'captcha', 'source': 'emoji'}, 'entity', 0, {})
        self.assertEqual((found.id, answer), (42, '🐙→🦊'))


class KeepaliveWindowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()

    def test_pick_inside_window(self):
        pick = self.b['_keepalive_window_pick']
        base = int(datetime(2026, 12, 1, 0, 30, tzinfo=self.b['tzinfo']()).timestamp())
        with patch.object(time, 'time', return_value=base):
            for _ in range(20):
                at = pick(base, '09:00', '11:30')
                local = datetime.fromtimestamp(at, self.b['tzinfo']())
                self.assertEqual(local.date().isoformat(), '2026-12-01')
                self.assertTrue(9 * 60 <= local.hour * 60 + local.minute <= 11 * 60 + 30)

    def test_pick_rejects_bad_or_past_window(self):
        pick = self.b['_keepalive_window_pick']
        base = int(datetime(2026, 12, 1, 0, 0, tzinfo=self.b['tzinfo']()).timestamp())
        self.assertEqual(pick(base, '', ''), 0)
        self.assertEqual(pick(base, '12:00', '11:00'), 0)
        self.assertEqual(pick(base, '09:00', '25:00'), 0)

    def test_next_at_without_window_is_exact_interval(self):
        next_at = self.b['_keepalive_next_at']
        base = 1_800_000_000
        self.assertEqual(next_at({'poll_interval': 7 * 86400, 'keep_window': 0, 'win_start': '09:00', 'win_end': '11:00'}, base), base + 7 * 86400)

    def test_next_at_lands_in_window_day(self):
        next_at = self.b['_keepalive_next_at']
        tz = self.b['tzinfo']()
        base = int(datetime(2026, 12, 1, 10, 0, tzinfo=tz).timestamp())
        at = next_at({'poll_interval': 86400, 'keep_window': 1, 'win_start': '09:00', 'win_end': '10:30'}, base)
        local = datetime.fromtimestamp(at, tz)
        self.assertEqual(local.date().isoformat(), '2026-12-02')
        self.assertTrue(9 * 60 <= local.hour * 60 + local.minute <= 10 * 60 + 30)

    def test_short_interval_ignores_window(self):
        next_at = self.b['_keepalive_next_at']
        base = 1_800_000_000
        self.assertEqual(next_at({'poll_interval': 3600, 'keep_window': 1, 'win_start': '09:00', 'win_end': '10:00'}, base), base + 3600)

    def test_validation_accepts_and_rejects_window(self):
        AutoIn = self.b['AutoIn']; valid = self.b['_valid_auto']
        base = dict(type='keepalive', name='群保号', target='@group', reply_text='1', poll_interval=7 * 86400)
        valid(AutoIn(keep_window=1, win_start='09:00', win_end='11:00', **base))
        valid(AutoIn(**base))
        valid(AutoIn(keep_window=0, win_start='11:00', win_end='09:00', **base))
        with self.assertRaises(HTTPException):
            valid(AutoIn(keep_window=1, win_start='11:00', win_end='09:00', **base))
        with self.assertRaises(HTTPException):
            valid(AutoIn(keep_window=1, win_start='9:00', win_end='', **base))
        with self.assertRaises(HTTPException):
            valid(AutoIn(type='keepalive', name='短间隔', target='@group', reply_text='1',
                         poll_interval=3600, keep_window=1, win_start='09:00', win_end='11:00'))


class RedpacketWindowTests(unittest.TestCase):
    def setUp(self):
        self.b = load_backend()

    def test_window_allows_24h_by_default_and_handles_cross_midnight(self):
        open_window = self.b['_redpacket_window_open']
        def at(h, m):
            return datetime(2026, 12, 1, h, m, tzinfo=timezone.utc)
        self.assertTrue(open_window({'keep_window': 0, 'win_start': '', 'win_end': ''}, at(3, 0)))
        self.assertTrue(open_window({'keep_window': 1, 'win_start': '08:00', 'win_end': '23:00'}, at(8, 0)))
        self.assertFalse(open_window({'keep_window': 1, 'win_start': '08:00', 'win_end': '23:00'}, at(23, 0)))
        self.assertTrue(open_window({'keep_window': 1, 'win_start': '22:00', 'win_end': '02:00'}, at(23, 30)))
        self.assertTrue(open_window({'keep_window': 1, 'win_start': '22:00', 'win_end': '02:00'}, at(1, 59)))
        self.assertFalse(open_window({'keep_window': 1, 'win_start': '22:00', 'win_end': '02:00'}, at(2, 0)))
        self.assertFalse(open_window({'keep_window': 1, 'win_start': '22:00', 'win_end': '02:00'}, at(12, 0)))

    def test_redpacket_validation_accepts_and_rejects_window(self):
        AutoIn = self.b['AutoIn']; valid = self.b['_valid_auto']
        base = dict(type='redpacket', name='红包', groups='-100560')
        valid(AutoIn(**base))
        valid(AutoIn(keep_window=1, win_start='08:00', win_end='23:00', **base))
        valid(AutoIn(keep_window=1, win_start='22:00', win_end='02:00', **base))
        with self.assertRaises(HTTPException):
            valid(AutoIn(keep_window=1, win_start='09:00', win_end='09:00', **base))
        with self.assertRaises(HTTPException):
            valid(AutoIn(keep_window=1, win_start='25:00', win_end='23:00', **base))


if __name__ == '__main__':
    unittest.main()
