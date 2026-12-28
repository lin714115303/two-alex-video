"""Small OS boundary shared by all workflows; no network or shell evaluation."""
import errno
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import time
import subprocess


def is_windows():
    return platform.system() == 'Windows'


def configure_console():
    # Redirected Windows Python otherwise commonly uses a legacy code page.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='replace')


def runtime_python(runtime):
    return Path(runtime) / ('Scripts/python.exe' if is_windows() else 'bin/python')


def lock_file(stream, blocking=True):
    """Exclusive process lock held until the stream closes (including on crash).

    Callers open persistent lock files in a+b mode, never truncate or delete
    them. Windows locks byte zero; POSIX uses flock to retain old lock semantics.
    """
    if not is_windows():
        import fcntl
        fcntl.flock(stream.fileno(), fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        return
    import msvcrt
    # Windows permits byte-range locks beyond EOF, including empty lock files.
    # Do not write a sentinel before acquisition: concurrent starters could race.
    while True:
        stream.seek(0)
        try:
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            return
        except OSError as exc:
            if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                raise
            if not blocking:
                raise BlockingIOError(errno.EAGAIN, 'Project lock is held by another process') from exc
            time.sleep(.05)


def command_argv(cmd):
    """Run npm's Windows shims through Node so user text never enters cmd.exe."""
    argv = [str(x) for x in cmd]
    if not is_windows() or not argv:
        return argv
    executable = Path(shutil.which(argv[0]) or argv[0])
    if executable.suffix.lower() == '.ps1':
        raise RuntimeError('请使用 Node 实际入口或 npm 的 .cmd 启动器，不直接运行 PowerShell 脚本')
    if executable.suffix.lower() not in ('.cmd', '.bat'):
        return argv
    name = executable.stem.lower()
    packages = {'mmx': 'mmx-cli', 'npm': 'npm', 'npx': 'npm', 'hyperframes': 'hyperframes', 'remotion': '@remotion/cli'}
    package = packages.get(name)
    node = executable.parent/'node.exe'
    node = str(node) if node.is_file() else shutil.which('node')
    if package and node:
        modules = executable.parent.parent if executable.parent.name == '.bin' else executable.parent/'node_modules'
        folder = modules/package
        manifest = folder/'package.json'
        if manifest.is_file():
            bins = json.loads(manifest.read_text(encoding='utf-8')).get('bin', {})
            entry = bins.get(name) if isinstance(bins, dict) else bins
            if isinstance(entry, str):
                script = (folder/entry).resolve()
                if folder.resolve() in script.parents and script.is_file():
                    return [node, str(script), *argv[1:]]
    raise RuntimeError('Windows 无法解析此启动器，请检查 Node 与本项目 node_modules。 Use node.exe plus the actual CLI JS '
                       'entrypoint, or install the CLI using npm; arbitrary .cmd/.bat adapters are unsupported.')


def default_font():
    """Find the requested font only; do not substitute another typeface."""
    explicit = os.environ.get('DINGTALK_FONT')
    if explicit:
        return str(Path(explicit).expanduser())
    if is_windows():
        roots = [Path(os.environ.get('LOCALAPPDATA', Path.home()/'AppData/Local'))/'Microsoft/Windows/Fonts',
                 Path(os.environ.get('WINDIR', 'C:/Windows'))/'Fonts']
    elif platform.system() == 'Darwin':
        roots = [Path.home()/'Library/Fonts', Path('/Library/Fonts')]
    else:
        roots = [Path.home()/'.local/share/fonts', Path.home()/'.fonts', Path('/usr/share/fonts/truetype')]
    names = ('DingTalk JinBuTi.ttf', 'DingTalk-JinBuTi.ttf', 'DingTalk JinBuTi Regular.ttf')
    for root in roots:
        for name in names:
            path = root/name
            if path.is_file():
                return str(path)
    return str(roots[0]/names[0])


def environment():
    if platform.system() == 'Linux' and ('microsoft' in platform.release().lower() or os.environ.get('WSL_DISTRO_NAME')):
        return 'WSL'
    return platform.system()


def reserved_name(name):
    import ntpath
    from pathlib import PureWindowsPath
    if hasattr(ntpath, 'isreserved'):
        return ntpath.isreserved(name)
    return PureWindowsPath(name).is_reserved()


def cli_errors():
    """Standalone commands only. Keep the underlying cause and a nonzero exit."""
    configure_console()
    def show(kind, error, trace):
        if os.environ.get('ALEX_DEBUG') or not isinstance(error, (OSError, ValueError, RuntimeError, ImportError, KeyError, subprocess.SubprocessError)):
            return sys.__excepthook__(kind, error, trace)
        if isinstance(error, (ImportError, ModuleNotFoundError)):
            hint = '依赖无法加载，请用运行此命令的 Python 执行 scripts/check_environment.py'
        elif isinstance(error, FileExistsError):
            hint = '目标已存在，请使用全新目录或文件名，保留旧工程'
        elif isinstance(error, PermissionError):
            hint = '检查读写权限、文件占用和安全软件，关闭占用成片的播放器后重试'
        elif isinstance(error, FileNotFoundError):
            hint = '找不到文件或程序，请检查当前系统的路径和 PATH，Windows 与 WSL 不共用虚拟环境'
        elif isinstance(error, subprocess.TimeoutExpired):
            hint = '运行超时，请检查工具是否可用、资源及日志'
        elif isinstance(error, (ValueError, KeyError)):
            hint = '请核对配置、输入和审核证据，使用 UTF-8 JSON'
        else:
            hint = '本步骤失败，请核对运行环境与下方原因，详见 references/installation.md'
        print(f'{hint}。{kind.__name__}: {error}',file=sys.stderr)
    sys.excepthook = show
