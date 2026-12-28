#!/usr/bin/env python3
"""Local face/scene scan, reviewable crop plans and cached silent source assets."""
import argparse
import bisect
import copy
import html
import math
import os
import re
import inspect
import statistics
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path

from media_common import (artifact, cached, commit, digest, identity, key, probe,
                          read_json, run, stream_duration, tool, write_json)

VERSION = 1
MODEL_NAME = 'face_detection_yunet_2023mar.onnx'
MODEL_SHA = '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'
MODEL_URL = 'https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models/face_detection_yunet/' + MODEL_NAME
MODEL_HOME = Path.home()/'.cache/two-alex-video/models'


def deps():
    try:
        import cv2
        import numpy as np
        from PIL import Image
    except (ImportError,OSError) as exc:
        raise RuntimeError('Use the skill visual runtime: install requirements-visual.txt in an isolated venv.') from exc
    if not hasattr(cv2, 'FaceDetectorYN'):
        raise RuntimeError('OpenCV FaceDetectorYN is required (OpenCV >= 4.8).')
    cv2.setNumThreads(2)
    return cv2, np


def load_detector(model,size):
    cv2,np=deps()
    path=Path(model).expanduser()
    if not path.is_file():
        raise FileNotFoundError(f'缺少 YuNet 模型 {path}，可指定 --model 或经同意运行 visual_recut.py setup')
    if digest(path)!=MODEL_SHA:
        raise ValueError('YuNet SHA-256 不匹配，请核对 2023mar 版模型，不能使用 Git LFS 指针或网页')
    try:
        # Avoid passing a non-ASCII model path to the native loader.
        return cv2.FaceDetectorYN.create('onnx',np.frombuffer(path.read_bytes(),np.uint8),np.empty(0,np.uint8),size,.8,.3,5000)
    except (TypeError,cv2.error):
        try:
            return cv2.FaceDetectorYN.create(str(path),'',size,.8,.3,5000)
        except cv2.error as exc:
            raise RuntimeError('YuNet 加载失败，请核对 OpenCV 版本、模型路径及架构') from exc


def setup_model():
    MODEL_HOME.mkdir(parents=True, exist_ok=True)
    dest = MODEL_HOME/MODEL_NAME
    if dest.exists() and digest(dest) == MODEL_SHA:
        license_path=MODEL_HOME/'YuNet-LICENSE.txt'
        if not license_path.exists():
            with urllib.request.urlopen('https://raw.githubusercontent.com/opencv/opencv_zoo/main/models/face_detection_yunet/LICENSE',timeout=60) as response:
                license_path.write_bytes(response.read(20000))
        return {'model': str(dest), 'status': 'cached', 'sha256': MODEL_SHA}
    with urllib.request.urlopen(MODEL_URL, timeout=60) as response:
        data = response.read(2_000_000)
    import hashlib
    if hashlib.sha256(data).hexdigest() != MODEL_SHA:
        raise ValueError('Model checksum mismatch; refusing to install')
    temp = dest.with_suffix('.partial'); temp.write_bytes(data); os.replace(temp, dest)
    license_url = 'https://raw.githubusercontent.com/opencv/opencv_zoo/main/models/face_detection_yunet/LICENSE'
    with urllib.request.urlopen(license_url, timeout=60) as response:
        (MODEL_HOME/'YuNet-LICENSE.txt').write_bytes(response.read(20000))
    return {'model': str(dest), 'status': 'downloaded', 'sha256': MODEL_SHA}


def dimensions(meta):
    v = next(s for s in meta['streams'] if s['codec_type'] == 'video')
    sar = v.get('sample_aspect_ratio', '1:1')
    sar = Fraction(sar.replace(':', '/')) if sar not in ('N/A', '0:1') else Fraction(1)
    width, height = round(v['width'] * sar), v['height']
    rotation = next((float(s['rotation']) for s in v.get('side_data_list', []) if 'rotation' in s),
                    float(v.get('tags', {}).get('rotate', 0)))
    if abs(rotation / 90 - round(rotation / 90)) > .001:
        raise ValueError('Non-right-angle rotation needs explicit normalization before scanning')
    if round(rotation / 90) % 2: width, height = height, width
    return width, height, rotation


def source_timeline(source, meta):
    data = __import__('json').loads(run([tool('ffprobe'), '-v', 'error', '-select_streams', 'v:0',
        '-show_frames', '-show_entries', 'frame=best_effort_timestamp_time,duration_time', '-of', 'json', source], timeout=900))
    frames = data['frames']
    pts = [float(f['best_effort_timestamp_time']) for f in frames]
    if not pts or any(not math.isfinite(t) for t in pts) or any(b <= a for a,b in zip(pts, pts[1:])):
        raise ValueError('Missing/non-increasing source PTS; normalize explicitly, do not guess time')
    origin = pts[0]; pts = [t-origin for t in pts]
    tail = float(frames[-1].get('duration_time', 0)) or (pts[-1]-pts[-2] if len(pts)>1 else stream_duration(meta))
    return pts, origin, max(stream_duration(meta), pts[-1]+tail)


def iou(a, b):
    if a is None or b is None: return 0.0
    left, top = max(a['x'], b['x']), max(a['y'], b['y'])
    right = min(a['x']+a['width'], b['x']+b['width'])
    bottom = min(a['y']+a['height'], b['y']+b['height'])
    overlap = max(0,right-left)*max(0,bottom-top)
    return overlap/(a['width']*a['height']+b['width']*b['height']-overlap)


def crop_envelope(boxes, width, height, aspect):
    if not boxes: return None
    left = min(b['x']-b['width']*.12 for b in boxes)
    top = min(b['y']-b['height']*.22 for b in boxes)
    right = max(b['x']+b['width']*1.12 for b in boxes)
    bottom = max(b['y']+b['height']*1.12 for b in boxes)
    w = max(right-left,(bottom-top)*aspect); h=w/aspect
    # Never force an unsafe zoom merely to fill the output aspect ratio; render pads it.
    w=min(width,w); h=min(height,h)
    x=max(0,min(width-w,(left+right-w)/2)); y=max(0,min(height-h,(top+bottom-h)/2))
    x=int(x)//2*2; y=int(y)//2*2
    w=min(width-x,math.ceil(w/2)*2)//2*2; h=min(height-y,math.ceil(h/2)*2)//2*2
    return {'x':x,'y':y,'width':w,'height':h}


def validate_rect(rect, width, height):
    if not isinstance(rect, dict) or set(rect) != {'x','y','width','height'}:
        raise ValueError('Crop must contain x,y,width,height')
    if any(type(v) is not int for v in rect.values()): raise ValueError('Crop coordinates must be integers')
    x,y,w,h=(rect[k] for k in ('x','y','width','height'))
    if min(x,y)<0 or min(w,h)<2 or x+w>width or y+h>height:
        raise ValueError('Crop exceeds display-oriented source bounds')
    if any(v%2 for v in (x,y,w,h)): raise ValueError('Use even crop coordinates for yuv420 output')


def visual_signature(plan, segment):
    fields = ('start_frame','end_frame','crop','action','freeze_time','label','broll','identity_confirmed','broll_rejection_reason')
    return key({'source':plan['source'],'fps':plan['fps'],'size':plan['display_size'],
                'portrait_size':plan.get('portrait_size'),
                'segment':{k:segment.get(k) for k in fields}})


def validate_plan(plan, reviewed=False, reviewed_ids=None):
    fps=Fraction(str(plan['fps'])); total=plan['total_frames']; w,h=plan['display_size']
    if any(type(n) is not int or n<2 for n in (w,h)):raise ValueError('Invalid source dimensions')
    if fps<=0 or type(total) is not int or total<=0: raise ValueError('Invalid output timeline')
    last=0; ids=set()
    for s in plan['segments']:
        a,b=s['start_frame'],s['end_frame']
        if type(a) is not int or type(b) is not int or a!=last or b<=a or b>total:
            raise ValueError('Segments must cover output frames exactly, without gaps/overlaps')
        if not isinstance(s['id'],str) or not re.fullmatch(r'[A-Za-z0-9_-]+',s['id']):raise ValueError('Invalid segment id')
        if s['id'] in ids: raise ValueError('Duplicate segment id')
        ids.add(s['id']);last=b
        if s.get('crop') is not None:validate_rect(s['crop'],w,h)
        if s.get('broll') is not None:
            br=s['broll'];validate_rect(br['crop'],w,h)
            if br['kind'] not in ('image','video'):raise ValueError('Unknown B-roll kind')
            if br['kind']=='image' and not 0<=float(br['source_time'])<plan['source_duration']:
                raise ValueError('Still source_time outside source')
        action=s.get('action','crop')
        if action not in ('crop','freeze','omit'):raise ValueError('Unknown presenter action')
        if action=='crop' and s.get('crop') is None and reviewed and (reviewed_ids is None or s['id'] in reviewed_ids):raise ValueError('No usable crop for '+s['id'])
        if action=='freeze':
            if not s.get('label') or not 0<=float(s['freeze_time'])<plan['source_duration']:
                raise ValueError('Freeze needs source time and visible label')
            if s.get('crop') is None:raise ValueError('Freeze needs a crop')
        if reviewed and (reviewed_ids is None or s['id'] in reviewed_ids):
            r=s.get('review',{})
            if r.get('status')!='approved' or not r.get('reviewer') or not r.get('evidence') or not r.get('note'):
                raise ValueError('Unreviewed segment '+s['id'])
            if not all(Path(f).is_file() for f in r['evidence']):raise ValueError('Missing review evidence')
            if r.get('visual_signature') != visual_signature(plan,s):raise ValueError('Review is stale for '+s['id'])
            if s.get('crop') is None and action!='omit':raise ValueError('No usable crop: '+s['id'])
            if s.get('identity_confirmed') is not True and action!='omit':
                raise ValueError('Presenter identity must be visually confirmed: '+s['id'])
            if s.get('broll_candidate') and s.get('broll') is None and not s.get('broll_rejection_reason'):
                raise ValueError('Resolve B-roll candidate: '+s['id'])
    if last!=total:raise ValueError('Incomplete output timeline')


def make_plan(scan, fps, portrait_size, calibration=None):
    if type(fps) is not int or not 1<=fps<=120 or len(portrait_size)!=2 or any(type(x) is not int or x<2 or x%2 for x in portrait_size):
        raise ValueError('Invalid FPS or portrait size')
    calibration=calibration or {}
    if calibration and calibration.get('source_sha256')!=scan['source'].get('sha256'):
        raise ValueError('Calibration belongs to another source')
    region=calibration.get('safe_region')
    if region:validate_rect(region,*scan['display_size'])
    frames=scan['frames'];duration=scan['source_duration'];total=math.ceil(duration*fps-1e-7)
    # Scene changes plus bounded windows keep a fixed crop from spanning arbitrary camera motion.
    boundaries={0,total}; cuts=[]; last_cut=-100
    for f in frames[1:]:
        if f['change']>.23 or f['local_change']>.5:
            if f['time']-last_cut>.20:
                n=round(f['time']*fps)
                if 0<n<total:boundaries.add(n);cuts.append(n);last_cut=f['time']
    # Persistent horizontal overlay edges split layouts; ordinary handheld motion does not.
    stable_edge=None;candidate_edge=None;candidate_start=0
    for f in frames:
        value=f.get('overlay_edge')
        same=lambda a,b: (a is None and b is None) or (a is not None and b is not None and abs(a-b)<24)
        if not same(value,candidate_edge):candidate_edge=value;candidate_start=f['time']
        if f['time']-candidate_start>=.12 and not same(candidate_edge,stable_edge):
            n=round(candidate_start*fps)
            if 0<n<total:boundaries.add(n);cuts.append(n)
            stable_edge=candidate_edge
    for n in range(round(12*fps),total,round(12*fps)):boundaries.add(n)
    # Isolate even very short detection loss/multiple-face spans; never silently interpolate them.
    previous=None
    for f in frames:
        state='single' if len(f['faces'])==1 else ('none' if not f['faces'] else 'multiple')
        if previous is not None and state!=previous:
            n=round(f['time']*fps)
            if 0<n<total:boundaries.add(n)
        previous=state
    boundaries=sorted(boundaries);segments=[];layouts=[];w,h=scan['display_size']
    times=[f['time'] for f in frames]
    for i,(a,b) in enumerate(zip(boundaries,boundaries[1:])):
        lo=max(0,bisect.bisect_right(times,a/fps)-1);hi=bisect.bisect_left(times,b/fps)
        group=frames[lo:max(lo+1,hi)];boxes=[f['faces'][0]['box'] for f in group if len(f['faces'])==1]
        reasons=[]
        if any(not f['faces'] for f in group):reasons.append('face_not_detected')
        if any(len(f['faces'])>1 for f in group):reasons.append('multiple_faces_identity_review')
        if a in cuts:reasons.append('scene_or_overlay_boundary')
        if any(f['dark'] for f in group):reasons.append('dark_frame')
        if any(f['blur']<12 for f in group):reasons.append('blur_candidate')
        crop=crop_envelope(boxes,w,h,portrait_size[0]/portrait_size[1])
        if crop and (crop['width']*crop['height']>w*h*.8):reasons.append('wide_motion_or_overlay_review')
        edges=[f['overlay_edge'] for f in group if f.get('overlay_edge') is not None]
        candidate=None
        if len(edges)>=len(group)*.5:
            ch=round(statistics.median(edges)/2)*2
            candidate={'crop':{'x':0,'y':0,'width':w//2*2,'height':ch},
                       'reason':'persistent horizontal edge; screenshot/video/background candidate, not semantic classification'}
        if region and boxes:
            crop=dict(region)
            if candidate:
                bottom=crop['y']+crop['height'];top=max(crop['y'],candidate['crop']['height']+4)
                if bottom-top>=2:crop.update(y=top,height=(bottom-top)//2*2)
                else:crop=None
            if crop:
                for f in group:
                    if len(f['faces'])==1:
                        points=f['faces'][0].get('landmarks',[])
                        if any(not(crop['x']<=x<=crop['x']+crop['width'] and crop['y']<=y<=crop['y']+crop['height']) for x,y in points):
                            reasons.append('landmark_outside_calibrated_crop');break
            else:reasons.append('overlay_leaves_no_safe_crop')
        label=next((j for j,c in enumerate(layouts) if iou(c,crop)>.82),None)
        if label is None:label=len(layouts);layouts.append(crop)
        representatives=sorted(set([group[0]['index'],group[len(group)//2]['index'],group[-1]['index']]))
        segments.append({'id':f's{i+1:04d}','start_frame':a,'end_frame':b,'source_range':[a/fps,min(b/fps,duration)],
            'layout':f'layout-{label+1:02d}','crop':crop,'action':'crop','identity_confirmed':False,
            'broll_candidate':candidate,'broll':None,'reasons':reasons,
            'representative_source_frames':representatives,'review':{'status':'pending'}})
    plan={'schema_version':VERSION,'source':scan['source'],'scan_signature':scan['signature'],
        'source_duration':duration,'source_pts_origin':scan['pts_origin'],'display_size':[w,h],
        'rotation':scan['rotation'],'fps':fps,'total_frames':total,'portrait_size':list(portrait_size),
        'coordinate_space':'display-oriented square pixels, after autorotation; output intervals are half-open',
        'segments':segments,'status':'review_required','automatic_semantic_classification':False,
        'calibration':calibration}
    validate_plan(plan);return plan


def scan_video(source, out, model, fps=30, max_side=640, portrait_size=(720,800), calibration=None):
    started=time.monotonic();cv2,np=deps();source=Path(source).expanduser().resolve(strict=True)
    out=Path(out).expanduser().resolve();out.mkdir(parents=True,exist_ok=True)
    model=Path(model).expanduser().resolve()
    if not model.is_file(): raise FileNotFoundError(f'缺少 YuNet 模型 {model}，请指定 --model 或经同意运行 setup')
    if digest(model)!=MODEL_SHA:raise ValueError('Expected pinned YuNet model; run setup')
    request={'source':identity(source),'model':MODEL_SHA,'cv2':cv2.__version__,'scanner_code':key([inspect.getsource(f) for f in (scan_video,dimensions,source_timeline,load_detector)]),
             'max_side':max_side}
    signature=key(request);cache=out/'scan.json'
    existing=out/'visual-plan.json'
    if existing.exists() and read_json(existing).get('scan_signature')!=signature:
        raise FileExistsError('Existing plan uses another scan; choose a new --out before changing inputs or tools')
    if cached(cache,signature):
        scan=read_json(cache);status='cached'
    else:
        meta=probe(source);w,h,rotation=dimensions(meta);pts,origin,duration=source_timeline(source,meta)
        ratio=min(1,max_side/max(w,h));pw=max(32,round(w*ratio)//2*2);ph=max(32,round(h*ratio)//2*2)
        detector=load_detector(model,(pw,ph))
        cmd=[tool('ffmpeg'),'-v','error','-i',str(source),'-map','0:v:0','-an','-sn','-dn',
             '-vf',f'scale={pw}:{ph},setsar=1','-fps_mode','passthrough','-pix_fmt','bgr24','-f','rawvideo','pipe:1']
        results=[];previous=None;count=pw*ph*3
        with (out/'scan-decode.log').open('wb') as errors:
            proc=subprocess.Popen(cmd,stdout=subprocess.PIPE,stderr=errors)
            try:
                for i,t in enumerate(pts):
                    raw=proc.stdout.read(count)
                    if len(raw)!=count:raise RuntimeError('Decoder/PTS count mismatch')
                    frame=np.frombuffer(raw,np.uint8).reshape(ph,pw,3)
                    small=cv2.resize(cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY),(96,96))
                    diff=np.zeros((96,96),np.uint8) if previous is None else cv2.absdiff(small,previous)
                    local=max(float(diff[y:y+24,x:x+24].mean())/255 for y in range(0,96,24) for x in range(0,96,24))
                    _,found=detector.detect(frame);faces=[]
                    if found is not None:
                        for face in found:
                            x,y,bw,bh=map(float,face[:4]);x*=w/pw;y*=h/ph;bw*=w/pw;bh*=h/ph
                            faces.append({'box':{'x':round(x,3),'y':round(y,3),'width':round(bw,3),'height':round(bh,3)},
                                'confidence':round(float(face[-1]),5),
                                'landmarks':[[round(float(face[j])*w/pw,3),round(float(face[j+1])*h/ph,3)] for j in range(4,14,2)]})
                    gray=cv2.cvtColor(frame,cv2.COLOR_BGR2GRAY).astype(np.int16)
                    edge_scores=(np.abs(gray[2:]-gray[:-2])>25).mean(axis=1)
                    candidates=np.where(edge_scores>.72)[0]
                    candidates=candidates[(candidates>ph*.15)&(candidates<ph*.60)]
                    overlay_edge=round(float(candidates[-1])*h/ph/2)*2 if len(candidates) else None
                    results.append({'overlay_edge':overlay_edge,'index':i,'time':t,'faces':faces,'change':round(float(diff.mean())/255,5),
                        'local_change':round(local,5),'dark':bool(small.mean()<12),
                        'blur':round(float(cv2.Laplacian(small,cv2.CV_64F).var()),3)})
                    previous=small
                    if i%1500==0:print(f'Scanned {i}/{len(pts)} source frames',file=sys.stderr,flush=True)
                if proc.stdout.read(1):raise RuntimeError('More decoded frames than PTS records')
                if proc.wait()!=0:raise RuntimeError('Decode failed; see scan-decode.log')
            finally:
                if proc.poll() is None:proc.kill();proc.wait()
                proc.stdout.close()
        scan={'signature':signature,'source':request['source'],'display_size':[w,h],'rotation':rotation,
              'pts_origin':origin,'source_duration':duration,'proxy_size':[pw,ph],'frames':results,
              'engine':{'name':'OpenCV YuNet','version':cv2.__version__,'model_sha256':MODEL_SHA},
              'elapsed_seconds':round(time.monotonic()-started,3),'coverage':'every decoded source frame; no identity recognition'}
        write_json(cache,scan);commit(cache,signature);status='built'
    plan=make_plan(scan,fps,portrait_size,calibration);plan['scan_path']=str(cache);planpath=out/'visual-plan.json'
    if planpath.exists() and read_json(planpath)!=plan:
        raise FileExistsError('Different existing plan: choose a new --out folder; reviewed work is never overwritten')
    write_json(planpath,plan)
    return {'scan':status,'elapsed_seconds':round(time.monotonic()-started,3),'source_frames':len(scan['frames']),
            'segments':len(plan['segments']),'plan':str(planpath),'status':plan['status']}


def balanced_sum(expressions):
    if len(expressions)==1:return expressions[0]
    middle=len(expressions)//2
    return '('+balanced_sum(expressions[:middle])+'+'+balanced_sum(expressions[middle:])+')'


def make_report(planpath):
    from PIL import Image,ImageDraw
    planpath=Path(planpath).resolve();p=read_json(planpath);validate_plan(p);out=planpath.parent
    source=Path(p['source']['path'])
    if digest(source)!=p['source']['sha256']:raise ValueError('Source changed')
    scanpath=Path(p.get('scan_path',out/'scan.json'));scan=read_json(scanpath)
    if not cached(scanpath,p['scan_signature']):raise ValueError('Scan evidence changed or incomplete')
    if scan['signature']!=p['scan_signature']:raise ValueError('Plan/scan mismatch')
    # A single sequential decode extracts all requested images; no per-frame ffmpeg launch.
    wanted=set()
    for s in p['segments']:
        wanted.update(s.get('representative_source_frames',[]))
        for t in [s['start_frame']/p['fps'],s['end_frame']/p['fps']]:
            n=bisect.bisect_left([f['time'] for f in scan['frames']],t)
            wanted.update(x for x in (n-1,n,n+1) if 0<=x<len(scan['frames']))
    wanted=sorted(wanted);folder=out/'review-frames';folder.mkdir(exist_ok=True)
    preview_height=round(480*p['display_size'][1]/p['display_size'][0]/2)*2
    signature=key({'source':p['source'],'frames':wanted,'size':[480,preview_height],'version':VERSION})
    marker=folder/'manifest.json';ready=False
    if cached(marker,signature):
        record=read_json(marker);ready=all(Path(x['path']).is_file() and digest(x['path'])==x['sha256'] for x in record['images'])
    if not ready:
        select=balanced_sum([f'eq(n,{i})' for i in wanted])
        script=out/'review-filter.txt';script.write_text(f"select='{select}',scale=480:{preview_height},setsar=1",encoding='utf-8')
        run([tool('ffmpeg'),'-v','error','-y','-i',str(source),'-map','0:v:0','-an','-vf',script.read_text(encoding='utf-8'),
             '-fps_mode','vfr','-q:v','3',str(folder/'%06d.jpg')],timeout=900)
        paths=[folder/f'{j+1:06d}.jpg' for j in range(len(wanted))]
        if not all(f.exists() for f in paths):raise RuntimeError('Review extraction incomplete')
        write_json(marker,{'images':[identity(f) for f in paths],'source_frames':wanted});commit(marker,signature)
    mapping={n:folder/f'{j+1:06d}.jpg' for j,n in enumerate(wanted)}
    sheets=out/'review-sheets';sheets.mkdir(exist_ok=True);cards=[];tiles=[]
    w,h=p['display_size']
    for s in p['segments']:
        reps=s.get('representative_source_frames',[])
        mid=reps[len(reps)//2] if reps else wanted[0]
        im=Image.open(mapping[mid]).convert('RGB');draw=ImageDraw.Draw(im)
        for box,color in [(s.get('crop'),'#ff3939'),((s.get('broll') or s.get('broll_candidate') or {}).get('crop'),'#19af55')]:
            if box:
                x,y,bw,bh=(box[k] for k in ('x','y','width','height'))
                draw.rectangle((x/w*im.width,y/h*im.height,(x+bw)/w*im.width,(y+bh)/h*im.height),outline=color,width=3)
        im.thumbnail((240,427));tile=Image.new('RGB',(240,485),'white');tile.paste(im,(0,58));d=ImageDraw.Draw(tile)
        d.text((5,3),f"{s['id']} {s['start_frame']/p['fps']:.2f}-{s['end_frame']/p['fps']:.2f}s",fill='black')
        d.text((5,20),s['layout']+' '+s['review']['status'],fill='black');d.text((5,37),','.join(s['reasons'])[:34],fill='black');tiles.append(tile)
        thumb=sheets/(s['id']+'.jpg');tile.save(thumb)
        links=' '.join(f'<a href="{mapping[n].relative_to(out)}">frame {n}</a>' for n in reps)
        a=s['start_frame']/p['fps'];b=s['end_frame']/p['fps']
        cards.append(f'<article><img src="review-sheets/{s["id"]}.jpg"><p>{html.escape(", ".join(s["reasons"]) or "布局和人物待复查")}</p>{links}<p><button onclick="seek({a})">播放该段</button> {a:.3f}–{b:.3f}s</p></article>')
    contacts=[]
    for j in range(0,len(tiles),12):
        part=tiles[j:j+12];sheet=Image.new('RGB',(960,485*math.ceil(len(part)/4)),'white')
        for k,t in enumerate(part):sheet.paste(t,(k%4*240,k//4*485))
        dest=sheets/f'contact-{j//12:03d}.jpg';sheet.save(dest);contacts.append(str(dest))
    src=html.escape(source.as_uri(),quote=True)
    page=f'''<!doctype html><meta charset="utf-8"><title>裁切方案复查</title><style>body{{font-family:system-ui;margin:24px;background:#edf2f8}}.cards{{display:flex;flex-wrap:wrap;gap:12px}}article{{width:260px;padding:12px;background:white}}img{{max-width:100%}}video{{max-height:50vh;max-width:95%}}p{{overflow-wrap:anywhere}}button{{padding:8px}}</style><h1>裁切方案复查</h1><p>红框：人物裁切候选。绿框：非人物区域候选，可能只是背景。检测不识别讲述者身份，所有方案需实际复查。此页只预览，不批准。</p><p>浏览器禁止 file 视频时可选择同一个本地原片：</p><input type="file" accept="video/*" onchange="v.src=URL.createObjectURL(this.files[0])"><video id="v" src="{src}" controls></video><div class="cards">{''.join(cards)}</div><script>function seek(t){{v.currentTime=t;v.play();}}</script>'''
    (out/'review.html').write_text(page,encoding='utf-8');write_json(out/'review-index.json',{'plan_sha256':digest(planpath),'contacts':contacts,'frames':str(marker),'status':'pending'})
    return {'report':str(out/'review.html'),'contact_sheets':len(contacts),'frames':len(wanted),'status':'pending'}


def apply_review(planpath, overridepath, output):
    p=read_json(planpath);o=read_json(overridepath);validate_plan(p)
    if o.get('source_sha256')!=p['source']['sha256'] or o.get('plan_sha256')!=digest(planpath):
        raise ValueError('Overrides belong to another source or plan')
    result=copy.deepcopy(p)
    # Explicit replacement supports refined/split boundaries without touching detection evidence.
    if 'segments' in o:result['segments']=o['segments']
    else:
        changes=o.get('changes',{});known={s['id'] for s in result['segments']}
        if set(changes)-known:raise ValueError('Unknown override segment ids')
        permitted={'crop','action','freeze_time','label','broll','broll_rejection_reason','identity_confirmed','review'}
        for s in result['segments']:
            change=changes.get(s['id'],{})
            if set(change)-permitted:raise ValueError('Unknown override fields')
            changed=any(s.get(k)!=value for k,value in change.items() if k!='review')
            if changed and 'review' not in change:s['review']={'status':'pending'}
            if any(k in change and s.get(k)!=change[k] for k in ('crop','action','freeze_time')) and 'identity_confirmed' not in change:
                s['identity_confirmed']=False
            s.update(change)
            if 'review' in change and s['review'].get('status')=='approved':
                s['review']['visual_signature']=visual_signature(result,s)
    if 'segments' in o:
        for s in result['segments']:
            if s.get('review',{}).get('status')=='approved' and 'visual_signature' not in s['review']:
                s['review']['visual_signature']=visual_signature(result,s)
    validate_plan(result)
    result['override_sha256']=digest(overridepath);result['parent_plan_sha256']=digest(planpath)
    try:validate_plan(result,reviewed=True);result['status']='ready_for_asset_render'
    except ValueError:result['status']='review_required'
    output=Path(output).resolve()
    if output.exists():raise FileExistsError('Choose a new reviewed plan path')
    write_json(output,result)
    return {'plan':str(output),'status':result['status']}


def render_assets(planpath,out,jobs=2,segment_ids=None):
    start=time.monotonic();p=read_json(planpath)
    ids=set(segment_ids) if segment_ids else None
    if ids is not None and ids-{s['id'] for s in p['segments']}:raise ValueError('Unknown requested segment')
    validate_plan(p,reviewed=True,reviewed_ids=ids)
    source=Path(p['source']['path'])
    if digest(source)!=p['source']['sha256']:raise ValueError('Source hash mismatch')
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=True);fps=Fraction(str(p['fps']));w,h=p['display_size'];pw,ph=p['portrait_size']
    if any(type(x) is not int or x<2 or x%2 for x in (pw,ph)):raise ValueError('Portrait size must be positive even integers')
    ff=tool('ffmpeg');ff_version=run([ff,'-version']).splitlines()[0];tasks=[];skipped=[]
    def add(s,role,crop,kind='video',still=None):
        frames=s['end_frame']-s['start_frame'];duration=float(Fraction(frames,1)/fps)
        spec={'source':p['source'],'start_frame':s['start_frame'],'end_frame':s['end_frame'],'fps':str(fps),
              'crop':crop,'role':role,'kind':kind,'still':still,'portrait_size':[pw,ph],
              'display_size':[w,h],'source_pts_origin':p['source_pts_origin'],
              'script':digest(__file__),'ffmpeg':ff_version,'crf':16,'label':s.get('label') if kind=='freeze' else None}
        suffix='.png' if kind=='image' else '.mp4';path=out/(key(spec)[:24]+suffix)
        tasks.append((s,role,kind,still,crop,frames,duration,spec,path))
    for s in p['segments']:
        if ids is not None and s['id'] not in ids:continue
        if s['action']=='omit':skipped.append({'id':s['id'],'start_frame':s['start_frame'],'end_frame':s['end_frame'],'reason':s['review']['note']})
        else:add(s,'presenter',s['crop'],'freeze' if s['action']=='freeze' else 'video',s.get('freeze_time'))
        if s.get('broll'):
            br=s['broll'];add(s,'broll',br['crop'],br['kind'],br.get('source_time'))
    # Reuse verified scan timestamps; fully cached exports never decode the source again.
    if any(not cached(task[-1],key(task[-2])) for task in tasks):
        scanpath=Path(p['scan_path']) if p.get('scan_path') else None
        if scanpath and cached(scanpath,p.get('scan_signature')):
            scan=read_json(scanpath)
            if scan['source']['sha256']!=p['source']['sha256']:raise ValueError('Scan source mismatch')
            pts=[f['time'] for f in scan['frames']];origin=scan['pts_origin']
        else:pts,origin,_=source_timeline(source,probe(source))
        if abs(origin-p['source_pts_origin'])>.00001:raise ValueError('PTS origin mismatch')
    def build_task(task):
        s,role,kind,still,rect,frames,duration,spec,path=task
        def build(tmp):
            a=float(Fraction(s['start_frame'],1)/fps);b=float(Fraction(s['end_frame'],1)/fps)
            # Decode with a short pre-roll, preserve absolute timestamps for VFR-to-CFR alignment.
            selected_pts=pts[max(0,bisect.bisect_right(pts,still if kind in ('image','freeze') else a)-1)]
            seek=max(0,selected_pts-1)
            cmd=[ff,'-v','error','-y','-copyts','-ss',str(seek),'-i',str(source),'-map','0:v:0','-an']
            vf=[f'scale={w}:{h}:flags=lanczos','setsar=1']
            if kind in ('image','freeze'):
                vf += [f'trim=start={selected_pts+p["source_pts_origin"]}', 'setpts=PTS-STARTPTS']
                if kind=='freeze':vf += ['trim=end_frame=1',f'tpad=stop_mode=clone:stop_duration={duration}',f'fps={fps}']
            else:
                vf += [f'setpts=PTS-{p["source_pts_origin"]}/TB',f'fps={fps}:round=near',
                       f'trim=start={a}:end={b}','setpts=PTS-STARTPTS']
            vf += ['crop='+':'.join(str(rect[k]) for k in ('width','height','x','y'))]
            if role=='presenter':vf += [f'scale={pw}:{ph}:force_original_aspect_ratio=decrease:force_divisible_by=2:flags=lanczos',f'pad={pw}:{ph}:(ow-iw)/2:(oh-ih)/2']
            if kind!='image':vf += [f'tpad=stop_mode=clone:stop_duration={float(1/fps)}']
            cmd += ['-vf',','.join(vf),'-frames:v',str(1 if kind=='image' else frames)]
            if kind!='image':cmd += ['-c:v','libx264','-preset','fast','-crf','16','-threads','2','-pix_fmt','yuv420p','-movflags','+faststart']
            cmd += [str(tmp)];run(cmd,timeout=1800)
            if kind!='image':
                v=next(v for v in probe(tmp)['streams'] if v['codec_type']=='video')
                if int(v.get('nb_frames',0))!=frames:raise RuntimeError('Wrong rendered frame count')
                run([ff,'-v','error','-i',str(tmp),'-f','null','-'],timeout=1800)
        status=artifact(path,spec,build)
        return {'segment':s['id'],'role':role,'kind':kind,'path':str(path),'sha256':digest(path),'status':status,
                'start_frame':s['start_frame'],'end_frame':s['end_frame'],'label':s.get('label') if kind=='freeze' else None}
    with ThreadPoolExecutor(max_workers=jobs) as pool:assets=list(pool.map(build_task,tasks))
    report={'plan_sha256':digest(planpath),'selected_segments':sorted(ids) if ids is not None else 'all','assets':assets,'omitted_presenter_intervals':skipped,
            'elapsed_seconds':round(time.monotonic()-start,3),'built':sum(a['status']=='built' for a in assets),
            'cached':sum(a['status']=='cached' for a in assets),'status':'assets_exported_review_required',
            'audio':'Silent assets; final composition must use the original audio exactly once.',
            'freeze_labels':'Any freeze asset requires its manifest label visibly composited in the final video.'}
    manifest=out/('render-'+digest(planpath)[:12]+'-'+(key(sorted(ids))[:8] if ids is not None else 'all')+'.json')
    report['manifest']=str(manifest);write_json(manifest,report);return report


def main():
    parser=argparse.ArgumentParser(description=__doc__);sub=parser.add_subparsers(dest='command',required=True)
    sub.add_parser('setup',help='Download the checksum-pinned small YuNet model')
    p=sub.add_parser('scan');p.add_argument('source');p.add_argument('--out',required=True);p.add_argument('--model',default=str(MODEL_HOME/MODEL_NAME))
    p.add_argument('--fps',type=int,default=30);p.add_argument('--max-side',type=int,default=640)
    p.add_argument('--portrait-size',type=int,nargs=2,default=(720,800))
    p.add_argument('--calibration',help='Source-bound JSON containing safe_region; never approves a crop')
    p=sub.add_parser('plan',help='Rebuild crop candidates from cached detections without rerunning the model')
    p.add_argument('scan');p.add_argument('--out',required=True);p.add_argument('--calibration')
    p.add_argument('--fps',type=int,default=30);p.add_argument('--portrait-size',type=int,nargs=2,default=(720,800))
    p=sub.add_parser('report');p.add_argument('plan')
    p=sub.add_parser('apply');p.add_argument('plan');p.add_argument('overrides');p.add_argument('--out',required=True)
    p=sub.add_parser('render');p.add_argument('plan');p.add_argument('--out',required=True);p.add_argument('--jobs',type=int,choices=range(1,5),default=2);p.add_argument('--segments',nargs='+')
    a=parser.parse_args()
    if a.command=='setup':result=setup_model()
    elif a.command=='scan':
        if not 1<=a.fps<=120 or not 256<=a.max_side<=1280 or any(x<2 or x%2 for x in a.portrait_size):parser.error('Invalid analysis/output dimensions or fps')
        result=scan_video(a.source,a.out,a.model,a.fps,a.max_side,a.portrait_size,read_json(a.calibration) if a.calibration else None)
    elif a.command=='plan':
        if Path(a.out).exists():raise FileExistsError('Choose a new candidate plan path')
        scan=read_json(a.scan)
        if digest(scan['source']['path'])!=scan['source']['sha256']:raise ValueError('Source changed')
        result=make_plan(scan,a.fps,a.portrait_size,read_json(a.calibration) if a.calibration else None)
        result['scan_path']=str(Path(a.scan).resolve())
        write_json(a.out,result);result={'plan':str(Path(a.out).resolve()),'segments':len(result['segments']),'status':'review_required'}
    elif a.command=='report':result=make_report(a.plan)
    elif a.command=='apply':result=apply_review(a.plan,a.overrides,a.out)
    else:result=render_assets(a.plan,a.out,a.jobs,a.segments)
    print(__import__('json').dumps(result,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    from platform_support import cli_errors
    cli_errors()
    main()
