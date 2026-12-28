#!/usr/bin/env python3
"""Discover required skills; install only missing ones with Codex's official installer.

Runtime libraries/models are set up by Codex following references/installation.md.
No writes or network without --install (except an explicitly requested report).
"""
import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys


# Verified official repository snapshots; existing installations are never upgraded.
SOURCES = {
    'greensock/gsap-skills': ('aed9cfd3277740755f6bfc1155c7aa645403b760', (
        'gsap-core', 'gsap-timeline', 'gsap-performance', 'gsap-plugins',
        'gsap-react', 'gsap-frameworks', 'gsap-utils', 'gsap-scrolltrigger')),
    'heygen-com/hyperframes': ('1ec03c4e190fb7262c8ad65884dfd576a81f1ebd', (
        'hyperframes', 'hyperframes-cli', 'hyperframes-registry', 'media-use')),
    'remotion-dev/skills': ('7e541aa4d7361dfaca0780a565a47307eb7bdfbb', (
        'remotion-best-practices', 'remotion-create', 'remotion-markup',
        'remotion-multimedia', 'remotion-render', 'remotion-studio',
        'remotion-captions', 'remotion-docs', 'remotion-interactivity')),
}
# First-stage capability reading; framework helpers are installed only when used.
CORE = ('gsap-core', 'gsap-timeline', 'hyperframes', 'remotion-best-practices')
KNOWN = {name for _, names in SOURCES.values() for name in names}


def discover(roots, files=()):
    """Read immediate skill entries, including symlinks; plugin paths are explicit."""
    candidates = list(files)
    for root in roots:
        if root.is_dir():
            candidates.extend(root.glob('*/SKILL.md'))
    found = {}
    for path in candidates:
        try:
            content = path.read_text(encoding='utf-8-sig')
        except (OSError, UnicodeError):
            continue
        front = re.match(r'\A---\s*\n(.*?)\n---(?:\s|$)', content, re.S)
        name = re.search(r'^name:\s*([^\n]+)', front[1], re.M) if front else None
        if name:
            name = name[1].strip().strip('\"\'').split(':')[-1]
            if name in KNOWN:
                found.setdefault(name, str(path.resolve()))
    return found


def bootstrap(names, destination, roots, files, installer=None, install=False):
    unknown = set(names) - KNOWN
    if unknown:
        raise ValueError('Unknown skills: ' + ', '.join(sorted(unknown)))
    roots = [destination, *roots]
    found = discover(roots, files)
    actions = []
    missing = [name for name in names if name not in found]
    blocked = {name for name in missing if (destination/name).exists()}
    for name in sorted(blocked):
        actions.append({'skill': name, 'status': 'needs_repair',
                        'reason': 'Destination exists without a matching readable SKILL.md; not overwritten'})
    if install and missing:
        if not installer or not installer.is_file():
            actions.append({'status': 'installer_missing',
                            'reason': 'Locate the installed skill-installer helper; see installation.md fallback'})
        else:
            for repo, (ref, available) in SOURCES.items():
                selected = [n for n in missing if n in available and n not in blocked]
                if not selected:
                    continue
                argv = [sys.executable, str(installer), '--repo', repo, '--ref', ref,
                        '--path', *['skills/' + n for n in selected], '--dest', str(destination)]
                action = {'skills': selected, 'repo': repo, 'ref': ref, 'argv': argv}
                try:
                    result = subprocess.run(argv, capture_output=True, text=True,
                                            encoding='utf-8', errors='replace', timeout=300)
                    action.update(returncode=result.returncode, stdout=result.stdout[-8000:],
                                  stderr=result.stderr[-8000:])
                except (OSError, subprocess.TimeoutExpired) as exc:
                    action.update(error=str(exc))
                found = discover(roots, files)
                action['status'] = ('installed' if all(n in found for n in selected)
                                    and action.get('returncode') == 0 else 'failed')
                actions.append(action)
    found = discover(roots, files)
    missing = [n for n in names if n not in found]
    failures = any(a['status'] in ('failed', 'needs_repair') for a in actions)
    return {
        'status': 'skills_present' if not missing and not failures else 'needs_setup',
        'checked_at': datetime.now(timezone.utc).isoformat(),
        'required': list(names), 'found': {n: found[n] for n in names if n in found},
        'missing': missing, 'actions': actions,
        'not_checked': ['Referenced skill content and compatibility',
                        'Python/Node/FFmpeg runtime libraries, models and fonts',
                        'Browser/render and audiovisual review'],
    }


def main():
    codex_home = Path(os.environ.get('CODEX_HOME', str(Path.home()/'.codex'))).expanduser()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install', action='store_true')
    parser.add_argument('--skill', action='append', choices=sorted(KNOWN))
    parser.add_argument('--skills-dir', type=Path, default=codex_home/'skills')
    parser.add_argument('--skill-root', type=Path, action='append', default=[])
    parser.add_argument('--skill-file', type=Path, action='append', default=[],
                        help='Active plugin SKILL.md from the current skill catalog')
    parser.add_argument('--no-default-roots', action='store_true',
                        help='Use only explicit roots/files and destination (isolated setup check)')
    parser.add_argument('--installer', type=Path,
                        default=codex_home/'skills/.system/skill-installer/scripts/install-skill-from-github.py')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    roots = args.skill_root[:]
    if not args.no_default_roots:
        roots += [codex_home/'skills', Path.home()/'.agents/skills', Path.cwd()/'.agents/skills',
                  Path.cwd()/'.codex/skills']
    report = bootstrap(args.skill or CORE, args.skills_dir.expanduser().resolve(),
                       [p.expanduser().resolve() for p in roots],
                       [p.expanduser().resolve() for p in args.skill_file],
                       args.installer.expanduser().resolve(), args.install)
    output = json.dumps(report, ensure_ascii=False, indent=2)
    if args.report:
        path = args.report.expanduser()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('x',encoding='utf-8') as stream: stream.write(output + '\n')
    print(output)
    return 0 if report['status'] == 'skills_present' else 1


if __name__ == '__main__':
    from platform_support import cli_errors
    cli_errors()
    sys.exit(main())
