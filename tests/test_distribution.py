"""Isolated tests. No third-party installer, real credentials, or project data."""
import os
import json
import sys
import tempfile
import unittest
import stat
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from media_common import read_json, digest, SKILL, resolve
from platform_support import environment, command_argv, reserved_name
from check_environment import check
from verify_delivery import verify,flag_issues
from speech_design import portrait_assets


class Portability(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory(prefix='中文 空格 & ',dir=Path.home() if self._testMethodName=='test_isolation_and_unconfirmed_visibility' else None)
        self.addCleanup(d.cleanup)
        self.dir=Path(d.name)

    def test_utf8_bom(self):
        f=self.dir/'工程.json'
        f.write_text('{"名":"一"}',encoding='utf-8-sig')
        self.assertEqual(read_json(f)['名'],'一')

    def test_windows_npm_project_launcher(self):
        root=self.dir/'node_modules'
        shim=root/'.bin/hyperframes.cmd'
        shim.parent.mkdir(parents=True)
        shim.touch()
        folder=root/'hyperframes'
        folder.mkdir()
        (folder/'package.json').write_text('{"bin":{"hyperframes":"./hf.mjs"}}',encoding='utf-8')
        main=folder/'hf.mjs'
        main.touch()
        with patch('platform_support.is_windows',return_value=True),patch('shutil.which',side_effect=lambda s: 'node.exe' if s=='node' else None):
            self.assertEqual(command_argv([shim,'输入&%TEMP%','|']),['node.exe',str(main.resolve()),'输入&%TEMP%','|'])
            with self.assertRaises(RuntimeError):command_argv(['unknown.ps1'])

    def test_windows_flags(self):
        self.assertEqual(flag_issues(SimpleNamespace(st_file_attributes=1030)),['HIDDEN','SYSTEM','REPARSE_POINT'])
        self.assertEqual(flag_issues(SimpleNamespace(st_flags=0x8000)),['UF_HIDDEN'])
        self.assertTrue(reserved_name('COM1.txt'))
        self.assertTrue(reserved_name('nul'))
        self.assertFalse(reserved_name('普通名称'))

    def test_wsl(self):
        with patch('platform.system',return_value='Linux'),patch('platform.release',return_value='microsoft-standard-WSL2'):
            self.assertEqual(environment(),'WSL')
            with self.assertRaisesRegex(ValueError,'WSL'):resolve(self.dir,'C:/work/file.json')

    def test_isolation_and_unconfirmed_visibility(self):
        a=self.dir/'原文件.mp4'
        b=self.dir/'成片.mp4'
        a.write_bytes(b'synthetic bytes for file checks')
        b.write_bytes(a.read_bytes())
        self.assertEqual(verify(a,b)['visibility'],'pending')
        with self.assertRaises(ValueError):verify(a,a)
        b.write_bytes(b'changed')
        with self.assertRaises(ValueError):verify(a,b)
        b.unlink()
        try:os.link(a,b)
        except OSError:self.skipTest('No hardlink support on this volume')
        with self.assertRaises(ValueError):verify(a,b)

    def test_missing_tools_do_not_pass_or_install(self):
        with patch('check_environment.tool',side_effect=RuntimeError('absent')),patch('subprocess.run') as proc:
            result=check('speech',font=self.dir/'missing.ttf')
            self.assertEqual(result['status'],'needs_setup')
            self.assertTrue(all(c.get('fix') for c in result['checks'] if not c['ok']))
            proc.assert_not_called()

    def test_all_host_assets(self):
        manifest=read_json(SKILL/'assets/sha256.json')
        for name,expected in manifest.items():
            self.assertEqual(digest(SKILL/'assets'/name),expected)
        self.assertEqual(len(portrait_assets({'portrait_mode':'alex_comic'})),2)
        self.assertEqual(portrait_assets({'portrait_mode':'real'}),{})

    def test_tampering(self):
        d=self.dir/'portrait'
        d.mkdir()
        (self.dir/'sha256.json').write_text('{}',encoding='utf-8')
        (d/'alex.png').write_bytes(b'wrong')
        with patch('speech_design.PORTRAIT',d),self.assertRaisesRegex(ValueError,'清单'):
            portrait_assets({'portrait_mode':'alex_comic'})
