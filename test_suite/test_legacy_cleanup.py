"""旧版根目录模块清理的白名单、备份和恢复测试。"""
import hashlib
import tempfile
from pathlib import Path
import unittest
from unittest import mock

import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import legacy_cleanup  # noqa: E402


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class LegacyCleanupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.app = self.base / "app"
        self.app.mkdir()
        for name in legacy_cleanup.LEGACY_MODULES:
            (self.app / (name + ".py")).write_text("VALUE = %r\n" % name, encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def _legacy_roots(self, skip=()):
        for name in legacy_cleanup.LEGACY_MODULES:
            if name in skip:
                continue
            (self.base / (name + ".py")).write_text("OLD = %r\n" % name, encoding="utf-8")

    def test_preview_and_cleanup_only_touch_whitelist(self):
        self._legacy_roots()
        keep = self.base / "custom_workflow.py"
        keep.write_text("KEEP = 1\n", encoding="utf-8")
        notes = self.base / "notes.py"
        notes.write_text("USER = 1\n", encoding="utf-8")
        before_keep = digest(keep)
        before_notes = digest(notes)
        before_app = {path.name: digest(path) for path in self.app.glob("*.py")}

        preview = legacy_cleanup.preview(self.base)
        self.assertEqual(preview["ready"], 17)
        self.assertEqual(preview["blocked"], 0)

        result = legacy_cleanup.cleanup(self.base, self_check=False)
        self.assertEqual(len(result["moved"]), 17)
        for name in legacy_cleanup.LEGACY_MODULES:
            self.assertFalse((self.base / (name + ".py")).exists(), name)
        self.assertEqual(digest(keep), before_keep)
        self.assertEqual(digest(notes), before_notes)
        self.assertEqual({path.name: digest(path) for path in self.app.glob("*.py")}, before_app)
        backup = self.base / result["backup"]
        self.assertTrue((backup / "manifest.json").is_file())
        self.assertEqual(len(list(backup.glob("*.py"))), 17)

        restored = legacy_cleanup.restore_latest(self.base)
        self.assertEqual(len(restored["restored"]), 17)
        for name in legacy_cleanup.LEGACY_MODULES:
            self.assertTrue((self.base / (name + ".py")).is_file(), name)
        self.assertEqual(digest(keep), before_keep)
        self.assertEqual(digest(notes), before_notes)
        self.assertEqual(legacy_cleanup.preview(self.base)["latest_backup"], "")
        with self.assertRaises(legacy_cleanup.LegacyCleanupError):
            legacy_cleanup.restore_latest(self.base)

    def test_missing_app_module_blocks_that_file(self):
        self._legacy_roots()
        (self.app / "ai_ops.py").unlink()
        preview = legacy_cleanup.preview(self.base)
        item = next(item for item in preview["modules"] if item["name"] == "ai_ops")
        self.assertEqual(item["status"], "missing_app")
        result = legacy_cleanup.cleanup(self.base, self_check=False)
        self.assertEqual(len(result["moved"]), 16)
        self.assertTrue((self.base / "ai_ops.py").is_file())
        self.assertFalse((self.base / "account_runtime.py").exists())

    def test_symlink_is_never_followed(self):
        target = self.base / "target.py"
        target.write_text("TARGET = 1\n", encoding="utf-8")
        (self.base / "ai_ops.py").symlink_to(target)
        preview = legacy_cleanup.preview(self.base)
        item = next(item for item in preview["modules"] if item["name"] == "ai_ops")
        self.assertEqual(item["status"], "unsafe")
        result = legacy_cleanup.cleanup(self.base, self_check=False)
        self.assertNotIn("ai_ops", result["moved"])
        self.assertTrue(target.is_file())
        self.assertTrue((self.base / "ai_ops.py").is_symlink())

    def test_self_check_failure_restores_every_moved_file(self):
        self._legacy_roots()
        before = {name: digest(self.base / (name + ".py")) for name in legacy_cleanup.LEGACY_MODULES}
        with mock.patch.object(legacy_cleanup, "_self_check", side_effect=RuntimeError("import failed")):
            with self.assertRaises(legacy_cleanup.LegacyCleanupError):
                legacy_cleanup.cleanup(self.base, self_check=True)
        for name in legacy_cleanup.LEGACY_MODULES:
            self.assertTrue((self.base / (name + ".py")).is_file(), name)
            self.assertEqual(digest(self.base / (name + ".py")), before[name], name)

    def test_restore_refuses_to_overwrite(self):
        self._legacy_roots()
        result = legacy_cleanup.cleanup(self.base, self_check=False)
        (self.base / "ai_ops.py").write_text("NEW = 1\n", encoding="utf-8")
        with self.assertRaises(legacy_cleanup.LegacyCleanupError):
            legacy_cleanup.restore_latest(self.base)
        self.assertEqual((self.base / "ai_ops.py").read_text(encoding="utf-8"), "NEW = 1\n")
        self.assertTrue((self.base / result["backup"] / "manifest.json").is_file())


if __name__ == "__main__":
    unittest.main()
