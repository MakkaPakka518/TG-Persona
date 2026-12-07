"""观看保号拉流路径：优先复刻真实客户端 original.{ext}，失败再退回 Static 直连。"""
import asyncio
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app import emby_keepalive  # noqa: E402


class _Resp:
    def __init__(self, status, chunks=()):
        self.status_code = status
        self._chunks = list(chunks)

    async def aiter_bytes(self):
        for chunk in self._chunks:
            yield chunk


class _StreamCtx:
    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self._resp

    async def __aexit__(self, *exc):
        return False


class _Client:
    """按 URL 后缀给不同响应，记录请求过的地址与请求头。"""

    def __init__(self, routes):
        self.routes = routes
        self.urls = []
        self.request_headers = []

    def stream(self, method, url, headers=None):
        self.urls.append(url)
        self.request_headers.append(dict(headers or {}))
        for suffix, resp in self.routes.items():
            if suffix in url.split("?")[0]:
                return _StreamCtx(resp)
        return _StreamCtx(_Resp(404))


def pull(client, **kw):
    return asyncio.run(emby_keepalive._pull(client, "https://s.example", {}, "tk", "42", "42",
                                            0, 1024, **kw))


class StreamVariantTests(unittest.TestCase):
    def test_original_path_first(self):
        self.assertEqual(emby_keepalive._stream_variants("42")[0],
                         "/emby/videos/42/original.mp4")

    def test_container_suffix_from_media_info(self):
        paths = emby_keepalive._stream_variants("42", "mov,mp4,m4a,3gp")
        self.assertIn("/emby/videos/42/original.mp4", paths)
        self.assertIn("/emby/Videos/42/stream.mp4", paths)
        self.assertNotIn("/emby/videos/42/original.mkv", paths)
        self.assertNotIn("/emby/Videos/42/stream.mkv", paths)

    def test_unknown_container_falls_back_to_mp4_and_mkv(self):
        paths = emby_keepalive._stream_variants("42", "")
        self.assertEqual(paths[:2], ["/emby/videos/42/original.mp4",
                                     "/emby/videos/42/original.mkv"])
        self.assertIn("/emby/Videos/42/stream.mp4", paths)
        self.assertIn("/emby/Videos/42/stream.mkv", paths)
        self.assertIn("/emby/Videos/42/stream", paths)

    def test_odd_container_is_dropped(self):
        paths = emby_keepalive._stream_variants("42", "not-a-container")
        self.assertIn("/emby/videos/42/original.mkv", paths)
        self.assertNotIn("/emby/videos/42/original.not-a-container", paths)


class PullFallbackTests(unittest.TestCase):
    def test_stream_404_falls_back_to_container_suffix(self):
        client = _Client({"/stream.mkv": _Resp(200, [b"x" * 700])})
        total, status, path = pull(client, container="mkv")
        self.assertEqual(total, 700)
        self.assertEqual(status, 200)
        self.assertEqual(path, "/emby/Videos/42/stream.mkv")

    def test_preferred_path_is_tried_first(self):
        client = _Client({"/stream.mkv": _Resp(200, [b"y" * 16])})
        data, _, _ = pull(client, container="mkv", prefer="/emby/Videos/42/stream.mkv")
        self.assertEqual(data, 16)
        self.assertIn("stream.mkv", client.urls[0])
        self.assertEqual(len(client.urls), 1)

    def test_original_uses_open_range_and_real_query(self):
        client = _Client({"/original.mkv": _Resp(206, [b"z" * 32])})
        total, status, path = pull(client, container="mkv", play_session_id="ps-9",
                                   device_id="dev-1")
        self.assertEqual((total, status), (32, 206))
        self.assertEqual(path, "/emby/videos/42/original.mkv")
        url = client.urls[0]
        self.assertIn("DeviceId=dev-1", url)
        self.assertIn("PlaySessionId=ps-9", url)
        self.assertIn("api_key=tk", url)
        self.assertIn("X-Emby-Token=tk", url)
        self.assertNotIn("Static=", url)
        self.assertEqual(client.request_headers[0]["Range"], "bytes=0-")
        self.assertNotIn("bytes=0-1023", client.request_headers[0]["Range"])

    def test_all_paths_404_returns_last_status(self):
        client = _Client({})
        total, status, path = pull(client, container="avi")
        self.assertEqual((total, status, path), (0, 404, ""))
        self.assertEqual(len(client.urls), 3)  # original.avi + stream.avi + stream

    def test_redirect_followed_is_reported_as_success(self):
        client = _Client({"/stream.mkv": _Resp(206, [b"z" * 32])})
        total, status, _ = pull(client, container="mkv")
        self.assertEqual((total, status), (32, 206))


if __name__ == "__main__":
    unittest.main()
