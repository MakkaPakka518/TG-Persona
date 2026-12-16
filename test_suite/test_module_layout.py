"""模块迁移边界与旧版清理白名单的回归测试。"""
import ast
from pathlib import Path
import importlib.util
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app import legacy_cleanup  # noqa: E402


class ModuleLayoutTests(unittest.TestCase):
    def test_cleanup_list_has_exact_modules(self):
        self.assertEqual(len(legacy_cleanup.LEGACY_MODULES), 17)
        self.assertEqual(len(set(legacy_cleanup.LEGACY_MODULES)), 17)
        for name in legacy_cleanup.LEGACY_MODULES:
            self.assertTrue((ROOT / "app" / (name + ".py")).is_file(), name)

    def test_root_python_files_are_classified(self):
        root_modules = {path.stem for path in ROOT.glob("*.py")}
        allowed = {Path(name).stem for name in legacy_cleanup.KEEP_ROOT}
        self.assertEqual(root_modules, allowed)
        for name in legacy_cleanup.LEGACY_MODULES:
            self.assertFalse((ROOT / (name + ".py")).exists(), name)

    def test_app_python_files_are_classified(self):
        app_modules = {path.stem for path in (ROOT / "app").glob("*.py")}
        allowed = set(legacy_cleanup.LEGACY_MODULES) | {"__init__", "legacy_cleanup",
                                                     "cf_diag", "human_mouse", "chat_evolution"}
        self.assertEqual(app_modules, allowed)

    def test_no_bare_imports_of_moved_modules(self):
        names = set(legacy_cleanup.LEGACY_MODULES)
        offenders = []
        for path in list(ROOT.glob("*.py")) + list((ROOT / "app").glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name.split(".")[0] in names:
                            offenders.append((path.name, alias.name))
                elif isinstance(node, ast.ImportFrom) and node.level == 0:
                    if (node.module or "").split(".")[0] in names:
                        offenders.append((path.name, node.module))
        self.assertEqual(offenders, [])

    def test_import_specs_resolve_inside_app_package(self):
        for name in legacy_cleanup.LEGACY_MODULES:
            spec = importlib.util.find_spec("app." + name)
            self.assertIsNotNone(spec, name)
            self.assertEqual(Path(spec.origin).resolve().parent,
                             (ROOT / "app").resolve(), name)


if __name__ == "__main__":
    unittest.main()
