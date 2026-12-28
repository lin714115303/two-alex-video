"""Per-project output presets, validated encoder settings and measured file facts."""
import copy
from fractions import Fraction
from pathlib import Path
from media_common import probe

QUALITY_PRESETS = {
    'standard': {'width': 1920, 'height': 1080,
                 'encoding': {'mode': 'crf', 'crf': 18, 'preset': 'fast'}},
    '4k-compact': {'width': 3840, 'height': 2160,
                   'encoding': {'mode': 'crf', 'crf': 18, 'preset': 'medium',
                                'intermediate_crf': 0, 'audio_bitrate': 256000}},
    '4k-high': {'width': 3840, 'height': 2160,
                'encoding': {'mode': 'cbr', 'bitrate': 40000000, 'preset': 'medium',
                             'intermediate_crf': 0, 'audio_bitrate': 256000}},
}


def resolve_video(defaults, supplied, quality=None):
    video = copy.deepcopy(supplied)
    selected = quality if quality is not None else video.get('quality')
    if selected is not None:
        if not isinstance(selected, str) or selected not in QUALITY_PRESETS:
            raise ValueError('quality must be one of: '+', '.join(QUALITY_PRESETS))
        preset = copy.deepcopy(QUALITY_PRESETS[selected])
        if quality is not None:
            # Explicit CLI selection replaces the previous profile, but preserves FPS/timing.
            video.update(preset)
            video.pop('crf', None)
        else:
            for k in ['width', 'height']:
                if k in video and video[k] != preset[k]:
                    raise ValueError('quality dimensions conflict; remove quality for custom dimensions')
            preset['encoding'].update(video.get('encoding', {}))
            video = {**preset, **video, 'encoding': preset['encoding']}
        video['quality'] = selected
    result = {**defaults, **video}
    encoding_settings(result)  # Reject malformed settings before paid synthesis.
    return result


def encoding_settings(video):
    supplied = video.get('encoding', {})
    if not isinstance(supplied, dict):
        raise ValueError('encoding must be an object')
    unknown = set(supplied) - {'mode', 'crf', 'bitrate', 'preset', 'intermediate_crf', 'audio_bitrate'}
    if unknown:
        raise ValueError('Unknown encoding setting: '+', '.join(sorted(unknown)))
    mode = supplied.get('mode', 'crf')
    if mode not in ['crf', 'cbr']:
        raise ValueError('encoding.mode must be crf or cbr')
    settings = {'mode': mode, 'crf': supplied.get('crf', video.get('crf', 18)),
                'preset': supplied.get('preset', 'medium' if mode == 'cbr' else 'fast'),
                'audio_bitrate': supplied.get('audio_bitrate', 192000)}
    settings['intermediate_crf'] = supplied.get('intermediate_crf', 0 if mode == 'cbr' else settings['crf'])
    for k in ['crf', 'intermediate_crf']:
        if type(settings[k]) is not int or not 0 <= settings[k] <= 51:
            raise ValueError(f'encoding.{k} must be an integer from 0 to 51')
    if settings['preset'] not in ['ultrafast', 'superfast', 'veryfast', 'faster', 'fast', 'medium', 'slow', 'slower', 'veryslow']:
        raise ValueError('Unsupported encoding preset')
    if type(settings['audio_bitrate']) is not int or not 32000 <= settings['audio_bitrate'] <= 320000:
        raise ValueError('audio_bitrate must be integer bits/second in 32000..320000')
    if mode == 'cbr':
        bitrate = supplied.get('bitrate')
        if type(bitrate) is not int or not 100000 <= bitrate <= 200000000:
            raise ValueError('encoding.bitrate must be integer bits/second in 100000..200000000')
        settings['bitrate'] = bitrate
    elif 'bitrate' in supplied:
        raise ValueError('encoding.bitrate requires mode cbr; CRF does not promise a fixed bitrate')
    return settings


def encoder_args(settings):
    args = ['-c:v', 'libx264', '-preset', settings['preset']]
    if settings['mode'] == 'crf':
        return args + ['-crf', str(settings['crf'])]
    rate = str(settings['bitrate'])
    # VBR HRD is MP4-compatible; filler maintains the requested transport rate.
    return args + ['-b:v', rate, '-minrate', rate, '-maxrate', rate,
                   '-bufsize', str(settings['bitrate']*2),
                   '-x264-params', 'nal-hrd=vbr:filler=1:force-cfr=1']


def media_summary(path, metadata=None):
    path = Path(path)
    meta = metadata or probe(path)
    video = next((s for s in meta['streams'] if s['codec_type'] == 'video'), {})
    audio = next((s for s in meta['streams'] if s['codec_type'] == 'audio'), {})
    def number(value):
        try:
            return int(value)
        except (TypeError, ValueError):
            return None
    duration = float(meta['format']['duration'])
    return {'width': video.get('width'), 'height': video.get('height'),
            'fps': float(Fraction(video.get('avg_frame_rate', '0/1'))),
            'video_codec': video.get('codec_name'), 'audio_codec': audio.get('codec_name'),
            'duration_seconds': duration, 'size_bytes': path.stat().st_size,
            'size_mb': round(path.stat().st_size/1000000, 2),
            'video_bitrate_bps': number(video.get('bit_rate')),
            'audio_bitrate_bps': number(audio.get('bit_rate')),
            'total_bitrate_bps': number(meta['format'].get('bit_rate')) or round(path.stat().st_size*8/duration)}
