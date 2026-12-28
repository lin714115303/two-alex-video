#!/usr/bin/env python3
"""Probe a source video and produce sampled frames for visual inspection."""
import argparse,json,math,shutil,subprocess
from pathlib import Path

from media_common import tool, run

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('video',type=Path);p.add_argument('--out',type=Path,required=True)
    p.add_argument('--samples',type=int,default=16)
    p.add_argument('--times',type=float,nargs='+',help='Inspect exact source seconds instead of uniform samples')
    args=p.parse_args()
    if not 1<=args.samples<=100:p.error('--samples must be 1..100')
    video=args.video.expanduser().resolve(strict=True);args.out.mkdir(parents=True,exist_ok=True)
    ff,fp=tool('ffmpeg'),tool('ffprobe')
    meta=json.loads(run([fp,'-v','error','-show_format','-show_streams','-of','json',str(video)]))
    streams=[s for s in meta['streams'] if s['codec_type']=='video']
    if not streams:raise ValueError('Input has no video stream')
    # Audio may outlast the final decoded picture in a screen recording.
    duration=float(streams[0].get('duration') or meta['format']['duration'])
    if duration<=0:raise ValueError('Invalid duration')
    times=args.times if args.times is not None else [max(0,duration-.5)*i/max(1,args.samples-1) for i in range(args.samples)]
    if not 1<=len(times)<=100 or any(not math.isfinite(t) or not 0<=t<duration for t in times):
        p.error('Provide 1..100 finite source timestamps within the video duration')
    sample_dir=args.out/'frames';sample_dir.mkdir(exist_ok=True)
    index=[]
    for i,sec in enumerate(times):
        path=sample_dir/f'{i+1:03}.png'
        subprocess.run([ff,'-v','error','-y','-ss',str(sec),'-i',str(video),'-frames:v','1',str(path)],check=True)
        if not path.is_file():raise RuntimeError('Frame extraction returned no image')
        index.append({'source_seconds':round(sec,4),'frame':str(path.resolve())})
    sheet=args.out/'contact-sheet.jpg'
    filters=f'scale=480:270:force_original_aspect_ratio=decrease,pad=480:270:(ow-iw)/2:(oh-ih)/2,tile=4x{math.ceil(len(times)/4)}:nb_frames={len(times)}'
    subprocess.run([ff,'-v','error','-y','-framerate','1','-start_number','1','-i',str(sample_dir/'%03d.png'),'-vf',filters,'-frames:v','1',str(sheet)],check=True)
    result={'source':str(video),'metadata':meta,'samples':index,'contact_sheet':str(sheet.resolve()),'note':'Review frames visually; sparse samples can miss short events.'}
    (args.out/'media-index.json').write_text(json.dumps(result,ensure_ascii=False,indent=2), encoding='utf-8')
    print(json.dumps({'duration':duration,'samples':len(index),'index':str((args.out/'media-index.json').resolve())},ensure_ascii=False))

if __name__ == '__main__':
    from platform_support import cli_errors
    cli_errors()
    main()
