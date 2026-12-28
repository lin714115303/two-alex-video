#!/usr/bin/env python3
"""离线检查所选步骤。只在指定 --report 或 --smoke-out 时写入新文件，不安装、不联网。"""
import argparse
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys

from media_common import probe, run, tool, write_json, read_json
from platform_support import cli_errors, environment, runtime_python

def version(s):
    m = re.search(r'(\d+)\.(\d+)', s)
    if not m:
        raise ValueError('无法识别版本 '+s[:100])
    return tuple(map(int,m.groups()))


def find_browser(explicit=None):
    choices = [explicit] if explicit else [
        shutil.which(n) for n in ('google-chrome','chromium','chromium-browser','chrome','msedge')]
    if not explicit:
        for root in (Path('/Applications'),Path.home()/'Applications'):
            for app in ('Google Chrome','Chromium','Microsoft Edge'):
                choices.append(root/(app+'.app')/'Contents/MacOS'/app)
        if environment()=='Windows':
            for root in ('PROGRAMFILES','PROGRAMFILES(X86)','LOCALAPPDATA'):
                if os.environ.get(root):
                    choices.extend(Path(os.environ[root])/app for app in
                        ('Google/Chrome/Application/chrome.exe','Microsoft/Edge/Application/msedge.exe'))
    for path in choices:
        if path and Path(path).expanduser().is_file() and os.access(Path(path).expanduser(),os.X_OK):
            return str(Path(path).expanduser())
    raise ValueError('找不到 Chrome/Chromium/Edge。用 --browser 指向本系统可执行文件，仍需实测渲染')


def check(mode='speech', font=None, *, visual=False, model=None, asr_python=None,
          denoise=False, binary=None, framework=None, project=None, browser=None, portrait=False):
    checks=[]
    def test(name,fn,hint):
        try:
            detail=fn()
            checks.append(dict(name=name,ok=True,detail=detail))
        except Exception as exc:
            checks.append(dict(name=name,ok=False,detail=str(exc)[-500:],fix=hint))

    def require(ok,detail):
        if not ok: raise ValueError(str(detail))
        return detail

    def executable(name,flag):
        path=tool(name)
        v=run([path,flag],timeout=15).strip().splitlines()[0]
        if name=='node':require(version(v)>=(22,19),v)
        return dict(path=path,version=v)
    test('Python >= 3.11',lambda:require(sys.version_info>=(3,11),sys.version.split()[0]),'推荐使用 Python 3.12 独立环境')
    for name in ('ffmpeg','ffprobe'):
        test(name,lambda:executable(name,'-version'),'安装含 ffmpeg 与 ffprobe 的完整构建并更新 PATH')
    def ff_features():
        ff=tool('ffmpeg')
        need={'encoders':{'libx264','aac','qtrle','pcm_s16le','png'},'filters':{'scale','overlay','pad','fps','tpad','aformat','highpass','volume'}}
        if mode=='subtitles':need={'encoders':{'pcm_s16le'}}
        for flag,keys in need.items():
            listing=run([ff,'-hide_banner','-'+flag],timeout=20)
            have={parts[1] for line in listing.splitlines() if len(parts:=line.split())>1}
            missing=keys-have
            require(not missing,'缺少 '+flag+' '+','.join(sorted(missing)))
        if visual or model:
            require('-fps_mode' in run([ff,'-hide_banner','-h','full'],timeout=20),'缺少 -fps_mode')
        return {k:sorted(v) for k,v in need.items()}
    test('FFmpeg features',ff_features,'使用含所需编码器及滤镜的完整 FFmpeg，避免精简版')
    def font_check():
        import PIL
        from PIL import ImageFont
        require((11,0)<=version(PIL.__version__)<(14,0),PIL.__version__)
        if not font:raise ValueError('缺少 --font 本期中文字体的文件路径')
        path=Path(font).expanduser()
        require(path.is_file(),f'字体不存在 {path}')
        face=ImageFont.truetype(str(path),36)
        masks={bytes(face.getmask(c)) for c in '中文字幕'}
        require(len(masks)==4 and all(masks),'中文测试字形缺失或重复')
        return dict(path=str(path),font=face.getname(),pillow=PIL.__version__)
    def numpy_check():
        import numpy
        return require((1,26)<=version(numpy.__version__)<(3,0),numpy.__version__)
    if mode!='subtitles' or font:
        test('Pillow / project font',font_check,'安装 requirements.txt，用 --font 选择可用中文 TTF/OTF/TTC 文件，并在浏览器复查')
    if mode!='subtitles' or visual or model or denoise or binary:
        test('NumPy',numpy_check,'在当前媒体解释器安装 requirements.txt')
    if mode=='speech' or framework:
        for n in ('node','npm','npx'):
            test(n,lambda:executable(n,'--version'),'建议 Node 24 LTS，检查 PATH、npm 及 npm 启动器，重开终端和 Codex')
    if framework or browser:
        test('browser file',lambda:find_browser(browser),'检查 --browser 和渲染器配置。WSL 用 Linux 浏览器')
    if framework:
        base=Path(project or Path.cwd()).expanduser().resolve()/'node_modules'
        def package(name):
            path=base/name/'package.json'
            d=read_json(path)
            require(d['name']==name,d['name'])
            if name in ('hyperframes','@remotion/cli'):
                entries=d.get('bin',{})
                entry=entries.get('remotion' if name.startswith('@') else name) if isinstance(entries,dict) else entries
                require(entry and (path.parent/entry).is_file(),'CLI 入口缺失')
            return dict(version=d['version'],path=str(path))
        names=['gsap']+(['hyperframes'] if framework=='hyperframes' else ['remotion','@remotion/cli','react','react-dom'])
        for package_name in names:
            test(package_name,lambda:package(package_name),'用 --project 指向已安装本地 npm 依赖的工程根目录，不会运行 npx 安装')
        if framework=='remotion':
            test('Remotion pair',lambda:require(package('remotion')['version']==package('@remotion/cli')['version'],'remotion / CLI 版本应一致'),'对齐 Remotion 包版本')
    if asr_python:
        def asr():
            # Query the requested venv without importing ML packages or fetching models.
            script=('import importlib.metadata as m,json,sys;print(json.dumps([sys.version.split()[0],'
                    '{n:m.version(n) for n in ("whisperx","torch","torchaudio","faster-whisper","ctranslate2","nltk")}]))')
            v,pkgs=json.loads(run([str(Path(asr_python).expanduser()),'-I','-B','-c',script],timeout=20))
            if pkgs['whisperx']=='3.8.6': require((3,10)<=version(v)<(3,14),v)
            return dict(python=v,packages=pkgs)
        test('WhisperX metadata',asr,'用 --asr-python 指向独立转写环境 python，可选 Python 3.12；另测模型、词时序及设备')
    if visual or model:
        def face():
            from visual_recut import MODEL_HOME,MODEL_NAME,load_detector,deps
            cv2,np=deps()
            require((4,8)<=version(cv2.__version__)<(6,0),cv2.__version__)
            detector=load_detector(model or MODEL_HOME/MODEL_NAME,(320,320))
            detector.detect(np.zeros((320,320,3),np.uint8))
            return dict(opencv=cv2.__version__,test='模型校验与空白帧推理，不代表人像识别通过')
        test('YuNet',face,'安装 requirements-visual.txt，核对 2023mar 模型 SHA 和 OpenCV；仅 setup 命令联网获取模型')
    if denoise or binary:
        from speech_noise import filter_tool
        test('DeepFilterNet CLI',lambda:run([filter_tool(binary),'-V'],timeout=15).strip(),'提供与当前平台及架构匹配的 deep-filter 可执行文件 --binary，需支持 -D -a -o')
    if portrait:
        def art():
            from speech_design import portrait_assets
            from PIL import Image
            from media_common import SKILL
            actual=portrait_assets({'portrait_mode':'alex_comic'})
            for n,h in actual.items():
                require(h==read_json(SKILL/'assets/sha256.json')['portrait/'+n],n+' 摘要不符')
                with Image.open(SKILL/'assets/portrait'/n) as im: im.verify()
            return actual
        test('Alex comic PNG',art,'从可信原包恢复两项素材，不得自动切回真人；本项不核验授权')
    return dict(status='checks_passed' if all(x['ok'] for x in checks) else 'needs_setup',
        system=environment(),machine=platform.machine(),python=sys.executable,mode=mode,checks=checks,
        runtime_python=str(runtime_python(Path.home()/'.cache/two-alex-video/runtime')),
        not_checked=['未选模块与外部创作技能（另跑 bootstrap_skills.py）','ASR 实际转写对齐、模型下载及设备',
                     '浏览器播放及真实框架渲染','授权、字幕准确性、实际音画听审、平台遮挡与文件管理器可见性'])


def smoke(out, font=None):
    """Actual render + cache resume, using synthetic picture and tone, never a user's assets."""
    from PIL import Image, ImageDraw, ImageFont
    from render_video import render_plan
    if font is None:
        raise ValueError('Specify the actual project font with --font')
    out = Path(out).expanduser().resolve()
    # Refuse reuse to protect previous reports and artifacts.
    out.mkdir(parents=True, exist_ok=False)
    ff = tool('ffmpeg')
    source, audio, overlay = out/'原片 test.mp4', out/'技术测试音.wav', out/'字幕图层.mov'
    run([ff, '-v', 'error', '-y', '-f', 'lavfi', '-i', 'color=c=0x101723:s=640x360:r=25:d=2',
         '-c:v', 'libx264', '-pix_fmt', 'yuv420p', source])
    run([ff, '-v', 'error', '-y', '-f', 'lavfi', '-i', 'sine=frequency=440:duration=2:sample_rate=48000', audio])
    picture = Image.new('RGBA', (640, 360), (0, 0, 0, 0))
    face = ImageFont.truetype(str(Path(font).expanduser()), 32)
    ImageDraw.Draw(picture).text((36, 260), '中文字幕 · 技术测试', font=face, fill='white')
    png = out/'字幕 test.png'
    picture.save(png)
    run([ff, '-v', 'error', '-y', '-loop', '1', '-framerate', '25', '-i', png,
         '-t', '2', '-c:v', 'qtrle', '-pix_fmt', 'argb', overlay])
    config = out/'render-plan.json'
    write_json(config, {'width': 640, 'height': 360, 'fps': 25, 'audio': str(audio),
        'overlay_video': str(overlay), 'output': str(out/'测试成片.mp4'), 'workdir': str(out/'缓存'),
        'segments': [{'source': str(source), 'start': 0, 'end': 2, 'frames': 50}]})
    first = render_plan(config, jobs=1)
    second = render_plan(config, jobs=1)
    run([ff, '-v', 'error', '-xerror', '-i', first['output'], '-f', 'null', '-'])
    if second['export'] != 'cached' or second['clips_built']:
        raise RuntimeError('Smoke export did not resume its unchanged artifacts')
    meta = probe(first['output'])
    v=[s for s in meta['streams'] if s['codec_type']=='video']
    a=[s for s in meta['streams'] if s['codec_type']=='audio']
    if (len(v)!=1 or len(a)!=1 or v[0]['codec_name']!='h264' or a[0]['codec_name']!='aac'
            or int(v[0].get('nb_frames',0))!=50 or abs(float(meta['format']['duration'])-2)>.1):
        raise RuntimeError('测试片的帧数、时长或音视频轨道异常')
    report = {'status': 'passed', 'system': platform.system(), 'first': first, 'resume': second,
              'media': meta, 'scope': 'Synthetic FFmpeg/Chinese overlay/audio/cache only; no TTS, ASR or HyperFrames'}
    write_json(out/'smoke-report.json', report)
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--mode',choices=['speech','media','subtitles'],default='speech',help='完整基础环境、媒体合成或仅转写基础')
    for name in ('font','model','asr-python','binary','browser','project','report','smoke-out'):
        p.add_argument('--'+name,type=Path)
    for name in ('visual','denoise','portrait'):
        p.add_argument('--'+name,action='store_true')
    p.add_argument('--framework',choices=['hyperframes','remotion'])
    a=vars(p.parse_args())
    out=a.pop('smoke_out')
    dest=a.pop('report')
    if dest and (dest.suffix.lower()!='.json' or dest.exists()):p.error('--report 须指定不存在的新 .json 文件')
    if a['mode']=='subtitles' and out:p.error('合成测试请使用 --mode media 或 speech')
    r=check(**a)
    if out:
        if r['status']!='checks_passed':
            r['smoke']={'status':'skipped','reason':'先处理所选项缺失，或用 --mode media 单独验证合成'}
        else:
            try:r['smoke']=smoke(out,a['font'])
            except Exception as exc:
                r.update(status='needs_setup',smoke=dict(status='failed',reason=str(exc)[-700:],fix='检查输出目录是否全新、可写，核对 FFmpeg 与字体'))
    text=json.dumps(r,ensure_ascii=False,indent=2)
    print(text)
    if dest:
        dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('x',encoding='utf-8') as f:f.write(text+'\n')
    return 0 if r['status']=='checks_passed' else 1


if __name__=='__main__':
    cli_errors()
    sys.exit(main())
