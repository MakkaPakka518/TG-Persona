"""后台任务存储：去重、完成态复用、失败和重启收尾。"""
import asyncio
import tempfile
import unittest
from pathlib import Path

from background_jobs import JobStore


class FakeRuntime:
    id = "default"
    label = "默认账号"

    def spawn(self, coroutine):
        return asyncio.create_task(coroutine)


class BackgroundJobStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="tgp-bg-jobs-")
        self.store = JobStore(Path(self.tmp.name) / "config.db")
        self.store.init()

    def tearDown(self):
        self.tmp.cleanup()

    async def _wait(self, job_id, status="done", timeout=2.0):
        deadline = asyncio.get_running_loop().time() + timeout
        while asyncio.get_running_loop().time() < deadline:
            job = self.store.get(job_id, "default")
            if job and job["status"] == status:
                return job
            await asyncio.sleep(0.01)
        self.fail("后台任务没有在限定时间内到达 %s" % status)

    def test_active_and_recent_success_are_deduplicated(self):
        async def scenario():
            release = asyncio.Event()
            calls = []

            async def runner():
                calls.append(1)
                await release.wait()
                return {"ok": True, "value": 7}

            first = self.store.start(FakeRuntime(), "demo", "1", {"x": 1}, runner,
                                     dedupe_seconds=60, title="示例")
            second = self.store.start(FakeRuntime(), "demo", "1", {"x": 1}, runner,
                                      dedupe_seconds=60, title="示例")
            self.assertEqual(first["id"], second["id"])
            self.assertEqual(first["status"], "queued")
            release.set()
            done = await self._wait(first["id"])
            self.assertEqual(done["result"], {"ok": True, "value": 7})
            self.assertEqual(calls, [1])

            third = self.store.start(FakeRuntime(), "demo", "1", {"x": 1}, runner,
                                     dedupe_seconds=60)
            self.assertEqual(third["id"], first["id"])
            self.assertEqual(third["status"], "done")
            self.assertEqual(calls, [1])

            other = self.store.start(FakeRuntime(), "demo", "1", {"x": 2}, runner,
                                     dedupe_seconds=60)
            self.assertNotEqual(other["id"], first["id"])
            release.set()
            await self._wait(other["id"])

        asyncio.run(scenario())

    def test_failure_is_visible_and_scoped_to_account(self):
        async def scenario():
            async def runner():
                raise RuntimeError("模拟失败")

            job = self.store.start(FakeRuntime(), "demo", "2", {}, runner,
                                   dedupe_seconds=60)
            failed = await self._wait(job["id"], "failed")
            self.assertIn("模拟失败", failed["error"])
            self.assertIsNone(self.store.get(job["id"], "other"))

        asyncio.run(scenario())

    def test_restart_marks_running_jobs_failed(self):
        async def scenario():
            release = asyncio.Event()

            async def runner():
                await release.wait()
                return {"ok": True}

            job = self.store.start(FakeRuntime(), "demo", "3", {}, runner)
            await asyncio.sleep(0.01)
            self.assertEqual(self.store.get(job["id"], "default")["status"], "running")
            self.assertEqual(self.store.recover_interrupted(), 1)
            failed = self.store.get(job["id"], "default")
            self.assertEqual(failed["status"], "failed")
            self.assertIn("服务重启", failed["error"])
            release.set()

        asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
