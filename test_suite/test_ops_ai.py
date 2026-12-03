"""问问AI 与诊断模块的无网络回归。"""
import asyncio
import io
import json
import sqlite3
import tempfile
import unittest
import zipfile
from unittest import mock
from pathlib import Path

import ai_ops
import diagnostics


class SafeShellTests(unittest.TestCase):
    def test_allows_read_only(self):
        result = ai_ops._safe_shell("free -m")
        self.assertTrue(result.get("ok"), result)

    def test_blocks_write_and_exec(self):
        for command in ("echo hi > /tmp/x", "awk 'BEGIN{system(\"id\")}'",
                        "sed -n 1p /etc/hosts", "systemctl restart tg-persona",
                        "ls; rm -rf /tmp/x", "curl -X POST http://127.0.0.1:4096/session"):
            with self.subTest(command=command):
                self.assertFalse(ai_ops._safe_shell(command).get("ok"))


class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.data = Path(self.temp.name) / "data"
        self.data.mkdir()
        diagnostics.init(self.data)

    def tearDown(self):
        self.temp.cleanup()

    def test_snapshot_restore_only_missing(self):
        session = self.data / "tg.session"
        conn = sqlite3.connect(session)
        conn.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO sessions(value) VALUES ('live')")
        conn.commit()
        conn.close()
        result = diagnostics.snapshot_sessions(self.data, "unit")
        self.assertTrue(result["ok"])
        session.unlink()
        restored = diagnostics.restore_missing_sessions(self.data)
        self.assertEqual(len(restored), 1)
        self.assertEqual(sqlite3.connect(session).execute(
            "SELECT value FROM sessions").fetchone()[0], "live")
        # 已存在的 session 绝不被旧快照覆盖。
        session.write_bytes(b"NEW")
        diagnostics.restore_missing_sessions(self.data)
        self.assertEqual(session.read_bytes(), b"NEW")

    def test_export_redacts_and_has_core_files(self):
        (self.data / "runtime.log").write_text("password=secret123\n", encoding="utf-8")
        diagnostics.event("unit", message="api_key=sk-abcdefgh12345678")
        blob = diagnostics.export_zip(self.data, Path(self.temp.name))
        with zipfile.ZipFile(io.BytesIO(blob)) as zf:
            names = set(zf.namelist())
            self.assertTrue({"system.json", "docker.json", "runtime.log",
                             "diagnostic.jsonl", "sessions.json", "README.txt"} <= names)
            text = b"".join(zf.read(name) for name in names).decode("utf-8", "replace")
        self.assertNotIn("secret123", text)
        self.assertNotIn("sk-abcdefgh12345678", text)


class OpsServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        base = Path(self.temp.name)
        (base / "data").mkdir()
        (base / "docs").mkdir()
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.settings = {}
        self.service = ai_ops.OpsService(
            base, base / "data", self.db, None, base / "docs" / "knowledge.md",
            lambda: [], lambda: [], self.settings.get,
            lambda key, value: self.settings.__setitem__(key, value))

    def tearDown(self):
        self.db.close()
        self.temp.cleanup()

    async def test_thread_fallback_without_python39_api(self):
        with mock.patch.object(ai_ops, "_HAS_TO_THREAD", False):
            value = await ai_ops._to_thread(lambda x: x + 1, 41)
        self.assertEqual(value, 42)

    async def test_base_chat_persists_and_returns_snapshot(self):
        async def fake(prompt):
            self.assertIn("[运行快照]", prompt)
            return "结论：先看 session\n证据：快照\n下一步：切巡检"
        self.service.call_ai = fake
        result = await self.service.chat("acct", "", "更新后为什么掉登录", "base")
        self.assertEqual(result["mode"], "base")
        self.assertIn("先看 session", result["answer"])
        self.assertTrue(result["chat_id"].startswith("ops_"))
        saved = self.service.get_chat(result["chat_id"], "acct")
        self.assertEqual([m["role"] for m in saved["messages"]], ["user", "assistant"])
        self.assertNotIn("pro_session_id", saved)

    async def test_plus_prompts_include_previous_turns(self):
        prompts = []

        async def fake(prompt):
            prompts.append(prompt)
            return '{"tool":"answer","text":"好的"}'

        self.service.call_ai = fake
        first = await self.service.chat("acct", "", "第一个问题", "plus")
        second = await self.service.chat("acct", first["chat_id"], "第二个问题", "plus")
        self.assertEqual(second["chat_id"], first["chat_id"])
        self.assertIn("第一个问题", prompts[1])
        self.assertIn("第二个问题", prompts[1])

    async def test_background_job_returns_then_finishes(self):
        started = asyncio.Event()
        release = asyncio.Event()

        async def fake(prompt):
            started.set()
            await release.wait()
            return "后台完成"

        self.service.call_ai = fake
        result = self.service.start_chat("acct", "", "后台问题", "base")
        await asyncio.wait_for(started.wait(), timeout=2)
        running = self.service.get_job(result["job_id"], "acct")
        self.assertEqual(running["status"], "running")
        saved = self.service.get_chat(result["chat_id"], "acct")
        self.assertEqual(saved["messages"][0]["content"], "后台问题")
        release.set()
        job = running
        for _ in range(100):
            job = self.service.get_job(result["job_id"], "acct")
            if job["status"] != "running":
                break
            await asyncio.sleep(0.01)
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["answer"], "后台完成")
        saved = self.service.get_chat(result["chat_id"], "acct")
        self.assertEqual([m["role"] for m in saved["messages"]], ["user", "assistant"])

    async def test_background_job_failure_is_persisted(self):
        async def fake(prompt):
            raise RuntimeError("模拟上游失败")

        self.service.call_ai = fake
        result = self.service.start_chat("acct", "", "会失败的问题", "base")
        job = self.service.get_job(result["job_id"], "acct")
        for _ in range(100):
            job = self.service.get_job(result["job_id"], "acct")
            if job["status"] != "running":
                break
            await asyncio.sleep(0.01)
        self.assertEqual(job["status"], "error")
        self.assertIn("模拟上游失败", job["error"])
        saved = self.service.get_chat(result["chat_id"], "acct")
        self.assertEqual(saved["job"]["status"], "error")
        self.assertEqual(saved["messages"][0]["content"], "会失败的问题")

    async def test_plus_runs_one_readonly_tool_then_answers(self):
        replies = iter([
            '{"tool":"shell","command":"free -m","why":"看内存"}',
            '{"tool":"answer","text":"内存正常"}',
        ])
        async def fake(prompt):
            return next(replies)
        self.service.call_ai = fake
        result = await self.service.chat("acct", "", "内存够吗", "plus")
        self.assertEqual(result["answer"], "内存正常")
        self.assertEqual(len(result["steps"]), 1)
        self.assertTrue(result["steps"][0]["ok"])
        self.assertEqual(result["steps"][0]["command"], "free -m")

    def test_pro_ready_requires_successful_test(self):
        self.assertFalse(self.service.config()["pro"]["ready"])
        self.service._opencode = lambda *args, **kwargs: []
        self.assertTrue(self.service.pro_test()["ok"])
        self.assertTrue(self.service.config()["pro"]["ready"])
        self.service.save_config({"pro": {"model": "opencode/test"}})
        self.assertFalse(self.service.config()["pro"]["ready"])

    def test_password_never_echoed(self):
        self.service.save_config({"pro": {"password": "top-secret", "url": "http://127.0.0.1:4096"}})
        cfg = self.service.config()
        self.assertTrue(cfg["pro"]["password_present"])
        self.assertNotIn("password", cfg["pro"])
        self.assertNotIn("top-secret", json.dumps(cfg))
