"""清理旧版根目录模块。

只处理从根目录迁入 app/ 的固定模块。这里不使用目录扫描或通配符：
清理名单是代码常量，避免把用户文件或未来新增模块误删。
"""
from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
APP_DIR = Path(__file__).resolve().parent

# 这个清单必须与实际迁入 app/ 的模块一一对应。
# main.py/updater.py/custom_workflow.py/diagnostics.py 等根目录入口永远不在这里。
LEGACY_MODULES = (
    "account_runtime",
    "ai_ops",
    "ai_control",
    "background_jobs",
    "cf_diag",
    "cf_signin",
    "chat_evolution",
    "human_mouse",
    "data_migration",
    "emby_keepalive",
    "icon_library",
    "instance_metrics",
    "persona_features",
    "persona_store",
    "proxy_kernel",
    "rule_match",
    "server_console",
    "task_management",
    "web_signin_browser",
    "webdav_backup",
)

# 根目录保留的 Python 入口。用于测试对账，清理逻辑不会读取这个集合来删文件。
KEEP_ROOT = (
    "main.py",
    "updater.py",
    "custom_workflow.py",
    "diagnostics.py",
    "docker_ops.py",
    "ai_assistant.py",
    "host_agent.py",
)

BACKUP_ROOT = "data/legacy-cleanup"
LOCK_NAME = "update.lock"


class LegacyCleanupError(RuntimeError):
    """清理或恢复被拒绝。"""


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _regular_file(path):
    try:
        info = path.lstat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode)


def _safe_subdir(base, *parts):
    """创建/校验项目内的真实目录，拒绝符号链接和越界路径。"""
    current = base
    for part in parts:
        current = current / part
        try:
            info = current.lstat()
        except FileNotFoundError:
            try:
                current.mkdir()
            except FileExistsError:
                pass
            except OSError as error:
                raise LegacyCleanupError("清理目录不可创建：%s（%s）" % (
                    current.relative_to(base), error)) from error
            try:
                info = current.lstat()
            except OSError as error:
                raise LegacyCleanupError("清理目录不可读取：%s（%s）" % (
                    current.relative_to(base), error)) from error
        except OSError as error:
            raise LegacyCleanupError("清理目录不可读取：%s（%s）" % (
                current.relative_to(base), error)) from error
        if stat.S_ISLNK(info.st_mode):
            raise LegacyCleanupError("清理目录是符号链接，拒绝操作：%s" %
                                     current.relative_to(base))
        if not stat.S_ISDIR(info.st_mode):
            raise LegacyCleanupError("清理目录不是目录：%s" %
                                     current.relative_to(base))
        try:
            current.resolve().relative_to(base)
        except ValueError as error:
            raise LegacyCleanupError("清理目录越出项目：%s" %
                                     current.relative_to(base)) from error
    return current


def _move_file(source, target):
    """移动文件；Docker 的 data 卷与项目根目录可能跨文件系统。"""
    try:
        os.replace(source, target)
        return
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
    temp = None
    try:
        fd, name = tempfile.mkstemp(prefix=".legacy-move-", dir=str(target.parent))
        os.close(fd)
        temp = Path(name)
        shutil.copy2(source, temp, follow_symlinks=False)
        with temp.open("rb") as handle:
            os.fsync(handle.fileno())
        os.replace(temp, target)
        temp = None
        try:
            source.unlink()
        except OSError:
            # 源文件仍在时不要把目标副本留下，避免同一模块出现两份。
            try:
                target.unlink()
            except OSError:
                pass
            raise
    finally:
        if temp is not None:
            try:
                temp.unlink()
            except OSError:
                pass


def _candidate(base, name):
    root = base / (name + ".py")
    app_file = base / "app" / (name + ".py")
    item = {
        "name": name,
        "size": 0,
        "status": "absent",
        "reason": "",
    }
    if not root.exists() and not root.is_symlink():
        item["reason"] = "根目录没有这个旧文件"
        return item
    if root.is_symlink() or not _regular_file(root):
        item["status"] = "unsafe"
        item["reason"] = "根目录文件不是普通文件，已跳过"
        return item
    item["size"] = root.stat().st_size
    if not app_file.exists() or not _regular_file(app_file):
        item["status"] = "missing_app"
        item["reason"] = "app/ 下没有对应模块，无法确认可安全替换"
        return item
    try:
        compile(app_file.read_bytes(), str(app_file), "exec", dont_inherit=True)
    except (OSError, SyntaxError, ValueError) as error:
        item["status"] = "invalid_app"
        item["reason"] = "app/ 模块无法编译：" + str(error)[:180]
        return item
    item["status"] = "ready"
    item["reason"] = "已确认 app/ 对应模块存在且可编译"
    return item


def preview(base=None):
    base = Path(base or BASE).resolve()
    items = [_candidate(base, name) for name in LEGACY_MODULES]
    ready = [item for item in items if item["status"] == "ready"]
    blocked = [item for item in items if item["status"] not in ("ready", "absent")]
    return {
        "ok": True,
        "modules": items,
        "ready": len(ready),
        "blocked": len(blocked),
        "absent": len([item for item in items if item["status"] == "absent"]),
        "total_bytes": sum(item["size"] for item in ready),
        "can_cleanup": bool(ready),
        "backup_root": BACKUP_ROOT,
        "latest_backup": _latest_backup_name(base),
    }


def _latest_backup_name(base):
    data = base / "data"
    if data.is_symlink():
        return ""
    root = base / BACKUP_ROOT
    if not root.is_dir() or root.is_symlink():
        return ""
    names = []
    for item in root.iterdir():
        if not item.is_dir() or item.is_symlink() or not _valid_backup_name(item.name):
            continue
        # 恢复成功后备份里只剩 manifest，不再提供“恢复上次清理”，
        # 避免按钮一直可点、点了却因根目录已存在同名文件而失败。
        if any(item.glob("*.py")):
            names.append(item.name)
    return max(names) if names else ""


def _valid_backup_name(name):
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return False
    return name.replace("-", "").isdigit()


def _new_backup_dir(base):
    root = _safe_subdir(base, "data", "legacy-cleanup")
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for attempt in range(100):
        name = stamp if attempt == 0 else "%s-%d" % (stamp, attempt)
        target = root / name
        try:
            target.mkdir()
            return target
        except FileExistsError:
            continue
    raise LegacyCleanupError("无法创建清理备份目录")


def _lock(base):
    data = _safe_subdir(base, "data")
    try:
        fd = os.open(str(data / LOCK_NAME), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    except OSError as error:
        raise LegacyCleanupError("更新锁文件不安全：%s" % error) from error
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise LegacyCleanupError("更新锁文件不安全")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return fd
    except BlockingIOError:
        os.close(fd)
        raise LegacyCleanupError("更新或清理正在进行，请稍后再试") from None
    except BaseException:
        os.close(fd)
        raise


def _unlock(fd):
    fcntl.flock(fd, fcntl.LOCK_UN)
    os.close(fd)


def _write_manifest(path, base, moved):
    payload = {
        "created_at": int(time.time()),
        "base": str(base),
        "modules": list(LEGACY_MODULES),
        "files": moved,
    }
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def _restore_files(base, backup_dir, files):
    checked = []
    for item in files:
        name = str(item.get("name") or "")
        if name not in LEGACY_MODULES:
            raise LegacyCleanupError("备份清单包含非白名单模块，拒绝恢复")
        source = backup_dir / (name + ".py")
        target = base / (name + ".py")
        if not _regular_file(source):
            raise LegacyCleanupError("备份文件缺失：" + name)
        if target.exists() or target.is_symlink():
            raise LegacyCleanupError("根目录已存在同名文件，拒绝覆盖：" + name)
        checked.append((name, source, target))
    restored = []
    for name, source, target in checked:
        _move_file(source, target)
        restored.append(name)
    return restored


def _self_check(base):
    names = ", ".join("app." + name for name in LEGACY_MODULES)
    code = "import " + names
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(base),
        capture_output=True,
        text=True,
        timeout=120,
    )
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "导入失败").strip()
        raise LegacyCleanupError("导入自检失败：" + detail[-800:])


def cleanup(base=None, self_check=True):
    base = Path(base or BASE).resolve()
    fd = _lock(base)
    try:
        # 拿到更新锁后重新检查，避免预览和清理之间文件被换掉。
        report = preview(base)
        ready = [item for item in report["modules"] if item["status"] == "ready"]
        if not ready:
            return {
                "ok": True,
                "moved": [],
                "skipped": [item for item in report["modules"] if item["status"] != "absent"],
                "backup": "",
                "freed_bytes": 0,
            }
        backup_dir = _new_backup_dir(base)
        manifest_files = [
            {"name": item["name"], "size": item["size"],
             "sha256": _sha256(base / (item["name"] + ".py"))}
            for item in ready
        ]
        _write_manifest(backup_dir / "manifest.json", base, manifest_files)
        moved = []
        try:
            for item in ready:
                name = item["name"]
                source = base / (name + ".py")
                target = backup_dir / (name + ".py")
                # 再次确认不是符号链接或目录，拒绝跟随任何替换。
                if source.is_symlink() or not _regular_file(source):
                    raise LegacyCleanupError("根目录文件已变化，停止清理：" + name)
                _move_file(source, target)
                moved.append(name)
            if self_check:
                _self_check(base)
        except BaseException as error:
            try:
                _restore_files(base, backup_dir,
                               [item for item in manifest_files if item["name"] in moved])
                shutil.rmtree(backup_dir, ignore_errors=True)
            except BaseException as restore_error:
                raise LegacyCleanupError(
                    "清理失败且自动恢复失败，请手动从 %s 恢复：%s" %
                    (backup_dir.relative_to(base), restore_error)
                ) from error
            raise LegacyCleanupError("清理失败，已从备份恢复：" + str(error)[:800]) from error
        return {
            "ok": True,
            "moved": moved,
            "skipped": [item for item in report["modules"]
                        if item["status"] not in ("ready", "absent")],
            "backup": str(backup_dir.relative_to(base)),
            "freed_bytes": sum(item["size"] for item in ready),
        }
    finally:
        _unlock(fd)


def restore_latest(base=None):
    base = Path(base or BASE).resolve()
    fd = _lock(base)
    try:
        report = preview(base)
        latest = report.get("latest_backup") or ""
        if not latest:
            raise LegacyCleanupError("没有可恢复的清理记录")
        backup_dir = base / BACKUP_ROOT / latest
        if not backup_dir.is_dir() or backup_dir.is_symlink():
            raise LegacyCleanupError("清理备份目录不安全")
        manifest_path = backup_dir / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise LegacyCleanupError("清理备份清单不可读取") from error
        files = manifest.get("files") if isinstance(manifest, dict) else None
        if not isinstance(files, list):
            raise LegacyCleanupError("清理备份清单格式不对")
        restored = _restore_files(base, backup_dir, files)
        return {"ok": True, "restored": restored, "backup": str(backup_dir.relative_to(base))}
    finally:
        _unlock(fd)
