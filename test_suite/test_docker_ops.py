"""Docker 数据卷/停机配置自检的纯解析测试。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import docker_ops


NAMED = (
    "36 35 98:0 /var/lib/docker/volumes/tgp-data/_data /app/data rw,relatime "
    "- ext4 /dev/vda1 rw\n"
)
ANONYMOUS = (
    "36 35 98:0 /var/lib/docker/volumes/"
    "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef/_data "
    "/app/data rw,relatime - ext4 /dev/vda1 rw\n"
)


class MountParseTests(unittest.TestCase):
    def test_named_volume_is_not_anonymous(self):
        mount = docker_ops.parse_mountinfo(NAMED)
        self.assertTrue(mount["mounted"])
        self.assertEqual(mount["volume_name"], "tgp-data")
        self.assertFalse(mount["anonymous"])

    def test_anonymous_volume_is_flagged(self):
        mount = docker_ops.parse_mountinfo(ANONYMOUS)
        self.assertTrue(mount["mounted"])
        self.assertTrue(mount["anonymous"])
        self.assertEqual(len(mount["volume_name"]), 64)

    def test_missing_mount_is_reported(self):
        mount = docker_ops.parse_mountinfo("1 2 3:4 / / ext4 rw - ext4 /dev/vda1 rw\n")
        self.assertFalse(mount["mounted"])
        self.assertEqual(mount["volume_name"], "")


class ConfigStatusTests(unittest.TestCase):
    def test_old_stopwaitsecs_is_not_synced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, target = root / "source.conf", root / "target.conf"
            source.write_text("[program:x]\nstopwaitsecs=60\n", encoding="utf-8")
            target.write_text("[program:x]\nstopwaitsecs=10\n", encoding="utf-8")
            status = docker_ops.config_status(source, target)
            self.assertFalse(status["synced"])
            self.assertEqual(status["source_stopwaitsecs"], 60)
            self.assertEqual(status["target_stopwaitsecs"], 10)

    def test_matching_config_is_synced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, target = root / "source.conf", root / "target.conf"
            source.write_text("[program:x]\nstopwaitsecs=60\n", encoding="utf-8")
            target.write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
            self.assertTrue(docker_ops.config_status(source, target)["synced"])


class DiagnoseTests(unittest.TestCase):
    def test_docker_anonymous_volume_gets_migration_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docker").mkdir()
            source = root / "docker/supervisord.conf"
            target = root / "supervisord.conf"
            source.write_text("[program:x]\nstopwaitsecs=60\n", encoding="utf-8")
            target.write_text("[program:x]\nstopwaitsecs=10\n", encoding="utf-8")
            with patch.dict(os.environ, {"TG_DEPLOY_MODE": "docker", "HOSTNAME": "abc123"}):
                data = docker_ops.diagnose(base=root, data_dir=root / "data",
                                           mountinfo_text=ANONYMOUS,
                                           supervisor_target=target)
        self.assertTrue(data["docker"])
        self.assertTrue(data["data"]["anonymous"])
        self.assertFalse(data["supervisor"]["synced"])
        self.assertIn("0123456789abcdef", data["commands"]["volume"])
        self.assertIn("docker stop abc123", data["commands"]["volume"])
        self.assertIn("docker restart abc123", data["commands"]["supervisor"])

    def test_non_docker_hides_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.dict(os.environ, {"TG_DEPLOY_MODE": ""}):
                data = docker_ops.diagnose(base=root, data_dir=root / "data",
                                           mountinfo_text=NAMED,
                                           supervisor_target=root / "missing")
        self.assertFalse(data["docker"])
        self.assertEqual(data["commands"], {})


if __name__ == "__main__":
    unittest.main()
