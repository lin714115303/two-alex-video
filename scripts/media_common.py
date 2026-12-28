"""Shared local media, atomic-cache and subprocess utilities (stdlib only)."""
import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from platform_support import command_argv, configure_console, is_windows

configure_console()

SKILL = Path(__file__).resolve().parent.parent


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.partial')
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    os.replace(tmp, path)


def key(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def identity(path):
    p = Path(path).resolve(strict=True)
    return {'path': str(p), 'sha256': digest(p)}


def tool(name, override=None):
    if override:
        p = Path(override).expanduser().resolve(strict=True)
        if not os.access(p, os.X_OK):
            raise ValueError(f'Not executable: {p}')
        return str(p)
    found = shutil.which(name)
    if found:
        return found
    if name == 'mmx' and not is_windows():
        candidates = sorted((Path.home() / '.nvm/versions/node').glob('*/bin/mmx'),
                            key=lambda p: p.stat().st_mtime, reverse=True)
        if candidates:
            return str(candidates[0])
    if sys.platform == 'darwin':
        for prefix in ('/opt/homebrew/bin','/usr/local/bin'):
            fallback = shutil.which(name,path=prefix)
            if fallback:
                return fallback
    raise RuntimeError(f'Missing executable: {name}。请安装对应工具或修正 PATH，重启终端和 Codex 后复查')


def run(cmd, timeout=600):
    result = subprocess.run(command_argv(cmd), capture_output=True, text=True,
                            encoding='utf-8', errors='replace', timeout=timeout)
    if result.returncode:
        raise RuntimeError(result.stderr[-2500:] or f'Command failed: {Path(cmd[0]).name}')
    return result.stdout


def probe(path):
    return json.loads(run([tool('ffprobe'), '-v', 'error', '-show_streams',
                           '-show_format', '-of', 'json', str(path)]))


def stream_duration(meta, kind='video'):
    stream = next((s for s in meta['streams'] if s['codec_type'] == kind), None)
    if stream is None:
        raise ValueError(f'No {kind} stream')
    return float(stream.get('duration') or meta['format']['duration'])


def partial(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path.with_name(path.stem + '.partial' + path.suffix)


def cached(path, cache_key):
    path = Path(path)
    sidecar = path.with_name(path.name + '.cache.json')
    try:
        record = read_json(sidecar)
        return (record['key'] == cache_key and path.is_file()
                and record['sha256'] == digest(path))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def commit(path, cache_key, extra=None):
    path = Path(path)
    write_json(path.with_name(path.name + '.cache.json'),
               {'key': cache_key, 'sha256': digest(path), **(extra or {})})


def artifact(path, request, build):
    """Commit only a successful build. Partial files never count as completed."""
    path = Path(path)
    cache_key = key(request)
    if cached(path, cache_key):
        return 'cached'
    tmp = partial(path)
    build(tmp)
    if not tmp.is_file() or not tmp.stat().st_size:
        raise RuntimeError(f'Empty artifact: {path}')
    os.replace(tmp, path)
    commit(path, cache_key)
    return 'built'


def concat_line(path):
    value = Path(path).resolve().as_posix()
    if '\n' in value or '\r' in value:
        raise ValueError('Newlines in file paths are unsupported')
    # Use an explicit file URL for drive letters in FFmpeg's concat demuxer.
    if is_windows() and len(value)>2 and value[1:3]==':/':
        value='file:'+value
    return "file '" + value.replace("'", "'\\''") + "'"


def require_pillow():
    try:
        import PIL  # noqa: F401
    except ImportError as exc:
        raise RuntimeError('Pillow is unavailable in this Python. Run setup_runtime.py, '
                           'then use the printed Python executable for this skill.') from exc


def resolve(base, value):
    from pathlib import PureWindowsPath
    if not is_windows() and PureWindowsPath(str(value)).drive:
        raise ValueError('当前解释器使用 POSIX 路径。WSL 请使用 /mnt/c/... 或 Linux 路径，勿混用 Windows 盘符')
    p = Path(value).expanduser()
    return (p if p.is_absolute() else Path(base) / p).resolve()
