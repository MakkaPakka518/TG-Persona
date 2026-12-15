"""问问AI 与诊断模块的无网络回归。"""
import asyncio
import io
import os
import json
import sqlite3
import tempfile
import unittest
import zipfile
from unittest import mock
from pathlib import Path

from app import ai_ops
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

    def test_snapshot_keeps_latest_four(self):
        session = self.data / "tg.session"
        conn = sqlite3.connect(session)
        conn.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY, value TEXT)")
        conn.execute("INSERT INTO sessions(value) VALUES ('live')")
        conn.commit()
        conn.close()
        root = self.data / "session-backups"
        for i in range(7):
            diagnostics.snapshot_sessions(self.data, "boot%d" % i)
            stamp = 1700000000 + i * 60
            newest = sorted(root.iterdir(), key=lambda p: p.name)[-1]
            os.utime(newest, (stamp, stamp))
        kept = sorted(p.name for p in root.iterdir())
        self.assertEqual(len(kept), diagnostics.SNAPSHOT_KEEP)
        self.assertEqual(diagnostics.SNAPSHOT_KEEP, 4)
        # 留的是时间最新的 4 份（boot3 ~ boot6）。
        self.assertTrue(all(name.split("-", 2)[2] in {"boot3", "boot4", "boot5", "boot6"}
                            for name in kept), kept)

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

    async def test_plus_rules_tool_reads_rule_page_not_tasks(self):
        self.service.rules_provider = lambda: [{
            "id": 1, "keywords": "snow,epx,eplayerx,雪佬", "regex": 0,
            "action": "react", "value": "👎", "reaction": "",
            "groups": "1001,1002", "enabled": 1, "created_at": 123,
        }]
        self.service.tasks_provider = lambda: [{
            "id": 9, "name": "自动化任务", "type": "grabcodes",
            "keywords": "开注,注册", "enabled": 1,
        }]
        prompts = []

        async def fake(prompt):
            prompts.append(prompt)
            if len(prompts) == 1:
                return '{"tool":"rules","query":"epx"}'
            return '{"tool":"answer","text":"规则 #1 关键词是 snow,epx,eplayerx,雪佬"}'

        self.service.call_ai = fake
        result = await self.service.chat("acct", "", "规则页关键词 epx 怎么设", "plus")
        self.assertIn("snow,epx,eplayerx,雪佬", result["answer"])
        self.assertEqual(result["steps"][0]["command"], "读取规则页关键词：epx")
        self.assertIn("keyword_rules", prompts[1])
        self.assertIn("规则页", prompts[1])
        self.assertIn("不要说自己没有 sqlite3", prompts[1])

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

    def test_parse_tool_supports_nested_fields(self):
        tool = ai_ops.OpsService._parse_tool(
            '准备修改：{"tool":"task_update","id":7,"fields":{"keywords":"a,b","enabled":1}}')
        self.assertEqual(tool["tool"], "task_update")
        self.assertEqual(tool["fields"]["keywords"], "a,b")

    async def test_plus_task_update_waits_for_confirmation(self):
        calls = []

        def tools(action, payload):
            calls.append((action, payload))
            if action == "preview":
                return {"ok": True, "task_id": 7, "name": "测试任务",
                        "changed": ["keywords"], "diff": [{"field": "keywords", "before": "a", "after": "a,b"}]}
            if action == "apply":
                return {"ok": True, "task_id": 7, "changed": ["keywords"], "snapshot_saved": True}
            raise AssertionError(action)

        self.service.task_tools = tools
        replies = iter([
            '{"tool":"task_update","id":7,"fields":{"keywords":"a,b"},"why":"用户明确要求"}',
            '{"tool":"answer","text":"已生成修改预案，请确认"}',
        ])

        async def fake(prompt):
            return next(replies)

        self.service.call_ai = fake
        first = await self.service.chat("acct", "", "把关键词改成 a,b", "plus")
        self.assertIn("请确认", first["answer"])
        pending = self.service.db.execute(
            "SELECT * FROM ai_ops_pending WHERE chat_id=?", (first["chat_id"],)).fetchone()
        self.assertIsNotNone(pending)
        self.assertEqual([item[0] for item in calls], ["preview"])

        token = pending["token"]
        replies = iter([
            '{"tool":"task_apply","token":"%s"}' % token,
            '{"tool":"answer","text":"已修改，快照已保存"}',
        ])

        seen_prompts = []

        async def fake2(prompt):
            seen_prompts.append(prompt)
            return next(replies)

        self.service.call_ai = fake2
        second = await self.service.chat("acct", first["chat_id"], "确认", "plus")
        self.assertIn("快照已保存", second["answer"])
        self.assertEqual([item[0] for item in calls], ["preview", "apply"])
        self.assertIn(token, seen_prompts[0])
        self.assertIsNone(self.service.db.execute(
            "SELECT * FROM ai_ops_pending WHERE chat_id=?", (first["chat_id"],)).fetchone())

    async def test_image_upload_is_used_and_expires(self):
        png = ("data:image/png;base64,"
               "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+/p9sAAAAASUVORK5CYII=")
        saved = self.service.save_image(png, "acct")
        self.assertTrue(self.service.image_path(saved["id"]))
        seen = {}

        async def fake(content):
            seen["content"] = content
            return "看到截图了"

        self.service.call_ai = fake
        result = await self.service.chat("acct", "", "", "base", images=[saved["id"]])
        self.assertEqual(result["answer"], "看到截图了")
        self.assertIsInstance(seen["content"], list)
        self.assertEqual(seen["content"][1]["type"], "image_url")
        chat = self.service.get_chat(result["chat_id"], "acct")
        self.assertEqual(chat["messages"][0]["images"], [saved["id"]])
        self.service.db.execute("UPDATE ai_ops_images SET created_at=? WHERE id=?",
                                (0, saved["id"]))
        self.service.db.commit()
        self.service._cleanup_images(force=True)
        self.assertFalse(self.service.image_path(saved["id"]))
        chat = self.service.get_chat(result["chat_id"], "acct")
        self.assertNotIn("images", chat["messages"][0])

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

    async def test_plus_reads_flock_hits_without_screenshot(self):
        detail = json.dumps({"error": 'Cannot find any entity corresponding to "-1004406303336"'})

        def fake(sql):
            if "ai_flock_jobs" in sql:
                return [{"id": 3, "name": "1", "enabled": 1, "groups": "-1004406303336"}]
            if "GROUP BY chat_id" in sql:
                return [{"chat_id": "-1004406303336", "grp_name": "REX 模块研讨"}]
            if "COUNT(*) AS total" in sql:
                return [{"total": 57, "failed": 57, "last_failed": 1796393910}]
            return [{"id": 2386, "ts": 1796393910, "chat_id": "-1004406303336",
                     "grp_name": "REX 模块研讨", "ok": 0, "content": "没拿到",
                     "reply": "", "detail": detail}]

        self.service.db_query = fake
        replies = iter([
            '{"tool":"flock","query":"REX","failed_only":true,"limit":5}',
            '{"tool":"answer","text":"REX 群的水群记录在持续失败，原因是找不到群实体。"}',
        ])

        async def answer(prompt):
            return next(replies)

        self.service.call_ai = answer
        result = await self.service.chat("acct", "", "看看 REX 水群为什么失败", "plus")
        self.assertEqual(len(result["steps"]), 1)
        self.assertIn("AI 水群", result["steps"][0]["command"])
        self.assertEqual(result["steps"][0]["failed"], 57)
        self.assertIn("找不到群实体", result["answer"])

    def test_permissions_defaults_and_full_access_respect_read_only(self):
        perms = self.service.permissions("acct")
        self.assertEqual(perms["access_mode"], "ask")
        self.assertTrue(perms["effective"]["project_read"])
        self.assertFalse(perms["effective"]["project_write"])
        self.assertTrue(perms["effective"]["tasks_write"])

        self.service.save_permissions("acct", {"full_access": True, "toggles": {}})
        perms = self.service.permissions("acct")
        self.assertTrue(perms["full_access"])
        self.assertTrue(all(perms["effective"].values()))

        self.service.save_permissions("acct", {"access_mode": "read"})
        perms = self.service.permissions("acct")
        self.assertFalse(perms["effective"]["project_write"])
        self.assertFalse(perms["effective"]["tasks_write"])
        self.assertTrue(perms["effective"]["project_read"])

    def test_plus_prompt_file_example_uses_app_package_path(self):
        prompt = self.service._plus_prompt("读一下项目文件", {}, [],
                                           self.service.permissions("acct"))
        self.assertIn('"path":"app/ai_ops.py"', prompt)
        self.assertNotIn('"path":"ai_ops.py"', prompt)

    def test_files_are_confined_to_project(self):
        (self.service.base / "main.py").write_text("print('ok')\n", encoding="utf-8")
        secret = self.service.base / "data" / "secret.txt"
        secret.write_text("do-not-read", encoding="utf-8")
        read = self.service._files("read", "main.py")
        self.assertTrue(read["ok"])
        self.assertIn("print('ok')", read["content"])
        blocked = self.service._files("read", "data/secret.txt")
        self.assertFalse(blocked["ok"])
        outside = self.service._files("read", "../outside.txt")
        self.assertFalse(outside["ok"])

    def test_large_file_read_supports_offset(self):
        path = self.service.base / "large.py"
        path.write_text("\n".join("line-%d" % i for i in range(700)), encoding="utf-8")
        first = self.service._files("read", "large.py")
        self.assertTrue(first["ok"])
        self.assertTrue(first["truncated"])
        self.assertEqual(first["offset"], 0)
        self.assertIn("line-0", first["content"])
        second = self.service._files("read", "large.py", offset=first["next_offset"])
        self.assertTrue(second["ok"])
        self.assertIn("line-500", second["content"])
        self.assertIsNone(second["next_offset"])

    def test_logs_search_returns_context(self):
        logs = self.service.data / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / "runtime.log").write_text(
            "启动完成\n水群任务开始\n没有可用消息\n", encoding="utf-8")
        result = self.service._logs("水群")
        self.assertTrue(result["ok"])
        self.assertEqual(result["count"], 1)
        self.assertIn("水群任务开始", result["items"][0]["text"])

    def test_logs_search_returns_newest_hits(self):
        logs = self.service.data / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        lines = ["水群 old-%02d" % index for index in range(25)]
        lines.append("2026-12-04 22:18:30 WARNING AI 水群失败: newest warning")
        (logs / "runtime.log").write_text("\n".join(lines) + "\n", encoding="utf-8")
        result = self.service._logs("水群", lines=20)
        self.assertTrue(result["ok"])
        self.assertEqual(result["count"], 20)
        self.assertIn("newest warning", result["items"][-1]["text"])

    def test_flock_reads_jobs_and_failed_hits(self):
        detail = json.dumps({"error": 'Cannot find any entity corresponding to "-1004406303336"'})

        def fake(sql):
            if "ai_flock_jobs" in sql:
                return [{"id": 3, "name": "1", "enabled": 1,
                         "groups": "-1004406303336", "start_time": "07:30",
                         "end_time": "01:30"}]
            if "GROUP BY chat_id" in sql:
                return [{"chat_id": "-1004406303336", "grp_name": "REX 模块研讨"}]
            if "COUNT(*) AS total" in sql:
                return [{"total": 57, "failed": 57, "last_failed": 1796393910}]
            return [{"id": 2386, "ts": 1796393910, "chat_id": "-1004406303336",
                     "grp_name": "REX 模块研讨", "ok": 0, "content": "没拿到",
                     "reply": "", "detail": detail}]

        self.service.db_query = fake
        result = self.service._flock("REX", failed_only=True, limit=10)
        self.assertTrue(result["ok"])
        self.assertEqual(result["failed"], 57)
        self.assertEqual(result["items"][0]["error"], 'Cannot find any entity corresponding to "-1004406303336"')
        self.assertTrue(result["items"][0]["at"])
        self.assertEqual(result["jobs"][0]["group_names"], ["REX 模块研讨"])

    def test_db_tool_is_read_only_and_limited(self):
        self.service.db_query = lambda sql: [{"name": "任务A"}]
        result = self.service._db("SELECT name FROM automations")
        self.assertTrue(result["ok"])
        self.assertEqual(result["rows"][0]["name"], "任务A")
        self.assertFalse(self.service._db("DELETE FROM automations")["ok"])
        self.assertFalse(self.service._db("SELECT 1; DROP TABLE automations")["ok"])
        self.assertFalse(self.service._db("PRAGMA journal_mode=WAL")["ok"])

    async def test_file_write_requires_confirmation_and_makes_backup(self):
        self.service.save_permissions(
            "acct", {"access_mode": "ask", "full_access": True, "toggles": {}})
        target = self.service.base / "docs" / "note.md"
        replies = iter([
            '{"tool":"file_write","path":"docs/note.md","content":"新内容\\n第二行","why":"测试"}',
            '{"tool":"answer","text":"修改预案已生成，请确认"}',
        ])

        async def fake(prompt):
            return next(replies)

        self.service.call_ai = fake
        first = await self.service.chat("acct", "", "把说明改成新内容", "plus")
        self.assertIn("请确认", first["answer"])
        self.assertFalse(target.exists())
        pending = self.service.db.execute(
            "SELECT * FROM ai_ops_file_pending WHERE chat_id=?", (first["chat_id"],)).fetchone()
        self.assertIsNotNone(pending)

        replies = iter([
            '{"tool":"file_apply","token":"%s"}' % pending["token"],
            '{"tool":"answer","text":"已写入，旧文件已备份"}',
        ])

        async def fake2(prompt):
            return next(replies)

        self.service.call_ai = fake2
        second = await self.service.chat("acct", first["chat_id"], "确认", "plus")
        self.assertIn("已备份", second["answer"])
        self.assertEqual(target.read_text(encoding="utf-8"), "新内容\n第二行")
        self.assertTrue(list((self.service.data / "ops-file-backups").glob("*.bak")))

    async def test_plus_final_answer_is_natural_language(self):
        async def fake(prompt):
            return '{"tool":"answer","text":"**结论**\\n\\n1. 任务列表里没有独立的水群任务\\n2. 它挂在 ai_flock 字段上"}'

        self.service.call_ai = fake
        result = await self.service.chat("acct", "", "为什么搜不到水群", "plus")
        self.assertNotIn('"tool"', result["answer"])
        self.assertNotIn("**", result["answer"])
        self.assertIn("1. 任务列表", result["answer"])

    def test_clean_answer_handles_broken_json_and_literal_newlines(self):
        text = '{"tool":"answer","text":"第一行\\n第二行 **加粗**"}'
        cleaned = ai_ops._clean_answer(text)
        self.assertNotIn('"tool"', cleaned)
        self.assertNotIn("**", cleaned)
        self.assertIn("第一行", cleaned)
        self.assertIn("第二行", cleaned)
        broken = '{"tool":"answer","text":"第一行\n第二行 ### 标题"}'
        cleaned = ai_ops._clean_answer(broken)
        self.assertNotIn('"tool"', cleaned)
        self.assertIn("第一行", cleaned)
        self.assertNotIn("###", cleaned)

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
