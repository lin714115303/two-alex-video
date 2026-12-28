"""Real local lock/CLI tests plus explicit Windows-branch simulations."""
import errno
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
import platform_support as ps
from media_common import run


class PlatformSupportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='platform 中文 ')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def test_runtime_paths_match_each_system(self):
        for system, suffix in [('Windows', 'Scripts/python.exe'), ('Darwin', 'bin/python'), ('Linux', 'bin/python')]:
            with patch('platform.system', return_value=system):
                self.assertEqual(ps.runtime_python(self.root), self.root/suffix)

    def test_native_process_lock_rejects_competitor_and_releases_on_exit(self):
        path = self.root/'工程.lock'
        code = ('import sys;sys.path.insert(0,sys.argv[1]);from platform_support import lock_file;'
                'f=open(sys.argv[2],"a+b");lock_file(f,blocking=False);print("acquired",flush=True);'
                'sys.stdin.read()')
        child = subprocess.Popen([sys.executable, '-c', code, str(Path(ps.__file__).parent), str(path)],
                                 stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            self.assertEqual(child.stdout.readline().strip(), 'acquired')
            with path.open('a+b') as lock:
                with self.assertRaises(BlockingIOError): ps.lock_file(lock, blocking=False)
            child.kill(); child.communicate(timeout=10)
            with path.open('a+b') as lock: ps.lock_file(lock, blocking=False)
        finally:
            if child.poll() is None: child.kill()
            child.communicate(timeout=10)

    def test_windows_lock_uses_byte_zero_and_normalizes_contention(self):
        with (self.root/'empty.lock').open('a+b') as stream:
            calls = []
            def locking(fd, mode, size):
                calls.append((fd, mode, size, stream.tell()))
                raise PermissionError(errno.EACCES, 'locked')
            fake = types.SimpleNamespace(LK_NBLCK=2, locking=locking)
            with patch('platform.system', return_value='Windows'), patch.dict(sys.modules, msvcrt=fake):
                with self.assertRaises(BlockingIOError): ps.lock_file(stream, blocking=False)
            self.assertEqual(calls, [(stream.fileno(), 2, 1, 0)])
            self.assertEqual(stream.seek(0, 2), 0)

    def test_windows_blocking_lock_waits_then_acquires(self):
        calls = []
        def locking(*args):
            calls.append(args)
            if len(calls) == 1: raise OSError(errno.EACCES, 'busy')
        fake = types.SimpleNamespace(LK_NBLCK=2, locking=locking)
        with (self.root/'test.lock').open('a+b') as stream:
            with patch('platform.system', return_value='Windows'), patch.dict(sys.modules, msvcrt=fake), patch.object(ps.time, 'sleep') as sleep:
                ps.lock_file(stream)
                self.assertEqual(len(calls), 2)
                sleep.assert_called_once()

    def test_windows_lock_does_not_hide_other_os_errors(self):
        def locking(*args): raise OSError(errno.EBADF, 'invalid descriptor')
        fake = types.SimpleNamespace(LK_NBLCK=2, locking=locking)
        with (self.root/'test.lock').open('a+b') as stream:
            with patch('platform.system', return_value='Windows'), patch.dict(sys.modules, msvcrt=fake):
                with self.assertRaises(OSError) as caught: ps.lock_file(stream)
                self.assertEqual(caught.exception.errno, errno.EBADF)

    def test_windows_npm_arguments_are_not_shell_evaluated(self):
        import shutil
        node = shutil.which('node')
        if not node: self.skipTest('Node is not installed')
        shim = self.root/'mmx.cmd'; shim.write_text('@echo off\n', encoding='utf-8')
        folder = self.root/'node_modules/mmx-cli'; folder.mkdir(parents=True)
        (folder/'package.json').write_text(json.dumps({'bin': {'mmx': 'main.js'}}), encoding='utf-8')
        script = folder/'main.js'; script.write_text('process.stdout.write(JSON.stringify(process.argv.slice(2)))', encoding='utf-8')
        text = '中文 & echo danger | %PATH% !name! "quote" $(test)'
        with patch('platform.system', return_value='Windows'):
            result = run([shim, '--text', text])
        self.assertEqual(json.loads(result), ['--text', text])

    def test_unknown_batch_adapter_is_rejected(self):
        with patch('platform.system', return_value='Windows'):
            with self.assertRaisesRegex(RuntimeError, 'entrypoint'):
                ps.command_argv([self.root/'unknown.cmd', 'hello'])

    def test_font_uses_windows_locations_and_honors_explicit_choice(self):
        font = self.root/'Microsoft/Windows/Fonts/DingTalk JinBuTi.ttf'
        font.parent.mkdir(parents=True); font.write_bytes(b'font fixture')
        env = dict(os.environ); env.pop('DINGTALK_FONT', None); env['LOCALAPPDATA'] = str(self.root)
        with patch('platform.system', return_value='Windows'), patch.dict(os.environ, env, clear=True):
            self.assertEqual(ps.default_font(), str(font))
            with patch.dict(os.environ, DINGTALK_FONT=str(self.root/'explicit.ttf')):
                self.assertEqual(ps.default_font(), str(self.root/'explicit.ttf'))

    def test_all_pipeline_entries_import_without_fcntl(self):
        wrapper = '''import builtins,runpy,sys
from unittest.mock import patch
real=builtins.__import__
def guarded(name,*a,**kw):
    if name=='fcntl': raise ImportError('fcntl unavailable on Windows')
    return real(name,*a,**kw)
sys.path.insert(0,sys.argv[1]); script=sys.argv[2];sys.argv=[script,'--help']
with patch('platform.system',return_value='Windows'),patch('builtins.__import__',side_effect=guarded):
    runpy.run_path(script,run_name='__main__')
'''
        scripts = Path(ps.__file__).parent
        for name in ('run_speech_pipeline.py', 'speech_design.py', 'subtitle_audit.py', 'check_environment.py', 'setup_runtime.py'):
            with self.subTest(entry=name):
                result = subprocess.run([sys.executable, '-c', wrapper, str(scripts), str(scripts/name)], capture_output=True)
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors='replace'))



if __name__ == '__main__': unittest.main()
