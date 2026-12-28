"""Offline workflow adapter. Synthetic test audio is not production narration."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

p = argparse.ArgumentParser()
for field in ('stage', 'out', 'source', 'srt', 'design', 'scripts'):
    p.add_argument('--'+field, required=True)
p.add_argument('--av')
p.add_argument('--fail-once')
a = p.parse_args()
sys.path.insert(0, a.scripts)
from media_common import digest, write_json
from speech_design import bind_design

out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
if a.fail_once and not Path(a.fail_once).exists():
    Path(a.fail_once).touch()
    (out/'unfinished.mp4').write_bytes(b'partial')
    raise SystemExit(7)
if a.stage == 'analysis':
    write_json(out/'analysis.json', {'av_sha256':digest(a.av),'srt_sha256': digest(a.srt), 'reviewed_by': 'offline fixture',
        'decisions': [{'cue': 1, 'type': 'author_opinion', 'keep': ['可能', '15度'],
                       'visual': 'Preserve qualifiers; synthetic fixture only'}]})
else:
    slot = '<div data-speech-portrait="alex_comic"></div>' if json.loads(
        Path(a.design).read_text(encoding='utf-8')).get('portrait_mode') == 'alex_comic' else ''
    (out/'index.html').write_text('<html><head></head><body><div class="speech-caption">可能是15度</div>' + slot + '</body></html>', encoding='utf-8')
    bind_design(a.design, out, 'preview' if a.stage == 'styles' else a.stage)
    if a.stage in ('demo', 'full'):
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', a.source, '-c:v', 'libx264',
                        '-threads', '1', '-c:a', 'aac', str(out/'video.mp4')], check=True)
