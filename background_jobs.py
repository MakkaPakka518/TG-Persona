"""可持久化的面板后台任务。

只用于“点击后可以离开前台”的长动作：接口先登记任务并立即返回 job_id，
前端轮询 /api/jobs/{id}。任务状态落 root 库，服务重启后不会永远停在 running。
"""
from __future__ import annotations

import hashlib
import json
import logging
import secrets
import sqlite3
import time
from contextlib import closing

log = logging.getLogger("persona.background_jobs")

ACTIVE_STATUSES = ("queued", "running")
RETENTION_SECONDS = 7 * 24 * 3600
MAX_RESULT_BYTES = 2 * 1024 * 1024

_SCHEMA = """
CREATE TABLE IF NOT EXISTS background_jobs (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    target TEXT NOT NULL DEFAULT '',
    params_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    stage TEXT NOT NULL DEFAULT '',
    progress INTEGER NOT NULL DEFAULT 0,
    result_json TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    created_at INTEGER NOT NULL,
    started_at INTEGER NOT NULL DEFAULT 0,
    finished_at INTEGER NOT NULL DEFAULT 0
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_background_jobs_active
    ON background_jobs(account_id, kind, target, params_hash)
    WHERE status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS idx_background_jobs_account_created
    ON background_jobs(account_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_background_jobs_status_finished
    ON background_jobs(status, finished_at);
"""


def _text(value, limit=1200):
    text = str(value or "").strip()
    return text[:limit]


def _exception_text(error):
    detail = getattr(error, "detail", None)
    if isinstance(detail, dict):
        detail = detail.get("message") or detail.get("error") or json.dumps(detail, ensure_ascii=False)
    return _text(detail or error or "后台任务失败")


def _successful_result(result):
    if not isinstance(result, dict):
        return False
    if "ok" in result:
        return bool(result["ok"])
    nested = result.get("result")
    return isinstance(nested, dict) and bool(nested.get("ok") or nested.get("already"))


class JobStore:
    def __init__(self, db_path):
        self.db_path = str(db_path)

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=10, check_same_thread=False)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=8000")
        return db

    def init(self):
        """建表、收尾上次进程遗留的 running 任务，并清理过期记录。"""
        with closing(self._connect()) as db:
            db.executescript(_SCHEMA)
            db.commit()
        self.recover_interrupted()
        self.prune()

    def recover_interrupted(self):
        now = int(time.time())
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT id FROM background_jobs WHERE status IN ('queued','running')"
            ).fetchall()
            if not rows:
                return 0
            db.execute(
                "UPDATE background_jobs SET status='failed', stage='', progress=0, "
                "error=?, finished_at=? WHERE status IN ('queued','running')",
                ("服务重启，后台任务已中断，请重试", now),
            )
            db.commit()
        log.warning("标记 %s 个重启遗留后台任务为失败", len(rows))
        return len(rows)

    def prune(self):
        cutoff = int(time.time()) - RETENTION_SECONDS
        with closing(self._connect()) as db:
            db.execute(
                "DELETE FROM background_jobs WHERE status IN ('done','failed') AND finished_at<?",
                (cutoff,),
            )
            db.commit()

    @staticmethod
    def _params_hash(params):
        raw = json.dumps(params or {}, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]

    @staticmethod
    def _public(row):
        if row is None:
            return None
        item = dict(row)
        item["queued"] = item.get("status") == "queued"
        item["running"] = item.get("status") == "running"
        item["done"] = item.get("status") == "done"
        item["failed"] = item.get("status") == "failed"
        raw = item.pop("result_json", "") or ""
        try:
            item["result"] = json.loads(raw) if raw else None
        except (TypeError, ValueError):
            item["result"] = None
        item.pop("params_hash", None)
        return item

    def get(self, job_id, account_id):
        job_id = str(job_id or "").strip()
        if not job_id:
            return None
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM background_jobs WHERE id=? AND account_id=?",
                (job_id, str(account_id or "")),
            ).fetchone()
        return self._public(row)

    def start(self, runtime, kind, target, params, runner, dedupe_seconds=0, title="", *, active_by_target=False):
        """登记并启动任务；同账号同参数的活动任务直接复用。

        dedupe_seconds>0 时，最近成功完成的同参数任务也会复用，用于写操作：
        页面报 Load failed 后用户再点一次，不会重复写库/发送/签到。
        """
        now = int(time.time())
        account_id = str(runtime.id)
        kind = str(kind or "").strip()
        target = str(target or "").strip()
        params_hash = self._params_hash(params)
        job_id = "%s-%s" % (int(time.time()), secrets.token_hex(6))
        active_sql = ("SELECT * FROM background_jobs WHERE account_id=? AND kind=? AND target=? "
                      "AND status IN ('queued','running') "
                      + ("" if active_by_target else "AND params_hash=? ")
                      + "ORDER BY created_at DESC LIMIT 1")
        active_args = (account_id, kind, target) + (() if active_by_target else (params_hash,))
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(active_sql, active_args).fetchone()
            if row is not None:
                db.commit()
                return self._public(row)
            if int(dedupe_seconds or 0) > 0:
                row = db.execute(
                    "SELECT * FROM background_jobs WHERE account_id=? AND kind=? AND target=? "
                    "AND params_hash=? AND status IN ('done','failed') AND finished_at>=? "
                    "ORDER BY finished_at DESC, rowid DESC LIMIT 1",
                    (account_id, kind, target, params_hash, now - int(dedupe_seconds)),
                ).fetchone()
                previous = self._public(row)
                if previous and previous["done"] and _successful_result(previous["result"]):
                    db.commit()
                    return previous
            db.execute(
                "INSERT INTO background_jobs(id,account_id,kind,title,target,params_hash,"
                "status,stage,progress,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (job_id, account_id, kind, _text(title, 120), target, params_hash,
                 "queued", "queued", 0, now),
            )
            db.commit()
        except sqlite3.IntegrityError:
            # 并发点击被 partial unique index 拦住时，返回已有活动任务。
            try:
                db.rollback()
            except Exception:
                pass
            row = db.execute(active_sql, active_args).fetchone()
            if row is not None:
                return self._public(row)
            raise
        finally:
            db.close()

        try:
            task = runtime.spawn(self._execute(job_id, runner))
            task.add_done_callback(lambda finished: self._finish_if_cancelled(job_id, finished))
        except BaseException as error:
            self._finish(job_id, "failed", error="后台任务启动失败：" + _exception_text(error))
            raise
        log.info("后台任务已登记 id=%s kind=%s account=%s", job_id, kind, account_id)
        return self.get(job_id, account_id)

    def _finish_if_cancelled(self, job_id, task):
        # 任务甚至可能在协程的第一行之前被取消。
        if task.cancelled():
            self._finish(job_id, "failed", error="账号已停止，后台任务已取消", stage="cancelled")
            log.warning("后台任务取消 id=%s", job_id)

    async def _execute(self, job_id, runner):
        try:
            self._update(job_id, status="running", stage="running", progress=5,
                         started_at=int(time.time()))
            result = await runner()
            self._finish(job_id, "done", result=result, stage="done", progress=100)
            log.info("后台任务完成 id=%s", job_id)
        except Exception as error:  # noqa: BLE001
            self._finish(job_id, "failed", error=_exception_text(error), stage="failed")
            log.warning("后台任务失败 id=%s: %s", job_id, _exception_text(error))

    def _update(self, job_id, **fields):
        allowed = {key: value for key, value in fields.items()
                   if key in ("status", "stage", "progress", "started_at", "finished_at")}
        if not allowed:
            return
        sql = "UPDATE background_jobs SET " + ",".join(key + "=?" for key in allowed) + " WHERE id=?"
        with closing(self._connect()) as db:
            db.execute(sql, (*allowed.values(), job_id))
            db.commit()

    def _finish(self, job_id, status, result=None, error="", stage="", progress=0):
        raw = ""
        if result is not None:
            try:
                raw = json.dumps(result, ensure_ascii=False, default=str)
            except (TypeError, ValueError):
                raw = json.dumps({"ok": False, "error": "后台任务结果无法序列化"}, ensure_ascii=False)
            if len(raw.encode("utf-8")) > MAX_RESULT_BYTES:
                raw = json.dumps({"ok": False, "error": "后台任务结果过大，未保存"}, ensure_ascii=False)
        with closing(self._connect()) as db:
            db.execute(
                "UPDATE background_jobs SET status=?, stage=?, progress=?, result_json=?, "
                "error=?, finished_at=? WHERE id=? AND status IN ('queued','running')",
                (status, stage or status, int(progress or 0), raw, _text(error),
                 int(time.time()), job_id),
            )
            db.commit()
