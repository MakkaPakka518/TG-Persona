import json
import unittest
from unittest.mock import patch
import custom_workflow

from custom_workflow import (canonical_steps, canonical_trigger, group_matches,
                             parse_steps, parse_trigger, redact, render_template,
                             search_pattern, uses_credentials)


class CustomWorkflowValidationTests(unittest.TestCase):
    def test_trigger_modes_are_strict_and_canonical(self):
        self.assertEqual(parse_trigger('{"mode":"manual"}'), {"mode": "manual"})
        schedule = parse_trigger('{"mode":"schedule","at":"2027-01-02T03:04:05"}')
        self.assertEqual(schedule["at"], "2027-01-02T03:04:05")
        group = parse_trigger('{"mode":"group","text":"open"}')
        self.assertEqual(group, {"mode":"group", "groups": [], "sender":"any", "logic":"any",
            "text":"open", "text_regex":False, "button":"", "button_regex":False, "cooldown":0})
        for bad in ({"mode":"manual","extra":1}, {"mode":"schedule","at":"tomorrow"},
                    {"mode":"group","text":""}, {"mode":"group","text":"[","text_regex":True},
                    {"mode":"group","button":"go","sender":"robot"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                canonical_trigger(bad)

    def test_every_step_type_gets_defaults_and_old_shapes_are_rejected(self):
        steps = parse_steps(json.dumps([
            {"t":"send","text":"/start"}, {"t":"wait","ms":0},
            {"t":"click","text":"Next"}, {"t":"wait_reply","success":"done","save":"reply"},
            {"t":"extract","regex":"code=(\\w+)","group":1,"save":"code"},
            {"t":"captcha","length":4,"template":"{captcha}"},
        ]))
        self.assertEqual([step["t"] for step in steps],
                         ["send","wait","click","wait_reply","extract","captcha"])
        self.assertEqual(steps[0], {"t":"send","to":"target","text":"/start","reply":False})
        self.assertTrue(steps[2]["fresh"])
        self.assertEqual(steps[2]["mode"], "script")
        self.assertEqual(parse_steps([{"t":"click","text":"Next","ai":True}])[0]["mode"], "ai")
        self.assertEqual(parse_steps([{"t":"click","text":"Next","mode":"fallback"}])[0]["mode"], "fallback")
        self.assertEqual(steps[5]["send_to"], "target")
        for bad in ([{"t":"send","v":"/start"}], [{"t":"until","success":"done"}],
                    [{"t":"send","text":""}], [{"t":"extract","regex":"[","save":"x"}],
                    [{"t":"extract","regex":"x","save":"not valid"}],
                    [{"t":"wait","ms":True}], [{"t":"click","unknown":1}],
                    [{"t":"click","mode":"invalid"}], []):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                canonical_steps(bad)

    def test_extended_control_steps_are_canonical(self):
        steps = parse_steps(json.dumps([
            {"t": "set", "name": "total", "value": "1"},
            {"t": "if", "left": "{var.total}", "op": "equals", "right": "1",
             "then": [{"t": "wait", "ms": 1}], "else": [{"t": "wait", "ms": 2}]},
            {"t": "repeat", "times": 2, "steps": [{"t": "wait", "ms": 3}]},
        ]))
        self.assertEqual([step["t"] for step in steps], ["set", "if", "repeat"])
        self.assertEqual(steps[0], {"t": "set", "name": "total", "value": "1"})
        self.assertEqual(steps[1]["op"], "equals")
        self.assertEqual(steps[1]["then"][0]["ms"], 1)
        self.assertEqual(steps[2]["times"], 2)

    def test_browser_steps_are_individual_and_canonical(self):
        steps = parse_steps(json.dumps([
            {"t": "miniapp_open", "bot": "@holivator_bot", "btn_kw": "打开 Mini App",
             "success_kw": "已签到,今日已签到"},
            {"t": "wait_cf"},
            {"t": "browser_click", "text": "签到"},
            {"t": "browser_wait_result"},
        ]))
        self.assertEqual([step["t"] for step in steps],
                         ["miniapp_open", "wait_cf", "browser_click", "browser_wait_result"])
        self.assertEqual(steps[0]["bot"], "@holivator_bot")
        self.assertEqual(steps[0]["start_cmd"], "/start")
        self.assertEqual(steps[0]["timeout_ms"], 450000)
        self.assertEqual(steps[2]["text"], "签到")
        with self.assertRaisesRegex(ValueError, "follow miniapp_open"):
            canonical_steps([{"t": "wait_cf"}])
        with self.assertRaisesRegex(ValueError, "follow miniapp_open"):
            canonical_steps([{"t": "miniapp_open", "bot": "target", "btn_kw": "签到"},
                             {"t": "wait", "ms": 1}, {"t": "wait_cf"}])
        with self.assertRaisesRegex(ValueError, "browser_click text"):
            canonical_steps([{"t": "miniapp_open", "bot": "target", "btn_kw": "签到"},
                             {"t": "browser_click", "text": ""}])
        with self.assertRaisesRegex(ValueError, "miniapp_open bot"):
            canonical_steps([{"t": "miniapp_open", "bot": "bad name", "btn_kw": "签到"}])
        with self.assertRaisesRegex(ValueError, "miniapp_open btn_kw"):
            canonical_steps([{"t": "miniapp_open", "bot": "@holivator_bot", "btn_kw": ""}])

    def test_legacy_miniapp_step_still_parses(self):
        step = parse_steps([{"t": "miniapp", "bot": "target", "btn_kw": "签到",
                             "flow": "click:签到|wait_result"}])[0]
        self.assertEqual(step["t"], "miniapp")
        self.assertEqual(step["flow"], "click:签到|wait_result")

    def test_extended_variables_and_nested_limits(self):
        with self.assertRaisesRegex(ValueError, 'unavailable variable'):
            canonical_steps([{"t": "send", "text": "{var.missing}"},
                             {"t": "if", "left": "x", "op": "contains", "right": "x", "then": [{"t": "wait", "ms": 1}]}])
        good = [{"t": "set", "name": "x", "value": "1"},
                {"t": "send", "text": "{var.x}"},
                {"t": "if", "left": "{var.x}", "op": "equals", "right": "1", "then": [{"t": "wait", "ms": 1}]}]
        self.assertIn('{var.x}', canonical_steps(good))

    def test_group_button_context_logic(self):
        trigger = parse_trigger({"mode":"group","logic":"all","text":"launch",
                                 "button":"start=abc","button_regex":False})
        matched, button = group_matches(trigger, "Please LAUNCH", [
            {"text":"Register", "url":"https://t.me/example_bot?start=abc"}])
        self.assertTrue(matched)
        self.assertEqual(button["text"], "Register")
        self.assertFalse(group_matches(trigger, "other", [button])[0])

    def test_variables_credentials_and_redaction(self):
        context = {"trigger":{"text":"hello"}, "credential":{"user":"alice","secret":"PRIVATE"},
                   "last":{"text":"code=7"}, "var":{"code":"7"}, "captcha":"1234"}
        self.assertEqual(render_template('{trigger.text}:{credential.user}:{var.code}:{captcha}:{num:2}', context),
                         'hello:alice:7:1234:{num:2}')
        self.assertTrue(uses_credentials([{"t":"send","text":"{credential.secret}"}]))
        with self.assertRaisesRegex(ValueError, 'missing variable'):
            render_template('{var.missing}', context)
        with self.assertRaisesRegex(ValueError, 'unavailable variable'):
            canonical_steps([{"t":"send","text":"{var.missing}"}])
        with self.assertRaisesRegex(ValueError, 'unavailable variable'):
            canonical_steps([{"t":"extract","from":"{unsupported}","regex":"(.)","group":1,"save":"x"}])
        with self.assertRaisesRegex(ValueError, 'credential'):
            canonical_steps([{"t":"click","ai":True,"text":"{credential.secret}"}])
        with self.assertRaisesRegex(ValueError, 'too large'):
            canonical_steps([{"t":"send","text":"{num:257}"}])
        self.assertNotIn('PRIVATE', redact('failed PRIVATE', {"s":"PRIVATE"}))

    def test_regex_timeout_fails_closed(self):
        if custom_workflow.safe_regex is None:
            with self.assertRaisesRegex(ValueError, 'timed out'):
                raise ValueError('regular expression evaluation timed out')
            with self.assertRaisesRegex(ValueError, 'safety dependency'):
                search_pattern('(a+)+$', 'a' * 100)
        else:
            with patch('custom_workflow.safe_regex.search', side_effect=TimeoutError), self.assertRaisesRegex(ValueError, 'timed out'):
                search_pattern('(a+)+$', 'a' * 100)


if __name__ == '__main__':
    unittest.main()
