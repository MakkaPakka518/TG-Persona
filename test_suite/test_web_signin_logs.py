"""网页流程结果应进入统一签到日志并遵守全局通知设置。"""
import unittest
from unittest.mock import Mock

from test_backend import load_backend


class WebSigninLogTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = load_backend()
        cursor = self.b["conn"].execute(
            "INSERT INTO web_signins(name,site,username,password) VALUES(?,?,?,?)",
            ("示例站点", "https://example.test", "user", "pass"),
        )
        self.web_signin_id = cursor.lastrowid
        self.b["conn"].commit()

    async def asyncTearDown(self):
        self.b["conn"].close()

    async def test_web_result_is_in_signin_logs_and_failure_reason_is_kept(self):
        self.b["set_setting"]("notify_on_fail", "1")
        self.b["_web_signin_record"](self.web_signin_id, {"ok": False, "message": "表单登录未通过站点确认", "site": "https://example.test"})
        result = await self.b["get_logs"](kind="signin")
        self.assertEqual(len(result["hits"]), 1)
        hit = result["hits"][0]
        self.assertEqual(hit["action"], "web_signin")
        self.assertFalse(hit["ok"])
        self.assertEqual(hit["content"], "示例站点")
        self.assertEqual(hit["reply"], "表单登录未通过站点确认")
        self.assertEqual(result["counts"]["signin"], 1)
        self.b["notify_event"].assert_called_once_with(
            "fail", "Web签到 · 示例站点", "表单登录未通过站点确认"
        )

    async def test_success_notification_uses_global_success_switch(self):
        self.b["set_setting"]("notify_on_success", "1")
        self.b["_web_signin_record"](self.web_signin_id, {"ok": True, "message": "签到成功", "site": "https://example.test"})
        self.b["notify_event"].assert_called_once_with("success", "Web签到 · 示例站点", "签到成功")
        result = await self.b["get_logs"](kind="signin")
        self.assertEqual(result["hits"][0]["action"], "web_signin")
        self.assertTrue(result["hits"][0]["ok"])
