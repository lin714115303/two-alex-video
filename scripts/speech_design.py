"""Export a project-owned design to identical browser/Demo/full assets."""
import argparse
import html
from html.parser import HTMLParser
import json
import re
import shutil
from pathlib import Path
from media_common import digest, key, read_json, resolve, write_json


PORTRAIT = Path(__file__).resolve().parents[1]/'assets'/'portrait'


def portrait_assets(design):
    mode = design.get('portrait_mode', 'real')
    if mode not in ('real', 'alex_comic'):
        raise ValueError('portrait_mode must be real or alex_comic')
    if not isinstance(design.get('portrait_nameplate', True), bool):
        raise ValueError('portrait_nameplate must be boolean')
    if mode == 'real':
        if design.get('portrait_nameplate'):
            raise ValueError('Comic nameplate requires alex_comic mode')
        return {}
    files = ['alex.png']
    if design.get('portrait_nameplate', True):
        files.append('nameplate.png')
    expected = read_json(PORTRAIT.parent/'sha256.json')
    checked = {}
    for name in files:
        sha = digest(PORTRAIT/name)
        if sha != expected.get('portrait/'+name):
            raise ValueError(f'本人漫画素材 {name} 与分发版清单不符，请核对来源并恢复原图，禁止自动切回真人')
        checked[name] = sha
    return checked


def check_portrait_pages(design, pages):
    # Only explicit speaker slots. Other video elements may carry silent B-roll.
    mode = design.get('portrait_mode', 'real')
    class Slots(HTMLParser):
        count = 0
        def handle_starttag(self, tag, attrs):
            fields = dict(attrs)
            if 'data-speech-portrait' not in fields:
                return
            if fields['data-speech-portrait'] != mode:
                raise ValueError('Conflicting portrait mode in project pages')
            if mode == 'alex_comic' and tag != 'div':
                raise ValueError('Use a div for the Alex comic portrait slot')
            self.count += 1

    total = 0
    for page in pages:
        text = page.read_text(encoding='utf-8')
        if 'data-speech-portrait' not in text.lower():
            continue
        parser = Slots()
        parser.feed(text)
        parser.close()
        total += parser.count
    if mode == 'alex_comic' and not total:
        raise ValueError('Missing Alex comic portrait slot')


def load_design(path):
    path = Path(path).resolve()
    value = read_json(path)
    canvas = value['canvas']
    if any(not isinstance(canvas[n], (int, float)) or canvas[n] <= 0
           for n in ('width', 'height', 'fps')):
        raise ValueError('Design canvas requires positive width/height/fps')
    fonts = {}
    for name, font in value.get('fonts', {}).items():
        if not re.fullmatch(r'[a-z][a-z0-9-]*', name):
            raise ValueError('Font keys must be CSS-safe names')
        source = resolve(path.parent, font)
        if not source.is_file():
            raise ValueError(f'Missing design font: {source}')
        fonts[name] = {'path': str(source), 'sha256': digest(source)}
    for name, token in value.get('tokens', {}).items():
        if not re.fullmatch(r'[a-z][a-z0-9-]*', name):
            raise ValueError('Token keys must be CSS-safe names')
        if not isinstance(token, (str, int, float)) or re.search(r'[;{}<>\n\r]', str(token)):
            raise ValueError('Tokens must be single CSS values')
    caption = value.get('caption', {})
    if caption.get('font') and caption['font'] not in fonts:
        raise ValueError('Caption font must reference an available project font')
    for name in ('font_size', 'max_width'):
        if name in caption and (not isinstance(caption[name], (int, float)) or caption[name] <= 0):
            raise ValueError('Caption dimensions must be positive')
    return value, fonts


def design_identity(path):
    value, fonts = load_design(path)
    identity = {'config': value, 'fonts': fonts}
    assets = portrait_assets(value)
    if assets:
        identity['portrait_assets'] = assets
    return identity


def export_design(path, out):
    identity = design_identity(path)
    value, fonts = identity['config'], identity['fonts']
    out = Path(out); out.mkdir(parents=True, exist_ok=True)
    css = ['/* Generated from project design; edit the JSON source. */']
    for name, font in fonts.items():
        source = Path(font['path'])
        dest = out/'fonts'/(name + source.suffix)
        dest.parent.mkdir(exist_ok=True); shutil.copy2(source, dest)
        css.append('@font-face{font-family:"Speech-' + name + '";src:url("fonts/' + dest.name + '")}')
    tokens = dict(value.get('tokens', {}))
    caption = value.get('caption', {})
    if 'font_size' in caption: tokens['caption-size'] = str(caption['font_size']) + 'px'
    if 'max_width' in caption: tokens['caption-width'] = str(caption['max_width']) + 'px'
    if 'font' in caption: tokens['caption-font'] = '"Speech-' + caption['font'] + '"'
    tokens.update({'canvas-width': value['canvas']['width'],
                   'canvas-height': value['canvas']['height']})
    css.append(':root{' + ''.join(f'--speech-{n}:{v};' for n, v in tokens.items()) + '}')
    # Bindings are authored CSS per composition, not a universal visual template.
    # Paths/selectors can vary; all three stages consume the same token source.
    for selector, declarations in value.get('css_bindings', {}).items():
        if re.search(r'[{}<>]', selector):
            raise ValueError('Invalid CSS selector')
        rendered = []
        for prop, token in declarations.items():
            if not re.fullmatch(r'[a-z-]+', prop) or token not in tokens:
                raise ValueError('CSS bindings must reference declared tokens')
            rendered.append(f'{prop}:var(--speech-{token}) !important;')
        css.append(selector + '{' + ''.join(rendered) + '}')
    if 'portrait_assets' in identity:
        (out/'portrait').mkdir(exist_ok=True)
        for name, sha in identity['portrait_assets'].items():
            dest = out/'portrait'/name
            shutil.copyfile(PORTRAIT/name, dest)
            if digest(dest) != sha:
                raise ValueError('Portrait asset changed during export')
        slot = '[data-speech-portrait="alex_comic"]'
        # Relative to the composition. Landscape projects place their own host slot.
        w,h = value['canvas']['width'],value['canvas']['height']
        scale = min(w/1080,h/1920) if h>w else min(h/1080,w/1920)
        css.append(slot + '{position:absolute;box-sizing:border-box;overflow:visible;'
                   + (f'left:{700*scale:g}px;top:{295*scale:g}px;' if h>w else '')
                   + f'width:{230*scale:g}px;height:{255*scale:g}px;'
                   + 'border-radius:17% / 15%;background:url("portrait/alex.png") center/cover no-repeat;}')
        css.append(slot + '>video{width:100%;height:100%;object-fit:cover;border-radius:inherit;display:block;}')
        if 'nameplate.png' in identity['portrait_assets']:
            css.append(slot + '::after{content:"";position:absolute;top:102%;right:0;width:123%;'
                       'aspect-ratio:692/116;background:url("portrait/nameplate.png") center/contain no-repeat;}')
    signature = key(identity)
    (out/'design.css').write_text('\n'.join(css) + '\n', encoding='utf-8')
    data = {'signature': signature, **value}
    write_json(out/'design.json', data)
    safe = json.dumps(data, ensure_ascii=False).replace('<', '\\u003c')
    (out/'design.js').write_text('window.SPEECH_DESIGN = ' + safe + ';\n', encoding='utf-8')
    return {'signature': signature, 'files': [str(p) for p in sorted(out.rglob('*')) if p.is_file()]}


def bind_design(path, target, role, pages=('index.html',)):
    """Install a snapshot into a NEW project/copy; never edit an approved render."""
    if role not in ('preview', 'demo', 'full'):
        raise ValueError('Unknown design role')
    target = Path(target).resolve()
    files = [resolve(target, page) for page in pages]
    if any(target not in p.parents or not p.is_file() for p in files):
        raise ValueError('HTML pages must exist inside the target project')
    check_portrait_pages(read_json(path), files)
    result = export_design(path, target/'speech-design')
    for page in files:
        import os
        prefix = Path(os.path.relpath(target/'speech-design', page.parent)).as_posix()
        snippet = ('<!-- speech-design:start -->\n'
                   f'<link rel="stylesheet" href="{html.escape(prefix)}/design.css">\n'
                   f'<script src="{html.escape(prefix)}/design.js"></script>\n'
                   '<!-- speech-design:end -->')
        text = page.read_text(encoding='utf-8')
        text = re.sub(r'<!-- speech-design:start -->.*?<!-- speech-design:end -->\s*', '', text, flags=re.S)
        if '</head>' not in text:
            raise ValueError('HTML page has no head element')
        page.write_text(text.replace('</head>', snippet + '\n</head>', 1), encoding='utf-8')
    write_json(target/'speech-design/binding.json', {'role': role, 'signature': result['signature'],
                'pages': [str(p.relative_to(target)) for p in files]})
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('design', type=Path); p.add_argument('--out', type=Path)
    p.add_argument('--target', type=Path); p.add_argument('--role', choices=['preview', 'demo', 'full'])
    p.add_argument('--page', action='append')
    a = p.parse_args()
    if a.target:
        result = bind_design(a.design, a.target, a.role, a.page or ['index.html'])
    elif a.out:
        result = export_design(a.design, a.out)
    else:
        p.error('Use --out or --target with --role')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    from platform_support import cli_errors
    cli_errors()
    main()
