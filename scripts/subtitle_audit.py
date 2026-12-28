"""Measured subtitle audit and word-boundary proposals; never rewrites captions."""
import argparse
import json
import re
from pathlib import Path
from media_common import digest, identity, read_json, write_json

STAMP = r'(\d{2,}):(\d{2}):(\d{2}),(\d{3})'


def read_srt(path):
    blocks = re.split(r'\n\s*\n', Path(path).read_text(encoding='utf-8-sig').strip())
    cues = []
    for block in blocks:
        lines = block.splitlines()
        if len(lines) < 3 or not lines[0].isdigit():
            raise ValueError('Invalid SRT cue/number')
        match = re.fullmatch(STAMP + r'\s*-->\s*' + STAMP, lines[1])
        if not match:
            raise ValueError('Invalid SRT timestamp')
        groups = list(map(int, match.groups()))
        if any(groups[n] >= 60 for n in (1, 2, 5, 6)):
            raise ValueError('Invalid SRT minute/second')
        seconds = lambda n: groups[n]*3600+groups[n+1]*60+groups[n+2]+groups[n+3]/1000
        cues.append({'id': int(lines[0]), 'start': seconds(0), 'end': seconds(4),
                     'text': '\n'.join(lines[2:])})
    if not cues: raise ValueError('Empty SRT')
    return cues


def audit(srt, out, duration, font=None, font_size=54, max_width=890,
          alignment=None, base=None, min_hold=.65, max_cps=18):
    cues = read_srt(srt)
    if duration <= 0 or min(font_size, max_width, min_hold, max_cps) <= 0:
        raise ValueError('Audit dimensions and duration must be positive')
    face = None
    if font:
        from PIL import ImageFont
        face = ImageFont.truetype(str(Path(font).expanduser()), round(font_size))
    words, data = [], {}
    if alignment:
        data = read_json(alignment)
        bound = data.get('source_sha256')
        if not bound or not base or bound != digest(base):
            raise ValueError('Alignment requires a matching base source_sha256')
        words = data.get('word_segments', []) or [w for s in data.get('segments', []) for w in s.get('words', [])]
    findings, proposals, protected = [], [], []
    def add(cue, code, severity='warning', **extra):
        findings.append({'cue': cue['id'], 'start': cue['start'], 'end': cue['end'],
                         'code': code, 'severity': severity, **extra})
    previous_end = 0
    seen = set()
    for cue in cues:
        start, end, text = cue['start'], cue['end'], cue['text']
        hold = end-start
        if cue['id'] in seen: add(cue, 'duplicate_id', 'error')
        seen.add(cue['id'])
        if not 0 <= start < end <= duration+.001: add(cue, 'bounds', 'error')
        if start < previous_end-.001: add(cue, 'overlap', 'error')
        previous_end = end
        if '\n' in text: add(cue, 'multiline')
        width = max((face.getlength(t) for t in text.splitlines()), default=0) if face else None
        crowded = width is not None and width > max_width
        if crowded: add(cue, 'overflow', measured_px=round(width, 2), available_px=max_width)
        if hold < min_hold: add(cue, 'short_hold', seconds=hold)
        cps = len(re.sub(r'\s', '', text))/max(.001, hold)
        if cps > max_cps: add(cue, 'reading_rate', characters_per_second=round(cps, 2))
        terms = re.findall(r'\d+(?:\.\d+)?(?:[%°度元万亿秒分钟]+)?|[A-Za-z][A-Za-z0-9._-]*|可能|不一定|并非|不是|不能|不要|没有|未必|不|没', text)
        if terms: protected.append({'cue': cue['id'], 'text': text, 'terms': terms})
        local = [w for w in words if isinstance(w.get('start'), (float, int)) and start <= w['start'] < end]
        low = [w for w in local if w.get('score', 1) < .5 or w.get('end') is None]
        if low: add(cue, 'alignment_uncertain', words=low)
        if crowded:
            boundaries = sorted({w['start'] for w in local if start+min_hold <= w['start'] <= end-min_hold})
            proposals.append({'cue': cue['id'], 'original_text': text, 'apply_automatically': False,
                'candidate_times': boundaries, 'timing_source': 'WhisperX word onsets' if boundaries else 'unavailable',
                'instruction': '结合原声按语义选断点；低置信词需听审。没有词时序时重新对齐，不按字数猜时间。'})
    result = {'schema_version': 1, 'srt': identity(srt), 'base': identity(base) if base else None,
        'alignment': identity(alignment) if alignment else None,
        'metrics': {'font': identity(Path(font).expanduser()) if font else None,
                    'font_size': font_size, 'max_width': max_width, 'duration': duration},
        'cues': cues, 'findings': findings, 'split_proposals': proposals, 'protected_terms': protected,
        'errors': sum(x['severity'] == 'error' for x in findings),
        'warnings': sum(x['severity'] == 'warning' for x in findings),
        'font_measurement': 'measured' if face else 'not_checked',
        'semantic_review': 'pending', 'listening_review': 'pending',
        'review_checklist': ['开头是否具体、有依据，避免空泛铺垫', '否定词、可能性、数字及观点归属是否保留',
             '标题与字幕是否重复；图示是否添加了原片没有的事实', '动画是否解释关系；情绪与过渡是否保留人物',
             '专名英文、长句断点与原声逐句核对']}
    out = Path(out); write_json(out/'subtitle-audit.json', result)
    rows = [f"- 字幕 {f['cue']}（{f['start']:.3f}–{f['end']:.3f}）：{f['severity']} / {f['code']}" for f in findings]
    report = (f"# 字幕与文案检查\n\n{len(cues)} 句；硬错误 {result['errors']} 项，提示 {result['warnings']} 项。"
              '\n\n本报告不修改原字幕；文案优化与听审仍待完成。\n\n' + '\n'.join(rows) +
              '\n\n## 逐项语义核对\n\n' + '\n'.join('- '+x for x in result['review_checklist']) + '\n')
    (out/'字幕与文案检查.md').write_text(report, encoding='utf-8')
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('srt', type=Path)
    p.add_argument('--out', required=True, type=Path); p.add_argument('--duration', type=float, required=True)
    p.add_argument('--font'); p.add_argument('--font-size', type=float, default=54)
    p.add_argument('--max-width', type=float, default=890); p.add_argument('--alignment'); p.add_argument('--base')
    a = p.parse_args(); result = audit(**vars(a))
    print(json.dumps({k: result[k] for k in ('errors', 'warnings', 'semantic_review')}, ensure_ascii=False))
    if result['errors']: raise SystemExit(2)


if __name__ == '__main__':
    from platform_support import cli_errors
    cli_errors()
    main()
