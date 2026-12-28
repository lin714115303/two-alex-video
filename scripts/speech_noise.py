"""Flag noisy intervals before mixing and after export. Never infer a listening pass."""
import argparse
import json
import tempfile
import wave
from pathlib import Path

from media_common import digest, identity, read_json, run, tool, write_json


def filter_tool(binary=None):
    from platform_support import is_windows
    cached = Path.home()/'.cache/two-alex-video/bin'/('deep-filter.exe' if is_windows() else 'deep-filter')
    return tool('deep-filter', binary or (cached if cached.is_file() else None))


def scan(media):
    import numpy as np
    # 100 ms windows, rectangular bins at 10 Hz, Hann smoothing.
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp)/'scan.wav'
        run([tool('ffmpeg'), '-nostdin', '-v', 'error', '-xerror', '-i', media,
             '-map', '0:a:0', '-ac', '1', '-ar', '16000', wav])
        rows = []
        with wave.open(str(wav)) as stream:
            window = np.hanning(1600)
            while raw := stream.readframes(1600*200):
                x = np.frombuffer(raw, '<i2').astype(float)/32768
                frames = np.pad(x, (0, -len(x) % 1600)).reshape(-1, 1600)
                power = abs(np.fft.rfft(frames*window))**2 * (2/1600**2/.375)
                rows.append(np.column_stack([power[:, 1:10].sum(1), power[:, 18:400].sum(1),
                                             power[:, 400:750].sum(1), (frames**2).mean(1)]))
            duration = stream.getnframes()/16000
    if not rows:
        raise ValueError('Empty speech track')
    levels = 10*np.log10(np.maximum(1e-12, np.vstack(rows)))
    low, speech, high, rms = levels.T
    flags = []
    def flag(kind, mask):
        indices = np.flatnonzero(mask)
        for group in np.split(indices, np.flatnonzero(np.diff(indices)>3)+1):
            if group.size:
                flags.append(dict(kind=kind, start=round(int(group[0])/10, 2),
                                  end=min(duration, (int(group[-1])+1)/10)))
    flag('low_frequency', (low > -38) & (low > speech-8))
    flag('high_frequency', (high > -42) & (high > speech-3))
    floor, loud = np.percentile(rms, [10, 90])
    if loud < -55:
        flag('weak_or_silent', rms < -55)
    elif floor > -38 and loud-floor < 18:
        flag('persistent_background_or_dense_speech', rms < floor+2)
    return dict(duration=duration, rms_dbfs_p10=round(float(floor), 2),
                rms_dbfs_p90=round(float(loud), 2), candidates=sorted(flags, key=lambda f:f['start']),
                listening='pending')


def check(media, directory):
    """Keep noise checks outside creative approval signatures, including legacy builds."""
    src = identity(media)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory/(src['sha256']+'.json')
    version = digest(__file__)
    report = {}
    if path.exists():
        try:
            report = read_json(path)
        except (ValueError, UnicodeError):
            pass
    if not (isinstance(report, dict) and report.get('scanner') == version
            and report.get('media') == src and isinstance(report.get('candidates'), list)):
        report = dict(scanner=version, media=src, **scan(media))
        write_json(path, report)
    return dict(report=str(path.resolve()), candidates=len(report['candidates']), listening='pending')


def clean(media, folder, mode, binary=None):
    """Work only on an isolated speech source, never replace the input or a previous take."""
    import numpy as np
    model = filter_tool(binary)
    version = run([model, '-V']).strip()
    folder = Path(folder)
    cutoff, attenuation = {'gentle': (65, 12), 'wind': (93, 30)}[mode]
    # One fresh take per attempt. Leave headroom and add tail context for delay compensation.
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        source, filtered = tmp/'speech.wav', tmp/'out'/'speech.wav'
        run([tool('ffmpeg'), '-nostdin', '-v', 'error', '-xerror', '-i', media, '-map', '0:a:0',
             '-af', f'aformat=sample_rates=48000:channel_layouts=mono,volume=-7dB,highpass=f={cutoff}:p=2',
             '-c:a', 'pcm_s16le', source])
        with wave.open(str(source)) as inp:
            n = inp.getnframes()
            data = inp.readframes(n)
        if not n:
            raise ValueError('Empty speech track')
        with wave.open(str(source), 'wb') as out:
            out.setparams((1, 2, 48000, 0, 'NONE', 'NONE'))
            out.writeframes(data + bytes(9600*2))
        run([model, '-D', '-a', str(attenuation), '-o', filtered.parent, source])
        with wave.open(str(filtered)) as inp:
            if (inp.getnchannels(), inp.getsampwidth(), inp.getframerate()) != (1, 2, 48000) or inp.getnframes()<n:
                raise ValueError('Denoiser changed format or lost the tail')
            y = np.frombuffer(inp.readframes(n), '<i2').astype(float)
        peak = float(abs(y).max())
        if not 0 < peak < 32767:
            raise ValueError('Silent or clipped result; inspect input and retry with adjusted levels')
        gain = min(10**(7/20), 0.89*32767/peak)
        folder.mkdir(parents=True, exist_ok=False)
        voice = folder/'voice.wav'
        with wave.open(str(voice), 'wb') as out:
            out.setparams((1, 2, 48000, 0, 'NONE', 'NONE'))
            out.writeframes((gain*y).round().astype('<i2').tobytes())
    result = dict(source=identity(media), voice=identity(voice), samples=n, model=version, mode=mode,
                  highpass_hz=cutoff, attenuation_limit_db=attenuation, gain=gain,
                  before=check(media, folder/'checks'), after=check(voice, folder/'checks'),
                  listening='pending')
    write_json(folder/'denoise.json', result)
    return result


if __name__ == '__main__':
    from platform_support import cli_errors
    cli_errors()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('media', type=Path)
    parser.add_argument('directory', type=Path)
    parser.add_argument('--mode', choices=['check','gentle','wind'], default='check')
    parser.add_argument('--binary')
    args = parser.parse_args()
    result = (check(args.media, args.directory) if args.mode == 'check'
              else clean(args.media, args.directory, args.mode, args.binary))
    print(json.dumps(result, ensure_ascii=False))
