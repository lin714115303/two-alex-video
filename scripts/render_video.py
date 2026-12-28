#!/usr/bin/env python3
"""Render source shots atomically; resume unchanged clips and the final export."""
import argparse
import concurrent.futures
import json
import math
from pathlib import Path
from media_common import artifact, cached, concat_line, identity, key, probe, read_json, resolve, run, stream_duration, tool, write_json

from export_settings import encoding_settings, encoder_args, media_summary

def render_plan(planpath, jobs=2, overwrite=False, dry_run=False):
    planpath = Path(planpath).resolve(strict=True); base = planpath.parent
    p = read_json(planpath)
    encoding = encoding_settings(p)
    explicit_encoding = 'encoding' in p
    clip_crf = encoding['intermediate_crf'] if explicit_encoding else p.get('crf', 18)
    w, h, fps = [p.get(k, v) for k, v in [('width', 1920), ('height', 1080), ('fps', 30)]]
    if any(type(x) is not int or x <= 0 for x in [w, h, fps]) or w % 2 or h % 2:
        raise ValueError('Positive integer FPS and positive even dimensions required')
    if not 1 <= jobs <= 4:
        raise ValueError('jobs must be 1..4')
    audio = resolve(base, p['audio']); output = resolve(base, p['output'])
    overlay = resolve(base, p['overlay_video']) if p.get('overlay_video') else None
    segments = p.get('segments', [])
    if not segments:
        raise ValueError('Render plan has no shots')
    sources = {}; prepared = []
    for s in segments:
        source = resolve(base, s['source'])
        if type(s['frames']) is not int or s['frames'] <= 0:
            raise ValueError('Every shot needs a positive integer frame count')
        if s.get('kind', 'video') not in ['image', 'video']:
            raise ValueError('Unsupported shot kind')
        if source not in sources:
            sources[source] = {'identity': identity(source)}
            if s.get('kind', 'video') == 'video':
                m = probe(source); v = next(x for x in m['streams'] if x['codec_type'] == 'video')
                sources[source].update(width=v['width'], height=v['height'], duration=stream_duration(m))
        meta = sources[source]
        if s.get('kind', 'video') == 'video':
            start, end = float(s.get('start', 0)), float(s['end'])
            if not all(math.isfinite(x) for x in [start, end]) or not 0 <= start < end <= meta['duration']+.001:
                raise ValueError('Source range exceeds the VIDEO stream duration')
            if s.get('timing') == 'realtime' and abs((end-start)-s['frames']/fps) > .00001:
                raise ValueError('Realtime presenter shots must match their original audio duration')
            crop = s.get('crop')
            if crop and (len(crop) != 4 or any(type(x) is not int for x in crop) or min(crop[:2]) <= 0
                         or min(crop[2:]) < 0 or crop[0]+crop[2] > meta['width'] or crop[1]+crop[3] > meta['height']):
                raise ValueError('Crop exceeds source frame bounds')
        scale = s.get('scale')
        if scale and (len(scale) != 2 or any(type(x) is not int or (x <= 0 and x != -2) for x in scale)
                      or scale == [-2, -2]):
            raise ValueError('scale needs two dimensions; at most one may be -2')
        if s.get('position') and (len(s['position']) != 2 or any(type(x) is not int or x < 0 for x in s['position'])):
            raise ValueError('position requires two nonnegative pixel coordinates')
        relevant = {k: s[k] for k in ['kind', 'frames', 'start', 'end', 'crop', 'scale', 'position', 'timing'] if k in s}
        prepared.append({'source': source, 'shot': s, 'request': {'version': 2, 'source': meta['identity'],
                         'shot': relevant, 'width': w, 'height': h, 'fps': fps,
                         'crf': clip_crf, 'background': p.get('background', '0x101723')}})
        if explicit_encoding:
            prepared[-1]['request']['scale_flags'] = 'lanczos'
    frames = sum(s['frames'] for s in segments); duration = frames/fps
    if output in set(sources) | {audio, overlay}:
        raise ValueError('Export would overwrite a source artifact')
    if abs(stream_duration(probe(audio), 'audio')-duration) > max(.08, 1/fps):
        raise ValueError('Narration and picture duration differ; repair measured timing before export')
    if overlay:
        m = probe(overlay); v = next(x for x in m['streams'] if x['codec_type'] == 'video')
        if (v['width'], v['height']) != (w, h) or abs(stream_duration(m)-duration) > max(.08, 1/fps):
            raise ValueError('Graphics track size or duration does not match the timeline')
    if dry_run:
        return {'dry_run': True, 'segments': len(segments), 'duration_seconds': duration,
                'frames': frames, 'output': str(output), 'encoding': encoding}
    ff = tool('ffmpeg'); work = resolve(base, p.get('workdir', 'render'))
    clips = work/'clips'; clips.mkdir(parents=True, exist_ok=True)
    def render(item):
        s, request, src = item['shot'], item['request'], item['source']
        path = clips/f'{key(request)[:28]}.mp4'
        def build(tmp):
            cmd = [ff, '-v', 'error', '-y']; vf = []
            if s.get('kind', 'video') == 'image':
                cmd += ['-loop', '1', '-framerate', str(fps), '-i', src]
            else:
                span = s['end']-s.get('start', 0)
                cmd += ['-ss', str(s.get('start', 0)), '-t', str(span), '-i', src]
                vf.append('setpts=PTS-STARTPTS' if s.get('timing') == 'realtime' else
                          f'setpts=(PTS-STARTPTS)/{span/(s["frames"]/fps):.12f}')
            vf.append(f'fps={fps}')
            if s.get('crop'):
                vf.append('crop='+':'.join(map(str, s['crop'])))
            if s.get('scale'):
                vf.append('scale='+':'.join(map(str, s['scale']))+(':flags=lanczos' if explicit_encoding else ''))
            else:
                vf.append(f'scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2'+(':flags=lanczos' if explicit_encoding else ''))
            pos = s.get('position', ['(ow-iw)/2', '(oh-ih)/2'])
            vf += [f'pad={w}:{h}:{pos[0]}:{pos[1]}:color={p.get("background", "0x101723")}',
                   'setsar=1', 'tpad=stop_mode=clone:stop_duration=0.1']
            cmd += ['-an', '-vf', ','.join(vf), '-frames:v', str(s['frames']), '-c:v', 'libx264',
                    '-preset', 'fast', '-crf', str(clip_crf), '-threads', '2', '-pix_fmt', 'yuv420p',
                    '-video_track_timescale', '15360', tmp]
            run(cmd)
            meta = probe(tmp); video = next(x for x in meta['streams'] if x['codec_type'] == 'video')
            if int(video.get('nb_frames', 0)) != s['frames']:
                raise RuntimeError('Source shot yielded too few frames; do not conceal it with a long frozen tail')
        return path, artifact(path, request, build)
    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        rendered = list(pool.map(render, prepared))
    picture = work/'picture.mp4'; listing = work/'picture.ffconcat'
    listing.write_text('\n'.join(concat_line(x[0]) for x in rendered)+'\n', encoding='utf-8')
    picture_status = artifact(picture, {'clips': [identity(x[0]) for x in rendered], 'version': 2},
        lambda tmp: run([ff, '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', listing,
                         '-an', '-c:v', 'copy', tmp]))
    request = {'version': 2, 'picture': identity(picture), 'audio': identity(audio),
               'overlay': identity(overlay) if overlay else None, 'fps': fps,
               'frames': frames, 'crf': p.get('crf', 18)}
    if explicit_encoding:
        request['encoding'] = encoding
    cache_key = key(request)
    if output.exists() and not cached(output, cache_key) and not overwrite:
        try:
            same_export = read_json(output.with_name(output.name+'.cache.json'))['key'] == cache_key
        except (OSError, KeyError, ValueError):
            same_export = False
        if not same_export:
            raise FileExistsError('Choose a new versioned output path or pass --overwrite explicitly')
    def finish(tmp):
        cmd = [ff, '-v', 'error', '-y', '-reinit_filter', '0', '-i', picture]
        if overlay:
            cmd += ['-reinit_filter', '0', '-i', overlay, '-i', audio, '-filter_complex',
                    f'[0:v]setpts=N/({fps}*TB)[base];[1:v]setpts=N/({fps}*TB)[g];'
                    '[base][g]overlay=0:0:format=auto,format=yuv420p[v]',
                    '-map', '[v]', '-map', '2:a:0']
            cmd += encoder_args(encoding) + ['-threads', '4', '-r', str(fps),
                    '-fps_mode', 'cfr', '-frames:v', str(frames)]
        else:
            cmd += ['-i', audio, '-map', '0:v:0', '-map', '1:a:0']
            if explicit_encoding:
                cmd += encoder_args(encoding) + ['-threads', '4', '-pix_fmt', 'yuv420p',
                        '-r', str(fps), '-fps_mode', 'cfr', '-frames:v', str(frames)]
            else:
                cmd += ['-c:v', 'copy']
        cmd += ['-t', str(duration), '-c:a', 'aac', '-b:a', str(encoding['audio_bitrate']), '-ar', '48000',
                '-movflags', '+faststart', tmp]
        run(cmd)
        v = next(x for x in probe(tmp)['streams'] if x['codec_type'] == 'video')
        if int(v.get('nb_frames', 0)) != frames:
            raise RuntimeError('Export frame count differs from the measured timeline')
    export_status = artifact(output, request, finish)
    report = {'output': str(output), 'duration_seconds': duration, 'frames': frames,
              'source_videos': [str(x) for x, m in sources.items() if 'duration' in m],
              'segments': len(segments), 'clip_files': [str(x[0]) for x in rendered],
              'clips_built': sum(x[1] == 'built' for x in rendered),
              'clips_cached': sum(x[1] == 'cached' for x in rendered),
              'picture': picture_status, 'export': export_status,
              'encoding': encoding, 'media': media_summary(output)}
    write_json(work/'render-report.json', report)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('plan', type=Path); p.add_argument('--jobs', type=int, default=2)
    p.add_argument('--overwrite', action='store_true'); p.add_argument('--dry-run', action='store_true')
    args = p.parse_args()
    print(json.dumps(render_plan(args.plan, args.jobs, args.overwrite, args.dry_run), ensure_ascii=False, indent=2))


if __name__ == '__main__':
    from platform_support import cli_errors
    cli_errors()
    main()
