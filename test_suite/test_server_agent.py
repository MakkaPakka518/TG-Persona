"""Host agent 文件管理与命令执行回归。"""
import importlib
import io
import json
import os
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from urllib.parse import quote

from fastapi.testclient import TestClient


class HostAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="tgp-agent-test-")
        base = Path(cls.tmp.name)
        cls.root = base / "root"
        cls.root.mkdir()
        cls.protected = base / "protected"
        cls.protected.mkdir()
        (cls.protected / "secret.txt").write_text("no", encoding="utf-8")
        cls.readonly = base / "readonly"
        cls.readonly.mkdir()
        cls.trash = base / "trash"
        (cls.root / "hello.txt").write_text("hello", encoding="utf-8")
        (cls.root / "dir").mkdir()
        os.symlink(str(cls.root / "hello.txt"), str(cls.root / "link.txt"))
        os.environ.update({
            "TG_AGENT_ROOT": str(base),
            "TG_AGENT_PROTECTED": str(cls.protected),
            "TG_AGENT_READONLY": str(cls.readonly),
            "TG_AGENT_TRASH": str(cls.trash),
            "TG_AGENT_TOKEN_FILE": "",
            "TG_AGENT_MAX_READ": str(1024 * 1024),
        })
        sys.modules.pop("host_agent", None)
        cls.agent = importlib.import_module("host_agent")
        cls.client = TestClient(cls.agent.app)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()
        sys.modules.pop("host_agent", None)

    def test_list_and_read(self):
        data = self.client.get("/v1/fs/list", params={"path": str(self.root)}).json()
        names = {item["name"] for item in data["entries"]}
        self.assertIn("hello.txt", names)
        self.assertIn("dir", names)
        self.assertIn("link.txt", names)
        read = self.client.get("/v1/fs/read", params={"path": str(self.root / "hello.txt")})
        self.assertEqual(read.status_code, 200)
        self.assertEqual(read.json()["content"], "hello")

    def test_traversal_and_symlink_are_rejected(self):
        outside = Path(self.tmp.name).parent / "etc-passwd"
        self.assertEqual(self.client.get("/v1/fs/read", params={"path": str(outside)}).status_code, 403)
        self.assertEqual(self.client.get("/v1/fs/read", params={"path": str(self.root / "link.txt")}).status_code, 403)
        self.assertEqual(self.client.get("/v1/fs/download", params={"path": str(self.root / "link.txt")}).status_code, 403)

    def test_protected_and_readonly(self):
        self.assertEqual(self.client.get("/v1/fs/read", params={"path": str(self.protected / "secret.txt")}).status_code, 403)
        write = self.client.put("/v1/fs/write", params={"path": str(self.protected / "new.txt")}, content=b"x")
        self.assertEqual(write.status_code, 403)
        write = self.client.put("/v1/fs/write", params={"path": str(self.readonly / "new.txt")}, content=b"x")
        self.assertEqual(write.status_code, 403)

    def test_write_upload_mkdir_rename(self):
        write = self.client.put("/v1/fs/write", params={"path": str(self.root / "new.txt")}, content="新内容".encode())
        self.assertEqual(write.status_code, 200)
        self.assertEqual(self.client.get("/v1/fs/read", params={"path": str(self.root / "new.txt")}).json()["content"], "新内容")
        upload = self.client.put("/v1/fs/upload", params={"path": str(self.root / "up.bin")}, content=b"abc")
        self.assertEqual(upload.status_code, 200)
        self.assertEqual((self.root / "up.bin").read_bytes(), b"abc")
        mkdir = self.client.post("/v1/fs/mkdir", json={"path": str(self.root / "newdir")})
        self.assertEqual(mkdir.status_code, 200)
        rename = self.client.post("/v1/fs/rename", json={"source": str(self.root / "newdir"), "target": str(self.root / "renamed")})
        self.assertEqual(rename.status_code, 200)
        self.assertTrue((self.root / "renamed").is_dir())

    def test_delete_moves_to_trash(self):
        target = self.root / "delete-me.txt"
        target.write_text("bye", encoding="utf-8")
        response = self.client.post("/v1/fs/delete", json={"paths": [str(target)]})
        self.assertEqual(response.status_code, 200)
        self.assertFalse(target.exists())
        self.assertTrue(any(self.trash.iterdir()))

    def test_trash_restore_and_purge(self):
        target = self.root / "restore-me.txt"
        target.write_text("back", encoding="utf-8")
        self.assertEqual(self.client.post("/v1/fs/delete", json={"paths": [str(target)]}).status_code, 200)
        trash = self.client.get("/v1/fs/trash").json()["items"]
        item = next(entry for entry in trash if entry.get("original") == str(target))
        self.assertTrue(item["name"])
        restored = self.client.post("/v1/fs/trash/restore", json={"name": item["name"]})
        self.assertEqual(restored.status_code, 200)
        self.assertEqual(target.read_text(encoding="utf-8"), "back")
        self.assertEqual(self.client.post("/v1/fs/trash/restore", json={"name": "missing"}).status_code, 404)

    def test_archive_extract_and_zip_slip(self):
        source = self.root / "pack"
        source.mkdir()
        (source / "a.txt").write_text("A", encoding="utf-8")
        archived = self.client.post("/v1/fs/archive", json={
            "paths": [str(source)], "format": "zip", "name": "pack.zip"})
        self.assertEqual(archived.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(archived.content)) as zf:
            self.assertIn("pack/a.txt", zf.namelist())
        unpack = self.root / "unpack"
        # 压缩包只存在于响应里，先落盘再解压，避免测试依赖临时文件。
        (self.root / "pack.zip").write_bytes(archived.content)
        extracted = self.client.post("/v1/fs/extract", json={"path": str(self.root / "pack.zip"), "dest": str(unpack)})
        self.assertEqual(extracted.status_code, 200)
        self.assertEqual((unpack / "pack" / "a.txt").read_text(encoding="utf-8"), "A")

        evil = io.BytesIO()
        with zipfile.ZipFile(evil, "w") as zf:
            zf.writestr("../evil.txt", "bad")
        (self.root / "evil.zip").write_bytes(evil.getvalue())
        blocked = self.client.post("/v1/fs/extract", json={"path": str(self.root / "evil.zip"), "dest": str(self.root / "evil-out")})
        self.assertEqual(blocked.status_code, 400)
        self.assertFalse((self.root.parent / "evil.txt").exists())

    def test_chunk_upload_resume_and_range(self):
        target = self.root / "chunk.bin"
        init = self.client.post("/v1/fs/upload/init", json={"path": str(target), "size": 10})
        self.assertEqual(init.status_code, 200)
        upload_id = init.json()["upload_id"]
        first = self.client.put("/v1/fs/upload/chunk", params={"upload_id": upload_id, "offset": 0}, content=b"01234")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.json()["offset"], 5)
        resumed = self.client.post("/v1/fs/upload/init", json={"path": str(target), "size": 10})
        self.assertEqual(resumed.json()["offset"], 5)
        self.assertTrue(resumed.json()["resumed"])
        second = self.client.put("/v1/fs/upload/chunk", params={"upload_id": upload_id, "offset": 5}, content=b"56789")
        self.assertEqual(second.status_code, 200)
        complete = self.client.post("/v1/fs/upload/complete", json={"upload_id": upload_id})
        self.assertEqual(complete.status_code, 200)
        self.assertEqual(target.read_bytes(), b"0123456789")

        ranged = self.client.get("/v1/fs/download", params={"path": str(target)}, headers={"Range": "bytes=2-5"})
        self.assertEqual(ranged.status_code, 206)
        self.assertEqual(ranged.content, b"2345")
        self.assertEqual(ranged.headers.get("content-range"), "bytes 2-5/10")

    def test_chmod(self):
        target = self.root / "mode.txt"
        target.write_text("x", encoding="utf-8")
        result = self.client.post("/v1/fs/chmod", json={"path": str(target), "mode": "600"})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["mode"], "0o600")
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_pty_streams_interactive_shell(self):
        with self.client.websocket_connect("/v1/pty?cwd=" + quote(str(self.root))) as ws:
            time.sleep(0.8)
            ws.send_text(json.dumps({"type": "resize", "cols": 100, "rows": 30}))
            ws.send_bytes(b'printf "PTY_TEST_$((6*7))\\n"\n')
            output = b""
            for _ in range(40):
                message = ws.receive()
                if message.get("type") == "websocket.close":
                    break
                output += message.get("bytes") or (message.get("text") or "").encode()
                if b"PTY_TEST_42" in output:
                    break
        self.assertIn(b"PTY_TEST_42", output)

    def test_exec_and_timeout(self):
        result = self.client.post("/v1/exec", json={"command": "printf hello", "timeout": 5, "cwd": str(self.root)})
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json()["stdout"], "hello")
        self.assertEqual(result.json()["code"], 0)
        timeout = self.client.post("/v1/exec", json={"command": "sleep 2", "timeout": 0.2, "cwd": str(self.root)})
        self.assertEqual(timeout.status_code, 200)
        self.assertTrue(timeout.json()["timed_out"])


if __name__ == "__main__":
    unittest.main()
