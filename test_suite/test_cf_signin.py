"""CF 验证签到（小程序 + Turnstile）：配置与载荷的纯逻辑，不联网、不起浏览器。"""
import json
import unittest
from types import SimpleNamespace
from pathlib import Path

import cf_signin
from test_backend import load_backend


class CfConfigTests(unittest.TestCase):
    def test_defaults_fill_missing_fields(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot'})
        self.assertEqual(row['bot'], '@Levildebot')
        self.assertEqual(row['start_cmd'], '/start')
        self.assertEqual(row['btn_kw'], '签到')
        self.assertEqual(row['confirm'], '立即签到')
        self.assertIn('签到成功', row['success_kw'])
        self.assertEqual(row['name'], 'Levildebot')
        self.assertEqual(len(row['id']), 10)

    def test_bot_username_normalized_and_validated(self):
        self.assertEqual(cf_signin.normalize_target({'bot': 'Levildebot'})['bot'], '@Levildebot')
        with self.assertRaises(ValueError):
            cf_signin.normalize_target({'bot': '  '})
        with self.assertRaises(ValueError):
            cf_signin.normalize_target({'bot': '@ab'})
        with self.assertRaises(ValueError):
            cf_signin.normalize_target({'bot': '@lev ildebot'})

    def test_blank_button_texts_fall_back_to_defaults(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot', 'btn_kw': '  ', 'confirm': ''})
        self.assertEqual(row['btn_kw'], '签到')
        self.assertEqual(row['confirm'], '立即签到')

    def test_existing_id_is_kept(self):
        row = cf_signin.normalize_target({'bot': '@Levildebot'}, existing_id='abc123')
        self.assertEqual(row['id'], 'abc123')

    def test_load_targets_drops_garbage(self):
        blob = json.dumps([
            {'id': 'a1', 'name': '好', 'bot': '@goodbot'},
            {'id': 'a2', 'bot': 'bad name'},
            'not-a-dict',
            {'id': 'a3', 'bot': '@anotherbot'},
        ], ensure_ascii=False)
        rows = cf_signin.load_targets(blob)
        self.assertEqual([row['id'] for row in rows], ['a1', 'a3'])
        self.assertEqual(cf_signin.load_targets('{oops'), [])
        self.assertEqual(cf_signin.load_targets(None), [])

    def test_load_targets_caps_count(self):
        rows = [{'id': 'x%d' % i, 'bot': '@bot%d' % i} for i in range(cf_signin.MAX_TARGETS + 5)]
        self.assertEqual(len(cf_signin.load_targets(json.dumps(rows))), cf_signin.MAX_TARGETS)

    def test_upsert_replaces_or_appends(self):
        first = cf_signin.normalize_target({'bot': '@onebot'}, existing_id='id1')
        second = cf_signin.normalize_target({'bot': '@twobot'}, existing_id='id2')
        rows = cf_signin.upsert_target([first], second)
        self.assertEqual([row['id'] for row in rows], ['id1', 'id2'])
        renamed = dict(first, name='改过')
        rows = cf_signin.upsert_target(rows, renamed)
        self.assertEqual(len(rows), 2)
        self.assertEqual([row['name'] for row in rows if row['id'] == 'id1'], ['改过'])

    def test_upsert_respects_max(self):
        rows = [cf_signin.normalize_target({'bot': '@bot%d' % i}, existing_id='x%d' % i)
                for i in range(cf_signin.MAX_TARGETS)]
        extra = cf_signin.normalize_target({'bot': '@extra'}, existing_id='new')
        with self.assertRaises(ValueError):
            cf_signin.upsert_target(rows, extra)

    def test_drop_target(self):
        rows = [{'id': 'a', 'bot': '@a'}, {'id': 'b', 'bot': '@b'}]
        self.assertEqual([row['id'] for row in cf_signin.drop_target(rows, 'a')], ['b'])
        self.assertEqual(len(rows), 2)  # 不改原列表

    def test_split_accepts_chinese_and_pipe(self):
        self.assertEqual(cf_signin._split('签到成功,今日已签到|已签到'), ['签到成功', '今日已签到', '已签到'])
        self.assertEqual(cf_signin._split('  '), [])

    def test_proxy_mapping(self):
        self.assertIsNone(cf_signin._proxy_of(None))
        node = cf_signin._proxy_of({'type': 'socks5', 'host': '127.0.0.1', 'port': 23001})
        self.assertEqual(node, {'server': 'socks5://127.0.0.1:23001'})
        node = cf_signin._proxy_of({'type': 'http', 'host': '1.2.3.4', 'port': 8080,
                                    'user': 'u', 'pass': 'p'})
        self.assertEqual(node['server'], 'http://1.2.3.4:8080')
        self.assertEqual((node['username'], node['password']), ('u', 'p'))

    def test_preset_is_levilde(self):
        preset = cf_signin.PRESETS[0]
        self.assertEqual(preset['target']['bot'], '@Levildebot')
        self.assertEqual(preset['target']['confirm'], '立即签到')
        self.assertTrue(cf_signin.normalize_target(preset['target'])['id'])

    def test_env_status_shape(self):
        env = cf_signin.env_status()
        self.assertEqual(set(env), {'chromium', 'playwright', 'xvfb', 'fonts'})
        self.assertIsInstance(env['playwright'], bool)
        self.assertIsInstance(env['xvfb'], bool)
        self.assertIsInstance(env['fonts'], bool)


class CfPayloadTests(unittest.TestCase):
    def setUp(self):
        self.b = load_backend()

    def test_store_and_payload(self):
        self.b['set_setting']('cf_targets', '[]')
        self.b['set_setting']('cf_last', '{}')
        row = cf_signin.normalize_target({'name': 'Levilde', 'bot': '@Levildebot'}, existing_id='t1')
        self.b['_cf_store']([row])
        payload = self.b['_cf_payload']()
        self.assertEqual([item['id'] for item in payload['targets']], ['t1'])
        self.assertIn('env', payload)
        self.assertIn('presets', payload)
        self.assertFalse(payload['busy'])

    def test_payload_maps_shot_names_to_urls(self):
        self.b['set_setting']('cf_targets', '[]')
        self.b['set_setting']('cf_last', json.dumps({
            't1': {'ts': 1764540000, 'ok': True, 'text': '签到成功', 'shots': ['cf-20261130-005012-1-open.png']}
        }))
        payload = self.b['_cf_payload']()
        self.assertEqual(payload['last']['t1']['shot_urls'],
                         ['/api/cf/shot/cf-20261130-005012-1-open.png'])

    def test_broken_last_json_does_not_crash(self):
        self.b['set_setting']('cf_last', 'not json')
        self.assertEqual(self.b['_cf_last'](), {})



class CfEnvProgressTests(unittest.TestCase):
    def test_parse_percent_and_speed(self):
        info = cf_signin.parse_progress("Downloading playwright-1.64.1 |████░░| 45% 2.3 MB/s of 130.1 MB")
        self.assertEqual(info["percent"], 45.0)
        self.assertEqual(info["speed"], "2.3 MB/s")
        self.assertEqual(info["total"], "130.1 MB")

    def test_parse_rejects_out_of_range_and_empty(self):
        self.assertIsNone(cf_signin.parse_progress("1000% done")["percent"])
        self.assertIsNone(cf_signin.parse_progress("")["percent"])
        self.assertEqual(cf_signin.parse_progress("Using cached wheel")["speed"], "")

    def test_stage_plan_full_and_single(self):
        self.assertEqual([stage for stage, _, _ in cf_signin.stage_plan("all")],
                         ["playwright", "chromium", "xvfb", "fonts"])
        self.assertEqual(cf_signin.stage_plan("chromium"), [("chromium", 0, 100)])
        self.assertEqual(cf_signin.stage_bounds("all", "chromium"), (25, 80))
        self.assertEqual(cf_signin.stage_bounds("all", "fonts"), (92, 100))
        self.assertEqual(cf_signin.stage_bounds("all", "unknown"), (0, 100))

    def test_env_detail_shape(self):
        detail = cf_signin.env_detail()
        for key in ("playwright", "playwright_version", "chromium", "chromium_version",
                    "chrome_official", "xvfb", "root", "ready"):
            self.assertIn(key, detail)
        self.assertIsInstance(detail["ready"], bool)
        self.assertIsInstance(detail["chrome_official"], bool)

    def test_official_chrome_ranks_first(self):
        self.assertIn("google-chrome-stable", cf_signin.CHROME_CANDIDATES[0])
        self.assertEqual(cf_signin.CHROME_CANDIDATES[0], "/usr/bin/google-chrome-stable")

    def test_chrome_official_flag(self):
        self.assertTrue(cf_signin.chrome_official("/usr/bin/google-chrome-stable"))
        self.assertFalse(cf_signin.chrome_official(
            "/root/.cache/ms-playwright/chromium-1140/chrome-linux/chrome"))
        self.assertFalse(cf_signin.chrome_official(""))

    def test_missing_official_chrome_is_reported(self):
        status = cf_signin.env_detail()
        if not status["chromium"]:
            self.assertTrue(any("官方 Chrome" in item for item in status["problems"]))

    def test_only_official_chrome_is_accepted(self):
        # 不认 chromium / chromium-browser，也不读 Playwright 的浏览器缓存
        names = [path.rsplit("/", 1)[-1] for path in cf_signin.CHROME_CANDIDATES]
        self.assertTrue(all(name.startswith("google-chrome") or name == "chrome" for name in names))
        self.assertNotIn("/usr/bin/chromium", cf_signin.CHROME_CANDIDATES)
        self.assertFalse(cf_signin.chrome_official("/usr/bin/chromium"))
        self.assertFalse(cf_signin.chrome_official(
            "/root/.cache/ms-playwright/chromium-1140/chrome-linux/chrome"))


class CfEnvJobTests(unittest.TestCase):
    def setUp(self):
        self.b = load_backend()

    def test_progress_maps_into_stage_range(self):
        self.b['_cf_env_job']().update({"running": True, "target": "all", "stage": "", "percent": 0.0,
                                        "speed": "", "total": "", "log": []})
        note = self.b['_cf_env_note']
        note("== 安装 Chrome（官方 deb）")
        note("45% 3.1 MB/s of 130 MB")
        job = self.b['_cf_env_snapshot']()
        self.assertEqual(job["stage"], "chromium")
        self.assertAlmostEqual(job["percent"], 25 + 55 * 0.45, places=1)
        self.assertEqual(job["speed"], "3.1 MB/s")
        self.assertEqual(job["total"], "130 MB")

    def test_progress_never_goes_backwards_on_new_stage(self):
        job = self.b['_cf_env_job']()
        job.update({"running": True, "target": "all", "stage": "chromium", "percent": 80.0, "log": []})
        self.b['_cf_env_note']("== 安装 Xvfb（有头模式需要，缺了会自动退到无头）")
        self.assertEqual(job["stage"], "xvfb")
        self.assertGreaterEqual(job["percent"], 80.0)

    def test_log_is_capped(self):
        job = self.b['_cf_env_job']()
        job.update({"running": True, "target": "all", "log": []})
        for index in range(460):
            self.b['_cf_env_note']("line %d" % index)
        self.assertLessEqual(len(job["log"]), 400)


class CfEnvResourceTests(unittest.TestCase):
    def test_small_machine_suggests_swap(self):
        problems, suggest = cf_signin.resource_advice({
            "mem_total_mb": 964, "mem_available_mb": 400, "swap_total_mb": 0,
            "disk_free_gb": 20})
        self.assertEqual(problems, [])
        self.assertGreaterEqual(suggest, 1)

    def test_disk_and_memory_problems(self):
        problems, _ = cf_signin.resource_advice({
            "mem_total_mb": 964, "mem_available_mb": 120, "swap_total_mb": 1024,
            "disk_free_gb": 0.8})
        joined = "；".join(problems)
        self.assertIn("磁盘", joined)
        self.assertIn("可用内存", joined)

    def test_big_machine_needs_nothing(self):
        problems, suggest = cf_signin.resource_advice({
            "mem_total_mb": 4096, "mem_available_mb": 3000, "swap_total_mb": 0,
            "disk_free_gb": 40})
        self.assertEqual((problems, suggest), ([], 0))

    def test_suggest_is_capped_and_sane(self):
        _, suggest = cf_signin.resource_advice({
            "mem_total_mb": 512, "mem_available_mb": 200, "swap_total_mb": 0,
            "disk_free_gb": 10})
        self.assertIn(suggest, (1, 2))

    def test_add_swap_rejects_bad_size(self):
        out = cf_signin.add_swap(3, lambda _m: None)
        self.assertFalse(out["ok"])

    def test_add_swap_needs_root_when_not_root(self):
        if hasattr(cf_signin.os, "geteuid") and cf_signin.os.geteuid() == 0:
            self.skipTest("root 环境下略过非 root 分支")
        out = cf_signin.add_swap(1, lambda _m: None)
        self.assertFalse(out["ok"])
        self.assertEqual(out["reason"], "need-root")


class Py38CompatTests(unittest.TestCase):
    def test_main_avoids_asyncio_to_thread(self):
        """线上 venv 是 Python 3.8，asyncio.to_thread 不存在，必须走兼容封装。"""
        src = (Path(__file__).resolve().parent.parent / "main.py").read_text(encoding="utf-8")
        self.assertIn("def _to_thread(", src)
        self.assertNotIn("await asyncio.to_thread(", src)

    def test_to_thread_fallback_runs(self):
        import asyncio
        saved = getattr(asyncio, "to_thread", None)
        try:
            if hasattr(asyncio, "to_thread"):
                del asyncio.to_thread

            async def main():
                def fn(a, b=1):
                    return a + b
                loop = asyncio.get_event_loop()
                return await loop.run_in_executor(None, lambda: fn(2, b=3))
            self.assertEqual(asyncio.run(main()), 5)
        finally:
            if saved is not None:
                asyncio.to_thread = saved


class SwapAdjustTests(unittest.TestCase):
    ENTRIES = [{"path": "/swapfile", "size_mb": 1024, "used_mb": 800},
               {"path": "/swapfile2", "size_mb": 1024, "used_mb": 0}]

    def test_plan_none(self):
        self.assertEqual(cf_signin.plan_swap(self.ENTRIES, 2)["action"], "none")

    def test_plan_add(self):
        plan = cf_signin.plan_swap(self.ENTRIES, 4)
        self.assertEqual(plan["action"], "add")
        self.assertEqual(plan["add_mb"], 2048)

    def test_plan_remove_picks_panel_files(self):
        plan = cf_signin.plan_swap(self.ENTRIES, 1)
        self.assertEqual(plan["action"], "remove")
        self.assertEqual([e["path"] for e in plan["files"]], ["/swapfile2"])

    def test_plan_refuses_below_system_swap(self):
        plan = cf_signin.plan_swap(self.ENTRIES, 0)
        self.assertEqual(plan["action"], "refuse")

    def test_plan_keeps_system_file(self):
        for entry in cf_signin.plan_swap(self.ENTRIES, 1)["files"]:
            self.assertTrue(cf_signin._swap_ours(entry["path"]))
        self.assertFalse(cf_signin._swap_ours("/swapfile"))
        self.assertTrue(cf_signin._swap_ours("/swapfile12"))

    def test_set_swap_rejects_out_of_range(self):
        for gb in (-1, 33):
            out = cf_signin.set_swap(gb, lambda _m: None)
            self.assertFalse(out["ok"])

    def test_set_swap_needs_root(self):
        if hasattr(cf_signin.os, "geteuid") and cf_signin.os.geteuid() == 0:
            self.skipTest("root 环境下略过非 root 分支")
        out = cf_signin.set_swap(2, lambda _m: None)
        self.assertEqual(out["reason"], "need-root")

    def test_resources_expose_swap_min(self):
        res = cf_signin.system_resources()
        self.assertIn("swap_min_mb", res)


class SwapPlanTests(unittest.TestCase):
    def entries(self, *rows):
        return [{"path": p, "size_mb": s, "used_mb": u} for p, s, u in rows]

    def test_plan_add_when_target_bigger(self):
        got = cf_signin.plan_swap(self.entries(("/swapfile", 1024, 843)), 2)
        self.assertEqual((got["action"], got["add_mb"]), ("add", 1024))

    def test_plan_none_when_equal(self):
        got = cf_signin.plan_swap(self.entries(("/swapfile", 1024, 0), ("/swapfile2", 1024, 0)), 2)
        self.assertEqual(got["action"], "none")

    def test_plan_removes_our_file_first(self):
        got = cf_signin.plan_swap(
            self.entries(("/swapfile", 1024, 843), ("/swapfile2", 2048, 10)), 1)
        self.assertEqual(got["action"], "remove")
        self.assertEqual([f["path"] for f in got["files"]], ["/swapfile2"])

    def test_plan_refuses_below_system_swap(self):
        got = cf_signin.plan_swap(self.entries(("/swapfile", 1024, 10)), 0)
        self.assertEqual(got["action"], "refuse")

    def test_plan_ignores_system_swap_file(self):
        got = cf_signin.plan_swap(self.entries(("/swapfile", 2048, 0)), 1)
        self.assertEqual(got["action"], "refuse")

    def test_set_swap_rejects_out_of_range(self):
        self.assertFalse(cf_signin.set_swap(99, lambda _m: None)["ok"])
        self.assertFalse(cf_signin.set_swap(-1, lambda _m: None)["ok"])

    def test_swap_ours_only_panel_files(self):
        self.assertTrue(cf_signin._swap_ours("/swapfile2"))
        self.assertTrue(cf_signin._swap_ours("/swapfile12"))
        self.assertFalse(cf_signin._swap_ours("/swapfile"))
        self.assertFalse(cf_signin._swap_ours("/swapfile1"))
        self.assertFalse(cf_signin._swap_ours("/dev/sda5"))


class ButtonPickTests(unittest.TestCase):
    class Btn:
        def __init__(self, text, url=None, nested=None):
            self.text = text
            if url is not None:
                self.url = url
            if nested is not None:
                self.button = SimpleNamespace(url=nested)

    def test_url_from_plain_url(self):
        self.assertEqual(cf_signin._button_url(self.Btn("签到", "https://x.test/a")), "https://x.test/a")

    def test_url_from_nested_button(self):
        self.assertEqual(cf_signin._button_url(self.Btn("签到", None, "https://x.test/b")), "https://x.test/b")

    def test_callback_button_has_no_url(self):
        self.assertEqual(cf_signin._button_url(self.Btn("签到")), "")
    def test_url_from_layer229_type_webview(self):
        btn = SimpleNamespace(text="签到", type=SimpleNamespace(url="https://x.test/web"))
        self.assertEqual(cf_signin._button_url(btn), "https://x.test/web")

    def test_kind_shows_inner_type(self):
        btn = SimpleNamespace(text="签到", type=SimpleNamespace(url=""))
        self.assertTrue(cf_signin._button_kind(btn).endswith("SimpleNamespace"))


if __name__ == '__main__':
    unittest.main()
