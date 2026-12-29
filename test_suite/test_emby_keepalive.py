"""观看保号：身份自洽、播放计划、拉流控量、执行链路与自愈（全部离线）"""
import asyncio
import json
import random
import re
import sqlite3
import time
import unittest
from datetime import datetime
from unittest.mock import patch, AsyncMock, Mock

import httpx
from httpx import AsyncClient as RealAsyncClient

from app import emby_keepalive as ka
# 其它测试可能 import main 并注册真实出口解析器；观看保号单测必须从本机直连开始。
ka.set_proxy_resolver(None)


def setUpModule():
    """unittest 会先 import 全量模块，main 可能在导入期覆盖解析器；模块测试启动时再清一次。"""
    ka.set_proxy_resolver(None)


def make_db():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL DEFAULT '')")
    ka.init_schema(db)
    return db


class FakeEmby:
    """把 httpx 请求转到内存假站点，同时记录请求序列"""

    def __init__(self, stream_status=206, login_ok=True, cached_token_valid=True,
                 play_session="ps-1", size=900 * 1024 * 1024, bitrate=8 * 1000 * 1000,
                 items=None, search_items=None, series_items=None,
                 media_sources=None, fail_sources=None, fail_items=None,
                 history_items=None, content_bytes=12 * 1024 * 1024,
                 stream_redirect_to="", playing_status=204, progress_status=204):
        self.requests = []
        self.request_urls = []
        self.stream_redirect_to = stream_redirect_to
        self.request_headers = []
        self.bodies = []
        self.stream_status = stream_status
        self.playing_status = playing_status
        self.progress_status = progress_status
        self.login_ok = login_ok
        self.cached_token_valid = cached_token_valid
        self.play_session = play_session
        self.size = size
        self.bitrate = bitrate
        self.content = b"x" * content_bytes
        self.items = items if items is not None else [
            {"Id": "i1", "Name": "示例剧集", "RunTimeTicks": 30 * 60 * 10000000}]
        self.search_items = search_items if search_items is not None else [
            {"Id": "i2", "Name": "指定电影", "Type": "Movie",
             "RunTimeTicks": 45 * 60 * 10000000, "ProductionYear": 2024,
             "UserData": {"Played": False}}]
        self.series_items = series_items if series_items is not None else []
        self.history_items = history_items if history_items is not None else []
        self.media_sources = media_sources if media_sources is not None else [{
            "Id": "ms1", "Name": "1080p", "Size": self.size,
            "MediaStreams": [{"Type": "Video", "BitRate": self.bitrate}],}]
        self.fail_sources = set(fail_sources or ())
        self.fail_items = set(fail_items or ())

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.request_urls.append(str(request.url))
        self.requests.append((request.method, path, request.url.query.decode()))
        self.request_headers.append(dict(request.headers))
        body = b""
        if request.content:
            body = request.content
            self.bodies.append((path, body.decode(errors="replace")))
        if path == "/emby/System/Info/Public":
            return httpx.Response(200, json={"ProductName": "Emby"})
        if path == "/emby/System/Info":
            return httpx.Response(200, json={})
        if path == "/emby/Users/Me" or path == "/emby/Users/u1":
            return httpx.Response(200, json={"Id": "u1"}) if self.cached_token_valid \
                else httpx.Response(401)
        if path == "/emby/Users/AuthenticateByName":
            if not self.login_ok:
                return httpx.Response(401, json={"error": "bad"})
            return httpx.Response(200, json={"AccessToken": "tok-new", "User": {"Id": "u1"}})
        if path == "/emby/Users":
            return httpx.Response(200, json=[{"Id": "u1", "Name": "test"}])
        if path == "/emby/Users/u1/Items" and request.url.params.get("SearchTerm") is not None:
            term = request.url.params.get("SearchTerm") or ""
            found = [x for x in list(self.search_items) + list(self.series_items)
                     if term.lower() in str(x.get("Name") or "").lower()]
            return httpx.Response(200, json={"Items": found, "TotalRecordCount": len(found)})
        if path == "/emby/Users/u1/Items" and request.url.params.get("Filters"):
            filter_name = request.url.params.get("Filters") or ""
            rows = self.history_items or list(self.items) + list(self.series_items)
            found = []
            for item in rows:
                user_data = item.get("UserData") or {}
                played = bool(user_data.get("Played"))
                position = int(user_data.get("PlaybackPositionTicks") or 0)
                if filter_name == "IsPlayed" and played:
                    found.append(item)
                elif filter_name == "IsResumable" and not played and position > 0:
                    found.append(item)
            found.sort(key=lambda item: str((item.get("UserData") or {}).get("LastPlayedDate") or ""),
                       reverse=True)
            return httpx.Response(200, json={"Items": found, "TotalRecordCount": len(found)})
        if path == "/emby/Users/u1/Items" and request.url.params.get("ParentId"):
            parent = request.url.params.get("ParentId") or ""
            found = [x for x in self.series_items
                     if str(x.get("SeriesId") or "") == parent]
            try:
                start = max(0, int(request.url.params.get("StartIndex") or 0))
                limit = max(1, int(request.url.params.get("Limit") or len(found) or 1))
            except (TypeError, ValueError):
                start, limit = 0, len(found) or 1
            return httpx.Response(200, json={"Items": found[start:start + limit],
                                             "TotalRecordCount": len(found)})
        if path.count("/") == 5 and path.startswith("/emby/Users/u1/Items/"):
            item_id = path.rsplit("/", 1)[-1]
            for item in list(self.items) + list(self.search_items) + list(self.series_items):
                if str(item.get("Id") or "") == item_id:
                    return httpx.Response(200, json=item)
            return httpx.Response(404, json={"path": path})
        if path == "/emby/Items":
            return httpx.Response(200, json={"Items": self.items})
        if "/Images/Primary" in path:
            return httpx.Response(200, content=b"\xff\xd8\xff\xe0fake",
                                  headers={"Content-Type": "image/jpeg"})
        if path.endswith("/PlaybackInfo"):
            return httpx.Response(200, json={
                "PlaySessionId": self.play_session,
                "MediaSources": self.media_sources})
        if path == "/cdn/video.mp4":
            return httpx.Response(206, content=self.content[:1024],
                                  headers={"Content-Range": "bytes 0-1/999"})
        if ("/Videos/" in path or "/videos/" in path) and \
                ("/original." in path or path.endswith("/stream")):
            if self.stream_redirect_to:
                return httpx.Response(302, headers={"Location": self.stream_redirect_to})
            match = re.search(r"/emby/(?:Videos|videos)/([^/]+)/", path, re.I)
            item_id = match.group(1) if match else ""
            source_id = request.url.params.get("MediaSourceId") or "ms1"
            if item_id in self.fail_items:
                return httpx.Response(404)
            if self.stream_status not in (200, 206) or source_id in self.fail_sources:
                return httpx.Response(404 if source_id in self.fail_sources else self.stream_status)
            return httpx.Response(206, content=self.content,
                                  headers={"Content-Range": "bytes 0-1/999"})
        if path == "/emby/Sessions/Playing":
            return httpx.Response(self.playing_status)
        if path == "/emby/Sessions/Playing/Progress":
            return httpx.Response(self.progress_status,
                                  text="heartbeat rejected" if self.progress_status >= 400 else "")
        if path == "/emby/Sessions/Playing/Stopped":
            return httpx.Response(204)
        if path == "/emby/Sessions/Capabilities/Full":
            return httpx.Response(204)
        if "/PlayedItems/" in path:
            return httpx.Response(204)
        if path.endswith("/UserData"):
            return httpx.Response(204)
        return httpx.Response(404, json={"path": path})

    def factory(self, *args, **kwargs):
        self.factory_kwargs = dict(kwargs)
        return RealAsyncClient(transport=httpx.MockTransport(self.handler), timeout=5.0,
                                 trust_env=False)


def account_row(db, **overrides):
    payload = {"name": "测试保活", "base_url": "https://emby.example.com",
               "username": "demo", "password": "pw", "template_key": "senplayer"}
    payload.update(overrides)
    account = ka.create_account(db, payload)
    return ka.get_account(db, account["id"])


class ProfileTests(unittest.TestCase):
    def test_headers_are_consistent(self):
        profile = {"client": "SenPlayer", "version": "6.2.2", "device": "iPhone",
                   "device_id": "9c4e7a2b-6d8f-4b3a-9e2c-1f5d8a0b7e64", "ua": "SenPlayer/6.2.2"}
        headers = ka.build_headers(profile)
        self.assertEqual(headers["User-Agent"], "SenPlayer/6.2.2")
        self.assertEqual(headers["Accept-Language"], "zh-CN,zh-Hans;q=0.9")
        self.assertTrue(headers["X-Emby-Authorization"].startswith('MediaBrowser Client="SenPlayer"'))
        self.assertIn('Client="SenPlayer"', headers["X-Emby-Authorization"])
        self.assertIn('DeviceId="9c4e7a2b-6d8f-4b3a-9e2c-1f5d8a0b7e64"', headers["X-Emby-Authorization"])
        self.assertNotIn("x-emby-client", headers)
        self.assertNotIn("x-emby-device-id", headers)
        self.assertNotIn("X-Emby-Token", headers)

        authed = ka.build_headers(profile, "tok-1", "u1")
        self.assertEqual(authed["X-Emby-Token"], "tok-1")
        self.assertTrue(authed["X-Emby-Authorization"].startswith('MediaBrowser Token="tok-1"'))
        self.assertIn('Token="tok-1"', authed["X-Emby-Authorization"])
        self.assertIn('Emby UserId="u1"', authed["X-Emby-Authorization"])
        self.assertIn('Client="SenPlayer"', authed["X-Emby-Authorization"])

    def test_validate_profile_rejects_mismatch(self):
        ok, msg = ka.validate_profile("SenPlayer", "6.2.2", "iPhone", "SenPlayer/6.2.2", "abc12345")
        self.assertTrue(ok, msg)
        for bad in (
            ("SenPlayer", "6.2.2", "iPhone", "Yamby/6.2.2", "abc12345"),
            ("Emby Web", "4.8.0", "Chrome", "Emby Web/4.8.0", "abc12345"),
            ("SenPlayer", "", "iPhone", "SenPlayer/6.2.2", "abc12345"),
            ("SenPlayer", "6.2.2", "iPhone", "SenPlayer/6.2.2", "no"),
        ):
            ok, _ = ka.validate_profile(*bad)
            self.assertFalse(ok, bad)

    def test_default_notify_mode_is_all_and_migrates_once(self):
        db = make_db()
        account = account_row(db, notify_mode="fail")
        self.assertEqual(account["notify_mode"], "fail")
        db.execute("DELETE FROM settings WHERE key='emby_notify_all_v1'")
        db.commit()
        ka.init_schema(db)
        self.assertEqual(ka.get_account(db, account["id"])["notify_mode"], "all")
        db.execute("UPDATE emby_accounts SET notify_mode='fail' WHERE id=?", (account["id"],))
        db.commit()
        ka.init_schema(db)
        self.assertEqual(ka.get_account(db, account["id"])["notify_mode"], "fail")

    def test_template_seeded_and_device_fixed(self):
        db = make_db()
        templates = ka.list_templates(db)
        sen = next(t for t in templates if t["key"] == "senplayer")
        rex = next(t for t in templates if t["key"] == "rex")
        self.assertTrue(sen["builtin"])
        self.assertEqual((sen["version"], sen["ua"]), ("6.4.1", "SenPlayer/6.4.1"))
        self.assertEqual((rex["version"], rex["ua"]), ("1.2", "Rex-Standard/1.2"))
        self.assertEqual(sen["device_id"], "")
        self.assertEqual(rex["device_id"], "")
        first = account_row(db)
        second = account_row(db, name="第二个")
        self.assertTrue(ka.DEVICE_ID_RE.match(first["device_id"]))
        self.assertNotEqual(first["device_id"], second["device_id"])
        # 身份绑定后再次执行不再变
        again = ka.profile_of(first)
        self.assertEqual(again["device_id"], first["device_id"])

    def test_builtin_template_refreshes_version_and_clears_device_id(self):
        db = make_db()
        db.execute("UPDATE emby_templates SET version='6.2.2', ua='SenPlayer/6.2.2', "
                   "device_id='keep-device-1' WHERE key='senplayer'")
        db.commit()
        ka.init_schema(db)
        sen = next(t for t in ka.list_templates(db) if t["key"] == "senplayer")
        self.assertEqual(sen["version"], "6.4.1")
        self.assertEqual(sen["ua"], "SenPlayer/6.4.1")
        self.assertEqual(sen["device_id"], "")

    def test_reapplying_template_keeps_existing_device_id(self):
        db = make_db()
        account = account_row(db)
        device_id = account["device_id"]
        updated = ka.update_account(db, account["id"],
                                    {"template_key": "senplayer", "name": "改名"})
        self.assertEqual(updated["device_id"], device_id)
        self.assertEqual(updated["version"], "6.4.1")

    def test_builtin_template_catalog_matches_latest_clients(self):
        db = make_db()
        templates = {t["key"]: t for t in ka.list_templates(db)}
        self.assertEqual(set(templates), {"senplayer", "eplayerx", "forward", "rex",
                                          "hills", "yamby", "capyplayer", "lenna"})
        self.assertEqual(templates["eplayerx"]["version"], "10.0.24")
        self.assertEqual(templates["eplayerx"]["ua"], "EPlayerX/10.0.24 (iPhone;iOS 27.3; Apple)")
        self.assertEqual(templates["hills"]["version"], "1.11.0")
        self.assertEqual(templates["hills"]["device"], "PD2608")
        self.assertEqual(templates["hills"]["ua"], "Hills/1.11.0 (android; 17)")
        self.assertEqual(templates["yamby"]["version"], "2.1.0.11")
        self.assertEqual(templates["capyplayer"]["version"], "1.1.8")
        self.assertEqual(templates["lenna"]["version"], "1.0.18")
        self.assertEqual(len(templates["rex"]["device_options"]), 16)
        names = [item["name"] for item in templates["rex"]["device_options"]]
        self.assertFalse(any("Plus" in name or name.endswith("e") for name in names), names)
        self.assertIn("vivo X500 Pro", [item["name"] for item in templates["hills"]["device_options"]])
        self.assertEqual(len(templates["hills"]["device_options"]), 6)

    def test_template_device_override_keeps_device_id_and_updates_hills_ua(self):
        db = make_db()
        account = account_row(db, template_key="hills", device="PD2217")
        self.assertEqual(account["device"], "PD2217")
        self.assertEqual(account["ua"], "Hills/1.11.0 (android; 15)")
        device_id = account["device_id"]
        updated = ka.update_account(db, account["id"], {"template_key": "hills", "device": "PD2608"})
        self.assertEqual(updated["device"], "PD2608")
        self.assertEqual(updated["ua"], "Hills/1.11.0 (android; 17)")
        self.assertEqual(updated["device_id"], device_id)

    def test_validate_profile_enforces_platform_and_device_form(self):
        cases = (
            ("SenPlayer", "6.4.1", "iPhone17,2", "SenPlayer/6.4.1", "abcdefgh", "senplayer"),
            ("Rex", "1.2", "iPhone", "Rex-Standard/1.2", "abcdefgh", "rex"),
            ("Hills", "1.11.0", "PD2608", "Hills/1.11.0 (android; 16)", "abcdefgh", "hills"),
            ("Hills", "1.11.0", "PD2217", "Hills/1.11.0 (android; 16)", "abcdefgh", "hills"),
            ("Hills", "1.11.0", "PD2608", "Hills/1.11.0 (android; 18)", "abcdefgh", "hills"),
            ("Yamby", "2.1.0.11", "V2217A", "Yamby/2.1.0.11(Android)", "abcdefgh", "yamby"),
            ("CapyPlayer", "1.1.8", "vivo-V2217A", "CapyPlayer/1.1.8", "abcdefgh", "capyplayer"),
        )
        for args in cases:
            ok, msg = ka.validate_profile(*args)
            self.assertFalse(ok, (args, msg))

    def test_old_senplayer_default_profile_migrates(self):
        db = make_db()
        cfg = {"default_profile": {"client": "SenPlayer", "version": "6.2.2",
                                   "device": "iPhone", "ua": "SenPlayer/6.2.2",
                                   "device_id": "keep-device-2"}}
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('emby_ka_config',?)",
                   (json.dumps(cfg),))
        db.commit()
        ka.init_schema(db)
        merged = ka.get_config(db)["default_profile"]
        self.assertEqual((merged["version"], merged["ua"]), ("6.4.1", "SenPlayer/6.4.1"))
        self.assertEqual(merged["device_id"], "keep-device-2")


class AppStoreVersionTests(unittest.TestCase):
    def _versions(self):
        return {
            "6443975850": "6.4.1",
            "6747369377": "10.0.24",
            "6801583759": "1.2",
            "6502967807": "1.0.18",
        }

    def _fetcher(self, versions, calls=None, errors=None):
        async def fetch(app_id):
            if calls is not None:
                calls.append(app_id)
            if errors and app_id in errors:
                raise RuntimeError(errors[app_id])
            return versions[app_id]
        return fetch

    def test_ua_formatters_only_change_version(self):
        cases = {
            "senplayer": ("6.4.2", "SenPlayer/6.4.2"),
            "eplayerx": ("10.0.25", "EPlayerX/10.0.25 (iPhone;iOS 27.3; Apple)"),
            "rex": ("1.3", "Rex-Standard/1.3"),
            "lenna": ("1.0.19", "Lenna/1.0.19"),
        }
        for key, (version, expected) in cases.items():
            self.assertEqual(ka.builtin_ua_for_version(key, version, "fallback"), expected)
        self.assertEqual(ka.builtin_ua_for_version("forward", "2.0", "Forward-Standard/1.3.18"),
                         "Forward-Standard/1.3.18")

    def test_parse_app_store_version_matches_track_id(self):
        payload = {"resultCount": 1, "results": [{"trackId": 6443975850, "version": "6.3.5"}]}
        self.assertEqual(ka.parse_app_store_version(payload, "6443975850"), "6.3.5")
        with self.assertRaises(ValueError):
            ka.parse_app_store_version(payload, "1")
        with self.assertRaises(ValueError):
            ka.parse_app_store_version(
                {"results": [{"trackId": 6443975850, "version": "6.4 beta"}]}, "6443975850")

    def test_refresh_updates_only_newer_and_preserves_ua_format(self):
        db = make_db()
        now = 1_800_000_000
        versions = self._versions()
        versions.update({
            "6443975850": "6.3.5",
            "6747369377": "10.0.25",
            "6801583759": "1.3",
            "6502967807": "1.0.17",
        })
        out = asyncio.run(ka.refresh_app_store_versions(
            db, now=now, fetcher=self._fetcher(versions)))
        results = {item["key"]: item for item in out["results"]}
        self.assertEqual(results["senplayer"]["status"], "behind")
        self.assertEqual(results["eplayerx"]["status"], "updated")
        self.assertEqual(results["rex"]["status"], "updated")
        self.assertEqual(results["lenna"]["status"], "behind")
        templates = {item["key"]: item for item in ka.list_templates(db)}
        self.assertEqual((templates["senplayer"]["version"], templates["senplayer"]["ua"]),
                         ("6.4.1", "SenPlayer/6.4.1"))
        self.assertEqual((templates["eplayerx"]["version"], templates["eplayerx"]["ua"]),
                         ("10.0.25", "EPlayerX/10.0.25 (iPhone;iOS 27.3; Apple)"))
        self.assertEqual((templates["rex"]["version"], templates["rex"]["ua"]),
                         ("1.3", "Rex-Standard/1.3"))
        self.assertEqual((templates["lenna"]["version"], templates["lenna"]["ua"]),
                         ("1.0.18", "Lenna/1.0.18"))
        self.assertEqual(templates["eplayerx"]["device_id"], "")
        self.assertEqual(templates["eplayerx"]["version_check"]["status"], "updated")
        self.assertEqual(templates["senplayer"]["version_check"]["status"], "behind")
        self.assertNotIn("version_check", templates["forward"])
        # 重启后不能把自动升级过的版本退回硬编码基线。
        ka.init_schema(db)
        templates = {item["key"]: item for item in ka.list_templates(db)}
        self.assertEqual(templates["eplayerx"]["version"], "10.0.25")
        self.assertEqual(templates["rex"]["version"], "1.3")
        # 商店后来返回更低版本时既不能降级模板，也不能在重启后降回基线。
        versions["6747369377"] = "10.0.24"
        asyncio.run(ka.refresh_app_store_versions(
            db, force=True, now=now + 100, fetcher=self._fetcher(versions)))
        ka.init_schema(db)
        templates = {item["key"]: item for item in ka.list_templates(db)}
        self.assertEqual(templates["eplayerx"]["version"], "10.0.25")
        self.assertEqual(templates["eplayerx"]["ua"], "EPlayerX/10.0.25 (iPhone;iOS 27.3; Apple)")

    def test_refresh_cadence_failure_retry_and_force(self):
        db = make_db()
        now = 1_800_000_000
        versions = self._versions()
        calls = []
        asyncio.run(ka.refresh_app_store_versions(
            db, now=now, fetcher=self._fetcher(versions, calls)))
        self.assertEqual(len(calls), 4)
        calls.clear()
        asyncio.run(ka.refresh_app_store_versions(
            db, now=now + 14 * 86400, fetcher=self._fetcher(versions, calls)))
        self.assertEqual(calls, [])
        asyncio.run(ka.refresh_app_store_versions(
            db, now=now + 15 * 86400, fetcher=self._fetcher(versions, calls)))
        self.assertEqual(len(calls), 4)
        calls.clear()
        rex_id = ka.APP_STORE_IOS_IDS["rex"]
        asyncio.run(ka.refresh_app_store_versions(
            db, now=now + 30 * 86400,
            fetcher=self._fetcher(versions, calls, {rex_id: "App Store 超时"})))
        self.assertEqual(len(calls), 4)
        rex = {item["key"]: item for item in ka.list_templates(db)}["rex"]
        self.assertEqual(rex["version"], "1.2")
        self.assertEqual(rex["version_check"]["status"], "error")
        self.assertIn("App Store 超时", rex["version_check"]["error"])
        self.assertEqual(rex["version_check"]["success_at"], now + 15 * 86400)
        calls.clear()
        asyncio.run(ka.refresh_app_store_versions(
            db, now=now + 30 * 86400 + 3600, fetcher=self._fetcher(versions, calls)))
        self.assertEqual(calls, [])
        asyncio.run(ka.refresh_app_store_versions(
            db, now=now + 30 * 86400 + 6 * 3600, fetcher=self._fetcher(versions, calls)))
        self.assertEqual(calls, [rex_id])
        self.assertEqual({item["key"]: item for item in ka.list_templates(db)}["rex"]
                         ["version_check"]["status"], "latest")
        calls.clear()
        asyncio.run(ka.refresh_app_store_versions(
            db, force=True, now=now + 30 * 86400 + 6 * 3600 + 1,
            fetcher=self._fetcher(versions, calls)))
        self.assertEqual(len(calls), 4)

    def test_refresh_rethrows_cancellation_inside_exception_group(self):
        async def scenario():
            db = make_db()
            started = asyncio.Event()

            async def fetch(_app_id):
                started.set()
                try:
                    await asyncio.sleep(5)
                except asyncio.CancelledError:
                    # 模拟 httpx/anyio 把取消后的失败包成 ExceptionGroup。
                    raise ExceptionGroup(
                        "unhandled errors in a TaskGroup", [AssertionError("NO NETWORK")])

            task = asyncio.create_task(
                ka.refresh_app_store_versions(db, force=True, fetcher=fetch))
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            return db

        db = asyncio.run(scenario())
        self.assertTrue(all(item["checked_at"] == 0
                            for item in ka.version_check_summary(db)["items"]))



class GooglePlayVersionTests(unittest.TestCase):
    def _fetcher(self, versions, calls=None, errors=None):
        async def fetch(package_id):
            if calls is not None:
                calls.append(package_id)
            if errors and package_id in errors:
                raise RuntimeError(errors[package_id])
            return versions[package_id]
        return fetch

    def test_android_ua_formatters_only_change_version(self):
        self.assertEqual(
            ka.builtin_ua_for_version("hills", "1.13.0", "Hills/1.11.0 (android; 17)"),
            "Hills/1.13.0 (android; 17)")
        self.assertEqual(
            ka.builtin_ua_for_version("yamby", "2.0.5.5", "Yamby/2.1.0.11(Android)"),
            "Yamby/2.0.5.5(Android)")
        self.assertEqual(
            ka.builtin_ua_for_version("capyplayer", "1.2.1", "CapyPlayer/1.1.8"),
            "CapyPlayer/1.2.1")

    def test_parse_google_play_version_from_meta_or_sdk_payload(self):
        meta_html = ('<html><meta itemprop="softwareVersion" content="1.2.1">'
                     '<span>com.feifeiduck.capyplayer</span></html>')
        self.assertEqual(ka.parse_google_play_version(meta_html, "com.feifeiduck.capyplayer"),
                         "1.2.1")
        sdk_html = ('<html>com.mountains.hills<script>AF_initDataCallback([null,'
                    '[[["1.13.0"]],[[[45]]],["com.mountains.hills"]]])</script></html>')
        self.assertEqual(ka.parse_google_play_version(sdk_html, "com.mountains.hills"), "1.13.0")
        with self.assertRaises(ValueError):
            ka.parse_google_play_version("", "com.mountains.hills")
        with self.assertRaises(ValueError):
            ka.parse_google_play_version(sdk_html, "com.hush.yamby")
        with self.assertRaises(ValueError):
            ka.parse_google_play_version("<html>没有版本</html>", "com.hush.yamby")

    def test_google_play_refresh_updates_templates_syncs_follow_and_never_downgrades(self):
        db = make_db()
        now = 1_800_000_000
        hills_follow = account_row(db, name="Hills 追新", template_key="hills",
                                   device="PD2217", device_id="hills-follow-0001")
        hills_custom = account_row(db, name="Hills 自定义", template_key="hills",
                                   version_mode="custom", version="1.10.0",
                                   device="PD2217", device_id="hills-custom-0002")
        capy_follow = account_row(db, name="Capy 追新", template_key="capyplayer",
                                  device_id="capy-follow-0003")
        yamby_follow = account_row(db, name="Yamby 追新", template_key="yamby",
                                   device_id="yamby-follow-0004")
        self.assertEqual((hills_follow["version"], hills_follow["ua"]),
                         ("1.11.0", "Hills/1.11.0 (android; 15)"))
        self.assertEqual(yamby_follow["ua"], "Yamby/2.1.0.11(Android)")
        versions = {
            "com.mountains.hills": "1.13.0",
            "com.hush.yamby": "2.0.5.5",
            "com.feifeiduck.capyplayer": "1.2.1",
        }
        out = asyncio.run(ka.refresh_google_play_versions(
            db, force=True, now=now, fetcher=self._fetcher(versions)))
        results = {item["key"]: item for item in out["results"]}
        self.assertEqual(results["hills"]["status"], "updated")
        self.assertEqual(results["capyplayer"]["status"], "updated")
        self.assertEqual(results["yamby"]["status"], "behind")
        self.assertTrue(all(item["source"] == "google_play" for item in out["results"]))
        templates = {item["key"]: item for item in ka.list_templates(db)}
        self.assertEqual((templates["hills"]["version"], templates["hills"]["ua"]),
                         ("1.13.0", "Hills/1.13.0 (android; 17)"))
        self.assertEqual((templates["capyplayer"]["version"], templates["capyplayer"]["ua"]),
                         ("1.2.1", "CapyPlayer/1.2.1"))
        self.assertEqual((templates["yamby"]["version"], templates["yamby"]["ua"]),
                         ("2.1.0.11", "Yamby/2.1.0.11(Android)"))
        self.assertEqual(templates["hills"]["version_check"]["source"], "google_play")
        self.assertEqual(templates["hills"]["version_check"]["source_id"], "com.mountains.hills")
        hills_follow = ka.get_account(db, hills_follow["id"])
        hills_custom = ka.get_account(db, hills_custom["id"])
        capy_follow = ka.get_account(db, capy_follow["id"])
        self.assertEqual((hills_follow["version"], hills_follow["ua"], hills_follow["device_id"]),
                         ("1.13.0", "Hills/1.13.0 (android; 15)", "hills-follow-0001"))
        self.assertEqual((hills_custom["version"], hills_custom["ua"], hills_custom["device_id"]),
                         ("1.10.0", "Hills/1.10.0 (android; 15)", "hills-custom-0002"))
        self.assertEqual((capy_follow["version"], capy_follow["ua"], capy_follow["device_id"]),
                         ("1.2.1", "CapyPlayer/1.2.1", "capy-follow-0003"))
        # 重启不能把自动升级过的安卓模板降回硬编码基线。
        ka.init_schema(db)
        templates = {item["key"]: item for item in ka.list_templates(db)}
        self.assertEqual((templates["hills"]["version"], templates["hills"]["ua"]),
                         ("1.13.0", "Hills/1.13.0 (android; 17)"))
        self.assertEqual((templates["capyplayer"]["version"], templates["capyplayer"]["ua"]),
                         ("1.2.1", "CapyPlayer/1.2.1"))
        # Yamby 商店以后更高时再更新，保留其无空格 (Android) 格式。
        versions["com.hush.yamby"] = "2.2.0.0"
        asyncio.run(ka.refresh_google_play_versions(
            db, force=True, now=now + 100, fetcher=self._fetcher(versions)))
        templates = {item["key"]: item for item in ka.list_templates(db)}
        self.assertEqual((templates["yamby"]["version"], templates["yamby"]["ua"]),
                         ("2.2.0.0", "Yamby/2.2.0.0(Android)"))
        yamby_follow = ka.get_account(db, yamby_follow["id"])
        self.assertEqual((yamby_follow["version"], yamby_follow["ua"], yamby_follow["device_id"]),
                         ("2.2.0.0", "Yamby/2.2.0.0(Android)", "yamby-follow-0004"))
        # 商店回退时只记录 behind，不降级模板和追新任务。
        versions["com.hush.yamby"] = "2.1.0.1"
        asyncio.run(ka.refresh_google_play_versions(
            db, force=True, now=now + 200, fetcher=self._fetcher(versions)))
        self.assertEqual({item["key"]: item for item in ka.list_templates(db)}["yamby"]["version"],
                         "2.2.0.0")

    def test_google_play_failure_keeps_template_and_records_error(self):
        db = make_db()
        now = 1_800_000_000
        versions = {"com.mountains.hills": "1.13.0", "com.hush.yamby": "2.0.5.5",
                    "com.feifeiduck.capyplayer": "1.2.1"}
        asyncio.run(ka.refresh_google_play_versions(
            db, force=True, now=now,
            fetcher=self._fetcher(versions, errors={"com.mountains.hills": "Google Play 超时"})))
        hills = {item["key"]: item for item in ka.list_templates(db)}["hills"]
        self.assertEqual(hills["version"], "1.11.0")
        self.assertEqual(hills["version_check"]["status"], "error")
        self.assertIn("Google Play 超时", hills["version_check"]["error"])
        summary = ka.version_check_summary(db)
        self.assertEqual(len(summary["items"]), 7)
        android = {item["key"]: item for item in summary["items"]}
        self.assertEqual(android["hills"]["source"], "google_play")
        self.assertEqual(android["hills"]["package_id"], "com.mountains.hills")
        self.assertEqual(android["capyplayer"]["status"], "updated")

    def test_refresh_store_versions_combines_ios_and_android(self):
        db = make_db()
        now = 1_800_000_000
        ios_calls, gp_calls = [], []

        async def ios_fetch(app_id):
            ios_calls.append(app_id)
            return {"6443975850": "6.4.1", "6747369377": "10.0.25",
                    "6801583759": "1.2", "6502967807": "1.0.18"}[app_id]

        async def gp_fetch(package_id):
            gp_calls.append(package_id)
            return {"com.mountains.hills": "1.13.0", "com.hush.yamby": "2.0.5.5",
                    "com.feifeiduck.capyplayer": "1.2.1"}[package_id]

        out = asyncio.run(ka.refresh_store_versions(
            db, force=True, now=now, app_store_fetcher=ios_fetch,
            google_play_fetcher=gp_fetch))
        results = {item["key"]: item for item in out["results"]}
        self.assertEqual(len(ios_calls), 4)
        self.assertEqual(len(gp_calls), 3)
        self.assertEqual(results["eplayerx"]["source"], "app_store")
        self.assertEqual(results["hills"]["source"], "google_play")
        self.assertEqual(results["eplayerx"]["status"], "updated")
        self.assertEqual(results["hills"]["status"], "updated")
        self.assertEqual(results["yamby"]["status"], "behind")
        self.assertEqual(results["capyplayer"]["status"], "updated")
        self.assertEqual(out["summary"]["interval_days"], 15)
        self.assertEqual(len(out["summary"]["items"]), 7)


class VersionModeTests(unittest.TestCase):
    def _fetcher(self, versions):
        async def fetch(app_id):
            return versions[app_id]
        return fetch

    def _versions(self, **overrides):
        versions = {
            "6443975850": "6.4.1",
            "6747369377": "10.0.24",
            "6801583759": "1.2",
            "6502967807": "1.0.18",
        }
        for key, value in overrides.items():
            versions[ka.APP_STORE_IOS_IDS[key]] = value
        return versions

    def test_replace_ua_version_preserves_client_format(self):
        cases = [
            ("senplayer", "SenPlayer/6.4.1", "6.5.0", "SenPlayer/6.5.0"),
            ("eplayerx", "EPlayerX/10.0.24 (iPhone;iOS 27.3; Apple)", "10.1.0",
             "EPlayerX/10.1.0 (iPhone;iOS 27.3; Apple)"),
            ("rex", "Rex-Standard/1.2", "1.3", "Rex-Standard/1.3"),
            ("lenna", "Lenna/1.0.18", "1.0.19", "Lenna/1.0.19"),
        ]
        for key, ua, version, expected in cases:
            self.assertEqual(ka.template_ua_for_version(key, version, "iPhone", ua), expected)
        self.assertEqual(ka.replace_ua_version("Forward-Standard/1.3.18", "1.4.0", "1.3.18"),
                         "Forward-Standard/1.4.0")
        self.assertEqual(ka.normalize_version_mode("follow"), "follow")
        self.assertEqual(ka.normalize_version_mode("custom"), "custom")
        self.assertEqual(ka.normalize_version_mode("weird", "follow"), "follow")

    def test_new_template_account_defaults_follow_and_custom_override(self):
        db = make_db()
        follow = account_row(db)
        self.assertEqual(follow["version_mode"], "follow")
        self.assertEqual(follow["version"], "6.4.1")
        self.assertEqual(follow["ua"], "SenPlayer/6.4.1")
        custom = account_row(db, name="自定义版本", version_mode="custom", version="6.2.0")
        self.assertEqual(custom["version_mode"], "custom")
        self.assertEqual(custom["version"], "6.2.0")
        self.assertEqual(custom["ua"], "SenPlayer/6.2.0")
        self.assertEqual(custom["device_id"], custom["device_id"])
        self.assertEqual({a["id"]: a["version_mode"] for a in ka.list_accounts(db)}[custom["id"]],
                         "custom")

    def test_old_database_migration_marks_existing_tasks_custom(self):
        db = make_db()
        old = account_row(db)
        db.execute("ALTER TABLE emby_accounts DROP COLUMN version_mode")
        db.commit()
        ka.init_schema(db)
        migrated = ka.get_account(db, old["id"])
        self.assertEqual(migrated["version_mode"], "custom")
        self.assertEqual(migrated["version"], "6.4.1")
        fresh = account_row(db, name="迁移后新任务")
        self.assertEqual(fresh["version_mode"], "follow")
        self.assertEqual({a["id"]: a["version_mode"] for a in ka.list_accounts(db)}[old["id"]],
                         "custom")

    def test_follow_syncs_on_app_store_refresh_and_keeps_device_id(self):
        db = make_db()
        follow = account_row(db, name="追新任务", device_id="follow-device-0001")
        custom = account_row(db, name="自定义任务", version_mode="custom",
                             version="6.2.0", device_id="custom-device-0002")
        eplayer = account_row(db, name="EPlayerX 追新", template_key="eplayerx",
                              device_id="eplayer-device-0003")
        self.assertEqual(eplayer["ua"], "EPlayerX/10.0.24 (iPhone;iOS 27.3; Apple)")
        out = asyncio.run(ka.refresh_app_store_versions(
            db, force=True, now=1_800_000_000,
            fetcher=self._fetcher(self._versions(senplayer="6.5.0", eplayerx="10.1.0"))))
        self.assertTrue(any(item["status"] == "updated" for item in out["results"]))
        f = ka.get_account(db, follow["id"])
        c = ka.get_account(db, custom["id"])
        e = ka.get_account(db, eplayer["id"])
        self.assertEqual((f["version"], f["ua"], f["device_id"]),
                         ("6.5.0", "SenPlayer/6.5.0", "follow-device-0001"))
        self.assertEqual((c["version"], c["ua"], c["device_id"]),
                         ("6.2.0", "SenPlayer/6.2.0", "custom-device-0002"))
        self.assertEqual((e["version"], e["ua"], e["device_id"]),
                         ("10.1.0", "EPlayerX/10.1.0 (iPhone;iOS 27.3; Apple)",
                          "eplayer-device-0003"))
        # 商店回退版本或请求失败时，不降级追新任务，也不动自定义任务。
        asyncio.run(ka.refresh_app_store_versions(
            db, force=True, now=1_800_000_100,
            fetcher=self._fetcher(self._versions(senplayer="6.3.0", eplayerx="9.9.9"))))
        self.assertEqual(ka.get_account(db, follow["id"])["version"], "6.5.0")
        self.assertEqual(ka.get_account(db, custom["id"])["version"], "6.2.0")

    def test_save_and_delete_template_sync_follow_accounts_only(self):
        db = make_db()
        ka.save_template(db, {"key": "mysen", "name": "我的 Sen", "client": "SenPlayer",
                              "version": "3.0.0", "device": "iPhone", "ua": "SenPlayer/3.0.0"})
        follow = account_row(db, name="模板追新", template_key="mysen",
                             device_id="tpl-follow-0001")
        custom = account_row(db, name="模板自定义", template_key="mysen",
                             version_mode="custom", version="3.0.0",
                             device_id="tpl-custom-0002")
        self.assertEqual(follow["version_mode"], "follow")
        self.assertEqual(follow["version"], "3.0.0")
        ka.save_template(db, {"key": "mysen", "name": "我的 Sen", "client": "SenPlayer",
                              "version": "3.1.0", "device": "iPhone", "ua": "SenPlayer/3.1.0"})
        f = ka.get_account(db, follow["id"])
        c = ka.get_account(db, custom["id"])
        self.assertEqual((f["version"], f["ua"], f["device_id"]),
                         ("3.1.0", "SenPlayer/3.1.0", "tpl-follow-0001"))
        self.assertEqual((c["version"], c["ua"], c["device_id"]),
                         ("3.0.0", "SenPlayer/3.0.0", "tpl-custom-0002"))
        ka.delete_template(db, "mysen")
        f = ka.get_account(db, follow["id"])
        c = ka.get_account(db, custom["id"])
        self.assertEqual((f["template_key"], f["version_mode"], f["version"]),
                         ("", "custom", "3.1.0"))
        self.assertEqual((c["template_key"], c["version_mode"], c["version"]),
                         ("", "custom", "3.0.0"))

    def test_update_account_switches_version_mode_without_breaking_ua(self):
        db = make_db()
        acc = account_row(db, device_id="switch-device-0001")
        acc = ka.update_account(db, acc["id"], {"version_mode": "custom", "version": "6.2.0"})
        self.assertEqual((acc["version_mode"], acc["version"], acc["ua"]),
                         ("custom", "6.2.0", "SenPlayer/6.2.0"))
        acc = ka.update_account(db, acc["id"], {"version_mode": "follow"})
        self.assertEqual((acc["version_mode"], acc["version"], acc["ua"]),
                         ("follow", "6.4.1", "SenPlayer/6.4.1"))
        self.assertEqual(acc["device_id"], "switch-device-0001")
        acc = ka.update_account(db, acc["id"], {"template_key": "eplayerx", "version_mode": "custom",
                                                "version": "10.0.30"})
        self.assertEqual((acc["template_key"], acc["client"], acc["version"], acc["ua"]),
                         ("eplayerx", "EPlayerX", "10.0.30",
                          "EPlayerX/10.0.30 (iPhone;iOS 27.3; Apple)"))
        acc = ka.update_account(db, acc["id"], {"template_key": "", "version_mode": "follow"})
        self.assertEqual((acc["template_key"], acc["version_mode"]), ("", "custom"))

    def test_no_template_account_is_forced_custom(self):
        db = make_db()
        acc = ka.create_account(db, {
            "name": "无模板", "base_url": "https://emby.example.com",
            "template_key": "", "version_mode": "follow",
            "client": "SenPlayer", "version": "6.0.0", "device": "iPhone",
            "ua": "SenPlayer/6.0.0", "device_id": "notpl-device-0001"})
        self.assertEqual(acc["version_mode"], "custom")
        acc = ka.update_account(db, acc["id"], {"version_mode": "follow"})
        self.assertEqual(acc["version_mode"], "custom")
        self.assertEqual(acc["version"], "6.0.0")

    def test_custom_hills_template_key_uses_device_android_lock(self):
        db = make_db()
        ka.save_template(db, {"key": "myhills", "name": "我的 Hills", "client": "Hills",
                              "version": "1.11.0", "device": "PD2608",
                              "ua": "Hills/1.11.0 (android; 17)"})
        acc = account_row(db, name="自定义 Hills", template_key="myhills", device="PD2217",
                          device_id="myhills-device-0001")
        self.assertEqual((acc["version_mode"], acc["ua"]),
                         ("follow", "Hills/1.11.0 (android; 15)"))
        ka.save_template(db, {"key": "myhills", "name": "我的 Hills", "client": "Hills",
                              "version": "1.12.0", "device": "PD2608",
                              "ua": "Hills/1.12.0 (android; 17)"})
        synced = ka.get_account(db, acc["id"])
        self.assertEqual(synced["ua"], "Hills/1.12.0 (android; 15)")

    def test_hills_follow_sync_keeps_device_android_lock(self):
        db = make_db()
        acc = account_row(db, name="iQOO 10", template_key="hills", device="PD2217",
                          device_id="hills-device-0001")
        self.assertEqual(acc["ua"], "Hills/1.11.0 (android; 15)")
        ka.save_template(db, {"key": "hills", "name": "Hills", "client": "Hills",
                              "version": "1.12.0", "device": "PD2608",
                              "ua": "Hills/1.12.0 (android; 17)"})
        synced = ka.get_account(db, acc["id"])
        self.assertEqual(synced["version"], "1.12.0")
        self.assertEqual(synced["ua"], "Hills/1.12.0 (android; 15)")
        self.assertEqual((synced["device"], synced["device_id"]), ("PD2217", "hills-device-0001"))


class RhythmTests(unittest.TestCase):
    def test_play_seconds_map(self):
        self.assertEqual(ka.play_sec_by_runtime(15 * 60 * 10000000), 90)
        self.assertEqual(ka.play_sec_by_runtime(60 * 60 * 10000000), 390)
        self.assertGreaterEqual(ka.play_sec_by_runtime(0), 90)
        self.assertLessEqual(ka.play_sec_by_runtime(0), 390)
        self.assertEqual(ka.play_sec_by_runtime(35 * 60 * 10000000), 223)

    def test_build_plan_is_monotonic_and_exact(self):
        random.seed(7)
        start, play = 100 * 10000000, 190
        end = start + play * 10000000
        plan, meta = ka.build_plan(start, end, play)
        self.assertEqual(len(plan), 19)
        self.assertEqual(plan[-1], end)
        for earlier, later in zip(plan, plan[1:]):
            self.assertGreaterEqual(later, earlier)
        self.assertTrue(meta["buffer_ticks"] >= 1)
        self.assertTrue(meta["seeks"])

    def test_build_plan_can_disable_weak_net_and_seek(self):
        start, play = 100 * 10000000, 190
        end = start + play * 10000000
        plan, meta = ka.build_plan(start, end, play, weak_net=False, seek=False)
        self.assertEqual(plan[-1], end)
        self.assertEqual(meta["buffer_ticks"], 0)
        self.assertEqual(meta["seeks"], [])

    def test_cap_bytes(self):
        cap = ka.cap_bytes(4096 * 1024 * 1024, 8 * 1000 * 1000, 90, 400)
        self.assertEqual(cap, 400 * 1024 * 1024)
        need = int(90 * 8 * 1000 * 1000 / 8)
        self.assertEqual(ka.cap_bytes(10 * 1024 * 1024, 8 * 1000 * 1000, 90, 400), need)
        self.assertEqual(ka.cap_bytes(0, 0, 90, 120), 120 * 1024 * 1024)

    def test_next_run_within_half_to_full_interval(self):
        for _ in range(50):
            offset = ka.next_run_offset_ms(20)
            self.assertGreaterEqual(offset, int(10 * 86400000))
            self.assertLessEqual(offset, int(20 * 86400000) + 1)

    def test_next_run_is_varied_not_fixed(self):
        offsets = [ka.next_run_offset_ms(20) for _ in range(40)]
        self.assertGreater(len(set(offsets)), 30)
        # 每次连坐落的时钟都不一样，不会永远同一时刻
        hours = {((o // 3600000) % 24) for o in offsets}
        self.assertGreater(len(hours), 6)


class HeartbeatTests(unittest.TestCase):
    def test_first_beat_can_be_slow(self):
        with patch.object(ka.random, "random", return_value=0.0), \
             patch.object(ka.random, "uniform", return_value=1.8):
            self.assertAlmostEqual(ka.heartbeat_delay(0), ka.HEARTBEAT_SEC * 1.8)

    def test_first_beat_usually_near_ten_seconds(self):
        with patch.object(ka.random, "random", return_value=0.9), \
             patch.object(ka.random, "uniform", return_value=0.95):
            self.assertAlmostEqual(ka.heartbeat_delay(0), ka.HEARTBEAT_SEC * 0.95)

    def test_later_beats_jitter(self):
        with patch.object(ka.random, "uniform", return_value=1.26):
            self.assertAlmostEqual(ka.heartbeat_delay(3), ka.HEARTBEAT_SEC * 1.26)

    def test_drop_only_happens_in_middle(self):
        with patch.object(ka.random, "random", return_value=0.0):
            self.assertFalse(ka.should_drop_heartbeat(0, 10))
            self.assertTrue(ka.should_drop_heartbeat(4, 10))
            self.assertFalse(ka.should_drop_heartbeat(9, 10))


class AccountDefaultsTests(unittest.TestCase):
    def test_new_account_keeps_userdata_by_default(self):
        db = make_db()
        account = account_row(db)
        self.assertEqual(account["ending_action"], "keep")
        self.assertEqual(account["clean_userdata"], 0)

    def test_explicit_clean_userdata_still_works(self):
        db = make_db()
        account = account_row(db, clean_userdata=1)
        self.assertEqual(account["ending_action"], "clean")
        self.assertEqual(account["clean_userdata"], 1)

    def test_explicit_ending_overrides_default(self):
        db = make_db()
        account = account_row(db, ending_action="clean",
                              dur_min_sec=60, dur_max_sec=60)
        self.assertEqual(account["ending_action"], "clean")
        self.assertEqual(account["clean_userdata"], 1)


class TaskProxyTests(unittest.TestCase):
    def test_old_account_follows_default_proxy(self):
        db = make_db()
        row = account_row(db)
        self.assertEqual(row["proxy_node"], "")

    def test_task_proxy_node_round_trip_and_normalize(self):
        db = make_db()
        row = account_row(db, proxy_node="node-a")
        self.assertEqual(row["proxy_node"], "node-a")
        self.assertEqual(ka.update_account(db, row["id"], {"proxy_node": "direct"})["proxy_node"], "direct")
        self.assertEqual(ka.update_account(db, row["id"], {"proxy_node": "follow"})["proxy_node"], "")


class QuotaModeTests(unittest.TestCase):
    def test_quota_mode_defaults_to_rolling_and_normalizes(self):
        db = make_db()
        row = account_row(db)
        self.assertEqual(row["quota_mode"], "rolling")
        self.assertEqual(ka.update_account(db, row["id"], {"quota_mode": "calendar"})["quota_mode"],
                         "calendar")
        self.assertEqual(ka.update_account(db, row["id"], {"quota_mode": "daily"})["quota_mode"],
                         "calendar")
        self.assertEqual(ka.update_account(db, row["id"], {"quota_mode": "rolling"})["quota_mode"],
                         "rolling")
        self.assertEqual(ka.normalize_quota_mode("weird"), "rolling")

    def test_quota_mode_returned_in_account_payload(self):
        db = make_db()
        row = account_row(db, duration_mode="quota", quota_mode="calendar")
        listed = {a["id"]: a for a in ka.list_accounts(db)}[row["id"]]
        self.assertEqual(listed["duration"]["quota_mode"], "calendar")
        self.assertEqual(listed["quota"]["period"], "calendar")


class IconTests(unittest.TestCase):
    def test_icon_url_round_trip_and_clear(self):
        db = make_db()
        row = account_row(db, name="带图标", icon_url="https://cdn.example.com/emby.png")
        self.assertEqual(row["icon_url"], "https://cdn.example.com/emby.png")
        listed = {a["name"]: a for a in ka.list_accounts(db)}
        self.assertEqual(listed["带图标"]["icon_url"], "https://cdn.example.com/emby.png")
        updated = ka.update_account(db, row["id"], {"icon_url": ""})
        self.assertEqual(updated["icon_url"], "")

    def test_icon_url_rejects_unsafe_values(self):
        db = make_db()
        for bad in ("javascript:alert(1)", "ftp://example.com/x.png",
                    "http://user:pass@example.com/x.png", "https://example.com/a b.png"):
            with self.assertRaises(ValueError):
                ka.create_account(db, {"name": "坏图标", "base_url": "https://emby.example.com",
                                       "template_key": "senplayer", "icon_url": bad})
        row = account_row(db, name="已有图标")
        for bad in ("data:image/png;base64,abc", "//example.com/x.png", "<img src=x>"):
            with self.assertRaises(ValueError):
                ka.update_account(db, row["id"], {"icon_url": bad})


class ProbeScheduleTests(unittest.TestCase):
    def _fixed_account(self):
        db = make_db()
        account = account_row(db, name="只测连通")
        future = int(time.time()) + 7 * 86400
        db.execute("UPDATE emby_accounts SET next_run_at=?, retry_at=?, last_run_at=?, "
                   "last_result='success', last_detail='原排期详情', fail_count=2, "
                   "circuit_until=0 WHERE id=?",
                   (future, 0, future - 3600, account["id"]))
        db.commit()
        return db, ka.get_account(db, account["id"])

    def _assert_unchanged(self, before, after):
        for key in ("next_run_at", "retry_at", "last_run_at", "last_result",
                    "last_detail", "fail_count", "circuit_until"):
            self.assertEqual(after[key], before[key], key)

    def test_probe_success_does_not_touch_schedule_or_status(self):
        db, before = self._fixed_account()
        ka._finish(db, "test", before, 0, {"ok": True, "msg": "连通正常"},
                   ka.get_config(db), None, probe=True)
        after = ka.get_account(db, before["id"])
        self._assert_unchanged(before, after)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM emby_runs").fetchone()[0], 1)

    def test_probe_failure_does_not_create_retry_or_advance_schedule(self):
        db, before = self._fixed_account()
        ka._finish(db, "test", before, 0, {"ok": False, "msg": "登录失败"},
                   ka.get_config(db), None, probe=True)
        after = ka.get_account(db, before["id"])
        self._assert_unchanged(before, after)


class StreamDomainProbeTests(unittest.IsolatedAsyncioTestCase):
    def _fixed_account(self, **overrides):
        db = make_db()
        account = account_row(db, name="探测推流", **overrides)
        future = int(time.time()) + 7 * 86400
        db.execute("UPDATE emby_accounts SET next_run_at=?, retry_at=?, last_run_at=?, "
                   "last_result='success', last_detail='原排期详情', fail_count=2, "
                   "circuit_until=0 WHERE id=?",
                   (future, 0, future - 3600, account["id"]))
        db.commit()
        return db, ka.get_account(db, account["id"])

    def _snapshot(self, db, account_id):
        row = dict(db.execute("SELECT * FROM emby_accounts WHERE id=?", (account_id,)).fetchone())
        jobs = db.execute("SELECT COUNT(*) FROM emby_jobs WHERE account_id=?", (account_id,)).fetchone()[0]
        runs = db.execute("SELECT COUNT(*) FROM emby_runs WHERE account_id=?", (account_id,)).fetchone()[0]
        return row, jobs, runs

    async def test_redirect_reports_push_domain_and_leaves_all_state_untouched(self):
        db, before = self._fixed_account()
        snap_before = self._snapshot(db, before["id"])
        fake = FakeEmby(stream_redirect_to="https://push.example.com/cdn/video.mp4?token=secret")
        with patch.object(ka.httpx, "AsyncClient", fake.factory):
            result = await ka.probe_stream_domains(db, before)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["server_domain"], "emby.example.com")
        self.assertEqual(result["push_domains"], ["push.example.com"])
        self.assertTrue(result["independent"])
        self.assertFalse(result["same_as_server"])
        self.assertEqual(result["redirect_chain"], ["emby.example.com", "push.example.com"])
        self.assertIn("push.example.com", fake.request_urls[0] + " " + " ".join(fake.request_urls))
        self.assertNotIn("secret", json.dumps(result, ensure_ascii=False))
        self.assertEqual(self._snapshot(db, before["id"]), snap_before)
        paths = [p for _m, p, _q in fake.requests]
        for forbidden in ("/emby/Sessions/Playing", "/emby/Sessions/Playing/Progress",
                          "/emby/Sessions/Playing/Stopped"):
            self.assertNotIn(forbidden, paths)
        self.assertFalse(any("UserData" in p or "PlayedItems" in p for p in paths), paths)

    async def test_no_redirect_reports_same_domain(self):
        db, before = self._fixed_account()
        snap_before = self._snapshot(db, before["id"])
        fake = FakeEmby()
        with patch.object(ka.httpx, "AsyncClient", fake.factory):
            result = await ka.probe_stream_domains(db, before)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["push_domains"], ["emby.example.com"])
        self.assertFalse(result["independent"])
        self.assertTrue(result["same_as_server"])
        self.assertEqual(self._snapshot(db, before["id"]), snap_before)

    async def test_failure_leaves_schedule_and_history_untouched(self):
        db, before = self._fixed_account()
        snap_before = self._snapshot(db, before["id"])
        fake = FakeEmby(fail_sources={"ms1"})
        with patch.object(ka.httpx, "AsyncClient", fake.factory):
            with self.assertRaises(ValueError) as ctx:
                await ka.probe_stream_domains(db, before)
        self.assertIn("推流探测失败", str(ctx.exception))
        self.assertEqual(self._snapshot(db, before["id"]), snap_before)

    async def test_busy_account_is_rejected_without_network_or_writes(self):
        db, before = self._fixed_account()
        ka.enqueue(db, before["id"], "auto")
        snap_before = self._snapshot(db, before["id"])
        fake = FakeEmby()
        with patch.object(ka.httpx, "AsyncClient", fake.factory):
            with self.assertRaises(ValueError) as ctx:
                await ka.probe_stream_domains(db, before)
        self.assertIn("已有保号任务", str(ctx.exception))
        self.assertEqual(fake.requests, [])
        self.assertEqual(self._snapshot(db, before["id"]), snap_before)


class DurationTests(unittest.TestCase):
    def test_task_options_are_per_account(self):
        db = make_db()
        fixed = account_row(db, name='固定', weak_net_mode='off', seek_mode='on',
                            ending_action='mark')
        random_task = account_row(db, name='随机', weak_net_mode='random',
                                  seek_mode='random', ending_action='random')
        a = ka.task_options(fixed)
        self.assertFalse(a['weak_net'])
        self.assertTrue(a['seek'])
        self.assertEqual(a['ending'], 'mark')
        db.execute("UPDATE emby_accounts SET next_weak_net=0,next_seek=1,"
                   "next_ending_action='keep' WHERE id=?", (random_task['id'],))
        db.commit()
        b = ka.task_options(ka.get_account(db, random_task['id']))
        self.assertFalse(b['weak_net'])
        self.assertTrue(b['seek'])
        self.assertEqual(b['ending'], 'keep')
        # 固定 endings 同步兼容旧 clean_userdata
        updated = ka.update_account(db, fixed['id'], {'ending_action': 'keep'})
        self.assertEqual(updated['clean_userdata'], 0)
        updated = ka.update_account(db, fixed['id'], {'clean_userdata': 0})
        self.assertEqual(updated['ending_action'], 'keep')

    def test_global_config_has_no_cap_or_duration(self):
        db = make_db()
        cfg = ka.get_config(db)
        for key in ("cap_mb", "duration_mode", "dur_min_sec", "dur_max_sec",
                    "quota_days", "quota_minutes"):
            self.assertNotIn(key, cfg)
        # 老客户端仍传这些字段也不会写进全局
        ka.save_config(db, {"cap_mb": 1024, "duration_mode": "quota",
                            "quota_days": 21})
        cfg = ka.get_config(db)
        for key in ("cap_mb", "duration_mode", "quota_days"):
            self.assertNotIn(key, cfg)

    def test_duration_is_per_account(self):
        db = make_db()
        first = account_row(db, name="任务A", duration_mode="range",
                            dur_min_sec=600, dur_max_sec=900)
        second = account_row(db, name="任务B", duration_mode="quota", quota_days=21,
                             quota_minutes=20)
        third = account_row(db, name="任务C")
        a = ka.account_duration(first)
        self.assertEqual((a["mode"], a["dur_min_sec"], a["dur_max_sec"]),
                         ("range", 600, 900))
        b = ka.account_duration(second)
        self.assertEqual((b["mode"], b["quota_days"], b["quota_minutes"]), ("quota", 21, 20))
        c = ka.account_duration(third)
        self.assertEqual((c["mode"], c["dur_min_sec"], c["dur_max_sec"]), ("bytes", 180, 300))
        # 反着填自动对调；越界收紧
        ka.update_account(db, first["id"], {"dur_min_sec": 3000, "dur_max_sec": 60})
        fixed = ka.account_duration(ka.get_account(db, first["id"]))
        self.assertLessEqual(fixed["dur_min_sec"], fixed["dur_max_sec"])
        listed = {a["name"]: a for a in ka.list_accounts(db)}
        self.assertEqual(listed["任务B"]["duration_mode"], "quota")
        self.assertEqual(listed["任务B"]["duration"]["quota_days"], 21)
        self.assertEqual(listed["任务A"]["duration_mode"], "range")

    def test_target_never_exceeds_runtime(self):
        cfg = {"dur_min_sec": 600, "dur_max_sec": 900, "quota_minutes": 20}
        # 16 分钟的片，目标 10~15 分钟也只能看满 16 分钟以内
        sec = ka.target_play_sec("range", cfg, 16 * 60, 8 * 1000 * 1000, 1024 ** 3)
        self.assertLessEqual(sec, int(16 * 60 * 0.97))
        # 时长任务剩余 20 分钟，片只有 3 分钟
        sec = ka.target_play_sec("quota", cfg, 180, 8 * 1000 * 1000, 1024 ** 3,
                                 remaining_sec=1200)
        self.assertLessEqual(sec, 174)
        self.assertGreater(sec, 100)

    def test_target_by_bytes_and_cap(self):
        # 8Mbps、400MB ≈ 400 秒
        sec = ka.target_play_sec("bytes", {}, 3600, 8 * 1000 * 1000, 400 * 1024 * 1024)
        self.assertTrue(380 <= sec <= 420, sec)
        # 码率未知时给一个保守值，不超过片长
        sec = ka.target_play_sec("bytes", {}, 120, 0, 400 * 1024 * 1024)
        self.assertEqual(sec, 116)

    def test_time_mode_budget_accounts_for_readahead(self):
        # 1MB/s 看 1200 秒，另加 25 秒读前缓冲、10 秒余量和 4MB 兜底
        need = ka.time_budget_bytes(1200, 1000000)
        self.assertGreater(need, 1200 * 1000000)
        self.assertGreaterEqual(need, int((1200 + 25 + 10) * 1000000))

    def test_time_modes_ignore_traffic_cap(self):
        # 固定时间随机：20MB 只够约 20 秒，但时间模式不能被它截断
        sec = ka.target_play_sec("range", {"dur_min_sec": 600, "dur_max_sec": 900},
                                 3600, 8 * 1000 * 1000, 20 * 1024 * 1024)
        self.assertTrue(600 <= sec <= 900, sec)
        # 周期累计：剩余 20 分钟，同样不受流量上限影响
        sec = ka.target_play_sec("quota", {"quota_minutes": 20}, 3600,
                                 8 * 1000 * 1000, 20 * 1024 * 1024, remaining_sec=1200)
        self.assertEqual(sec, 1200)

    def test_quota_progress_window(self):
        db = make_db()
        account = account_row(db)
        now = int(time.time())
        rows = [(account["id"], 1, "ok", 600, now - 3600),
                (account["id"], 1, "ok", 300, now - 86400 * 3),
                (account["id"], 1, "ok", 999, now - 86400 * 20),   # 窗口外
                (account["id"], 0, "fail", 500, now - 600)]        # 失败不算
        for acc, ok, msg, sec, ts in rows:
            db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
                       "VALUES(?,?,?,?,?,?,?,?)", (acc, ok, msg, "片", sec, 0, "[]", ts))
        db.commit()
        q = ka.quota_progress(db, account["id"], 14, 20)
        self.assertEqual(q["days"], 14)
        self.assertEqual(q["target_sec"], 1200)
        self.assertEqual(q["watched_sec"], 900)
        self.assertEqual(q["remaining_sec"], 300)
        self.assertEqual(q["runs"], 2)
        self.assertEqual(q["pct"], 75)

    def test_task_progress_moves_only_with_watched_time(self):
        self.assertEqual(ka.task_progress(0, 600), 0)
        self.assertEqual(ka.task_progress(300, 600), 50)
        self.assertEqual(ka.task_progress(900, 600), 99)
        self.assertEqual(ka.task_progress(0, 0), 0)
        self.assertEqual(ka.task_progress(-10, 600), 0)

    def test_cap_is_per_account(self):
        db = make_db()
        big = account_row(db, name="大流量", stream_cap_mb=3072)
        small = account_row(db, name="小流量", stream_cap_mb=300)
        self.assertEqual(ka.effective_cap_mb(big), 3072)
        self.assertEqual(ka.effective_cap_mb(small), 300)
        listed = {a["name"]: a for a in ka.list_accounts(db)}
        self.assertEqual(listed["大流量"]["cap_mb_effective"], 3072)
        self.assertEqual(listed["小流量"]["cap_mb_effective"], 300)
        self.assertIn("quota", listed["大流量"])
        # 空值 / 0 落到默认 400，不再有“跟随全局”
        ka.update_account(db, small["id"], {"stream_cap_mb": 0})
        self.assertEqual(ka.effective_cap_mb(ka.get_account(db, small["id"])), 400)
        # 上限已放宽到 3072，再大仍收紧到 3072
        ka.update_account(db, big["id"], {"stream_cap_mb": 9999})
        self.assertEqual(ka.effective_cap_mb(ka.get_account(db, big["id"])), 3072)

    def test_old_global_config_migrates_into_each_account_once(self):
        db = make_db()
        account = account_row(db)
        db.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('emby_ka_config',?)",
                   ('{"cap_mb": 1024, "duration_mode": "quota", "quota_days": 21, '
                    '"quota_minutes": 30}',))
        db.execute("UPDATE emby_accounts SET stream_cap_mb=0, duration_mode='', "
                   "dur_min_sec=0, dur_max_sec=0, quota_days=0, quota_minutes=0 WHERE id=?",
                   (account["id"],))
        db.execute("DELETE FROM settings WHERE key='emby_per_task_v1'")
        db.commit()
        ka.init_schema(db)
        row = ka.get_account(db, account["id"])
        self.assertEqual(row["stream_cap_mb"], 1024)
        self.assertEqual(row["duration_mode"], "quota")
        self.assertEqual(row["quota_days"], 21)
        self.assertEqual(row["quota_minutes"], 30)
        # 迁移只跑一次，之后用户改成什么就保持什么
        ka.update_account(db, account["id"], {"stream_cap_mb": 500, "quota_days": 7})
        ka.init_schema(db)
        row = ka.get_account(db, account["id"])
        self.assertEqual(row["stream_cap_mb"], 500)
        self.assertEqual(row["quota_days"], 7)


class QuotaRunTests(unittest.IsolatedAsyncioTestCase):
    """quota 模式：一部片不够长就换下一部，直到凑够周期目标。"""

    def setUp(self):
        self.db = make_db()
        self.fake = FakeEmby(items=[
            {"Id": "i1", "Name": "短片", "RunTimeTicks": 120 * 10000000},
            {"Id": "i2", "Name": "长片", "RunTimeTicks": 3600 * 10000000}])

    async def _run(self, account, manual=False):
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory), \
             patch.object(ka, "HEARTBEAT_SEC", 0.005), \
             patch.object(ka, "CLEAN_DELAY_SEC", 0), \
             patch.object(ka, "SEGMENT_MB", 1), \
             patch.object(ka, "STALL_RANGE", (0, 0)):
            return await ka.run_keepalive(self.db, account, key="test", manual=manual)

    async def test_quota_switches_to_next_item_when_short(self):
        account = account_row(self.db, duration_mode="quota", quota_days=21,
                              quota_minutes=5, stream_cap_mb=1024)
        with patch.object(ka.random, "choice", side_effect=lambda seq: seq[0]):
            result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        # 目标 300 秒：短片 2 分钟(≤116s) 不够，必须换片；实际会随机多看 10~180 秒。
        self.assertGreaterEqual(result["play_sec"], 300)
        self.assertLessEqual(result["play_sec"], 480)
        names = [s["name"] for s in result["steps"]]
        self.assertIn("继续看下一部", names)
        self.assertIn("观看时长任务", names)
        self.assertIn("21 天累计", result["msg"])

    async def test_quota_skips_when_goal_reached(self):
        account = account_row(self.db, duration_mode="quota", quota_days=7,
                              quota_minutes=20, stream_cap_mb=1024)
        self.db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (account["id"], 1, "ok", "片", 20 * 60, 0, "[]", int(time.time()) - 3600))
        self.db.commit()
        account = ka.get_account(self.db, account["id"])
        result = await self._run(account)
        self.assertTrue(result["ok"])
        self.assertEqual(result["play_sec"], 0)
        self.assertIn("已达标", result["msg"])
        self.assertTrue(result.get("quota_full"))
        self.assertGreater(result.get("quota_next_at", 0), int(time.time()))
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertNotIn("/emby/Sessions/Playing", paths)

    async def test_manual_quota_override_watches_instead_of_skipping(self):
        account = account_row(self.db, duration_mode="quota", quota_days=7,
                              quota_minutes=1, stream_cap_mb=1024)
        self.db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (account["id"], 1, "ok", "片", 60, 0, "[]", int(time.time()) - 3600))
        self.db.commit()
        account = ka.get_account(self.db, account["id"])
        result = await self._run(account, manual=True)
        self.assertTrue(result["ok"], result["msg"])
        self.assertGreater(result["play_sec"], 0)
        self.assertNotIn("已达标", result["msg"])
        self.assertIn("手动执行", [s["name"] for s in result["steps"]])
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertIn("/emby/Sessions/Playing", paths)

    async def test_manual_quota_always_watches_full_configured_duration(self):
        account = account_row(self.db, duration_mode="quota", quota_days=28,
                              quota_minutes=1, stream_cap_mb=1024)
        # 只看了 30 秒，周期尚未满；手动执行仍应看完整 1 分钟，而不是只补 30 秒。
        self.db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (account["id"], 1, "ok", "片", 30, 0, "[]", int(time.time()) - 3600))
        self.db.commit()
        account = ka.get_account(self.db, account["id"])
        result = await self._run(account, manual=True)
        self.assertTrue(result["ok"], result["msg"])
        self.assertGreaterEqual(result["play_sec"], 50)
        self.assertIn("手动执行", [s["name"] for s in result["steps"]])

    def test_quota_watch_plan_overshoots_by_ten_to_180_seconds(self):
        with patch.object(ka.random, "randint", return_value=10):
            self.assertEqual(ka.quota_watch_plan(600), 610)
        with patch.object(ka.random, "randint", return_value=180):
            self.assertEqual(ka.quota_watch_plan(600), 780)
        self.assertEqual(ka.quota_watch_plan(0), 0)

    def test_calendar_quota_single_day_resets_at_local_midnight(self):
        db = make_db()
        account = account_row(db, duration_mode="quota", quota_minutes=70,
                              quota_mode="calendar")
        with patch.object(ka, "_now", return_value=2_000_000_000):
            midnight = ka.local_midnight()
        # 昨天看过 70 分钟：滚动窗口会算进来，1 天自然日必须清零。
        for finished in (midnight - 3600, midnight - 7200):
            db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
                       "VALUES(?,?,?,?,?,?,?,?)",
                       (account["id"], 1, "ok", "片", 2100, 0, "[]", finished))
        db.commit()
        with patch.object(ka, "_now", return_value=midnight + 3600):
            rolling = ka.quota_progress(db, account["id"], 1, 70, "rolling")
            calendar = ka.quota_progress(db, account["id"], 1, 70, "calendar")
        self.assertGreater(rolling["watched_sec"], 0)
        self.assertEqual(calendar["watched_sec"], 0)
        self.assertEqual(calendar["remaining_sec"], 70 * 60)
        self.assertEqual(calendar["period"], "calendar")
        self.assertEqual(calendar["day_start"], midnight)
        self.assertEqual(calendar["days"], 1)

    def test_calendar_quota_splits_cross_midnight_run(self):
        db = make_db()
        account = account_row(db, duration_mode="quota", quota_minutes=70,
                              quota_mode="calendar")
        midnight = ka.local_midnight()
        # 23:50 开始看 20 分钟，跨过午夜：1 天模式下只有 10 分钟落在今天。
        db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
                   "VALUES(?,?,?,?,?,?,?,?)",
                   (account["id"], 1, "ok", "片", 1200, 0, "[]", midnight + 600))
        db.commit()
        progress = ka.quota_progress(db, account["id"], 1, 70, "calendar")
        self.assertEqual(progress["watched_sec"], 600)
        self.assertEqual(progress["watched_today_sec"], 600)

    def test_calendar_quota_21_days_keeps_accumulating(self):
        """21 天 20 分钟：21 是自然日天数，不是每天 20 分钟。"""
        db = make_db()
        account = account_row(db, duration_mode="quota", quota_days=21,
                              quota_minutes=20, quota_mode="calendar")
        midnight = ka.local_midnight()
        # 窗口起点 = 今天 00:00 往前 20 天；昨天看 3 分钟、前天看 5 分钟都要累计。
        rows = [(180, midnight + 600), (300, midnight - 86400 - 3600)]
        # 窗口外（第 21 天整条掉出去）与卡在窗口边界跨午夜的记录各一条。
        rows.append((600, midnight - 21 * 86400 + 60))
        rows.append((600, midnight - 20 * 86400 + 120))
        for sec, finished in rows:
            db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
                       "VALUES(?,?,?,?,?,?,?,?)",
                       (account["id"], 1, "ok", "片", sec, 0, "[]", finished))
        db.commit()
        progress = ka.quota_progress(db, account["id"], 21, 20, "calendar")
        self.assertEqual(progress["days"], 21)
        self.assertEqual(progress["day_start"], midnight - 20 * 86400)
        # 今天 3 分钟 + 前天 5 分钟 + 边界那条只算落在窗口内的 120 秒
        self.assertEqual(progress["watched_sec"], 180 + 300 + 120)
        self.assertEqual(progress["watched_today_sec"], 180)
        self.assertEqual(progress["remaining_sec"], 1200 - 600)
        # 滚动模式同期会额外算进「21 天前」那条，说明两种窗口确实不同
        rolling = ka.quota_progress(db, account["id"], 21, 20, "rolling")
        self.assertGreater(rolling["watched_sec"], progress["watched_sec"])

    def test_calendar_quota_next_free_at_single_day(self):
        db = make_db()
        account = account_row(db, duration_mode="quota", quota_minutes=10,
                              quota_mode="calendar")
        now = int(time.time())
        db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
                   "VALUES(?,?,?,?,?,?,?,?)",
                   (account["id"], 1, "ok", "片", 600, 0, "[]", now))
        db.commit()
        release = ka.quota_next_free_at(db, account["id"], 1, 10, "calendar")
        self.assertEqual(release, ka.local_midnight(now) + 86400 + 60)
        self.assertEqual(ka.quota_next_free_at(db, account["id"], 1, 600, "calendar"), 0)

    def test_calendar_quota_next_free_at_drops_oldest_day(self):
        """多天自然日窗口：达标后要等最早那天掉出窗口才重新需要观看。"""
        db = make_db()
        account = account_row(db, duration_mode="quota", quota_days=21,
                              quota_minutes=20, quota_mode="calendar")
        now = int(time.time())
        midnight = ka.local_midnight(now)
        # 固定本测试时钟，避免相邻调用跨自然日边界时出现假失败。
        with patch.object(ka, "_now", return_value=now):
            # 20 分钟都是 20 天前（窗口第一天）看的 → 明天 00:00 这条掉出窗口。
            db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
                       "VALUES(?,?,?,?,?,?,?,?)",
                       (account["id"], 1, "ok", "片", 1200, 0, "[]", midnight - 20 * 86400 + 3600))
            db.commit()
            self.assertEqual(ka.quota_next_free_at(db, account["id"], 21, 20, "calendar"),
                             midnight + 86400 + 60)
            # 换成今天看满：要等 21 天后这条掉出去。
            db.execute("DELETE FROM emby_runs")
            db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
                       "VALUES(?,?,?,?,?,?,?,?)",
                       (account["id"], 1, "ok", "片", 1200, 0, "[]", midnight + 3600))
            db.commit()
            self.assertEqual(ka.quota_next_free_at(db, account["id"], 21, 20, "calendar"),
                             midnight + 21 * 86400 + 60)

    def test_quota_next_free_at_waits_for_oldest_record_to_expire(self):
        db = make_db()
        account = account_row(db)
        finished = int(time.time()) - 3600
        db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
                   "VALUES(?,?,?,?,?,?,?,?)",
                   (account["id"], 1, "ok", "片", 600, 0, "[]", finished))
        db.commit()
        release = ka.quota_next_free_at(db, account["id"], 28, 10)
        self.assertEqual(release, finished + 28 * 86400 + 60)

    def test_quota_full_finish_keeps_last_watch_and_skips_zero_run(self):
        db = make_db()
        account = account_row(db, duration_mode="quota", quota_days=28,
                              quota_minutes=10)
        last_run = int(time.time()) - 1200
        db.execute("UPDATE emby_accounts SET last_run_at=?, last_result='success', "
                   "last_detail='上次观看' WHERE id=?", (last_run, account["id"]))
        db.commit()
        account = ka.get_account(db, account["id"])
        next_at = int(time.time()) + 12345
        ka._finish(db, "test", account, 0, {
            "ok": True, "msg": "本周期已达标，本次不重复观看", "steps": [],
            "quota_full": True, "quota_next_at": next_at}, ka.get_config(db), None)
        row = ka.get_account(db, account["id"])
        self.assertEqual(row["next_run_at"], next_at)
        self.assertEqual(row["last_run_at"], last_run)
        self.assertEqual(row["last_result"], "success")
        self.assertIn("等待配额释放", row["last_detail"])
        self.assertEqual(db.execute("SELECT COUNT(*) FROM emby_runs").fetchone()[0], 0)

    def test_quota_full_finish_marks_never_watched_account(self):
        db = make_db()
        account = account_row(db, duration_mode="quota", quota_days=28,
                              quota_minutes=10)
        next_at = int(time.time()) + 12345
        ka._finish(db, "test", account, 0, {
            "ok": True, "msg": "本周期已达标，本次不重复观看", "steps": [],
            "quota_full": True, "quota_next_at": next_at}, ka.get_config(db), None)
        row = ka.get_account(db, account["id"])
        self.assertEqual(row["next_run_at"], next_at)
        self.assertEqual(row["last_run_at"], 0)
        self.assertEqual(row["last_result"], "quota")
        self.assertIn("等待配额释放", row["last_detail"])

    async def test_single_run_still_capped_by_runtime(self):
        account = account_row(self.db, duration_mode="range", dur_min_sec=600,
                              dur_max_sec=900, stream_cap_mb=1024)
        with patch.object(ka.random, "choice", side_effect=lambda seq: seq[0]):
            result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        # 短片 120 秒，观看时长不能超过片长
        self.assertLessEqual(result["play_sec"], 120)
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertEqual(paths.count("/emby/Sessions/Playing"), 1)


TICKS = 10000000


def episode_row(item_id, season, number, name=None, played=False, percent=0,
                position=0, last_played=""):
    return {
        "Id": item_id, "Name": name or ("第%d集" % number), "Type": "Episode",
        "SeriesId": "s1", "SeriesName": "示例长剧",
        "ParentIndexNumber": season, "IndexNumber": number,
        "RunTimeTicks": 600 * TICKS,
        "UserData": {"Played": played, "PlayedPercentage": percent,
                     "PlaybackPositionTicks": position,
                     "LastPlayedDate": last_played},
    }


class WatchModeTests(unittest.IsolatedAsyncioTestCase):
    """继续观看 / 指定剧集：70% 续播、下一集、下一条历史、失败换集。"""

    def setUp(self):
        self.db = make_db()

    async def _run(self, account, fake):
        with patch.object(ka.httpx, "AsyncClient", fake.factory), \
             patch.object(ka, "HEARTBEAT_SEC", 0.01), \
             patch.object(ka, "STOP_DISCONNECT_DELAY_SEC", 0), \
             patch.object(ka, "CLEAN_DELAY_SEC", 0), \
             patch.object(ka, "SEGMENT_MB", 1), \
             patch.object(ka, "STALL_RANGE", (0, 0)):
            return await ka.run_keepalive(self.db, account, key="test")

    def _playing(self, fake):
        return [json.loads(body) for path, body in fake.bodies
                if path == "/emby/Sessions/Playing"]

    def test_seventy_percent_is_the_resume_boundary(self):
        self.assertTrue(ka.item_can_resume({"UserData": {
            "PlayedPercentage": 69.9, "PlaybackPositionTicks": 1}}))
        self.assertFalse(ka.item_can_resume({"UserData": {
            "PlayedPercentage": 70, "PlaybackPositionTicks": 1}}))
        self.assertFalse(ka.item_can_resume({"UserData": {
            "PlayedPercentage": 10, "Played": True}}))

    def test_series_mode_rejects_clean_and_requires_series(self):
        with self.assertRaises(ValueError):
            account_row(self.db, watch_mode="series", watch_series_id="")
        account = account_row(self.db, watch_mode="series", watch_series_id="s1",
                              watch_series_name="示例长剧", ending_action="clean")
        self.assertEqual(account["ending_action"], "keep")
        self.assertEqual(account["clean_userdata"], 0)
        options = ka.task_options(account, manual=True)
        self.assertEqual(options["ending"], "keep")

    async def test_continue_resumes_unfinished_episode_at_saved_position(self):
        e1 = episode_row("e1", 1, 1, played=False, percent=30, position=180 * TICKS,
                         last_played="2026-12-01T10:00:00Z")
        e2 = episode_row("e2", 1, 2)
        fake = FakeEmby(series_items=[e1, e2], history_items=[e1])
        account = account_row(self.db, watch_mode="continue", duration_mode="range",
                              dur_min_sec=300, dur_max_sec=300, stream_cap_mb=1024)
        result = await self._run(account, fake)
        self.assertTrue(result["ok"], result)
        playing = self._playing(fake)
        self.assertEqual(playing[0]["ItemId"], "e1")
        self.assertEqual(playing[0]["PositionTicks"], 180 * TICKS)
        self.assertIn("继续观看", " ".join(s["detail"] for s in result["steps"]))

    async def test_continue_advances_to_next_episode_after_finished_episode(self):
        e1 = episode_row("e1", 1, 1, played=True, percent=100,
                         last_played="2026-12-01T10:00:00Z")
        e2 = episode_row("e2", 1, 2)
        fake = FakeEmby(series_items=[e1, e2], history_items=[e1])
        account = account_row(self.db, watch_mode="continue", duration_mode="range",
                              dur_min_sec=300, dur_max_sec=300, stream_cap_mb=1024)
        result = await self._run(account, fake)
        self.assertTrue(result["ok"], result)
        playing = self._playing(fake)
        self.assertEqual(playing[0]["ItemId"], "e2")
        self.assertEqual(playing[0]["PositionTicks"], 0)

    async def test_continue_quota_advances_after_episode_plan_end_rounding(self):
        """#32：1488s 剧集按 int(片长*0.97)=1443s 播完，应按单集计划口径继续下一集。"""
        e1 = episode_row("e1", 1, 1, played=True, percent=100,
                         last_played="2026-12-01T10:00:00Z")
        e2 = episode_row("e2", 1, 2)
        e3 = episode_row("e3", 1, 3)
        for ep in (e1, e2, e3):
            ep["RunTimeTicks"] = 1488 * TICKS
        fake = FakeEmby(items=[], search_items=[], series_items=[e1, e2, e3], history_items=[e1])
        account = account_row(self.db, watch_mode="continue", duration_mode="quota",
                              quota_days=1, quota_minutes=70, quota_mode="calendar",
                              stream_cap_mb=1024)
        with patch.object(ka, "quota_watch_plan", return_value=4200):
            result = await self._run(account, fake)
        self.assertTrue(result["ok"], result)
        ids = [body["ItemId"] for body in self._playing(fake)]
        self.assertEqual(ids, ["e2", "e3"], result.get("steps"))
        self.assertIn("继续看下一部", [s["name"] for s in result["steps"]])
        self.assertEqual(result["play_sec"], 1443 * 2)

    async def test_continue_quota_stops_normally_when_budget_runs_out(self):
        """#32：剩余预算 600 秒时播满预算应正常结束，不能误判为片尾而接播。"""
        e1 = episode_row("e1", 1, 1, played=True, percent=100,
                         last_played="2026-12-01T10:00:00Z")
        e2 = episode_row("e2", 1, 2)
        e3 = episode_row("e3", 1, 3)
        for ep in (e1, e2, e3):
            ep["RunTimeTicks"] = 1488 * TICKS
        fake = FakeEmby(series_items=[e1, e2, e3], history_items=[e1])
        account = account_row(self.db, watch_mode="continue", duration_mode="quota",
                              quota_days=1, quota_minutes=10, quota_mode="calendar",
                              stream_cap_mb=1024)
        with patch.object(ka, "quota_watch_plan", return_value=600):
            result = await self._run(account, fake)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["play_sec"], 600)
        self.assertEqual([body["ItemId"] for body in self._playing(fake)], ["e2"])
        self.assertNotIn("继续看下一部", [s["name"] for s in result["steps"]])

    async def test_continue_movie_falls_through_to_next_history(self):
        movie = {"Id": "m1", "Name": "已看完电影", "Type": "Movie",
                 "RunTimeTicks": 600 * TICKS,
                 "UserData": {"Played": True, "PlayedPercentage": 100,
                              "LastPlayedDate": "2026-12-02T10:00:00Z"}}
        e1 = episode_row("e1", 1, 1, percent=20, position=120 * TICKS,
                         last_played="2026-12-01T10:00:00Z")
        fake = FakeEmby(series_items=[e1], history_items=[movie, e1], items=[movie])
        account = account_row(self.db, watch_mode="continue", duration_mode="range",
                              dur_min_sec=120, dur_max_sec=120, stream_cap_mb=1024)
        result = await self._run(account, fake)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self._playing(fake)[0]["ItemId"], "e1")

    async def test_play_history_requests_last_played_date_field(self):
        """#30：Fields 里必须显式带 UserDataLastPlayedDate，否则服务端不返回播放时间。"""
        e1 = episode_row("e1", 1, 1, played=True, percent=100,
                         last_played="2026-12-01T10:00:00Z")
        e2 = episode_row("e2", 1, 2)
        fake = FakeEmby(series_items=[e1, e2], history_items=[e1])
        account = account_row(self.db, watch_mode="continue", duration_mode="range",
                              dur_min_sec=60, dur_max_sec=60, stream_cap_mb=1024)
        await self._run(account, fake)
        history_queries = [q for m, path, q in fake.requests
                           if path == "/emby/Users/u1/Items" and "Filters=" in q]
        self.assertTrue(history_queries)
        for query in history_queries:
            self.assertIn("UserDataLastPlayedDate", query)

    async def test_continue_prefers_newer_played_series_over_older_resume(self):
        """最近看完 A 的一集，要接着看 A 的下一集，而不是更早没看完的 B（#30）。"""
        b1 = {"Id": "b1", "Name": "B 第1集", "Type": "Episode", "SeriesId": "sB",
              "SeriesName": "旧剧乙", "ParentIndexNumber": 1, "IndexNumber": 1,
              "RunTimeTicks": 600 * TICKS,
              "UserData": {"Played": False, "PlayedPercentage": 15,
                           "PlaybackPositionTicks": 90 * TICKS,
                           "LastPlayedDate": "2026-12-01T10:00:00Z"}}
        b2 = {"Id": "b2", "Name": "B 第2集", "Type": "Episode", "SeriesId": "sB",
              "SeriesName": "旧剧乙", "ParentIndexNumber": 1, "IndexNumber": 2,
              "RunTimeTicks": 600 * TICKS, "UserData": {"Played": False}}
        a1 = {"Id": "a1", "Name": "A 第1集", "Type": "Episode", "SeriesId": "sA",
              "SeriesName": "新剧甲", "ParentIndexNumber": 1, "IndexNumber": 1,
              "RunTimeTicks": 600 * TICKS,
              "UserData": {"Played": True, "PlayedPercentage": 100,
                           "LastPlayedDate": "2026-12-14T20:00:00Z"}}
        a2 = {"Id": "a2", "Name": "A 第2集", "Type": "Episode", "SeriesId": "sA",
              "SeriesName": "新剧甲", "ParentIndexNumber": 1, "IndexNumber": 2,
              "RunTimeTicks": 600 * TICKS, "UserData": {"Played": False}}
        fake = FakeEmby(series_items=[b1, b2, a1, a2], history_items=[b1, a1])
        account = account_row(self.db, watch_mode="continue", duration_mode="range",
                              dur_min_sec=120, dur_max_sec=120, stream_cap_mb=1024)
        result = await self._run(account, fake)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self._playing(fake)[0]["ItemId"], "a2")

    async def test_continue_history_falls_back_when_dates_missing(self):
        """服务端仍不返回播放时间时退化成两条列表各自顺序（未看完优先），不报错。"""
        b1 = {"Id": "b1", "Name": "B 第1集", "Type": "Episode", "SeriesId": "sB",
              "RunTimeTicks": 600 * TICKS,
              "UserData": {"Played": False, "PlayedPercentage": 15,
                           "PlaybackPositionTicks": 90 * TICKS}}
        a1 = {"Id": "a1", "Name": "A 第1集", "Type": "Episode", "SeriesId": "sA",
              "RunTimeTicks": 600 * TICKS,
              "UserData": {"Played": True, "PlayedPercentage": 100}}
        a2 = {"Id": "a2", "Name": "A 第2集", "Type": "Episode", "SeriesId": "sA",
              "RunTimeTicks": 600 * TICKS, "UserData": {"Played": False}}
        fake = FakeEmby(series_items=[b1, a1, a2], history_items=[b1, a1])
        account = account_row(self.db, watch_mode="continue", duration_mode="range",
                              dur_min_sec=120, dur_max_sec=120, stream_cap_mb=1024)
        result = await self._run(account, fake)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self._playing(fake)[0]["ItemId"], "b1")

    async def test_continue_without_history_falls_back_to_random_latest(self):
        latest = {"Id": "i1", "Name": "最新电影", "Type": "Movie",
                  "RunTimeTicks": 600 * TICKS}
        fake = FakeEmby(items=[latest], history_items=[])
        account = account_row(self.db, watch_mode="continue", duration_mode="range",
                              dur_min_sec=120, dur_max_sec=120, stream_cap_mb=1024)
        result = await self._run(account, fake)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self._playing(fake)[0]["ItemId"], "i1")
        self.assertIn("退回随机观看", " ".join(s["detail"] for s in result["steps"]))

    async def test_series_starts_at_first_episode(self):
        e1 = episode_row("e1", 1, 1)
        e2 = episode_row("e2", 1, 2)
        fake = FakeEmby(series_items=[e1, e2])
        account = account_row(self.db, watch_mode="series", watch_series_id="s1",
                              watch_series_name="示例长剧", ending_action="mark",
                              duration_mode="range", dur_min_sec=120, dur_max_sec=120,
                              stream_cap_mb=1024)
        result = await self._run(account, fake)
        self.assertTrue(result["ok"], result)
        playing = self._playing(fake)
        self.assertEqual(playing[0]["ItemId"], "e1")
        self.assertEqual(playing[0]["PositionTicks"], 0)
        self.assertIn("第1集", result["watch_next_episode_label"])
        ka._finish(self.db, "test", account, 0, result, ka.get_config(self.db), lambda *a: None)
        self.assertIn("第1集", ka.get_account(self.db, account["id"])["watch_next_episode_label"])

    async def test_preview_next_episode_reads_playback_and_persists(self):
        e1 = episode_row("e1", 1, 1, played=True, percent=100,
                         last_played="2026-12-01T10:00:00Z")
        e2 = episode_row("e2", 1, 2)
        fake = FakeEmby(series_items=[e1, e2])
        account = account_row(self.db, watch_mode="series", watch_series_id="s1",
                              watch_series_name="示例长剧", ending_action="mark")
        with patch.object(ka.httpx, "AsyncClient", fake.factory):
            out = await ka.refresh_next_episode_label(self.db, account)
        self.assertTrue(out["ok"], out)
        self.assertIn("第2集", out["label"])
        self.assertEqual(ka.get_account(self.db, account["id"])["watch_next_episode_label"],
                         out["label"])

    async def test_series_mark_advances_to_next_episode(self):
        e1 = episode_row("e1", 1, 1, played=True, percent=100,
                         last_played="2026-12-01T10:00:00Z")
        e2 = episode_row("e2", 1, 2)
        fake = FakeEmby(series_items=[e1, e2])
        account = account_row(self.db, watch_mode="series", watch_series_id="s1",
                              watch_series_name="示例长剧", ending_action="mark",
                              duration_mode="range", dur_min_sec=120, dur_max_sec=120,
                              stream_cap_mb=1024)
        result = await self._run(account, fake)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self._playing(fake)[0]["ItemId"], "e2")
        self.assertIn("第2集", result["watch_next_episode_label"])

    async def test_series_keeps_watching_until_requested_duration(self):
        e1 = episode_row("e1", 1, 1)
        e2 = episode_row("e2", 1, 2)
        fake = FakeEmby(series_items=[e1, e2])
        account = account_row(self.db, watch_mode="series", watch_series_id="s1",
                              watch_series_name="示例长剧", ending_action="keep",
                              duration_mode="range", dur_min_sec=900, dur_max_sec=900,
                              stream_cap_mb=1024)
        result = await self._run(account, fake)
        self.assertTrue(result["ok"], result)
        playing = self._playing(fake)
        self.assertEqual([body["ItemId"] for body in playing], ["e1", "e2"])
        self.assertGreaterEqual(result["play_sec"], 850)
        self.assertLessEqual(result["play_sec"], 900)

    async def test_series_finishes_reverts_to_latest_and_notifies(self):
        e1 = episode_row("e1", 1, 1, played=True, percent=100,
                         last_played="2026-12-01T10:00:00Z")
        e2 = episode_row("e2", 1, 2, played=True, percent=100,
                         last_played="2026-12-02T10:00:00Z")
        fake = FakeEmby(series_items=[e1, e2])
        account = account_row(self.db, watch_mode="series", watch_series_id="s1",
                              watch_series_name="示例长剧", ending_action="mark",
                              duration_mode="range", dur_min_sec=120, dur_max_sec=120,
                              stream_cap_mb=1024)
        result = await self._run(account, fake)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["series_finished"], result)
        calls = []
        ka._finish(self.db, "test", account, 0, result, ka.get_config(self.db),
                   lambda kind, name, detail="": calls.append((kind, name, detail)))
        row = ka.get_account(self.db, account["id"])
        self.assertEqual(row["watch_mode"], "latest")
        self.assertEqual(row["watch_series_id"], "")
        self.assertEqual(row["series_done_name"], "示例长剧")
        self.assertGreater(row["series_done_at"], 0)
        self.assertEqual(len(calls), 1, calls)
        self.assertIn("最后一集", calls[0][2])
        self.assertIn("最新入库", calls[0][2])
        self.assertEqual(row["watch_next_episode_label"], "")

    async def test_changing_watch_mode_or_series_clears_finished_reminder(self):
        account = account_row(self.db, watch_mode="latest")
        self.db.execute("UPDATE emby_accounts SET series_done_at=?, series_done_name=? WHERE id=?",
                        (123, "旧剧", account["id"]))
        self.db.commit()
        ka.update_account(self.db, account["id"], {"watch_mode": "continue"})
        self.assertEqual(ka.get_account(self.db, account["id"])["series_done_at"], 0)
        self.db.execute("UPDATE emby_accounts SET series_done_at=?, series_done_name=? WHERE id=?",
                        (123, "旧剧", account["id"]))
        self.db.commit()
        ka.update_account(self.db, account["id"], {
            "watch_mode": "series", "watch_series_id": "s2", "watch_series_name": "新剧"})
        row = ka.get_account(self.db, account["id"])
        self.assertEqual(row["series_done_at"], 0)
        self.assertEqual(row["series_done_name"], "")

    async def test_series_tries_next_episode_after_all_versions_fail(self):
        e1 = episode_row("e1", 1, 1)
        e2 = episode_row("e2", 1, 2)
        fake = FakeEmby(
            series_items=[e1, e2], fail_items={"e1"},
            media_sources=[
                {"Id": "ms1", "Name": "1080p", "Size": 900 * 1024 * 1024,
                 "MediaStreams": [{"Type": "Video", "BitRate": 8 * 1000 * 1000}]},
                {"Id": "ms2", "Name": "720p", "Size": 400 * 1024 * 1024,
                 "MediaStreams": [{"Type": "Video", "BitRate": 4 * 1000 * 1000}]},
            ])
        account = account_row(self.db, watch_mode="series", watch_series_id="s1",
                              watch_series_name="示例长剧", ending_action="keep",
                              duration_mode="range", dur_min_sec=120, dur_max_sec=120,
                              stream_cap_mb=1024)
        result = await self._run(account, fake)
        self.assertTrue(result["ok"], result)
        self.assertEqual(self._playing(fake)[0]["ItemId"], "e2")
        names = [s["name"] for s in result["steps"]]
        self.assertIn("切换媒体源", names)
        self.assertIn("换下一集", names)


class CapabilityPingTests(unittest.TestCase):
    """独立开 App 请求：默认/自定义/全局覆盖和每段时间各一条。"""

    def setUp(self):
        self.db = make_db()

    def test_default_and_custom_windows(self):
        self.assertEqual(ka.normalize_cap_windows(None),
                         [{"start": "12:00", "end": "14:00"},
                          {"start": "18:00", "end": "22:00"}])
        self.assertEqual(ka.normalize_cap_windows([]), [])
        self.assertEqual(
            ka.normalize_cap_windows(["09:00-10:30", {"start": "21:00", "end": "01:00"}]),
            [{"start": "09:00", "end": "10:30"},
             {"start": "21:00", "end": "01:00"}])
        with self.assertRaises(ValueError):
            ka.normalize_cap_windows([{"start": "12:00", "end": "12:00"}], strict=True)

    def test_account_null_uses_default_and_empty_list_disables(self):
        default = account_row(self.db)
        self.assertEqual(ka.account_cap_windows(ka.get_account(self.db, default["id"])["cap_windows"]),
                         ka.cap_default_windows())
        off = account_row(self.db, name="关闭开App", cap_windows=[])
        self.assertEqual(ka.account_cap_windows(ka.get_account(self.db, off["id"])["cap_windows"]), [])

    def test_global_config_overrides_account(self):
        account = account_row(self.db, cap_windows=[{"start": "09:00", "end": "10:00"}])
        cfg = ka.save_config(self.db, {
            "cap_global_enabled": 1,
            "cap_global_windows": [{"start": "12:00", "end": "14:00"},
                                   {"start": "18:00", "end": "22:00"}]})
        effective = ka.effective_cap_windows(cfg, ka.get_account(self.db, account["id"]))
        self.assertEqual(len(effective), 2)
        self.assertEqual(effective[0], {"start": "12:00", "end": "14:00"})
        cfg = ka.save_config(self.db, {"cap_global_enabled": 0})
        effective = ka.effective_cap_windows(cfg, ka.get_account(self.db, account["id"]))
        self.assertEqual(effective, [{"start": "09:00", "end": "10:00"}])

    def test_schedule_one_row_per_window_and_pre_run_extra(self):
        account = account_row(self.db)
        day = datetime(2026, 12, 4, 7, 0).timestamp()
        next_at = datetime(2026, 12, 4, 12, 20).timestamp()
        self.db.execute("UPDATE emby_accounts SET next_run_at=? WHERE id=?",
                        (int(next_at), account["id"]))
        self.db.commit()
        ka._ensure_cap_ping_rows(self.db, ka.get_config(self.db), int(day))
        rows = self.db.execute("SELECT * FROM emby_cap_pings WHERE account_id=? ORDER BY window_key",
                               (account["id"],)).fetchall()
        by_key = {row["window_key"]: row for row in rows}
        self.assertIn("w0:12:00-14:00", by_key)
        self.assertIn("w1:18:00-22:00", by_key)
        self.assertIn("pre:%d" % int(next_at), by_key)
        self.assertEqual(by_key["pre:%d" % int(next_at)]["scheduled_at"], int(next_at) - ka.CAP_PING_PRE_SEC)
        self.assertLessEqual(by_key["w0:12:00-14:00"]["scheduled_at"],
                             int(datetime(2026, 12, 4, 14, 0).timestamp()) - 1)

    def test_overlapping_windows_each_get_a_row(self):
        account = account_row(self.db, cap_windows=[
            {"start": "12:00", "end": "15:00"},
            {"start": "13:00", "end": "14:00"},
        ])
        now = int(datetime(2026, 12, 4, 11, 0).timestamp())
        ka._ensure_cap_ping_rows(self.db, ka.get_config(self.db), now)
        rows = self.db.execute("SELECT window_key FROM emby_cap_pings WHERE account_id=? "
                               "AND window_key LIKE 'w%'", (account["id"],)).fetchall()
        self.assertEqual(len(rows), 2, rows)


class CapabilityPingTickTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = make_db()

    async def test_standalone_capabilities_only_sends_capability_request(self):
        account = account_row(self.db, api_key="tok-cap")
        fake = FakeEmby()
        with patch.object(ka.httpx, "AsyncClient", fake.factory):
            ok, error = await ka._report_capabilities_once(self.db, account)
        self.assertTrue(ok, error)
        self.assertEqual([path for _method, path, _query in fake.requests],
                         ["/emby/Sessions/Capabilities/Full"])

    async def test_due_ping_is_sent_once_without_playback(self):
        account = account_row(self.db, cap_windows=[{"start": "12:00", "end": "14:00"}])
        now = int(datetime(2026, 12, 4, 13, 0).timestamp())
        self.db.execute("UPDATE emby_accounts SET next_run_at=? WHERE id=?",
                        (now - 3600, account["id"]))
        self.db.commit()
        ka._ensure_cap_ping_rows(self.db, ka.get_config(self.db), now)
        self.db.execute("UPDATE emby_cap_pings SET scheduled_at=? WHERE account_id=?",
                        (now - 1, account["id"]))
        self.db.commit()
        calls = []

        async def fake_send(db, row):
            calls.append(row["id"])
            return True, ""

        with patch.object(ka, "_now", return_value=now), \
                patch.object(ka, "_report_capabilities_once", side_effect=fake_send):
            first = await ka.tick_capability_pings(self.db)
            second = await ka.tick_capability_pings(self.db)
        self.assertEqual(first, 1)
        self.assertEqual(second, 0)
        self.assertEqual(len(calls), 1)
        self.assertFalse(self.db.execute("SELECT 1 FROM emby_runs").fetchone())


class WatchWindowTests(unittest.IsolatedAsyncioTestCase):
    """总时间范围：只影响自动任务，支持跨午夜，范围外不启动。"""

    def setUp(self):
        self.db = make_db()

    def test_window_supports_normal_and_overnight_ranges(self):
        night = {"window_enabled": 1, "window_start": "01:00", "window_end": "06:00"}
        day = {"window_enabled": 1, "window_start": "09:00", "window_end": "17:00"}
        at = lambda h, m=0: datetime(2026, 12, 4, h, m).timestamp()
        self.assertTrue(ka.in_watch_window(night, at(1, 0)))
        self.assertTrue(ka.in_watch_window(night, at(5, 59)))
        self.assertFalse(ka.in_watch_window(night, at(6, 0)))
        self.assertFalse(ka.in_watch_window(night, at(7, 0)))
        self.assertTrue(ka.in_watch_window(day, at(9, 30)))
        self.assertFalse(ka.in_watch_window(day, at(8, 59)))
        self.assertFalse(ka.in_watch_window(day, at(17, 0)))
        self.assertTrue(ka.in_watch_window({"window_enabled": 0}, at(12, 0)))

    def test_save_config_rejects_same_window_edges(self):
        with self.assertRaises(ValueError):
            ka.save_config(self.db, {"window_enabled": 1, "window_start": "01:00",
                                     "window_end": "01:00"})
        cfg = ka.save_config(self.db, {"window_enabled": 1, "window_start": "1:00",
                                       "window_end": "6:00"})
        self.assertEqual((cfg["window_start"], cfg["window_end"]), ("01:00", "06:00"))

    async def test_tick_outside_window_delays_auto_schedule(self):
        account = account_row(self.db)
        ts = int(datetime(2026, 12, 4, 7, 0).timestamp())
        self.db.execute("UPDATE emby_accounts SET next_run_at=?, last_run_at=? WHERE id=?",
                        (ts - 10, ts - 86400, account["id"]))
        self.db.commit()
        ka.save_config(self.db, {"window_enabled": 1, "window_start": "01:00", "window_end": "06:00"})
        with patch.object(ka, "_now", return_value=ts):
            await ka.tick(self.db, "test-window")
        row = ka.get_account(self.db, account["id"])
        self.assertGreater(row["next_run_at"], ts)
        jobs = self.db.execute("SELECT * FROM emby_jobs WHERE account_id=?", (account["id"],)).fetchall()
        self.assertEqual(len(jobs), 0)

    async def test_save_config_reschedules_future_runs_into_window(self):
        account = account_row(self.db)
        now = int(datetime(2026, 12, 5, 9, 51).timestamp())
        future = int(datetime(2026, 12, 9, 21, 12).timestamp())
        inside = int(datetime(2026, 12, 6, 5, 13).timestamp())
        self.db.execute("UPDATE emby_accounts SET next_run_at=?, last_run_at=? WHERE id=?",
                        (future, now - 86400, account["id"]))
        self.db.commit()
        with patch.object(ka, "_now", return_value=now):
            ka.save_config(self.db, {"window_enabled": 1, "window_start": "01:00", "window_end": "06:00"})
        row = ka.get_account(self.db, account["id"])
        start = int(datetime(2026, 12, 10, 1, 0).timestamp())
        end = int(datetime(2026, 12, 10, 6, 0).timestamp())
        self.assertGreater(row["next_run_at"], start)
        self.assertLess(row["next_run_at"], end)

        self.db.execute("UPDATE emby_accounts SET next_run_at=? WHERE id=?", (inside, account["id"]))
        self.db.commit()
        with patch.object(ka, "_now", return_value=now):
            ka.save_config(self.db, {"window_enabled": 1, "window_start": "01:00", "window_end": "06:00"})
        row = ka.get_account(self.db, account["id"])
        self.assertEqual(row["next_run_at"], inside)

    async def test_start_aligned_future_runs_are_spread_inside_window(self):
        account = account_row(self.db)
        now = int(datetime(2026, 12, 5, 21, 15).timestamp())
        start = int(datetime(2026, 12, 6, 1, 0).timestamp())
        self.db.execute("UPDATE emby_accounts SET next_run_at=?, last_run_at=? WHERE id=?",
                        (start, now - 86400, account["id"]))
        self.db.commit()
        with patch.object(ka, "_now", return_value=now):
            ka.save_config(self.db, {"window_enabled": 1, "window_start": "01:00", "window_end": "06:00"})
        row = ka.get_account(self.db, account["id"])
        self.assertNotEqual(row["next_run_at"], start)
        self.assertGreater(row["next_run_at"], start)
        self.assertLess(row["next_run_at"], int(datetime(2026, 12, 6, 6, 0).timestamp()))

    async def test_tick_reschedules_future_runs_outside_window(self):
        account = account_row(self.db)
        now = int(datetime(2026, 12, 5, 9, 51).timestamp())
        future = int(datetime(2026, 12, 5, 15, 57).timestamp())
        with patch.object(ka, "_now", return_value=now):
            ka.save_config(self.db, {"window_enabled": 1, "window_start": "01:00", "window_end": "06:00"})
            # 写入测试排期放在 save_config 之后，让被测的 tick 负责重排。
            self.db.execute("UPDATE emby_accounts SET next_run_at=?, last_run_at=? WHERE id=?",
                            (future, now - 86400, account["id"]))
            self.db.commit()
            await ka.tick(self.db, "test-window-future")
        row = ka.get_account(self.db, account["id"])
        start = int(datetime(2026, 12, 6, 1, 0).timestamp())
        self.assertGreater(row["next_run_at"], start)
        self.assertLess(row["next_run_at"], int(datetime(2026, 12, 6, 6, 0).timestamp()))
        jobs = self.db.execute("SELECT * FROM emby_jobs WHERE account_id=?", (account["id"],)).fetchall()
        self.assertEqual(len(jobs), 0)

    async def test_retry_schedule_ignores_window_reorder(self):
        account = account_row(self.db)
        now = int(datetime(2026, 12, 5, 7, 0).timestamp())
        retry_at = int(datetime(2026, 12, 5, 11, 0).timestamp())
        self.db.execute("UPDATE emby_accounts SET next_run_at=?, retry_at=?, last_result='fail' "
                        "WHERE id=?", (retry_at, retry_at, account["id"]))
        self.db.commit()
        with patch.object(ka, "_now", return_value=now):
            ka.save_config(self.db, {"window_enabled": 1, "window_start": "01:00", "window_end": "06:00"})
        row = ka.get_account(self.db, account["id"])
        self.assertEqual(row["next_run_at"], retry_at)
        self.assertEqual(row["retry_at"], retry_at)

    async def test_due_retry_runs_outside_window(self):
        account = account_row(self.db)
        now = int(datetime(2026, 12, 5, 11, 0).timestamp())
        retry_at = now
        self.db.execute("UPDATE emby_accounts SET next_run_at=?, retry_at=?, last_result='fail' "
                        "WHERE id=?", (retry_at, retry_at, account["id"]))
        self.db.commit()
        ka.save_config(self.db, {"window_enabled": 1, "window_start": "01:00", "window_end": "06:00"})
        with patch.object(ka, "_now", return_value=now), \
                patch.object(ka, "_run_job", AsyncMock()):
            await ka.tick(self.db, "test-retry-outside")
        job = self.db.execute("SELECT * FROM emby_jobs WHERE account_id=?",
                              (account["id"],)).fetchone()
        self.assertIsNotNone(job)
        self.assertEqual(job["status"], "running")

    async def test_advance_outside_window_keeps_watched_auto_job_waiting(self):
        account = account_row(self.db)
        ts = int(datetime(2026, 12, 4, 7, 0).timestamp())
        self.db.execute("UPDATE emby_accounts SET last_run_at=? WHERE id=?",
                        (ts - 86400, account["id"]))
        self.db.commit()
        ka.enqueue(self.db, account["id"], "auto")
        ka.save_config(self.db, {"window_enabled": 1, "window_start": "01:00", "window_end": "06:00"})
        with patch.object(ka, "_now", return_value=ts):
            await ka.advance(self.db, "test-window-advance")
        row = self.db.execute("SELECT status FROM emby_jobs WHERE account_id=?",
                              (account["id"],)).fetchone()
        self.assertEqual(row["status"], "waiting")

    async def test_advance_outside_window_starts_first_run_auto_job(self):
        account = account_row(self.db)
        ka.enqueue(self.db, account["id"], "auto")
        ka.save_config(self.db, {"window_enabled": 1, "window_start": "01:00", "window_end": "06:00"})
        ts = int(datetime(2026, 12, 4, 7, 0).timestamp())
        with patch.object(ka, "_now", return_value=ts), \
                patch.object(ka, "_run_job", AsyncMock()):
            await ka.advance(self.db, "test-window-first-run")
        row = self.db.execute("SELECT status FROM emby_jobs WHERE account_id=?",
                              (account["id"],)).fetchone()
        self.assertEqual(row["status"], "running")

    async def test_new_account_first_run_ignores_window(self):
        account = account_row(self.db)
        ts = int(datetime(2026, 12, 4, 7, 0).timestamp())
        ka.save_config(self.db, {"window_enabled": 1, "window_start": "01:00", "window_end": "06:00"})
        self.db.execute("UPDATE emby_accounts SET next_run_at=? WHERE id=?", (ts - 1, account["id"]))
        self.db.commit()
        with patch.object(ka, "_now", return_value=ts), \
                patch.object(ka, "_run_job", AsyncMock()):
            await ka.tick(self.db, "test-first-run-outside")
        job = self.db.execute("SELECT status FROM emby_jobs WHERE account_id=?",
                              (account["id"],)).fetchone()
        self.assertIsNotNone(job)
        self.assertEqual(job["status"], "running")

    def test_new_account_first_watch_is_scheduled_within_three_minutes(self):
        now = int(datetime(2026, 12, 5, 9, 51).timestamp())
        with patch.object(ka, "_now", return_value=now):
            account = account_row(self.db)
        self.assertGreaterEqual(account["next_run_at"], now)
        self.assertLessEqual(account["next_run_at"], now + ka.FIRST_RUN_SPREAD_SEC)
        with patch.object(ka, "_now", return_value=now):
            disabled = account_row(self.db, name="停用任务", enabled=0)
        self.assertEqual(disabled["next_run_at"], 0)

    def test_never_run_future_schedule_is_promoted_within_three_minutes(self):
        account = account_row(self.db)
        now = int(datetime(2026, 12, 5, 9, 51).timestamp())
        future = now + 86400
        self.db.execute("UPDATE emby_accounts SET next_run_at=? WHERE id=?", (future, account["id"]))
        self.db.commit()
        with patch.object(ka, "_now", return_value=now):
            changed = ka.reschedule_outside_window(
                self.db, {"window_enabled": 1, "window_start": "01:00", "window_end": "06:00"})
        row = ka.get_account(self.db, account["id"])
        self.assertGreaterEqual(changed, 1)
        self.assertGreaterEqual(row["next_run_at"], now)
        self.assertLessEqual(row["next_run_at"], now + ka.FIRST_RUN_SPREAD_SEC)

    def test_quota_full_never_run_account_is_not_promoted(self):
        account = account_row(self.db)
        now = int(datetime(2026, 12, 5, 9, 51).timestamp())
        future = now + 86400
        self.db.execute("UPDATE emby_accounts SET next_run_at=?, last_result='quota' WHERE id=?",
                        (future, account["id"]))
        self.db.commit()
        with patch.object(ka, "_now", return_value=now):
            changed = ka.reschedule_outside_window(
                self.db, {"window_enabled": 1, "window_start": "01:00", "window_end": "06:00"})
        row = ka.get_account(self.db, account["id"])
        self.assertEqual(changed, 0)
        self.assertEqual(row["next_run_at"], future)


class PlaybackInfoTests(unittest.IsolatedAsyncioTestCase):
    async def test_returns_all_sources_in_order(self):
        data = {"PlaySessionId": "ps-1", "MediaSources": [
            {"Id": "ms1", "Name": "1080p", "Size": 900,
             "MediaStreams": [{"Type": "Video", "BitRate": 8000000}]},
            {"Id": "ms2", "Name": "720p", "Size": 400,
             "MediaStreams": [{"Type": "Video", "BitRate": 4000000}]},
        ]}
        with patch.object(ka, "_json_call", AsyncMock(return_value={"data": data})):
            info = await ka._playback_info(None, "https://emby.example.com", {}, "tok",
                                           "u1", "i1", {"device_id": "d"})
        self.assertEqual([s["media_source_id"] for s in info["sources"]], ["ms1", "ms2"])
        self.assertEqual([s["name"] for s in info["sources"]], ["1080p", "720p"])
        self.assertEqual(info["sources"][1]["bitrate"], 4000000)
        self.assertEqual(info["media_source_id"], "ms1")
        self.assertEqual(info["bitrate"], 8000000)


class PlaybackContractTests(unittest.IsolatedAsyncioTestCase):
    async def test_playback_info_declares_device_profile_and_stream_indexes(self):
        data = {
            "PlaySessionId": "ps-7",
            "MediaSources": [{
                "Id": "ms7", "Name": "1080p", "Container": "mkv", "Size": 12345,
                "MediaStreams": [
                    {"Type": "Video", "BitRate": 8000000, "Index": 0},
                    {"Type": "Audio", "Index": 1, "IsDefault": True},
                    {"Type": "Subtitle", "Index": 3, "IsDefault": True},
                    {"Type": "Audio", "Index": 2},
                ],
            }],
        }
        fake = AsyncMock(return_value={"data": data})
        with patch.object(ka, "_json_call", fake):
            info = await ka._playback_info(
                None, "https://emby.example.com", {"X": "1"}, "tok", "u1", "i1",
                {"device_id": "dev", "client": "SenPlayer"})
        self.assertEqual(info["play_session_id"], "ps-7")
        self.assertEqual(info["audio_stream_index"], 1)
        self.assertEqual(info["subtitle_stream_index"], 3)
        self.assertTrue(info["supports_direct_play"] is False)
        payload = fake.await_args.args[4]
        self.assertIn("DeviceProfile", payload)
        self.assertTrue(payload["EnableDirectPlay"])
        self.assertTrue(payload["EnableDirectStream"])
        self.assertTrue(payload["EnableTranscoding"])
        self.assertFalse(payload["IsPlayback"])
        query = fake.await_args.args[2]
        self.assertIn("IsPlayback=false", query)
        self.assertNotIn("DeviceId=", query)
        self.assertNotIn("api_key=", query)
        self.assertNotIn("X-Emby-Token=", query)
        self.assertNotIn("reqformat=", query)

    async def test_playback_info_get_fallback_uses_same_minimal_query(self):
        urls = []

        async def fake(_client, method, url, _headers, _payload=None):
            urls.append((method, url))
            if method == "POST":
                return {"data": None}
            return {"data": {"PlaySessionId": "ps-8", "MediaSources": [{"Id": "ms8"}]}}

        with patch.object(ka, "_json_call", fake):
            info = await ka._playback_info(
                None, "https://emby.example.com", {"X": "1"}, "tok", "u1", "i1",
                {"device_id": "dev", "client": "SenPlayer"})
        self.assertEqual(info["play_session_id"], "ps-8")
        self.assertEqual([m for m, _ in urls], ["POST", "GET"])
        get_url = urls[1][1]
        self.assertIn("IsPlayback=false", get_url)
        self.assertIn("AutoOpenLiveStream=false", get_url)
        self.assertIn("UserId=u1", get_url)
        self.assertNotIn("DeviceId=", get_url)
        self.assertNotIn("api_key=", get_url)
        self.assertNotIn("X-Emby-Token=", get_url)
        self.assertNotIn("reqformat=", get_url)

    async def test_session_body_carries_player_fields(self):
        state = {
            "item_id": "i1", "media_source_id": "ms1", "play_session_id": "ps1",
            "play_method": "DirectPlay", "start_ticks": 1230000000,
            "audio_stream_index": 1, "subtitle_stream_index": -1,
        }
        body = ka._session_body(state, "u1", {"device_id": "dev", "client": "SenPlayer",
                                             "version": "6.4.1"}, 4560000000)
        self.assertEqual(body["PlayMethod"], "DirectPlay")
        self.assertEqual(body["AudioStreamIndex"], 1)
        self.assertEqual(body["SubtitleStreamIndex"], -1)
        self.assertEqual(body["PlaybackStartTimeTicks"], 1230000000)
        self.assertEqual(body["VolumeLevel"], 100)
        self.assertFalse(body["IsMuted"])

    async def test_capabilities_report_has_media_types_and_commands(self):
        fake = AsyncMock(return_value={"status": 204, "data": None})
        with patch.object(ka, "_json_call", fake):
            ok = await ka._report_capabilities(None, "https://emby.example.com",
                                               {"X": "1"}, "tok")
        self.assertTrue(ok)
        body = fake.await_args.args[4]
        self.assertEqual(body["PlayableMediaTypes"], ["Audio", "Video"])
        self.assertIn("Play", body["SupportedCommands"])
        self.assertIn("SetSubtitleStreamIndex", body["SupportedCommands"])
        self.assertTrue(body["SupportsPersistentIdentifier"])

    async def test_capabilities_failure_does_not_raise(self):
        fake = AsyncMock(side_effect=RuntimeError("boom"))
        with patch.object(ka, "_json_call", fake):
            ok = await ka._report_capabilities(None, "https://emby.example.com",
                                               {"X": "1"}, "tok")
        self.assertFalse(ok)


class StreamPacingTests(unittest.TestCase):
    def test_rate_uses_bitrate_then_file_size(self):
        self.assertEqual(ka.stream_rate_bytes(1000, 8000000, 100), 1000000.0)
        self.assertEqual(ka.stream_rate_bytes(1000, 0, 100), 10.0)
        self.assertEqual(ka.stream_rate_bytes(0, 0, 100), 0.0)

    def test_next_bytes_keeps_only_readahead_buffer(self):
        rate = 1000.0  # 1KB/s
        # 播放到 100s，缓冲 25s，目标 125KB；已读 120KB，只补 5KB
        self.assertEqual(ka.next_stream_bytes(100 * 10000000, 120000, rate, 10 ** 9), 5000)
        # 已读超过目标时不补流
        self.assertEqual(ka.next_stream_bytes(0, 120000, rate, 10 ** 9), 0)
        # 没有码率时退回分段，但不超过剩余上限
        self.assertEqual(ka.next_stream_bytes(0, 0, 0, 1024), 1024)
        # 到达总上限后不再补
        self.assertEqual(ka.next_stream_bytes(999 * 10000000, 1024, rate, 1024), 0)


class SearchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = make_db()
        self.fake = FakeEmby()

    async def test_search_items_uses_media_search_and_account_headers(self):
        account = account_row(self.db)
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory):
            data = await ka.search_items(self.db, account, "指定")
        self.assertEqual(data["query"], "指定")
        self.assertEqual(len(data["items"]), 1)
        item = data["items"][0]
        self.assertEqual(item["id"], "i2")
        self.assertEqual(item["display_name"], "指定电影")
        self.assertEqual(item["runtime_sec"], 45 * 60)
        req = [x for x in self.fake.requests if x[1] == "/emby/Users/u1/Items"][0]
        self.assertIn("SearchTerm=%E6%8C%87%E5%AE%9A", req[2])
        self.assertIn("IncludeItemTypes=Movie%2CEpisode", req[2])
        self.assertIn("Recursive=true", req[2])
        headers = [h for h, x in zip(self.fake.request_headers, self.fake.requests)
                   if x[1] == "/emby/Users/u1/Items"][0]
        self.assertEqual(headers["user-agent"], "SenPlayer/6.4.1")
        self.assertIn('Client="SenPlayer"', headers["x-emby-authorization"])
        self.assertNotIn("x-emby-client", headers)
        self.assertIn("x-emby-token", headers)

    async def test_episode_name_is_deduped_and_has_group_key(self):
        self.fake = FakeEmby(search_items=[
            {"Id": "e2", "Name": "斗破苍穹 S02E01", "Type": "Episode",
             "SeriesId": "s2", "SeriesName": "斗破苍穹",
             "ParentIndexNumber": 2, "IndexNumber": 1,
             "RunTimeTicks": 15 * 60 * 10000000, "ProductionYear": 2024,
             "UserData": {"Played": False}},
        ])
        account = account_row(self.db)
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory):
            data = await ka.search_items(self.db, account, "斗破苍穹")
        item = data["items"][0]
        self.assertEqual(item["display_name"], "斗破苍穹 S02E01 · 第 1 集")
        self.assertEqual(item["series_id"], "s2")
        self.assertEqual(item["episode_code"], "S02E01")
        self.assertEqual(item["episode_title"], "第 1 集")
        self.assertNotIn("· 斗破苍穹 S02E01", item["display_name"])

    async def test_series_name_expands_first_episodes(self):
        self.fake = FakeEmby(search_items=[], series_items=[
            {"Id": "s1", "Name": "示例长剧", "Type": "Series"},
            {"Id": "e1", "Name": "第一集", "Type": "Episode", "SeriesId": "s1",
             "SeriesName": "示例长剧", "ParentIndexNumber": 1, "IndexNumber": 1,
             "RunTimeTicks": 40 * 60 * 10000000, "ProductionYear": 2025,
             "UserData": {"Played": False}},
        ])
        account = account_row(self.db)
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory):
            data = await ka.search_items(self.db, account, "示例长剧")
        self.assertEqual([x["id"] for x in data["items"]], ["e1"])
        self.assertEqual(data["items"][0]["display_name"], "示例长剧 S01E01 · 第一集")
        self.assertTrue(any("ParentId=s1" in q for _, p, q in self.fake.requests
                            if p == "/emby/Users/u1/Items"))
        self.assertEqual(data["series_meta"]["s1"]["episode_count"], 1)
        self.assertTrue(data["series_meta"]["s1"]["poster"].startswith("data:image/jpeg;base64,"))

    async def test_series_episodes_are_not_truncated_to_search_limit(self):
        episodes = [{
            "Id": "e%d" % n, "Name": "第%d集" % n, "Type": "Episode",
            "SeriesId": "s1", "SeriesName": "示例长剧",
            "ParentIndexNumber": 1, "IndexNumber": n,
            "RunTimeTicks": 24 * 60 * 10000000, "ProductionYear": 2025,
            "UserData": {"Played": False},
        } for n in range(1, 621)]
        self.fake = FakeEmby(search_items=[], series_items=[
            {"Id": "s1", "Name": "示例长剧", "Type": "Series"}] + episodes)
        account = account_row(self.db)
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory):
            data = await ka.search_items(self.db, account, "示例长剧", limit=100)
        self.assertEqual(len(data["items"]), 620)
        self.assertEqual(data["items"][0]["id"], "e1")
        self.assertEqual(data["items"][-1]["id"], "e620")
        self.assertEqual(data["series_meta"]["s1"]["episode_count"], 620)
        series_queries = [q for _, p, q in self.fake.requests if p == "/emby/Users/u1/Items"]
        self.assertTrue(any("Limit=24" in q for q in series_queries))
        self.assertTrue(any("StartIndex=24" in q for q in series_queries))

    async def test_movie_versions_come_from_media_sources(self):
        self.fake = FakeEmby(search_items=[{
            "Id": "m1", "Name": "斗破苍穹剧场版", "Type": "Movie",
            "ProductionYear": 2026, "RunTimeTicks": 2 * 3600 * 10000000,
            "ProviderIds": {"Tmdb": "42"},
            "MediaSources": [
                {"Id": "ms4k", "Name": "4K", "Size": 10 * 1024 ** 3,
                 "Container": "mkv", "Bitrate": 50000000,
                 "MediaStreams": [{"Type": "Video", "Height": 2160, "Width": 3840,
                                   "BitRate": 50000000, "Codec": "hevc",
                                   "VideoRange": "HDR10"}]},
            ],
            "AlternateMediaSources": [
                {"Id": "ms1080", "Name": "1080p", "Size": 5 * 1024 ** 3,
                 "Container": "mp4", "Bitrate": 8000000,
                 "MediaStreams": [{"Type": "Video", "Height": 1080, "Width": 1920,
                                   "BitRate": 8000000, "Codec": "h264",
                                   "VideoRange": "SDR"}]},
            ],
        }])
        account = account_row(self.db)
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory):
            data = await ka.search_items(self.db, account, "斗破苍穹")
        item = data["items"][0]
        self.assertEqual(item["movie_key"], "tmdb:42")
        self.assertEqual(len(item["versions"]), 2)
        self.assertEqual(item["versions"][0]["quality"], "4K HDR")
        self.assertEqual(item["versions"][0]["size"], 10 * 1024 ** 3)
        self.assertEqual(item["versions"][0]["media_source_id"], "ms4k")
        self.assertEqual(item["versions"][1]["quality"], "1080p")

    async def test_episode_versions_come_from_media_sources(self):
        self.fake = FakeEmby(search_items=[{
            "Id": "e9", "Name": "斗破苍穹 S02E01", "Type": "Episode",
            "SeriesId": "s2", "SeriesName": "斗破苍穹",
            "ParentIndexNumber": 2, "IndexNumber": 1,
            "RunTimeTicks": 15 * 60 * 10000000, "ProductionYear": 2024,
            "MediaSources": [
                {"Id": "ems4k", "Name": "4K", "Size": 3 * 1024 ** 3,
                 "Container": "mkv", "Bitrate": 20000000,
                 "MediaStreams": [{"Type": "Video", "Height": 2160, "Width": 3840,
                                   "BitRate": 20000000, "Codec": "hevc",
                                   "VideoRange": "HDR10"}]},
            ],
            "AlternateMediaSources": [
                {"Id": "ems1080", "Name": "1080p", "Size": 900 * 1024 ** 2,
                 "Container": "mp4", "Bitrate": 4000000,
                 "MediaStreams": [{"Type": "Video", "Height": 1080, "Width": 1920,
                                   "BitRate": 4000000, "Codec": "h264",
                                   "VideoRange": "SDR"}]},
            ],
        }])
        account = account_row(self.db)
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory):
            data = await ka.search_items(self.db, account, "斗破苍穹")
        item = data["items"][0]
        self.assertEqual(item["series_id"], "s2")
        self.assertEqual(len(item["versions"]), 2)
        self.assertEqual(item["versions"][0]["media_source_id"], "ems4k")
        self.assertEqual(item["versions"][0]["quality"], "4K HDR")
        self.assertEqual(item["versions"][1]["media_source_id"], "ems1080")
        self.assertEqual(item["versions"][1]["quality"], "1080p")

    async def test_strm_only_movie_is_skipped(self):
        self.fake = FakeEmby(search_items=[{
            "Id": "m9", "Name": "STRM 电影", "Type": "Movie",
            "ProviderIds": {"Tmdb": "99"},
            "MediaSources": [{"Id": "strm1", "Name": "STRM 电影 (2026) STRM",
                              "Container": "strm"}],
        }, {
            "Id": "m8", "Name": "可播放电影", "Type": "Movie",
            "ProviderIds": {"Tmdb": "98"},
            "MediaSources": [{"Id": "real1", "Name": "1080p", "Container": "mp4",
                              "Size": 5 * 1024 ** 3,
                              "MediaStreams": [{"Type": "Video", "Height": 1080,
                                                "Width": 1920, "Codec": "h264"}]}],
        }])
        account = account_row(self.db)
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory):
            data = await ka.search_items(self.db, account, "电影")
        self.assertEqual([item["id"] for item in data["items"]], ["m8"])

    async def test_strm_source_is_skipped_but_real_source_kept(self):
        self.fake = FakeEmby(search_items=[{
            "Id": "m7", "Name": "混合电影", "Type": "Movie",
            "ProviderIds": {"Tmdb": "77"},
            "MediaSources": [
                {"Id": "strm1", "Name": "STRM", "Container": "strm"},
                {"Id": "real1080", "Name": "1080p", "Container": "mp4",
                 "Size": 5 * 1024 ** 3,
                 "MediaStreams": [{"Type": "Video", "Height": 1080,
                                   "Width": 1920, "Codec": "h264"}]},
            ],
        }])
        account = account_row(self.db)
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory):
            data = await ka.search_items(self.db, account, "混合电影")
        item = data["items"][0]
        self.assertEqual(len(item["versions"]), 1)
        self.assertEqual(item["versions"][0]["media_source_id"], "real1080")
        self.assertEqual(item["versions"][0]["quality"], "1080p")

    async def test_empty_search_term_is_rejected(self):
        account = account_row(self.db)
        with self.assertRaises(ValueError):
            await ka.search_items(self.db, account, "  ")


class RunTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = make_db()
        self.fake = FakeEmby()

    async def _run(self, account, **kwargs):
        kwargs.setdefault("probe", False)
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory), \
             patch.object(ka, "HEARTBEAT_SEC", 0.01), \
             patch.object(ka, "STOP_DISCONNECT_DELAY_SEC", 0), \
             patch.object(ka, "CLEAN_DELAY_SEC", 0), \
             patch.object(ka, "SEGMENT_MB", 1), \
             patch.object(ka, "STALL_RANGE", (0, 0)):
            return await ka.run_keepalive(self.db, account, key="test", **kwargs)

    async def test_playback_does_not_send_capabilities(self):
        account = account_row(self.db, duration_mode="range", dur_min_sec=60, dur_max_sec=60)
        result = await self._run(account)
        self.assertTrue(result["ok"], result)
        self.assertFalse(any(path == "/emby/Sessions/Capabilities/Full"
                             for _method, path, _query in self.fake.requests),
                         self.fake.requests)

    async def test_dropped_heartbeat_does_not_shrink_playback_duration(self):
        account = account_row(self.db, duration_mode="range", dur_min_sec=60, dur_max_sec=60)
        with patch.object(ka, "should_drop_heartbeat", side_effect=lambda index, total: index == 2):
            result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        self.assertEqual(result["play_sec"], 60)
        progress = [p for _m, p, _q in self.fake.requests
                    if p == "/emby/Sessions/Playing/Progress"]
        self.assertEqual(len(progress), 5, progress)

    async def test_stopped_is_sent_before_stream_disconnect(self):
        account = account_row(self.db, duration_mode="range", dur_min_sec=60, dur_max_sec=60)
        seen = []
        original = ka._LiveStream.stop

        async def tracked(stream):
            seen.append(any(path == "/emby/Sessions/Playing/Stopped"
                            for _method, path, _query in self.fake.requests))
            await original(stream)

        with patch.object(ka._LiveStream, "stop", tracked):
            result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        self.assertTrue(seen)
        self.assertTrue(seen[-1], seen)

    async def test_target_media_source_is_preferred(self):
        self.fake = FakeEmby(
            items=[{"Id": "i2", "Name": "指定电影", "RunTimeTicks": 45 * 60 * 10000000}],
            media_sources=[
                {"Id": "ms1", "Name": "1080p", "Size": self.fake.size,
                 "MediaStreams": [{"Type": "Video", "BitRate": self.fake.bitrate}]},
                {"Id": "ms2", "Name": "4K", "Size": self.fake.size,
                 "MediaStreams": [{"Type": "Video", "BitRate": self.fake.bitrate}]},
            ])
        account = account_row(self.db)
        result = await self._run(account, target_item={
            "id": "i2", "name": "指定电影", "media_source_id": "ms2"})
        self.assertTrue(result["ok"], result)
        playback = [json.loads(body) for path, body in self.fake.bodies
                    if path.endswith("/PlaybackInfo")]
        self.assertTrue(any(body.get("MediaSourceId") == "ms2" for body in playback), playback)
        stream_queries = [q for m, p, q in self.fake.requests
                          if "/original." in p or p.endswith("/stream")]
        self.assertTrue(any("MediaSourceId=ms2" in q for q in stream_queries), stream_queries)

    async def test_forced_item_ignores_quota_already_met(self):
        account = account_row(self.db, duration_mode="quota", quota_days=7,
                              quota_minutes=20, stream_cap_mb=1024)
        self.db.execute("INSERT INTO emby_runs(account_id,ok,msg,item,play_sec,bytes,steps_json,finished_at) "
                        "VALUES(?,?,?,?,?,?,?,?)",
                        (account["id"], 1, "ok", "片", 20 * 60, 0, "[]", int(time.time()) - 3600))
        self.db.commit()
        account = ka.get_account(self.db, account["id"])
        result = await self._run(account, target_item={"id": "i2", "name": "指定电影"})
        self.assertTrue(result["ok"], result["msg"])
        self.assertGreater(result["play_sec"], 0)
        self.assertNotIn("已达标", [x["name"] for x in result["steps"]])
        self.assertIn("指定影片：指定电影", [x["detail"] for x in result["steps"]])

    async def test_forced_item_watches_selected_title_without_switching(self):
        account = account_row(self.db, duration_mode="range", dur_min_sec=60,
                              dur_max_sec=60, stream_cap_mb=1024)
        result = await self._run(account, target_item={"id": "i2", "name": "指定电影"})
        self.assertTrue(result["ok"], result["msg"])
        self.assertEqual(result["item"], "指定电影")
        self.assertIn("指定影片：指定电影", [x["detail"] for x in result["steps"]])
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertIn("/emby/Users/u1/Items/i2", paths)
        self.assertIn("/emby/Items/i2/PlaybackInfo", paths)
        self.assertTrue(any("/videos/i2/original." in p for p in paths))
        self.assertNotIn("继续看下一部", [x["name"] for x in result["steps"]])

    async def test_direct_play_uses_real_path_single_long_stream_and_token_headers(self):
        account = account_row(self.db)
        result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        paths = [p for _m, p, _q in self.fake.requests]
        stream_paths = [p for p in paths if "/original." in p or p.endswith("/stream")]
        self.assertTrue(stream_paths, paths)
        self.assertEqual(len(stream_paths), 1, stream_paths)
        self.assertTrue(stream_paths[0].startswith("/emby/videos/i1/original."), stream_paths)
        self.assertFalse(any("/Videos/" in p for p in stream_paths), stream_paths)

        stream_queries = [q for _m, p, q in self.fake.requests
                          if "/original." in p or p.endswith("/stream")]
        self.assertTrue(stream_queries)
        self.assertIn("PlaySessionId=ps-1", stream_queries[0])
        self.assertIn("DeviceId=", stream_queries[0])
        self.assertIn("X-Emby-Token=tok-new", stream_queries[0])
        self.assertNotIn("Static=", stream_queries[0])

        stream_headers = [h for h, (_m, p, _q) in zip(self.fake.request_headers, self.fake.requests)
                          if "/original." in p]
        self.assertTrue(stream_headers)
        self.assertNotIn("range", stream_headers[0])
        self.assertEqual(stream_headers[0].get("icy-metadata"), "1")
        self.assertNotIn("accept-language", stream_headers[0])
        self.assertEqual(stream_headers[0].get("x-emby-token"), "tok-new")
        self.assertIn('Token="tok-new"', stream_headers[0]["x-emby-authorization"])
        self.assertIn('UserId="u1"', stream_headers[0]["x-emby-authorization"])
        self.assertNotIn('Emby UserId="u1"', stream_headers[0]["x-emby-authorization"])

        start_queries = [q for m, p, q in self.fake.requests
                         if m == "POST" and p == "/emby/Sessions/Playing"]
        self.assertTrue(start_queries)
        for part in ("StartIndex=0", "Limit=30", "Fields=BasicSyncInfo", "Recursive=true",
                     "EnableImageTypes=Primary"):
            self.assertIn(part, start_queries[0])
        progress_queries = [q for m, p, q in self.fake.requests
                            if m == "POST" and p == "/emby/Sessions/Playing/Progress"]
        self.assertTrue(progress_queries)
        self.assertIn("StartIndex=0", progress_queries[0])
        stopped_queries = [q for m, p, q in self.fake.requests
                           if m == "POST" and p == "/emby/Sessions/Playing/Stopped"]
        self.assertTrue(stopped_queries)
        self.assertIn("StartIndex=0", stopped_queries[0])
        for query in (start_queries[0], progress_queries[0], stopped_queries[0]):
            self.assertNotIn("X-Emby-Token=", query)
            self.assertNotIn("api_key=", query)

        playing = [json.loads(body) for path, body in self.fake.bodies
                   if path == "/emby/Sessions/Playing"]
        self.assertTrue(playing)
        self.assertEqual(playing[0]["PlayMethod"], "DirectPlay")

    async def test_hills_session_queries_carry_full_auth_query(self):
        account = account_row(self.db, template_key="hills", device="PD2217",
                              duration_mode="range", dur_min_sec=10, dur_max_sec=10)
        result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        queries = [q for m, p, q in self.fake.requests
                   if m == "POST" and p in ("/emby/Sessions/Playing",
                                            "/emby/Sessions/Playing/Progress",
                                            "/emby/Sessions/Playing/Stopped")]
        self.assertTrue(queries)
        for query in queries:
            self.assertIn("reqformat=json", query)
            self.assertIn("UserId=u1", query)
            self.assertIn("X-Emby-Client=Hills", query)
            self.assertIn("X-Emby-Device-Id=", query)
            self.assertIn("X-Emby-Token=tok-new", query)
            self.assertIn("X-Emby-Authorization=MediaBrowser", query)

    async def test_clients_without_session_query_send_no_query(self):
        account = account_row(self.db, template_key="yamby", device="vivo-V2217A",
                              duration_mode="range", dur_min_sec=10, dur_max_sec=10)
        result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        queries = [q for m, p, q in self.fake.requests
                   if m == "POST" and p in ("/emby/Sessions/Playing",
                                            "/emby/Sessions/Playing/Progress",
                                            "/emby/Sessions/Playing/Stopped")]
        self.assertTrue(queries)
        self.assertTrue(all(q == "" for q in queries), queries)

    async def test_happy_path_and_cleanup(self):
        account = account_row(self.db, ending_action="clean")
        result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        names = [s["name"] for s in result["steps"]]
        for expected in ("正在打开媒体库", "正在加载媒体库", "正在浏览详情页",
                         "正在获取播放地址", "视频加载中", "开始观看",
                         "本次观看结束", "正在退出播放", "已清除观看记录"):
            self.assertIn(expected, names)
        self.assertGreater(result["bytes"], 0)
        self.assertNotIn("非整片流量", result["msg"])
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertEqual(paths.count("/emby/Sessions/Playing"), 1)
        self.assertGreaterEqual(paths.count("/emby/Sessions/Playing/Progress"), 1)
        self.assertIn("/emby/Users/u1/Items/i1/UserData", paths)

    async def test_stream_short_of_minimum_is_not_a_success(self):
        self.fake = FakeEmby(content_bytes=64 * 1024)
        account = account_row(self.db, duration_mode="range", dur_min_sec=60, dur_max_sec=60)
        result = await self._run(account)
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["reason"], "stream_short")
        self.assertEqual(result["play_sec"], 0)
        end = [s for s in result["steps"] if s["name"] == "本次观看结束"][0]
        self.assertFalse(end["ok"])
        self.assertIn("最低要求", end["detail"])
        self.assertIn("心跳", end["detail"])

    async def test_zero_byte_stream_never_reports_success(self):
        self.fake = FakeEmby(content_bytes=0)
        account = account_row(self.db)
        result = await self._run(account)
        self.assertFalse(result["ok"], result)
        self.assertIn(result["reason"], ("not_playable", "no_data"))
        self.assertEqual(result["play_sec"], 0)
        self.assertEqual(result["bytes"], 0)

    async def test_strm_and_hls_sources_skip_minimum_stream_gate(self):
        """STRM / HLS 来源只有壳或播放列表，拉流量小也不该判失败（#27）。"""
        cases = [
            ({"Id": "ms1", "Name": "STRM 源", "Container": "strm", "Size": 0,
              "Path": "/media/movie.strm",
              "MediaStreams": [{"Type": "Video", "BitRate": 0}]}, "STRM"),
            ({"Id": "ms1", "Name": "HLS 源", "Container": "hls", "Size": 0,
              "Path": "https://cdn.example.com/live/index.m3u8",
              "IsInfiniteStream": True,
              "MediaStreams": [{"Type": "Video", "BitRate": 0}]}, "HLS"),
            ({"Id": "ms1", "Name": "1080p", "Container": "m3u8", "Size": 0,
              "Path": "/x/list.m3u8",
              "MediaStreams": [{"Type": "Video", "BitRate": 0}]}, "HLS"),
        ]
        for source, label in cases:
            self.fake = FakeEmby(media_sources=[source], content_bytes=64 * 1024,
                                 bitrate=0, size=0)
            account = account_row(self.db, duration_mode="range",
                                  dur_min_sec=60, dur_max_sec=60)
            result = await self._run(account)
            self.assertTrue(result["ok"], (label, result["msg"]))
            self.assertEqual(result["play_sec"], 60)
            self.assertGreater(result["bytes"], 0)
            end = [s for s in result["steps"] if s["name"] == "本次观看结束"][0]
            self.assertTrue(end["ok"])
            self.assertIn(label, end["detail"])
            self.assertIn("不按", end["detail"])
            expected = "STRM 壳源" if label == "STRM" else "HLS 分片源"
            self.assertIn(expected, result["msg"])
            self.assertIn("拉流只统计主连接（非整片流量）", result["msg"])

    async def test_unusual_source_note_reaches_card_history_and_notify(self):
        source = {"Id": "ms1", "Name": "HLS 源", "Container": "hls", "Size": 0,
                  "Path": "https://cdn.example.com/live/index.m3u8",
                  "IsInfiniteStream": True,
                  "MediaStreams": [{"Type": "Video", "BitRate": 0}]}
        self.fake = FakeEmby(media_sources=[source], content_bytes=64 * 1024,
                             bitrate=0, size=0)
        account = account_row(self.db, duration_mode="range",
                              dur_min_sec=60, dur_max_sec=60)
        result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        note = "HLS 分片源，拉流只统计主连接（非整片流量）"
        self.assertIn(note, result["msg"])
        sent = []
        def notify(kind, title, detail=""):
            sent.append((kind, title, detail))
        account = ka.get_account(self.db, account["id"])
        ka._finish(self.db, "test", account, 0, result, ka.get_config(self.db), notify)
        row = ka.get_account(self.db, account["id"])
        self.assertIn(note, row["last_detail"])
        run_msg = self.db.execute(
            "SELECT msg FROM emby_runs WHERE account_id=? ORDER BY id DESC LIMIT 1",
            (account["id"],)).fetchone()["msg"]
        self.assertIn(note, run_msg)
        self.assertEqual(len(sent), 1)
        self.assertIn(note, sent[0][2])
        self.assertEqual(ka.stream_kind_summary(["hls", "strm"]),
                         "含 HLS 分片源、STRM 壳源，拉流只统计主连接（非整片流量）")
        self.assertEqual(ka.stream_kind_summary([]), "")

    async def test_unknown_source_still_checks_minimum_stream(self):
        """识别不出来的来源维持原规则；零字节任何来源都不算成功。"""
        self.fake = FakeEmby(content_bytes=64 * 1024)
        account = account_row(self.db, duration_mode="range", dur_min_sec=60, dur_max_sec=60)
        result = await self._run(account)
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["reason"], "stream_short")
        # 心跳成功但一个字节都没读到：即使来源标成 HLS 也不能算成功
        self.fake = FakeEmby(content_bytes=0, media_sources=[{
            "Id": "ms1", "Name": "HLS 源", "Container": "hls", "Size": 0,
            "MediaStreams": [{"Type": "Video", "BitRate": 0}]}])
        result = await self._run(account)
        self.assertFalse(result["ok"], result)
        self.assertIn(result["reason"], ("not_playable", "no_data"))

    async def test_unusual_source_kind_detection(self):
        kind = ka.unusual_source_kind
        self.assertEqual(kind({"container": "strm"}), "strm")
        self.assertEqual(kind({"path": "/media/a.STRM"}), "strm")
        self.assertEqual(kind({"name": "剧集 strm"}), "")
        self.assertEqual(kind({"container": "hls"}), "hls")
        self.assertEqual(kind({"path": "/x/index.m3u8"}), "hls")
        self.assertEqual(kind({"name": "live.m3u"}), "hls")
        self.assertEqual(kind({"protocol": "HttpLiveStreaming"}), "hls")
        self.assertEqual(kind({"is_infinite_stream": True}), "hls")
        # 普通视频、只有大小缺失（Size=0）都不能当非常规来源
        self.assertEqual(kind({"container": "mkv", "path": "/media/a.mkv"}), "")
        self.assertEqual(kind({"name": "1080p", "size": 0}), "")
        self.assertEqual(kind({}), "")

    async def test_stream_threshold_respects_source_kind(self):
        ok = ka.stream_threshold_ok
        self.assertFalse(ok(64 * 1024, 1024 * 1024, ""))
        self.assertTrue(ok(2 * 1024 * 1024, 1024 * 1024, ""))
        self.assertTrue(ok(64 * 1024, 1024 * 1024, "hls"))
        self.assertTrue(ok(64 * 1024, 1024 * 1024, "strm"))
        self.assertFalse(ok(0, 1024 * 1024, "hls"))
        self.assertFalse(ok(0, 0, ""))

    async def test_minimum_stream_bytes_scales_with_plan(self):
        self.assertEqual(ka.minimum_stream_bytes(120, 8 * 1000 * 1000,
                                                 900 * 1024 * 1024), 10 * 1024 * 1024)
        self.assertEqual(ka.minimum_stream_bytes(10, 500 * 1000,
                                                 2 * 1024 * 1024), 1024 * 1024)
        self.assertEqual(ka.minimum_stream_bytes(60, 0, 0), 1024 * 1024)

    async def test_playing_accepts_any_successful_http_status(self):
        self.fake = FakeEmby(playing_status=202)
        account = account_row(self.db, duration_mode="range", dur_min_sec=60,
                              dur_max_sec=60, stream_cap_mb=1024)
        result = await self._run(account)
        self.assertTrue(result["ok"], result)
        started = next(step for step in result["steps"] if step["name"] == "开始观看")
        self.assertTrue(started["ok"])
        self.assertIn("HTTP 202", started["detail"])

    async def test_all_failed_heartbeats_report_established_session_and_http_status(self):
        for status in (401, 500):
            with self.subTest(status=status):
                self.fake = FakeEmby(progress_status=status)
                account = account_row(self.db, name="心跳失败-%s" % status,
                                      duration_mode="range", dur_min_sec=60,
                                      dur_max_sec=60, stream_cap_mb=1024)
                with patch.object(ka, "HEARTBEAT_SEC", 1):
                    result = await self._run(account)
                self.assertFalse(result["ok"])
                self.assertEqual(result["reason"], "heartbeat_failed")
                self.assertGreater(result["observed_sec"], 0)
                self.assertEqual(result["play_sec"], 0)
                self.assertIn("运行约 %ss" % result["observed_sec"], result["msg"])
                self.assertIn("播放会话已建立", result["msg"])
                self.assertIn("运行约", result["msg"])
                heartbeat = next(step for step in result["steps"] if step["name"] == "本次观看结束")
                self.assertIn("首次失败 HTTP %s" % status, heartbeat["detail"])

    async def test_expired_token_relogin(self):
        account = account_row(self.db)
        self.db.execute("UPDATE emby_accounts SET access_token='old-token', user_id='u1' WHERE id=?",
                        (account["id"],))
        self.db.commit()
        account = ka.get_account(self.db, account["id"])
        self.fake.cached_token_valid = False
        result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        names = [s["name"] for s in result["steps"]]
        self.assertIn("正在验证账号", names)
        self.assertIn("/emby/Users/AuthenticateByName", [p for _m, p, _q in self.fake.requests])

    async def test_cached_token_uses_auth_header_and_known_user_endpoint(self):
        account = account_row(self.db)
        self.db.execute("UPDATE emby_accounts SET access_token='old-token', user_id='u1' WHERE id=?",
                        (account["id"],))
        self.db.commit()
        account = ka.get_account(self.db, account["id"])
        result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertIn("/emby/Users/u1", paths)
        self.assertNotIn("/emby/Users/Me", paths)
        stream_headers = [h for h, (_m, p, _q) in zip(self.fake.request_headers, self.fake.requests)
                          if "/original." in p]
        self.assertTrue(stream_headers)
        self.assertEqual(stream_headers[0].get("x-emby-token"), "old-token")
        self.assertIn('Token="old-token"', stream_headers[0]["x-emby-authorization"])
        self.assertIn('UserId="u1"', stream_headers[0]["x-emby-authorization"])
        self.assertNotIn('Emby UserId="u1"', stream_headers[0]["x-emby-authorization"])

    async def test_watch_proxy_passed_to_httpx(self):
        account = account_row(self.db)
        ka.set_proxy_resolver(lambda _account: "socks5://127.0.0.1:1080")
        try:
            result = await self._run(account)
        finally:
            ka.set_proxy_resolver(None)
        self.assertTrue(result["ok"], result["msg"])
        self.assertEqual(self.fake.factory_kwargs.get("proxy"), "socks5://127.0.0.1:1080")
        self.assertIn("准备观看出口", [s["name"] for s in result["steps"]])

    async def test_invalid_watch_proxy_fails_before_network(self):
        account = account_row(self.db)
        def broken(_account):
            raise ValueError("观看保号出口节点已失效，请重新选择")
        ka.set_proxy_resolver(broken)
        try:
            result = await self._run(account)
        finally:
            ka.set_proxy_resolver(None)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "proxy")
        self.assertIn("出口节点已失效", result["msg"])
        self.assertEqual(self.fake.requests, [])

    async def test_not_playable_does_not_report_session(self):
        account = account_row(self.db)
        self.fake.stream_status = 404
        result = await self._run(account)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "not_playable")
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertNotIn("/emby/Sessions/Playing", paths)

    async def test_falls_back_to_next_media_source(self):
        account = account_row(self.db)
        self.fake.media_sources = [
            {"Id": "ms1", "Name": "1080p", "Size": 900 * 1024 * 1024,
             "MediaStreams": [{"Type": "Video", "BitRate": 8 * 1000 * 1000}]},
            {"Id": "ms2", "Name": "720p", "Size": 400 * 1024 * 1024,
             "MediaStreams": [{"Type": "Video", "BitRate": 4 * 1000 * 1000}]},
        ]
        self.fake.fail_sources = {"ms1"}
        result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        names = [s["name"] for s in result["steps"]]
        self.assertIn("切换媒体源", names)
        self.assertTrue(any("备用源" in s["detail"] for s in result["steps"]))
        playing = [json.loads(body) for path, body in self.fake.bodies
                   if path == "/emby/Sessions/Playing"]
        self.assertEqual(len(playing), 1)
        self.assertEqual(playing[0]["MediaSourceId"], "ms2")
        progress = [json.loads(body) for path, body in self.fake.bodies
                    if path == "/emby/Sessions/Playing/Progress"]
        self.assertTrue(progress)
        self.assertTrue(all(body["MediaSourceId"] == "ms2" for body in progress))

    async def test_uses_first_source_when_all_sources_play(self):
        account = account_row(self.db)
        self.fake.media_sources = [
            {"Id": "ms1", "Name": "1080p", "Size": 900 * 1024 * 1024,
             "MediaStreams": [{"Type": "Video", "BitRate": 8 * 1000 * 1000}]},
            {"Id": "ms2", "Name": "720p", "Size": 400 * 1024 * 1024,
             "MediaStreams": [{"Type": "Video", "BitRate": 4 * 1000 * 1000}]},
        ]
        result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        self.assertNotIn("切换媒体源", [s["name"] for s in result["steps"]])
        playing = [json.loads(body) for path, body in self.fake.bodies
                   if path == "/emby/Sessions/Playing"]
        self.assertEqual(playing[0]["MediaSourceId"], "ms1")

    async def test_all_media_sources_unplayable_does_not_report_session(self):
        account = account_row(self.db)
        self.fake.media_sources = [
            {"Id": "ms1", "Name": "1080p", "Size": 900 * 1024 * 1024},
            {"Id": "ms2", "Name": "720p", "Size": 400 * 1024 * 1024},
        ]
        self.fake.fail_sources = {"ms1", "ms2"}
        result = await self._run(account)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "not_playable")
        failed = [s for s in result["steps"] if s["name"] == "视频加载中"]
        self.assertTrue(failed and "所有媒体源" in failed[-1]["detail"])
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertNotIn("/emby/Sessions/Playing", paths)
        self.assertEqual([s["name"] for s in result["steps"]].count("切换媒体源"), 1)

    async def test_mark_uses_official_played_items_endpoint(self):
        account = account_row(self.db, ending_action="mark")
        result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertIn("/emby/Users/u1/PlayedItems/i1", paths)
        self.assertNotIn("/emby/Users/u1/Items/i1/UserData", paths)
        self.assertIn("已标记看完", [s["name"] for s in result["steps"]])
        mark_headers = [h for h, (_m, p, _q) in zip(self.fake.request_headers, self.fake.requests)
                        if p == "/emby/Users/u1/PlayedItems/i1"]
        self.assertTrue(mark_headers)
        self.assertEqual(mark_headers[-1]["user-agent"], "SenPlayer/6.4.1")
        self.assertIn('Client="SenPlayer"', mark_headers[-1]["x-emby-authorization"])
        self.assertNotIn("x-emby-client", mark_headers[-1])

    async def test_keep_leaves_userdata_untouched(self):
        account = account_row(self.db, ending_action="keep")
        result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertNotIn("/emby/Users/u1/PlayingItems/i1/UserData", paths)
        self.assertNotIn("/emby/Users/u1/Items/i1/UserData", paths)
        self.assertNotIn("/emby/Users/u1/PlayedItems/i1", paths)
        self.assertIn("保留观看进度", [s["name"] for s in result["steps"]])

    async def test_disabled_options_are_skipped(self):
        account = account_row(self.db, weak_net_mode="off", seek_mode="off",
                              ending_action="keep")
        result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        names = [s["name"] for s in result["steps"]]
        self.assertNotIn("起播缓冲中，网络有点慢", names)
        self.assertNotIn("拖动进度条", " ".join(names))
        self.assertNotIn("网络卡顿", names)

    async def test_clean_disabled_skips_userdata(self):
        account = account_row(self.db, clean_userdata=0)
        result = await self._run(account)
        self.assertTrue(result["ok"], result["msg"])
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertNotIn("/emby/Users/u1/Items/i1/UserData", paths)

    async def test_probe_mode_checks_only(self):
        account = account_row(self.db, mode="probe")
        result = await self._run(account)
        self.assertTrue(result["ok"])
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertNotIn("/emby/Sessions/Playing", paths)

    async def test_startup_recover_stops_leftover_session(self):
        account = account_row(self.db)
        self.db.execute("INSERT INTO emby_jobs(account_id,status,item_id,play_session_id,"
                        "media_source_id,play_sec,end_ticks,updated_at,started_at) "
                        "VALUES(?,?,?,?,?,?,?,?,?)",
                        (account["id"], "running", "i1", "ps-old", "ms1", 60,
                         600000000, int(time.time()) - 60, int(time.time()) - 120))
        self.db.commit()
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory):
            count = await ka.startup_recover(self.db, "test")
        self.assertEqual(count, 1)
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertIn("/emby/Sessions/Playing/Stopped", paths)

    async def test_startup_delays_overdue_account(self):
        account = account_row(self.db)
        now = int(time.time())
        self.db.execute("UPDATE emby_accounts SET next_run_at=? WHERE id=?", (now - 120, account["id"]))
        self.db.commit()
        await ka.startup_recover(self.db, "test")
        row = ka.get_account(self.db, account["id"])
        self.assertGreaterEqual(row["next_run_at"], int(time.time()) + 295)
        self.assertLessEqual(row["next_run_at"], int(time.time()) + 605)
        self.assertIn("服务刚恢复", row["last_detail"])

    async def test_startup_keeps_future_schedule(self):
        account = account_row(self.db)
        future = int(time.time()) + 86400
        self.db.execute("UPDATE emby_accounts SET next_run_at=? WHERE id=?", (future, account["id"]))
        self.db.commit()
        await ka.startup_recover(self.db, "test")
        self.assertEqual(ka.get_account(self.db, account["id"])["next_run_at"], future)

    async def test_success_and_failure_both_notify_with_default_mode(self):
        account = account_row(self.db)
        self.assertEqual(account["notify_mode"], "all")
        cfg = ka.get_config(self.db)
        calls = []
        def notify(kind, name, detail=""):
            calls.append((kind, name, detail))
        success = {"ok": True, "msg": "观看完成", "item": "示例", "play_sec": 90, "bytes": 1024,
                   "steps": [{"name": "开始观看", "ok": True}]}
        ka._finish(self.db, "test", account, 0, success, cfg, notify)
        failure = {"ok": False, "msg": "文件不可播", "item": "", "play_sec": 0, "bytes": 0,
                   "steps": [{"name": "拉流校验", "ok": False}]}
        ka._finish(self.db, "test", account, 0, failure, cfg, notify)
        self.assertEqual([x[0] for x in calls], ["success", "fail"])

    async def test_failure_sets_retry_without_consuming_interval(self):
        account = account_row(self.db)
        self.fake.login_ok = False
        self.db.execute("UPDATE emby_accounts SET access_token='' WHERE id=?", (account["id"],))
        self.db.commit()
        account = ka.get_account(self.db, account["id"])
        result = await self._run(account)
        self.assertFalse(result["ok"])
        cfg = ka.get_config(self.db)
        ka._finish(self.db, "test", account, 0, result, cfg, None)
        row = ka.get_account(self.db, account["id"])
        self.assertEqual(row["last_result"], "fail")
        self.assertGreaterEqual(row["retry_at"], int(time.time()) + 3 * 3600)


class QueueTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = make_db()

    async def test_cancel_waiting_job_removes_it(self):
        account = account_row(self.db)
        job = ka.enqueue(self.db, account["id"], "manual")
        self.assertTrue(ka.cancel_job(self.db, job))
        self.assertEqual(ka.queue_snapshot(self.db), [])

    async def test_run_job_passes_target_item(self):
        account = account_row(self.db)
        job = ka.enqueue(self.db, account["id"], "manual",
                         item_id="i2", item_name="指定电影")
        result = {"ok": True, "msg": "ok", "steps": [], "item": "指定电影",
                  "play_sec": 60, "bytes": 0}
        with patch.object(ka, "run_keepalive", new=AsyncMock(return_value=result)) as run, \
             patch.object(ka, "_finish") as finish:
            await ka._run_job(self.db, "test", job)
        self.assertEqual(run.call_args.kwargs["target_item"],
                         {"id": "i2", "name": "指定电影", "media_source_id": ""})
        self.assertTrue(finish.called)

    async def test_enqueue_persists_target_item(self):
        account = account_row(self.db)
        job = ka.enqueue(self.db, account["id"], "manual",
                         item_id="i2", item_name="指定电影")
        row = ka.queue_snapshot(self.db)[0]
        self.assertEqual(row["id"], job)
        self.assertEqual(row["target_item_id"], "i2")
        self.assertEqual(row["target_item_name"], "指定电影")
        self.assertEqual(row["item_id"], "")

    async def test_advance_respects_concurrency(self):
        first = account_row(self.db, name="A")
        second = account_row(self.db, name="B")
        ka.enqueue(self.db, first["id"], "manual")
        ka.enqueue(self.db, second["id"], "manual")
        with patch.object(ka, "_run_job", new=AsyncMock()) as run:
            await ka.advance(self.db, "test")
            await asyncio.sleep(0)
        rows = self.db.execute("SELECT account_id,status FROM emby_jobs").fetchall()
        self.assertEqual(len(rows), 2)
        self.assertEqual(ka.queue_snapshot(self.db)[0]["status"], "running")
        self.assertEqual(run.await_count, 1)

    async def test_finishing_one_job_keeps_the_other_live(self):
        first = account_row(self.db, name="A")
        second = account_row(self.db, name="B")
        ka.save_config(self.db, {"concurrency": 2})
        first_id = ka.enqueue(self.db, first["id"], "manual")
        second_id = ka.enqueue(self.db, second["id"], "manual")
        key = "concurrent-live-fixture"
        gates = {job: asyncio.Event() for job in (first_id, second_id)}

        async def play(_db, _account, job_id, **_kwargs):
            await gates[job_id].wait()
            return {"ok": True, "msg": "fixture", "play_sec": 60}

        with patch.object(ka, "run_keepalive", play):
            await ka.advance(self.db, key)
            first_task, second_task = (ka._TASKS[key][job] for job in (first_id, second_id))
            try:
                await asyncio.sleep(0)
                self.assertEqual(ka.live_snapshot(key)["job_id"], first_id)
                gates[first_id].set()
                await first_task
                live = ka.live_snapshot(key)
                self.assertEqual((live["job_id"], live["account"], live["running"]), (second_id, "B", True))
                self.assertFalse(second_task.done())
            finally:
                for gate in gates.values():
                    gate.set()
                await asyncio.gather(first_task, second_task)
        self.assertFalse(ka.live_snapshot(key).get("running"))

    async def test_immediate_with_free_slot_enqueues_priority_and_starts(self):
        account = account_row(self.db)
        future = int(time.time()) + 3600
        self.db.execute("UPDATE emby_accounts SET next_run_at=? WHERE id=?", (future, account["id"]))
        self.db.commit()
        result = ka.request_immediate(self.db, account["id"], confirm=False)
        self.assertEqual(result["state"], "queued")
        self.assertEqual(result["concurrency"], 1)
        row = self.db.execute("SELECT * FROM emby_jobs WHERE id=?", (result["job_id"],)).fetchone()
        self.assertEqual(row["priority"], 1)
        self.assertEqual(row["kind"], "manual")
        self.assertLessEqual(ka.get_account(self.db, account["id"])["next_run_at"], int(time.time()) + 1)
        with patch.object(ka, "_run_job", new=AsyncMock()):
            await ka.advance(self.db, "test")
            await asyncio.sleep(0)
        row = self.db.execute("SELECT status FROM emby_jobs WHERE id=?", (result["job_id"],)).fetchone()
        self.assertEqual(row["status"], "running")

    async def test_immediate_when_full_requires_confirm_without_writes(self):
        first = account_row(self.db, name="A")
        second = account_row(self.db, name="B")
        ka.enqueue(self.db, first["id"], "manual")
        self.db.execute("UPDATE emby_jobs SET status='running' WHERE account_id=?", (first["id"],))
        self.db.commit()
        before = ka.get_account(self.db, second["id"])["next_run_at"]
        result = ka.request_immediate(self.db, second["id"], confirm=False)
        self.assertEqual(result["state"], "needs_confirm")
        self.assertEqual((result["running"], result["concurrency"]), (1, 1))
        self.assertIsNone(self.db.execute("SELECT 1 FROM emby_jobs WHERE account_id=?",
                                          (second["id"],)).fetchone())
        self.assertEqual(ka.get_account(self.db, second["id"])["next_run_at"], before)

    async def test_immediate_confirm_queues_first_and_starts_after_slot_frees(self):
        first = account_row(self.db, name="A")
        second = account_row(self.db, name="B")
        third = account_row(self.db, name="C")
        ka.enqueue(self.db, first["id"], "manual")
        self.db.execute("UPDATE emby_jobs SET status='running' WHERE account_id=?", (first["id"],))
        ka.enqueue(self.db, third["id"], "auto")
        self.db.commit()
        result = ka.request_immediate(self.db, second["id"], confirm=True)
        self.assertEqual(result["state"], "queued")
        row = self.db.execute("SELECT * FROM emby_jobs WHERE id=?", (result["job_id"],)).fetchone()
        self.assertEqual((row["status"], row["priority"], row["kind"]), ("waiting", 1, "manual"))
        self.assertGreater(ka.get_account(self.db, second["id"])["next_run_at"], 0)
        self.db.execute("DELETE FROM emby_jobs WHERE account_id=?", (first["id"],))
        self.db.commit()
        with patch.object(ka, "_run_job", new=AsyncMock()):
            await ka.advance(self.db, "test")
            await asyncio.sleep(0)
        second_job = self.db.execute("SELECT status FROM emby_jobs WHERE account_id=?",
                                     (second["id"],)).fetchone()
        third_job = self.db.execute("SELECT status FROM emby_jobs WHERE account_id=?",
                                    (third["id"],)).fetchone()
        self.assertEqual(second_job["status"], "running")
        self.assertEqual(third_job["status"], "waiting")

    async def test_immediate_promotes_existing_waiting_job(self):
        account = account_row(self.db)
        job_id = ka.enqueue(self.db, account["id"], "auto")
        result = ka.request_immediate(self.db, account["id"], confirm=True)
        self.assertEqual(result["state"], "queued")
        self.assertTrue(result["promoted"])
        self.assertEqual(result["job_id"], job_id)
        rows = self.db.execute("SELECT * FROM emby_jobs WHERE account_id=?",
                               (account["id"],)).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["priority"], rows[0]["kind"]), (1, "manual"))
        self.assertGreater(ka.get_account(self.db, account["id"])["next_run_at"], 0)

    async def test_run_job_advances_queue_after_finish(self):
        account = account_row(self.db)
        job = ka.enqueue(self.db, account["id"], "manual")
        result = {"ok": True, "msg": "ok", "steps": [], "item": "", "play_sec": 1, "bytes": 0}
        with patch.object(ka, "run_keepalive", new=AsyncMock(return_value=result)), \
             patch.object(ka, "_finish"), patch.object(ka, "advance", new=AsyncMock()) as advance:
            await ka._run_job(self.db, "test", job)
        self.assertEqual(advance.await_count, 1)



class EmbyAiSuggestionTests(unittest.TestCase):
    def test_only_safe_fields_can_be_written(self):
        self.assertTrue(ka.ai_suggestion_ok('interval_days', 7))
        self.assertTrue(ka.ai_suggestion_ok('duration_mode', 'quota'))
        self.assertTrue(ka.ai_suggestion_ok('clean_userdata', False))
        self.assertFalse(ka.ai_suggestion_ok('device_id', 'x'))
        self.assertFalse(ka.ai_suggestion_ok('password', 'x'))
        self.assertFalse(ka.ai_suggestion_ok('interval_days', 0))
        self.assertFalse(ka.ai_suggestion_ok('notify_mode', 'sometimes'))

if __name__ == "__main__":
    unittest.main()


class FakeJellyfin(FakeEmby):
    """现代 Jellyfin（10.9+/12）假站点：根路径、Bearer 风格鉴权、无 /emby 前缀。"""

    def __init__(self, *args, unplayable_items=None, **kwargs):
        super().__init__(*args, **kwargs)
        # 真实 Jellyfin 片库里可能有没有 MediaSources 的孤立条目：PlaybackInfo 返回
        # MediaSources=[] + ErrorCode，取流端点拿不到媒体源时抛异常 → HTTP 400。
        self.unplayable_items = set(unplayable_items or ())

    def _playback_source_ids(self, item_id: str):
        if item_id in self.unplayable_items:
            return set()
        return {str(x.get("Id") or "") for x in self.media_sources if x.get("Id")}

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.request_urls.append(str(request.url))
        self.requests.append((request.method, path, request.url.query.decode()))
        self.request_headers.append(dict(request.headers))
        if request.content:
            self.bodies.append((path, request.content.decode(errors="replace")))
        if path.startswith("/emby"):
            return httpx.Response(404, json={"path": path})
        if path == "/System/Info/Public":
            return httpx.Response(200, json={"ProductName": "Jellyfin", "Version": "10.11.0"})
        if path in ("/Users",):
            return httpx.Response(200, json=[{"Id": "u1", "Name": "test"}])
        if path in ("/Users/Me", "/Users/u1"):
            return httpx.Response(200, json={"Id": "u1", "Name": "test"}) \
                if self.cached_token_valid else httpx.Response(401)
        if path == "/Users/AuthenticateByName":
            if not self.login_ok:
                return httpx.Response(401, json={"error": "bad"})
            return httpx.Response(200, json={"AccessToken": "tok-new", "User": {"Id": "u1"}})
        if path == "/Items":
            params = request.url.params
            if params.get("SearchTerm") is not None:
                term = params.get("SearchTerm") or ""
                found = [x for x in list(self.search_items) + list(self.series_items)
                         if term.lower() in str(x.get("Name") or "").lower()]
                return httpx.Response(200, json={"Items": found, "TotalRecordCount": len(found)})
            if params.get("Filters"):
                filter_name = params.get("Filters") or ""
                rows = self.history_items or list(self.items) + list(self.series_items)
                found = []
                for item in rows:
                    user_data = item.get("UserData") or {}
                    played = bool(user_data.get("Played"))
                    position = int(user_data.get("PlaybackPositionTicks") or 0)
                    if filter_name == "IsPlayed" and played:
                        found.append(item)
                    elif filter_name == "IsResumable" and not played and position > 0:
                        found.append(item)
                found.sort(key=lambda item: str((item.get("UserData") or {}).get("LastPlayedDate") or ""),
                           reverse=True)
                return httpx.Response(200, json={"Items": found, "TotalRecordCount": len(found)})
            if params.get("ParentId"):
                parent = params.get("ParentId") or ""
                found = [x for x in self.series_items
                         if str(x.get("SeriesId") or "") == parent]
                try:
                    start = max(0, int(params.get("StartIndex") or 0))
                    limit = max(1, int(params.get("Limit") or len(found) or 1))
                except (TypeError, ValueError):
                    start, limit = 0, len(found) or 1
                return httpx.Response(200, json={"Items": found[start:start + limit],
                                                 "TotalRecordCount": len(found)})
            return httpx.Response(200, json={"Items": self.items,
                                             "TotalRecordCount": len(self.items)})
        if path.endswith("/PlaybackInfo"):
            m_item = re.match(r"^/Items/([^/]+)/PlaybackInfo$", path)
            item_id = m_item.group(1) if m_item else ""
            if item_id in self.unplayable_items:
                return httpx.Response(200, json={
                    "MediaSources": [], "ErrorCode": "NoCompatibleStream"})
            return httpx.Response(200, json={
                "PlaySessionId": self.play_session,
                "MediaSources": self.media_sources})
        if "/Images/Primary" in path:
            return httpx.Response(200, content=b"\xff\xd8\xff\xe0fake",
                                  headers={"Content-Type": "image/jpeg"})
        m_stream = re.match(r"^/Videos/([^/]+)/stream(?:\.[^/]+)?$", path)
        if m_stream:
            stream_item = m_stream.group(1)
            ms_param = request.url.params.get("MediaSourceId") or ""
            valid_ids = self._playback_source_ids(stream_item)
            # 对齐真实 Jellyfin StreamingHelpers：MediaSourceId 不匹配任何媒体源，
            # 或条目本身没有媒体源时，端点不会返回视频，而是 400。
            if not valid_ids or ms_param not in valid_ids:
                return httpx.Response(400, json={"Message": "mediaSource not found"})
            if self.stream_status not in (200, 206):
                return httpx.Response(self.stream_status)
            return httpx.Response(206, content=self.content,
                                  headers={"Content-Range": "bytes 0-1/999"})
        if path in ("/Sessions/Playing", "/Sessions/Playing/Progress", "/Sessions/Playing/Stopped",
                    "/Sessions/Capabilities/Full"):
            return httpx.Response(204)
        match = re.match(r"^/Items/([^/]+)$", path)
        if match:
            item_id = match.group(1)
            for item in list(self.items) + list(self.search_items) + list(self.series_items):
                if str(item.get("Id") or "") == item_id:
                    return httpx.Response(200, json=item)
            return httpx.Response(404, json={"path": path})
        if re.match(r"^/UserPlayedItems/[^/]+$", path):
            return httpx.Response(204)
        if re.match(r"^/UserItems/[^/]+/UserData$", path):
            return httpx.Response(204)
        return httpx.Response(404, json={"path": path})


class JellyfinProtocolTests(unittest.TestCase):
    def test_default_emby_and_protocol_round_trip(self):
        db = make_db()
        legacy = account_row(db)
        self.assertEqual(legacy["protocol"], "emby")
        jf = account_row(db, name="Jellyfin", protocol="jellyfin")
        self.assertEqual(jf["protocol"], "jellyfin")
        updated = ka.update_account(db, jf["id"], {"protocol": "emby"})
        self.assertEqual(updated["protocol"], "emby")
        jf2 = ka.update_account(db, jf["id"], {"protocol": "jellyfin"})
        self.assertEqual(jf2["protocol"], "jellyfin")

    def test_legacy_table_gets_protocol_column(self):
        db = make_db()
        account = account_row(db)
        db.execute("ALTER TABLE emby_accounts DROP COLUMN protocol")
        db.commit()
        ka.init_schema(db)
        cols = [row[1] for row in db.execute("PRAGMA table_info(emby_accounts)")]
        self.assertIn("protocol", cols)
        self.assertEqual(ka.get_account(db, account["id"])["protocol"], "emby")

    def test_jellyfin_request_contract(self):
        profile = {"client": "SenPlayer", "version": "6.4.1", "device": "iPhone",
                   "device_id": "abc12345", "ua": "SenPlayer/6.4.1", "protocol": "jellyfin"}
        headers = ka.build_headers(profile, "tok-1", "u1")
        self.assertEqual(headers["Authorization"],
                         'MediaBrowser Token="tok-1", Client="SenPlayer", Device="iPhone", DeviceId="abc12345", Version="6.4.1"')
        for forbidden in ("X-Emby-Authorization", "X-Emby-Token", "Emby UserId"):
            self.assertNotIn(forbidden, headers)
        url = ka._with_key("https://jf.example.com/Items?userId=u1", "tok-1", "jellyfin")
        self.assertEqual(url, "https://jf.example.com/Items?userId=u1&api_key=tok-1")
        self.assertNotIn("X-Emby-Token", url)
        self.assertEqual(ka._items_url("jellyfin", "https://jf.example.com", "u1", "tok-1"),
                         "https://jf.example.com/Items?userId=u1&api_key=tok-1")
        self.assertEqual(ka._played_items_url("jellyfin", "https://jf.example.com", "u1", "i1", "tok-1"),
                         "https://jf.example.com/UserPlayedItems/i1?userId=u1&api_key=tok-1")
        self.assertEqual(ka._userdata_url("jellyfin", "https://jf.example.com", "u1", "i1", "tok-1"),
                         "https://jf.example.com/UserItems/i1/UserData?userId=u1&api_key=tok-1")
        self.assertEqual(ka.session_url(
            "https://jf.example.com", "/Sessions/Playing", profile, "tok-1", "u1"),
            "https://jf.example.com/Sessions/Playing")
        variants = ka._stream_variants("i1", "mp4", "jellyfin")
        self.assertEqual(variants, ["/Videos/i1/stream.mp4", "/Videos/i1/stream"])
        self.assertFalse(any("original" in x for x in variants))


class JellyfinRunTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.db = make_db()
        self.fake = FakeJellyfin()

    async def _run(self, account, **kwargs):
        kwargs.setdefault("probe", False)
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory), \
             patch.object(ka, "HEARTBEAT_SEC", 0.01), \
             patch.object(ka, "STOP_DISCONNECT_DELAY_SEC", 0), \
             patch.object(ka, "CLEAN_DELAY_SEC", 0), \
             patch.object(ka, "SEGMENT_MB", 1), \
             patch.object(ka, "STALL_RANGE", (0, 0)):
            return await ka.run_keepalive(self.db, account, key="test", **kwargs)

    async def test_clean_watch_uses_root_jellyfin_endpoints(self):
        account = account_row(self.db, protocol="jellyfin", ending_action="clean")
        result = await self._run(account)
        self.assertTrue(result["ok"], result)
        self.assertIn("已清除观看记录", [s["name"] for s in result["steps"]])
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertFalse(any(p.startswith("/emby") for p in paths), paths)
        self.assertIn("/System/Info/Public", paths)
        self.assertIn("/Users/AuthenticateByName", paths)
        self.assertTrue(any(p == "/Items" for p in paths), paths)
        self.assertIn("/Items/i1/PlaybackInfo", paths)
        self.assertTrue(any(re.match(r"^/Videos/i1/stream(?:\.[^/]+)?$", p) for p in paths), paths)
        self.assertIn("/Sessions/Playing", paths)
        self.assertTrue(any(p == "/Sessions/Playing/Progress" for p in paths), paths)
        self.assertIn("/Sessions/Playing/Stopped", paths)
        self.assertIn("/UserItems/i1/UserData", paths)

        items_queries = [q for _m, p, q in self.fake.requests if p == "/Items" and "Filters=" not in q
                         and "ParentId=" not in q and "SearchTerm=" not in q]
        self.assertTrue(items_queries)
        for query in items_queries:
            self.assertIn("userId=u1", query)
            self.assertIn("api_key=tok-new", query)
            self.assertNotIn("X-Emby-Token", query)
            self.assertNotIn("RunTimeTicks", query)
            self.assertNotIn("UserDataLastPlayedDate", query)
            self.assertNotIn("SeriesId", query)

        auth_headers = [h.get("authorization", "") for h in self.fake.request_headers]
        self.assertTrue(any(x.startswith('MediaBrowser Token="tok-new"') for x in auth_headers))
        for headers in self.fake.request_headers:
            self.assertNotIn("x-emby-authorization", headers)
            self.assertNotIn("x-emby-token", headers)

        session_requests = [(m, p, q) for m, p, q in self.fake.requests
                            if p in ("/Sessions/Playing", "/Sessions/Playing/Progress",
                                     "/Sessions/Playing/Stopped")]
        self.assertTrue(session_requests)
        for _m, _p, query in session_requests:
            self.assertEqual(query, "")
        session_bodies = [json.loads(body) for path, body in self.fake.bodies
                          if path.startswith("/Sessions/Playing")]
        self.assertTrue(session_bodies)
        for body in session_bodies:
            self.assertNotIn("UserId", body)
            self.assertNotIn("DeviceId", body)
            self.assertNotIn("QueueableMediaTypes", body)
        playback_bodies = [json.loads(body) for path, body in self.fake.bodies
                           if path.endswith("/PlaybackInfo")]
        self.assertTrue(playback_bodies)
        for body in playback_bodies:
            self.assertNotIn("DeviceId", body)
            self.assertNotIn("MediaSources", body)

    async def test_jellyfin_mark_played_endpoint(self):
        account = account_row(self.db, protocol="jellyfin", ending_action="mark")
        result = await self._run(account)
        self.assertTrue(result["ok"], result)
        self.assertIn("已标记看完", [s["name"] for s in result["steps"]])
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertIn("/UserPlayedItems/i1", paths)
        self.assertNotIn("/UserItems/i1/UserData", paths)
        self.assertFalse(any(p.startswith("/emby") for p in paths), paths)
        played_requests = [(m, p, q) for m, p, q in self.fake.requests
                           if p == "/UserPlayedItems/i1"]
        self.assertTrue(played_requests)
        self.assertIn("userId=u1", played_requests[0][2])
        self.assertIn("api_key=tok-new", played_requests[0][2])
        self.assertNotIn("X-Emby-Token", played_requests[0][2])

    async def test_jellyfin_search_and_next_episode(self):
        self.fake = FakeJellyfin(search_items=[], series_items=[
            {"Id": "s1", "Name": "示例长剧", "Type": "Series"},
            {"Id": "e1", "Name": "第一集", "Type": "Episode", "SeriesId": "s1",
             "SeriesName": "示例长剧", "ParentIndexNumber": 1, "IndexNumber": 1,
             "RunTimeTicks": 40 * 60 * 10000000, "ProductionYear": 2025,
             "UserData": {"Played": False}},
        ])
        account = account_row(self.db, protocol="jellyfin", watch_mode="series",
                              watch_series_id="s1", watch_series_name="示例长剧")
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory):
            data = await ka.search_items(self.db, account, "示例长剧")
            nxt = await ka.refresh_next_episode_label(self.db, account)
        self.assertEqual([x["id"] for x in data["items"]], ["e1"])
        self.assertTrue(nxt["ok"], nxt)
        self.assertEqual(nxt["episode_id"], "e1")
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertFalse(any(p.startswith("/emby") for p in paths), paths)
        search_queries = [q for m, p, q in self.fake.requests
                          if p == "/Items" and "SearchTerm=" in q]
        self.assertTrue(search_queries)
        self.assertIn("userId=u1", search_queries[0])
        self.assertNotIn("UserDataLastPlayedDate", search_queries[0])

    async def test_jellyfin_probe_stream_is_read_only(self):
        account = account_row(self.db, protocol="jellyfin")
        future = int(time.time()) + 7 * 86400
        self.db.execute("UPDATE emby_accounts SET next_run_at=?, retry_at=?, last_run_at=?, "
                        "last_result='success', last_detail='原排期详情', fail_count=2, "
                        "circuit_until=0 WHERE id=?",
                        (future, 0, future - 3600, account["id"]))
        self.db.commit()
        account = ka.get_account(self.db, account["id"])
        before = dict(self.db.execute("SELECT * FROM emby_accounts WHERE id=?", (account["id"],)).fetchone())
        jobs = self.db.execute("SELECT COUNT(*) FROM emby_jobs WHERE account_id=?", (account["id"],)).fetchone()[0]
        runs = self.db.execute("SELECT COUNT(*) FROM emby_runs WHERE account_id=?", (account["id"],)).fetchone()[0]
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory):
            result = await ka.probe_stream_domains(self.db, account)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["server_domain"], "emby.example.com")
        after = dict(self.db.execute("SELECT * FROM emby_accounts WHERE id=?", (account["id"],)).fetchone())
        self.assertEqual(after, before)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM emby_jobs WHERE account_id=?", (account["id"],)).fetchone()[0], jobs)
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM emby_runs WHERE account_id=?", (account["id"],)).fetchone()[0], runs)
        paths = [p for _m, p, _q in self.fake.requests]
        self.assertFalse(any(p.startswith("/emby") for p in paths), paths)
        self.assertFalse(any("UserData" in p or "PlayedItems" in p for p in paths), paths)

    async def test_jellyfin_probe_skips_item_without_media_sources(self):
        self.fake = FakeJellyfin(
            items=[{"Id": "bad", "Name": "无源条目", "RunTimeTicks": 1000},
                   {"Id": "good", "Name": "可播影片", "RunTimeTicks": 1000}],
            media_sources=[{"Id": "ms1", "Name": "1080p", "Container": "mp4",
                            "Size": 10 * 1024 * 1024,
                            "MediaStreams": [{"Type": "Video", "BitRate": 2000000}]}],
            unplayable_items={"bad"})
        account = account_row(self.db, protocol="jellyfin")
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory):
            result = await ka.probe_stream_domains(self.db, account)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["item"], "可播影片")
        self.assertEqual(result["stream_path"], "/Videos/good/stream.mp4")
        stream_queries = [q for _m, p, q in self.fake.requests
                          if p.startswith("/Videos/")]
        self.assertTrue(stream_queries)
        self.assertTrue(all("MediaSourceId=ms1" in q for q in stream_queries), stream_queries)

    async def test_jellyfin_probe_reports_empty_media_sources(self):
        self.fake = FakeJellyfin(items=[{"Id": "bad", "Name": "无源条目"}],
                                 unplayable_items={"bad"})
        account = account_row(self.db, protocol="jellyfin")
        with patch.object(ka.httpx, "AsyncClient", self.fake.factory):
            with self.assertRaises(ValueError) as ctx:
                await ka.probe_stream_domains(self.db, account)
        msg = str(ctx.exception)
        self.assertIn("无可用媒体源", msg)
        self.assertIn("NoCompatibleStream", msg)
        self.assertFalse(any(p.startswith("/Videos/") for _m, p, _q in self.fake.requests))
