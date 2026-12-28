"""Validate time-bound observations, not a model or an automatic listening pass."""
import argparse
import math
from pathlib import Path
from media_common import digest, probe, read_json, write_json


def validate(record, sha, duration):
    if not isinstance(record, dict) or record.get('source_sha256') != sha:
        raise ValueError('AV observation belongs to another source')
    def note(obj, key):
        value = obj.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError('Missing AV evidence: '+key)
    for key in ('method', 'reviewed_by'):
        note(record, key)
    if record.get('audio_heard') is not True or record.get('frames_seen') is not True:
        raise ValueError('Both audible speech and visible frames required')
    spans = record.get('windows')
    if not isinstance(spans, list) or not spans:
        raise ValueError('No AV windows')
    end = 0
    for row in spans:
        if not isinstance(row, dict):
            raise ValueError('Invalid AV observation')
        a,b = row.get('start'), row.get('end')
        if not all(type(t) in (int,float) and math.isfinite(t) for t in (a,b)):
            raise ValueError('Invalid AV times')
        if a<0 or b<=a or a>end+.05 or b>duration+.05 or b<=end:
            raise ValueError(f'AV coverage gap or invalid order near {end:.3f}s')
        if b-a>30.05:
            raise ValueError('Split AV observations at least every 30 seconds')
        for key in ('heard','seen','decision'):
            note(row,key)
        end=b
    if end < duration-.05:
        raise ValueError(f'AV evidence ends early at {end:.3f}s')
    return len(spans)


if __name__ == '__main__':
    from platform_support import cli_errors
    cli_errors()
    parser=argparse.ArgumentParser()
    parser.add_argument('media',type=Path)
    parser.add_argument('record',type=Path)
    args=parser.parse_args()
    sha=digest(args.media)
    duration=float(probe(args.media)['format']['duration'])
    if not args.record.exists():
        spans=[dict(start=t,end=min(t+20,duration),heard='',seen='',decision='')
               for t in range(0,math.ceil(duration),20)]
        write_json(args.record,dict(source_sha256=sha,method='',reviewed_by='',
                   audio_heard=False,frames_seen=False,windows=spans))
        print('awaiting_av_review',args.record)
    else:
        print('record_valid',validate(read_json(args.record),sha,duration),digest(args.record))
