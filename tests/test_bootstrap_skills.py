import importlib.util
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

SPEC = importlib.util.spec_from_file_location('bootstrap_skills',
    Path(__file__).resolve().parents[1]/'scripts/bootstrap_skills.py')
boot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(boot)


class BootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.dest = self.root/'skills'
        self.installer = self.root/'installer.py'
        self.installer.write_text('# fake installer for unit tests\n', encoding='utf-8')

    def skill(self, path, name):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('---\nname: ' + name + '\n---\n# Test\n', encoding='utf-8')
        return path

    def test_active_plugin_reused_without_install(self):
        path = self.skill(self.root/'plugin/SKILL.md', 'remotion-best-practices')
        with patch.object(boot.subprocess, 'run') as run:
            result = boot.bootstrap(['remotion-best-practices'], self.dest, [], [path],
                                    self.installer, True)
        self.assertEqual(result['status'], 'skills_present')
        run.assert_not_called()

    def test_install_missing_only_and_resume(self):
        existing = self.skill(self.dest/'gsap-core/SKILL.md', 'gsap-core')
        before = existing.read_bytes()
        def install(argv, **kwargs):
            self.assertIn('skills/gsap-timeline', argv)
            self.assertNotIn('skills/gsap-core', argv)
            self.skill(self.dest/'gsap-timeline/SKILL.md', 'gsap-timeline')
            return subprocess.CompletedProcess(argv, 0, 'installed', '')
        with patch.object(boot.subprocess, 'run', side_effect=install) as run:
            result = boot.bootstrap(['gsap-core', 'gsap-timeline'], self.dest, [], [], self.installer, True)
            again = boot.bootstrap(['gsap-core', 'gsap-timeline'], self.dest, [], [], self.installer, True)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(result['status'], 'skills_present')
        self.assertEqual(again['actions'], [])
        self.assertEqual(existing.read_bytes(), before)

    def test_conflict_never_overwritten(self):
        conflict = self.skill(self.dest/'gsap-core/SKILL.md', 'another-skill')
        before = conflict.read_bytes()
        with patch.object(boot.subprocess, 'run') as run:
            result = boot.bootstrap(['gsap-core'], self.dest, [], [], self.installer, True)
        run.assert_not_called()
        self.assertEqual(result['status'], 'needs_setup')
        self.assertEqual(conflict.read_bytes(), before)

    def test_read_only_missing_and_failed_install_not_passed(self):
        with patch.object(boot.subprocess, 'run') as run:
            result = boot.bootstrap(['gsap-core'], self.dest, [], [])
        run.assert_not_called()
        self.assertEqual(result['missing'], ['gsap-core'])
        self.assertFalse(self.dest.exists())
        with patch.object(boot.subprocess, 'run', return_value=subprocess.CompletedProcess([], 1, '', 'offline')):
            result = boot.bootstrap(['gsap-core'], self.dest, [], [], self.installer, True)
        self.assertEqual(result['status'], 'needs_setup')
        self.assertEqual(result['actions'][0]['status'], 'failed')


if __name__ == '__main__':
    unittest.main()
