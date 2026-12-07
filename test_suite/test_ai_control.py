"""AI 控制面纯逻辑测试：不联网、不导入 main。"""
import json
import unittest
from datetime import datetime

from app import ai_control
from ai_assistant import TYPE_SUGGESTIONS, valid_suggestion


class AIControlTests(unittest.TestCase):
    def test_audit_finds_cross_task_problems_without_ai(self):
        tasks = [
            {"id": 1, "name": "签到", "type": "signin", "enabled": 1, "target": "@example_bot",
             "command": "/start", "win_start": "08:00", "win_end": "09:00", "button_mode": "script",
             "ai_provider_ids": "deadbeefdeadbeef", "last_status": ""},
            {"id": 2, "name": "签到副本", "type": "signin", "enabled": 1, "target": "@example_bot",
             "command": "/start", "win_start": "08:00", "win_end": "09:00", "button_mode": "script",
             "ai_provider_ids": "", "last_status": "failed"},
            {"id": 3, "name": "过期定时", "type": "scheduled_register", "enabled": 1,
             "target": "@example_bot", "command": "/start", "btn_text": "注册", "keywords": "开注",
             "reply_text": "/start", "success_kw": "成功", "scheduled_at": "2020-01-01T00:00:00",
             "button_mode": "script"},
            {"id": 4, "name": "防验证", "type": "signin_guard", "enabled": 1,
             "target": "@example_bot", "groups": "", "btn_text": "验证", "button_mode": "script"},
        ]
        findings = ai_control.audit_tasks(
            tasks, validate_task=lambda row: ["窗口无效"] if row.get("id") == 1 else [],
            enabled_providers=set(), now=datetime(2026, 1, 1))
        codes = {(item["task_id"], item["code"]) for item in findings}
        self.assertIn((1, "invalid_config"), codes)
        self.assertIn((1, "provider_missing"), codes)
        self.assertIn((2, "duplicate_task"), codes)
        self.assertIn((3, "schedule_expired"), codes)
        self.assertIn((4, "empty_groups"), codes)
        self.assertTrue(all(item["severity"] in ("error", "warn", "info") for item in findings))

    def test_bulk_plan_merges_duplicates_and_drops_non_whitelist(self):
        tasks = [{"id": 7, "name": "签到", "type": "signin"}]
        obj = {"changes": [
            {"task_id": 7, "task_name": "签到", "fields": {"type": "custom", "command_delay": 1.5, "target": "@bad"}},
            {"task_id": 7, "task_name": "签到", "fields": {"command_delay": 2.5, "button_delay": 3}},
        ]}
        clean, warnings = ai_control.sanitize_bulk_changes(obj, tasks, TYPE_SUGGESTIONS, valid_suggestion)
        self.assertEqual(len(clean), 1)
        self.assertEqual(clean[0]["fields"], {"command_delay": 2.5, "button_delay": 3})
        self.assertTrue(any("type" in warning for warning in warnings))
        self.assertTrue(any("target" in warning for warning in warnings))

    def test_bulk_plan_rejects_out_of_range_value(self):
        tasks = [{"id": 8, "name": "签到", "type": "signin"}]
        clean, warnings = ai_control.sanitize_bulk_changes(
            {"changes": [{"task_id": 8, "fields": {"command_delay": 999}}]},
            tasks, TYPE_SUGGESTIONS, valid_suggestion)
        self.assertEqual(clean, [])
        self.assertTrue(any("范围" in warning or "不合法" in warning for warning in warnings))

    def test_candidates_clamp_scores_and_require_text(self):
        items = ai_control.sanitize_candidates({"candidates": [
            {"text": "在", "tone": "自然接话", "owner_score": 130, "ai_score": -1, "repeat_score": 50, "risk": "low"},
            {"text": "  ", "tone": "x"}, "bad",
        ]})
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["owner_score"], 100)
        self.assertEqual(items[0]["ai_score"], 0)
        self.assertEqual(items[0]["risk"], "low")


if __name__ == "__main__":
    unittest.main()
