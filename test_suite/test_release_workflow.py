"""Execute the real release YAML offline in throw-away Git repositories.

Only the workflow and release helpers are read from the project. All source
files, Git refs and release uploads are fixtures; nothing contacts GitHub.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile

try:
    import yaml
except ImportError:
    yaml = None

ROOT = Path(__file__).resolve().parents[1]
EXPRESSION = re.compile(r"\$\{\{\s*(.*?)\s*\}\}")
TOOLS = ("python3", "bash", "gzip", "tar", "sha256sum")


class WorkflowSandbox:
    """A checkout, a bare local origin, and an allowlisted child environment."""

    def __init__(self, case, workflow, version="1.0.4", tags=()):
        self.case = case
        self.workflow = workflow
        self.version = version
        self.temp = tempfile.TemporaryDirectory(prefix="tg-release-workflow-")
        case.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.remote = self.base / "origin.git"
        self.seed = self.base / "seed"
        self.repo = self.base / "checkout"
        self.bin = self.base / "bin"
        self.bin.mkdir()
        for name in TOOLS:
            (self.bin / name).symlink_to(shutil.which(name))
        self.git_log = self.base / "git.jsonl"
        self.gh_log = self.base / "gh.jsonl"
        self.summary = self.base / "summary.md"
        self.outputs = {}
        self.results = []
        self.steps = workflow["jobs"]["release"]["steps"]
        self.real_git = shutil.which("git")
        self.env = {
            "PATH": os.pathsep.join((str(self.bin), "/usr/bin", "/bin")),
            "HOME": str(self.base / "home"),
            "XDG_CONFIG_HOME": str(self.base / "home" / "config"),
            "TMPDIR": str(self.base), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
            "LD_LIBRARY_PATH": str(Path(sys.executable).resolve().parent.parent / "lib"),
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ALLOW_PROTOCOL": "file", "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "Offline Release Test",
            "GIT_AUTHOR_EMAIL": "release-test@example.invalid",
            "GIT_COMMITTER_NAME": "Offline Release Test",
            "GIT_COMMITTER_EMAIL": "release-test@example.invalid",
            "GITHUB_REF": "refs/heads/main",
            "GITHUB_REPOSITORY": "offline-fixture/TG-Persona",
            "GITHUB_STEP_SUMMARY": str(self.summary),
            "GH_TOKEN": "offline-fake-token-not-a-secret",
            "MOCK_GIT_LOG": str(self.git_log), "MOCK_GH_LOG": str(self.gh_log),
            "MOCK_ORIGIN": str(self.remote), "REAL_GIT": self.real_git,
        }
        Path(self.env["HOME"]).mkdir()
        self.git("init", "--bare", "-q", str(self.remote))
        self.seed.mkdir()
        self.git("init", "-q", "-b", "main", str(self.seed))
        files = {
            "VERSION": version + "\n",
            "CHANGELOG.md": (
                "# 更新日志\n\n"
                "## 1.0.4 · 2026-12-03\n### 修复\n- current feature\n\n"
                "## 1.0.3 · 2026-12-02\n### 新增\n- interim update\n\n"
                "## 1.0.2 · 2026-12-01\n### 优化\n- already released\n"
            ),
            "README.md": "# Fixture\n\n![version](https://img.shields.io/badge/version-v" + version + "-blue)\n",
            "main.py": "FIXTURE = 'main fixture, no application imports'\n",
            "updater.py": "FIXTURE = 'updater fixture, no network'\n",
            "app/__init__.py": "",
            "app/example.py": "VALUE = 1\n",
        }
        for name, content in files.items():
            path = self.seed / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        (self.seed / "release_tools").mkdir()
        for name in ("release_version.py", "sync_readme_version.py", "generate_release_notes.py"):
            shutil.copyfile(ROOT / "release_tools" / name, self.seed / "release_tools" / name)
        self.git("add", ".", cwd=self.seed)
        self.git("commit", "-qm", "fixture: initial source", cwd=self.seed)
        for tag in tags:
            self.git("tag", "-a", tag, "-m", "previous fixture release", cwd=self.seed)
        self.git("remote", "add", "origin", str(self.remote), cwd=self.seed)
        self.git("push", "-q", "origin", "main", "--tags", cwd=self.seed)
        self.git("symbolic-ref", "HEAD", "refs/heads/main", cwd=self.remote)
        self.git("clone", "-q", str(self.remote), str(self.repo))
        self.initial_sha = self.git("rev-parse", "HEAD", cwd=self.repo).stdout.strip()
        self.git("checkout", "-q", "--detach", self.initial_sha, cwd=self.repo)
        self.initial_tags = self.remote_tags()
        self._write_mocks()

    def git(self, *args, cwd=None):
        return subprocess.run([self.real_git, *args], cwd=cwd or self.base,
                              env=self.env, text=True, capture_output=True,
                              check=True, timeout=30)

    def _write_mocks(self):
        git_mock = '''import json, os, subprocess, sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ['MOCK_GIT_LOG'], 'a') as stream:
    stream.write(json.dumps({'argv': args, 'cwd': os.getcwd()}) + '\\n')
if args and args[0] == 'push':
    if any(arg == '-f' or arg.startswith(('--force', '+')) for arg in args):
        sys.exit('offline mock: force pushes are forbidden')
    if 'origin' not in args:
        sys.exit('offline mock: only local origin is allowed')
    remote = subprocess.check_output([os.environ['REAL_GIT'], 'remote', 'get-url', 'origin'], text=True).strip()
    if Path(remote).resolve() != Path(os.environ['MOCK_ORIGIN']).resolve():
        sys.exit('offline mock: non-fixture remote is forbidden')
sys.exit(subprocess.call([os.environ['REAL_GIT'], *args]))
'''
        gh_mock = '''import json, os, subprocess, sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ['MOCK_GH_LOG'], 'a') as stream:
    stream.write(json.dumps({'argv': args, 'token': os.environ.get('GH_TOKEN'), 'cwd': os.getcwd()}) + '\\n')
if args[:2] != ['release', 'create'] or '--verify-tag' not in args:
    sys.exit('offline mock: expected release create --verify-tag')
tag = args[2]
subprocess.check_call([os.environ['REAL_GIT'], '--git-dir', os.environ['MOCK_ORIGIN'],
                       'rev-parse', '--verify', 'refs/tags/' + tag], stdout=subprocess.DEVNULL)
assets = ['dist/TG-Persona-' + tag + '.tar.gz', 'dist/TG-Persona-' + tag + '.zip', 'dist/SHA256SUMS.txt']
if not all(asset in args and Path(asset).is_file() for asset in assets):
    sys.exit('offline mock: missing assets')
if args[args.index('--repo') + 1] != 'offline-fixture/TG-Persona':
    sys.exit('offline mock: wrong repository')
if os.environ.get('GH_TOKEN') != 'offline-fake-token-not-a-secret':
    sys.exit('offline mock: fake token missing')
print('offline mock: release created; no HTTP requests')
'''
        for name, code in (("git", git_mock), ("gh", gh_mock)):
            path = self.bin / name
            path.write_text("#!" + sys.executable + "\n" + code, encoding="utf-8")
            path.chmod(0o755)

    def resolve(self, expression):
        if expression == "github.token":
            return self.env["GH_TOKEN"]
        match = re.fullmatch(r"steps\.([\w-]+)\.outputs\.([\w-]+)", expression)
        if match:
            return self.outputs[match[1]][match[2]]
        raise AssertionError("Unsupported workflow expression: " + expression)

    def execute(self, ref="refs/heads/main", before_step=None):
        self.env["GITHUB_REF"] = ref
        for index, step in enumerate(self.steps):
            if "run" not in step:
                action = step.get("uses", "")
                self.case.assertTrue(action.startswith(("actions/checkout@", "actions/setup-python@")))
                continue
            if before_step:
                before_step(self, step)
            env = dict(self.env)
            for key, value in {**self.workflow["jobs"]["release"].get("env", {}),
                               **step.get("env", {})}.items():
                env[key] = EXPRESSION.sub(lambda m: self.resolve(m[1]), str(value))
            script = step["run"]
            self.case.assertNotRegex(script, EXPRESSION)
            self.case.assertNotRegex(script, r"\bpip(?:3)?\s+install\b")
            output = self.base / ("step-%d.out" % index)
            output.write_text("")
            env["GITHUB_OUTPUT"] = str(output)
            result = subprocess.run(
                [str(self.bin / "bash"), "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
                cwd=self.repo, env=env, text=True, capture_output=True, timeout=30)
            self.results.append((step, result))
            if "id" in step:
                self.outputs[step["id"]] = dict(line.split("=", 1) for line in
                                               output.read_text().splitlines() if "=" in line)
            if result.returncode:
                return result
        return result

    def remote_sha(self):
        return self.git("rev-parse", "refs/heads/main", cwd=self.remote).stdout.strip()

    def remote_tags(self):
        return self.git("tag", "--list", cwd=self.remote).stdout.splitlines()

    def calls(self, kind):
        path = self.git_log if kind == "git" else self.gh_log
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def advance_main(self):
        (self.seed / "concurrent.txt").write_text("new commit while release is packaging\n")
        self.git("add", ".", cwd=self.seed)
        self.git("commit", "-qm", "concurrent: main advanced", cwd=self.seed)
        self.git("push", "-q", "origin", "main", cwd=self.seed)
        return self.remote_sha()


@unittest.skipUnless(yaml is not None, "PyYAML missing; workflow CI must install pyyaml to execute offline release tests")
class ReleaseWorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        missing = [name for name in ("git", *TOOLS) if not shutil.which(name)]
        if missing:
            raise unittest.SkipTest("Offline workflow tools missing: " + ", ".join(missing))
        # BaseLoader keeps the YAML 1.1 key 'on' and every env value a string.
        cls.workflow = yaml.load((ROOT / ".github/workflows/release.yml").read_text(), Loader=yaml.BaseLoader)

    def sandbox(self, **kwargs):
        return WorkflowSandbox(self, self.workflow, **kwargs)

    def test_syntax_step_compiles_app_package(self):
        scripts = "\n".join(str(step.get("run", "")) for step in self.workflow["jobs"]["release"]["steps"])
        self.assertIn("compileall -q app", scripts)

    def assert_released(self, box, result):
        self.assertEqual(result.returncode, 0, "\n".join(
            step.get("name", "") + "\n" + run.stdout + run.stderr for step, run in box.results))
        self.assertEqual(len(box.results), sum("run" in step for step in box.steps))
        version, sha = box.version, box.initial_sha
        tag = "v" + version
        self.assertEqual(box.outputs["ver"], {"tag": tag, "sha": sha})
        self.assertEqual(box.git("rev-parse", tag + "^{}", cwd=box.remote).stdout.strip(), sha)
        self.assertEqual(box.git("cat-file", "-t", "refs/tags/" + tag, cwd=box.remote).stdout.strip(), "tag")

        dist = box.repo / "dist"
        tar_path = dist / ("TG-Persona-" + tag + ".tar.gz")
        zip_path = dist / ("TG-Persona-" + tag + ".zip")
        with tarfile.open(tar_path, "r:gz") as archive:
            self.assertEqual(archive.extractfile("tg-persona/VERSION").read(), (version + "\n").encode())
            tar_main = archive.extractfile("tg-persona/main.py").read()
        with zipfile.ZipFile(zip_path) as archive:
            self.assertEqual(archive.read("tg-persona/VERSION"), (version + "\n").encode())
            self.assertEqual(archive.read("tg-persona/main.py"), tar_main)
        self.assertEqual(tar_main, box.git("show", sha + ":main.py", cwd=box.repo).stdout.encode())
        checksums = dict(line.split(None, 1)[::-1] for line in (dist / "SHA256SUMS.txt").read_text().splitlines())
        self.assertEqual(checksums, {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                                     for path in (tar_path, zip_path)})

        notes = (dist / "CHANGELOG.md").read_text().strip()
        annotation = box.git("for-each-ref", "--format=%(contents)", "refs/tags/" + tag, cwd=box.remote)
        self.assertEqual(annotation.stdout.strip(), notes)
        gh = box.calls("gh")
        self.assertEqual(len(gh), 1)
        args = gh[0]["argv"]
        self.assertEqual(args[:3], ["release", "create", tag])
        self.assertIn("--verify-tag", args)
        self.assertEqual(gh[0]["token"], box.env["GH_TOKEN"])
        self.assertEqual(args[args.index("--notes-file") + 1], "dist/CHANGELOG.md")
        self.assertEqual(args[args.index("--title") + 1], "TG Persona " + tag)
        self.assertIn("releases/tag/" + tag, box.summary.read_text())
        pushes = [call["argv"] for call in box.calls("git") if call["argv"][:1] == ["push"]]
        self.assertEqual(pushes, [["push", "origin", "refs/tags/" + tag]])

    def assert_rejected_before_push(self, box, result, message):
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(message, result.stderr)
        self.assertFalse((box.repo / "dist").exists())
        self.assertEqual(box.remote_sha(), box.initial_sha)
        self.assertEqual(box.remote_tags(), box.initial_tags)
        self.assertEqual(box.calls("gh"), [])
        self.assertFalse(any(call["argv"][:1] == ["push"] for call in box.calls("git")))

    def test_publishes_committed_version_and_uses_all_unreleased_notes(self):
        box = self.sandbox(tags=("v1.0.2",))
        self.assert_released(box, box.execute())
        self.assertEqual(box.remote_sha(), box.initial_sha)
        self.assertEqual(box.remote_tags(), ["v1.0.2", "v1.0.4"])
        notes = (box.repo / "dist/CHANGELOG.md").read_text()
        self.assertIn("current feature", notes)
        self.assertIn("interim update", notes)
        self.assertNotIn("already released", notes)

    def test_archives_use_trigger_commit_when_worktree_and_main_change(self):
        box = self.sandbox()
        advanced = []

        def change_after_version_check(sandbox, step):
            if "git archive" in step["run"]:
                (sandbox.repo / "VERSION").write_text("9.9.9\n")
                (sandbox.repo / "main.py").write_text("DIRTY = True\n")
                advanced.append(sandbox.advance_main())

        self.assert_released(box, box.execute(before_step=change_after_version_check))
        self.assertEqual(advanced, [box.remote_sha()])
        self.assertNotEqual(box.remote_sha(), box.initial_sha)

    def test_tag_created_concurrently_is_not_overwritten(self):
        box = self.sandbox()
        tag_ref = "refs/tags/v" + box.version
        existing = []

        def create_conflicting_tag(sandbox, step):
            if "git push" in step["run"]:
                sandbox.git("tag", "-a", "v" + box.version, "-m", "concurrent tag", cwd=sandbox.seed)
                sandbox.git("push", "-q", "origin", tag_ref, cwd=sandbox.seed)
                existing.append(sandbox.git("rev-parse", tag_ref, cwd=sandbox.remote).stdout)

        result = box.execute(before_step=create_conflicting_tag)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(existing, [box.git("rev-parse", tag_ref, cwd=box.remote).stdout])
        self.assertEqual(box.remote_sha(), box.initial_sha)
        self.assertEqual(box.calls("gh"), [])

    def test_non_main_dispatch_is_rejected_before_version_or_push(self):
        for ref in ("refs/heads/dev", "refs/tags/v1.0.4", "refs/pull/1/merge", "main"):
            with self.subTest(ref=ref):
                box = self.sandbox()
                self.assert_rejected_before_push(box, box.execute(ref=ref), "请在 main 分支触发")
                self.assertEqual(len(box.results), 1)
                self.assertEqual(box.outputs, {})

    def test_existing_tag_is_rejected_before_packaging(self):
        box = self.sandbox(tags=("v1.0.4",))
        self.assert_rejected_before_push(box, box.execute(), "版本 v1.0.4 已存在")

    def test_invalid_version_file_is_rejected_before_packaging(self):
        box = self.sandbox(version="1.0")
        self.assert_rejected_before_push(box, box.execute(), "VERSION 格式错误")

    def test_stale_readme_badge_is_rejected_without_rewriting_it(self):
        box = self.sandbox()
        readme = box.repo / "README.md"
        stale = readme.read_text().replace("version-v1.0.4", "version-v1.0.3")
        readme.write_text(stale)
        self.assert_rejected_before_push(box, box.execute(), "README 版本徽章不是")
        self.assertEqual(readme.read_text(), stale)

    def test_workflow_is_manual_and_checks_out_the_trigger_commit(self):
        self.assertEqual(set(self.workflow["on"]), {"workflow_dispatch"})
        self.assertFalse(self.workflow["on"]["workflow_dispatch"])
        self.assertEqual(self.workflow["permissions"]["contents"], "write")
        self.assertEqual(self.workflow["concurrency"], {
            "group": "tg-persona-release-main", "cancel-in-progress": "false",
        })
        steps = self.workflow["jobs"]["release"]["steps"]
        checkouts = [step for step in steps if step.get("uses", "").startswith("actions/checkout@")]
        self.assertEqual(len(checkouts), 1)
        self.assertEqual(checkouts[0]["with"]["ref"], "${{ github.sha }}")
        self.assertEqual(checkouts[0]["with"]["fetch-depth"], "0")


if __name__ == "__main__":
    unittest.main()
