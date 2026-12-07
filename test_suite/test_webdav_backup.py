"""WebDAV archive uploads use a local HTTP fixture only."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import tempfile
from pathlib import Path
import threading
import unittest

from app import webdav_backup
class WebDAVHandler(BaseHTTPRequestHandler):
    body = b""
    auth = ""
    status = 201
    target = ""

    def do_PUT(self):
        type(self).target = self.path
        type(self).auth = self.headers.get("Authorization", "")
        type(self).body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
        self.send_response(type(self).status)
        self.end_headers()
        self.wfile.write(b"fixture response")

    def log_message(self, _format, *_args):
        return


class WebDAVBackupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), WebDAVHandler)
        cls.worker = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.worker.start()
        cls.url = "http://127.0.0.1:%d/dav/persona" % cls.server.server_port

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.worker.join(timeout=2)

    def test_put_streams_encrypted_archive_and_basic_auth(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.tgp"
            path.write_bytes(b"not a real archive: encrypted fixture payload")
            WebDAVHandler.status = 201
            self.assertEqual(webdav_backup.upload(self.url, "fixture-user", "fixture-pass", path,
                                                  "tg-persona-backup-1.tgp"), 201)
        self.assertEqual(WebDAVHandler.target, "/dav/persona/tg-persona-backup-1.tgp")
        self.assertTrue(WebDAVHandler.auth.startswith("Basic "))
        self.assertEqual(WebDAVHandler.body, path.read_bytes() if path.exists() else b"not a real archive: encrypted fixture payload")

    def test_put_rejects_non_success_status_without_echoing_server_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.tgp"
            path.write_bytes(b"fixture")
            WebDAVHandler.status = 401
            with self.assertRaisesRegex(ValueError, "HTTP 401") as error:
                webdav_backup.upload(self.url, "fixture-user", "sensitive-fixture", path,
                                     "tg-persona-backup-1.tgp")
        self.assertNotIn("sensitive-fixture", str(error.exception))
        self.assertNotIn("fixture response", str(error.exception))
        WebDAVHandler.status = 201

    def test_webdav_url_and_credentials_are_validated(self):
        for value in ("", "file:///tmp/archive", "https://user:pass@example.invalid/dav",
                      "https://example.invalid/dav?token=secret", "https://example.invalid/dav#fragment"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                webdav_backup.collection_url(value)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "fixture.tgp"
            path.write_bytes(b"fixture")
            for username, password in (("user", ""), ("", "pass"), ("bad:user", "pass"),
                                       ("user\r\nAuthorization", "pass")):
                with self.subTest(username=username), self.assertRaisesRegex(ValueError, "用户名和密码"):
                    webdav_backup.upload(self.url, username, password, path, "archive.tgp")
            for name in ("../escape.tgp", "folder/file.tgp", ""):
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "文件名"):
                    webdav_backup.upload(self.url, "", "", path, name)


if __name__ == "__main__":
    unittest.main()
