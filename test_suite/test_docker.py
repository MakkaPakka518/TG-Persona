"""Docker 专属分支的离线回归：不启动容器，只验证路径和环境开关。"""
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import proxy_kernel
import updater
import data_migration
from test_backend import load_backend


class DockerModeTests(unittest.TestCase):
    def test_container_mode_only_when_env_is_docker(self):
        with patch.dict(os.environ, {"TG_DEPLOY_MODE": "docker"}, clear=False):
            self.assertTrue(updater.container_mode())
        with patch.dict(os.environ, {"TG_DEPLOY_MODE": "systemd"}, clear=False):
            self.assertFalse(updater.container_mode())
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TG_DEPLOY_MODE", None)
            self.assertFalse(updater.container_mode())

    def test_relay_dir_can_move_to_persistent_volume(self):
        with patch.dict(os.environ, {"TG_RELAY_DIR": "/app/data/relay"}, clear=False):
            self.assertEqual(proxy_kernel._root(Path("/app")), Path("/app/data/relay"))
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TG_RELAY_DIR", None)
            self.assertEqual(proxy_kernel._root(Path("/app")), Path("/app/relay"))

    def test_dependency_check_uses_real_module_name(self):
        b = load_backend()
        self.assertIn("python_socks", [row[0] for row in b["DEPS_TABLE"]])
        self.assertNotIn("socks", [row[0] for row in b["DEPS_TABLE"]])

    def test_migration_keeps_docker_runtime_dirs(self):
        self.assertTrue({"venv", "deps", "tools", "relay", "friends.md"} <= data_migration.DOCKER_RUNTIME_NAMES)


if __name__ == "__main__":
    unittest.main()
