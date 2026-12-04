"""AI 写任务必须带快照的严格回归。"""
import ast
import asyncio
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
import unittest

from test_task_management import FIXTURE

ROOT = Path(__file__).resolve().parents[1]
COLS = FIXTURE["_AUTO_COLS"]
Auto = FIXTURE["AutoIn"]


class HTTPException(Exception):
    def __init__(self, status_code, detail):
        self.status_code, self.detail = status_code, detail


def load_snapshot_functions():
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    wanted = {"_save_ai_snapshot", "_ai_update_task_with_snapshot", "rollback_ai_config"}
    nodes = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted:
            node.decorator_list = []
            nodes.append(node)
    namespace = {
        "AutoIn": Auto, "_valid_auto": FIXTURE["_valid_auto"], "_auto_vals": FIXTURE["_auto_vals"],
        "_AUTO_COLS": COLS, "HTTPException": HTTPException, "json": json, "time": __import__("time"),
        "SimpleNamespace": SimpleNamespace,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "<snapshot-test>", "exec"), namespace)
    return namespace


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.conn = sqlite3.connect(":memory:")
        self.conn.row_factory = sqlite3.Row
        fields = ",".join(col + " TEXT" for col in COLS.split(","))
        self.conn.executescript(
            "CREATE TABLE automations(id INTEGER PRIMARY KEY AUTOINCREMENT," + fields + ");"
            "CREATE TABLE ai_config_snapshots(task_id INTEGER PRIMARY KEY,created_at INTEGER NOT NULL DEFAULT 0,"
            "source TEXT NOT NULL DEFAULT '',before_json TEXT NOT NULL DEFAULT '{}');"
            "CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT);")
        base = Auto(name="测试任务", target="@example_bot", command="/start")
        values = FIXTURE["_auto_vals"](base)
        self.conn.execute("INSERT INTO automations(" + COLS + ") VALUES(" + ",".join("?" for _ in values) + ")", values)
        self.conn.commit()
        self.aid = 1
        self.ns = load_snapshot_functions()
        self.ns.update(get_account_db=lambda: self.conn,
                       get_runtime=lambda: SimpleNamespace(auto_tasks=set()),
                       _reset_auto_schedule=lambda aid: None)

    def tearDown(self):
        self.conn.close()

    def value(self, col):
        return self.conn.execute("SELECT " + col + " FROM automations WHERE id=?", (self.aid,)).fetchone()[0]

    def test_update_writes_snapshot_and_rollback_restores(self):
        self.ns["_ai_update_task_with_snapshot"](self.aid, {"command_delay": 5, "retries": 3}, "AI 测试")
        snap = self.conn.execute("SELECT * FROM ai_config_snapshots WHERE task_id=?", (self.aid,)).fetchone()
        self.assertIsNotNone(snap)
        self.assertEqual(snap["source"], "AI 测试")
        before = json.loads(snap["before_json"])
        self.assertAlmostEqual(float(before["command_delay"]), 1.6)
        self.assertAlmostEqual(float(self.value("command_delay")), 5)
        asyncio.run(self.ns["rollback_ai_config"](self.aid))
        self.assertAlmostEqual(float(self.value("command_delay")), 1.6)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM ai_config_snapshots WHERE task_id=?", (self.aid,)).fetchone())

    def test_snapshot_failure_rolls_back_the_update(self):
        def fail(*args, **kwargs):
            raise RuntimeError("snapshot failed")
        self.ns["_save_ai_snapshot"] = fail
        with self.assertRaises(RuntimeError):
            self.ns["_ai_update_task_with_snapshot"](self.aid, {"command_delay": 7}, "AI 测试")
        self.assertAlmostEqual(float(self.value("command_delay")), 1.6)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM ai_config_snapshots WHERE task_id=?", (self.aid,)).fetchone())


if __name__ == "__main__":
    unittest.main()
