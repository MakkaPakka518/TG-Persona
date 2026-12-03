import importlib.util
from pathlib import Path
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    'release_notes', ROOT / 'release_tools/generate_release_notes.py')
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)

SAMPLE = '''# 更新日志

## 2.8.4 · 2026-12-03
### 新增
- current

## 2.8.3 · 2026-12-02
### 修复
- middle

## 2.8.2 · 2026-12-01
### 优化
- old

## 2.7.9 · 2026-11-30
### 修复
- before previous tag
'''


class ReleaseNotesTests(unittest.TestCase):
    def test_previous_tag_is_numeric_and_below_current(self):
        tags = ['v2.8.1', 'v2.7.9', 'beta', 'v2.8.10', 'v2.9.0']
        self.assertEqual(MODULE.previous_tag('2.8.4', tags), 'v2.8.1')
        self.assertEqual(MODULE.previous_tag('2.9.0', tags), 'v2.8.10')
        self.assertEqual(MODULE.previous_tag('2.7.0', tags), '')

    def test_notes_include_every_section_since_previous_tag(self):
        notes = MODULE.render_notes(SAMPLE, 'v2.8.4', 'v2.7.9')
        self.assertIn('## 2.8.4', notes)
        self.assertIn('## 2.8.3', notes)
        self.assertIn('## 2.8.2', notes)
        self.assertNotIn('## 2.7.9', notes)
        self.assertIn('自 2.7.9 以来的更新', notes)

    def test_first_release_only_uses_current_section(self):
        notes = MODULE.render_notes(SAMPLE, '2.8.4')
        self.assertIn('## 2.8.4', notes)
        self.assertNotIn('## 2.8.3', notes)

    def test_missing_current_entry_returns_empty(self):
        self.assertEqual(MODULE.render_notes(SAMPLE, '9.9.9', '2.8.4'), '')

    def test_cli_writes_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'CHANGELOG.md').write_text(SAMPLE, encoding='utf-8')
            output = root / 'dist/CHANGELOG.md'
            import subprocess, sys
            subprocess.run([sys.executable, str(ROOT / 'release_tools/generate_release_notes.py'),
                            '--current', 'v2.8.4', '--output', str(output)],
                           cwd=root, check=True, capture_output=True)
            self.assertIn('## 2.8.4', output.read_text(encoding='utf-8'))


if __name__ == '__main__':
    unittest.main()
