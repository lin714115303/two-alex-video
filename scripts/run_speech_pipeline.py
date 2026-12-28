#!/usr/bin/env python3
"""Resumable speech_graphics stages; creative work remains with Codex."""
import argparse
import copy
from platform_support import lock_file, command_argv, reserved_name
import json
import re
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from media_common import digest, identity, key, probe, read_json, resolve, write_json
from speech_design import check_portrait_pages, design_identity, export_design, load_design
from speech_workflow import edit_state
from speech_noise import check as check_noise
from av_evidence import validate as validate_av
from subtitle_audit import audit, read_srt

ORDER = ('inspect', 'roughcut', 'subtitles', 'audit', 'analysis', 'design', 'styles', 'demo', 'full')
DEPS = {'inspect': [], 'roughcut': ['inspect'], 'subtitles': ['roughcut'],
        'audit': ['roughcut', 'subtitles'], 'analysis': ['roughcut', 'subtitles'], 'design': [],
        'styles': ['analysis', 'design'], 'demo': ['styles'], 'full': ['demo']}
REQUIRED = {'roughcut': 'base', 'subtitles': 'srt', 'analysis': 'analysis',
            'styles': 'html', 'demo': 'video', 'full': 'video'}


def check_subtitle_timeline(srt, base):
    """Cheap checks for reused/generated SRT; never invokes ASR or realignment."""
    cues = read_srt(srt)
    duration = float(probe(base)['format']['duration'])
    seen, previous_end = set(), 0
    for cue in cues:
        if (cue['id'] in seen or not 0 <= cue['start'] < cue['end'] <= duration+.001
                or cue['start'] < previous_end-.001):
            raise ValueError('Subtitle audit has blocking timeline errors; check SRT against the current base')
        seen.add(cue['id']); previous_end = cue['end']


def input_stage_spec(stage, c, records):
    """Preserve the source by default; a supplied accurate SRT takes priority."""
    spec = c.get('stages', {}).get(stage)
    if stage == 'roughcut':
        cut = c.get('roughcut', {})
        if not isinstance(cut, dict) or not isinstance(cut.get('enabled', False), bool):
            raise ValueError('roughcut.enabled must be a boolean')
        if cut.get('enabled', False):
            if not str(cut.get('user_quote') or '').strip():
                raise ValueError('Explicit roughcut request needs the actual user_quote')
            return spec
        # Old imported bases and completed command results can still be reused.
        # A missing/changed old command result cannot be rebuilt without a request.
        if spec and ('import' in spec or
                     (stage in records and records[stage].get('action') != 'source_reused')):
            return spec
        return {'preserve_source': True}
    if stage == 'subtitles' and c.get('reuse_srt') is not None:
        supplied = c['reuse_srt']
        if not isinstance(supplied, dict) or not all(supplied.get(k) for k in
                ('path', 'sha256', 'base_sha256', 'provenance')):
            raise ValueError('reuse_srt needs path, sha256, base_sha256 and provenance')
        return {'import': {'srt': {'path': supplied['path'], 'sha256': supplied['sha256']}},
                'bindings': {'base': supplied['base_sha256']}, 'provenance': supplied['provenance']}
    return spec


def load_config(path):
    path = Path(path).resolve(); c = read_json(path)
    if c.get('workflow') != 'speech_graphics':
        raise ValueError('This entrypoint only supports speech_graphics')
    return path, c, resolve(path.parent, c.get('state', 'workflow.json'))


def valid(record):
    try:
        return (record.get('status') == 'complete' and bool(record.get('artifacts')) and
                all(digest(a['path']) == a['sha256'] for a in record['artifacts'].values()))
    except (OSError, KeyError, TypeError):
        return False


def approval_binding(record):
    return key({'signature': record['signature'], 'artifacts': record['artifacts']})


def legacy_content_matches(record, prior_audit, signature_data, current):
    """Preserve old approvals when only the analysis dependency schema changes."""
    if not prior_audit or not valid(prior_audit):
        return False
    legacy_deps = {'audit': approval_binding(prior_audit)}
    content_deps = {n: approval_binding(current[n]) for n in ('roughcut', 'subtitles')}
    return (record.get('dependencies') == legacy_deps
            and prior_audit.get('dependencies') == content_deps
            and record.get('signature') == key({**signature_data, 'deps': legacy_deps}))


def style_choice(state_path, record):
    """Migrate a quoted legacy choice once, even when stopping at styles."""
    with edit_state(state_path) as state:
        approvals = state['execution'].setdefault('approvals', {})
        choice = approvals.get('style', {})
        legacy = state.get('style_selection') or {}
        if not choice and legacy.get('user_quote') and not state.get('preview_build', {}).get('needs_review'):
            choice = {**legacy, 'binding': approval_binding(record), 'migrated': True}
            approvals['style'] = choice
        return copy.deepcopy(choice)


LEGACY_NOTE = '旧工程只读。续做请在独立新目录建立配置，复核原片、基片和字幕，按 references/av-first.md 补齐真实音画记录。'
AV_NOTE = '在独立新工程用 av_evidence.py 建立待填记录，实际逐段听看原片，填写后再次校验。禁止从字幕推填。'


def av_info(config, c, path, state):
    evidence = resolve(config.parent, c.get('av_review', 'av-review.json'))
    legacy = path.exists() and state.get('execution', {}).get('av_workflow_version') != 1
    return {'legacy_read_only': legacy, 'path': str(evidence),
            'record': 'present_unverified' if evidence.is_file() else 'missing',
            'next': LEGACY_NOTE if legacy else (AV_NOTE if not evidence.is_file() else '创作前核验原片哈希、窗口覆盖与观察内容。')}


def check_av(evidence, source_id):
    av = identity(evidence)
    validate_av(read_json(evidence), source_id['sha256'], float(probe(source_id['path'])['format']['duration']))
    if digest(evidence) != av['sha256']:
        raise ValueError('AV review changed during validation')
    return av


def check_portrait_permission(config, c, src):
    if not c.get('design'):
        return
    design = resolve(config.parent, c['design'])
    if not design.is_file() or read_json(design).get('portrait_mode') != 'alex_comic':
        return
    # Per-source reference stays in the private project, never in a public design.
    record = c.get('portrait_permission')
    if (not isinstance(record, dict) or record.get('source_sha256') != src['sha256']
            or not isinstance(record.get('reference'), str) or not record['reference'].strip()):
        raise ValueError('Alex comic requires portrait_permission for this source and use')


def check_approval_input(config, c, path):
    state = read_json(path) if path.exists() else {}
    info = av_info(config, c, path, state)
    if info['legacy_read_only']: raise ValueError(LEGACY_NOTE)
    if info['record'] == 'missing': raise ValueError(AV_NOTE)
    src = identity(resolve(config.parent, c['source']))
    av = check_av(info['path'], src)
    check_portrait_permission(config, c, src)
    records = state.get('execution', {}).get('records', {})
    analysis = records.get('analysis', {})
    if not valid(analysis) or read_json(analysis['artifacts']['analysis']['path']).get('av_sha256') != av['sha256']:
        raise ValueError('Rebuild analysis and visuals with the current AV review before approval')


def status(config, verify_artifacts=True):
    config, c, path = load_config(config)
    state = read_json(path) if path.exists() else {}
    execution = state.get('execution', {})
    records = execution.get('records', {})
    decisions = {}
    for kind, field in (('style', 'style_selection'), ('demo', 'demo_approval')):
        choice = execution.get('approvals', {}).get(kind) or state.get(field)
        if choice:
            decisions[kind] = {k: choice[k] for k in ('name', 'user_quote', 'full_authorized') if k in choice}
    source = str(resolve(config.parent, c['source']))
    return {'status': execution.get('status', state.get('status', 'not_started')),
            'state': str(path), 'integrity_checked': verify_artifacts,
            'resume': {'source': source, 'av_review': av_info(config, c, path, state),
                'design': str(resolve(config.parent, c['design'])) if c.get('design') else None,
                'recorded_decisions': decisions,
                'decision_note': 'Historical instructions only; execute checks current dependencies and approvals.',
                'full_authorization': execution.get('full_authorization'),
                'series': execution.get('series_inheritance'),
                'failure': execution.get('failure'),
                'review_path': str(path.parent/'review.json'),
                'review_note': 'Read actual review evidence before claiming quality; this status does not perform review.'},
            'last_run': execution.get('last_run'),
            'stages': {n: {'status': r.get('status'),
            'artifacts': {k: a['path'] for k, a in r.get('artifacts', {}).items()
                          if k in ('base', 'srt', 'analysis', 'html', 'video', 'report', 'json')},
            'build_seconds': r.get('build_seconds'),
            'artifacts_intact': valid(r) if verify_artifacts else None}
            for n, r in records.items()}}


def decide(config, kind, quote, name=None, authorize_full=False):
    if not quote or not quote.strip(): raise ValueError('Record the actual user instruction')
    config, c, path = load_config(config)
    check_approval_input(config, c, path)
    with edit_state(path) as state:
        e = state.setdefault('execution', {}); records = e.get('records', {})
        stage = 'styles' if kind == 'style' else 'demo'
        record = records.get(stage, {})
        if not valid(record): raise ValueError(f'Build current {stage} before recording approval')
        # Demo depends on styles indirectly. Both carry the actual installed design signature.
        if 'design_binding' in record['artifacts']:
            installed = read_json(record['artifacts']['design_binding']['path'])
            if not c.get('design') or installed['signature'] != key(design_identity(resolve(config.parent, c['design']))):
                raise ValueError('Rebuild visuals for the current portrait design before approval')
        binding = approval_binding(record)
        if kind == 'style' and not name: raise ValueError('Style name is required')
        field = 'style_selection' if kind == 'style' else 'demo_approval'
        if state.get(field): state.setdefault('decision_history', []).append({field: copy.deepcopy(state[field])})
        decision = {'user_quote': quote, 'binding': binding}
        if kind == 'style': decision['name'] = name
        else: decision['full_authorized'] = bool(authorize_full)
        state[field] = decision
        e.setdefault('approvals', {})[kind] = copy.deepcopy(decision)
        if kind == 'style' and 'preview_build' in state:
            state['preview_build']['needs_review'] = False
    return decision


def export_series(config, output, quote, delivery_root):
    """Reuse one actually approved Demo for an explicitly authorized video batch."""
    if not quote or not quote.strip(): raise ValueError('Record the actual batch authorization')
    config, c, state_path = load_config(config)
    check_approval_input(config, c, state_path)
    e = read_json(state_path)['execution']; records = e['records']; approvals = e.get('approvals', {})
    for stage, kind in (('styles', 'style'), ('demo', 'demo')):
        record = records.get(stage, {}); approval = approvals.get(kind, {})
        if (not valid(record) or not approval.get('user_quote') or
                approval.get('binding') != approval_binding(record)):
            raise ValueError('Series requires a current approved style and Demo')
    design = records.get('design', {})
    if not valid(design): raise ValueError('Series design artifacts are missing or changed')
    design_signature = key(design_identity(resolve(config.parent, c['design'])))
    if read_json(design['artifacts']['json']['path'])['signature'] != design_signature:
        raise ValueError('Current design differs from the approved Demo')
    if records['demo']['dependencies'].get('styles') != approval_binding(records['styles']):
        raise ValueError('Demo belongs to another style revision')
    if records['styles']['dependencies'].get('design') != approval_binding(design):
        raise ValueError('Style belongs to another design revision')
    name = approvals['style']['name']
    if records['demo'].get('style_name') != name:
        raise ValueError('Approved Demo was not made with the selected style; verify the current Demo stage')
    folder = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', name).strip(' .')
    if not folder: raise ValueError('Style name cannot form a folder name')
    if reserved_name(folder): folder = '_' + folder
    output = Path(output).expanduser().resolve()
    if output.exists(): raise FileExistsError('Keep prior series approval; choose a new manifest path')
    root = Path(delivery_root).expanduser().resolve()
    destination = (root/folder).resolve()
    if destination.parent != root: raise ValueError('Style folder escapes delivery root')
    series = {'schema_version': 1, 'style_name': name, 'style_folder': folder,
        'origin_state': str(state_path), 'style_binding': approval_binding(records['styles']),
        'demo_binding': approval_binding(records['demo']), 'design_signature': design_signature,
        'user_quote': quote, 'delivery_root': str(root), 'delivery_directory': str(destination)}
    write_json(output, series)
    return {'path': str(output), 'sha256': digest(output), 'delivery_directory': str(destination)}


def load_series(config, c):
    locator = c.get('series_style')
    if locator is None: return None
    path = resolve(config.parent, locator['path'])
    if digest(path) != locator['sha256']: raise ValueError('Series manifest hash mismatch')
    series = read_json(path)
    if series.get('schema_version') != 1 or not str(series.get('user_quote', '')).strip():
        raise ValueError('Missing batch authorization')
    e = read_json(series['origin_state'])['execution']
    for stage, kind in (('styles', 'style'), ('demo', 'demo')):
        record = e['records'].get(stage, {}); approval = e.get('approvals', {}).get(kind, {})
        expected = series['style_binding' if kind == 'style' else 'demo_binding']
        if (not valid(record) or approval_binding(record) != expected or
                approval.get('binding') != expected or not approval.get('user_quote')):
            raise ValueError('Series approval is stale or its evidence changed')
    if e['approvals']['style']['name'] != series['style_name']:
        raise ValueError('Series style name changed')
    if e['records']['demo'].get('style_name') != series['style_name']:
        raise ValueError('Series Demo belongs to another selected style')
    if key(design_identity(resolve(config.parent, c['design']))) != series['design_signature']:
        raise ValueError('Project design differs from approved series style')
    return {**series, 'manifest_path': str(path), 'manifest_sha256': locator['sha256']}


def execute(config, through='styles', full_authorization=None):
    config, c, state_path = load_config(config)
    root = config.parent
    previous = read_json(state_path) if state_path.exists() else {}
    if previous.get('workflow', 'speech_graphics') != 'speech_graphics':
        raise ValueError('Refusing to replace a different workflow')
    info = av_info(config, c, state_path, previous)
    creative = ORDER.index(through) >= ORDER.index('analysis')
    missing = creative and info['record'] == 'missing'
    if info['legacy_read_only'] or missing:
        return {'status': 'awaiting_av_review' if missing else 'legacy_project_read_only',
                'state': str(state_path), 'actions': {}, 'av_review': info}
    source_id = identity(resolve(root, c['source']))
    av = check_av(info['path'], source_id) if creative else None
    if ORDER.index(through) >= ORDER.index('design'):
        check_portrait_permission(config, c, source_id)
    state_path.parent.mkdir(parents=True, exist_ok=True)
    with state_path.with_name(state_path.stem + '-run.lock').open('a+b') as lock:
        try: lock_file(lock, blocking=False)
        except BlockingIOError as exc: raise RuntimeError('A speech run is already active') from exc
        if state_path.exists() and av_info(config, c, state_path, read_json(state_path))['legacy_read_only']:
            raise ValueError(LEGACY_NOTE)
        started = time.perf_counter()
        metrics = {'started_at': datetime.now(timezone.utc).isoformat(),
                   'through': through, 'stages': {}, 'scope': 'executor_only'}
        try:
            result = _execute(config, c, state_path, root, through, full_authorization, metrics, source_id, av)
            metrics['status'] = result['status']
            return result
        except Exception as exc:
            metrics.update(status='failed', error=str(exc))
            raise
        finally:
            metrics['elapsed_seconds'] = round(time.perf_counter()-started, 4)
            with edit_state(state_path) as state:
                state.setdefault('execution', {}).update(last_run=metrics, av_workflow_version=1)


def _execute(config, c, state_path, root, through, full_authorization, metrics, source_id, av):
    series = load_series(config, c)
    source = Path(source_id['path'])
    with edit_state(state_path) as state:
        if state.get('workflow', 'speech_graphics') != 'speech_graphics':
            raise ValueError('Refusing to replace a different workflow')
        state.setdefault('workflow', 'speech_graphics'); state.setdefault('schema_version', 1)
        state.setdefault('execution', {})['av_workflow_version'] = 1
        state['execution'].setdefault('records', {})
        if series:
            state['execution']['series_inheritance'] = series
    state = read_json(state_path); records = state['execution']['records']
    prior_audit = copy.deepcopy(records.get('audit'))
    context = {'source': str(source), 'project_dir': str(root)}
    if series:
        context['style_name'] = series['style_name']
        context['series.manifest'] = series['manifest_path']
    if c.get('design'): context['design_source'] = str(resolve(root, c['design']))
    current = {}; actions = {}

    def finish(value):
        with edit_state(state_path) as s:
            s['execution']['status'] = value
        return {'status': value, 'state': str(state_path), 'actions': actions}

    def expand(value):
        def replace(m):
            if m[1] not in context: raise ValueError(f'Unknown placeholder: {m[0]}')
            return str(context[m[1]])
        return re.sub(r'\{([a-z_][a-z0-9_.]*)\}', replace, str(value))

    if av:
        evidence = Path(av['path'])
        context['av.review'] = av['path']
        context['av.sha256'] = av['sha256']

    for stage in ORDER[:ORDER.index(through)+1]:
        if series and stage in ('styles', 'demo'): continue
        spec = input_stage_spec(stage, c, records)
        if stage not in ('inspect', 'audit', 'design') and not spec:
            return finish('awaiting_' + stage + '_preparation')
        # Stop at real human choices, preserving earlier decisions as history.
        latest = read_json(state_path)
        approvals = latest.get('execution', {}).get('approvals', {})
        if stage == 'demo':
            choice = style_choice(state_path, current['styles'])
            if choice.get('binding') != approval_binding(current['styles']):
                return finish('awaiting_style_selection')
            context['style_name'] = choice['name']
        if stage == 'full' and not series:
            approval = approvals.get('demo', {})
            if approval.get('binding') != approval_binding(current['demo']):
                return finish('awaiting_demo_approval')
            prior_authorization = latest['execution'].get('full_authorization', {})
            authorization = (approval.get('full_authorized') or full_authorization or
                (prior_authorization.get('binding') == approval['binding'] and prior_authorization.get('user_quote')))
            if not authorization: return finish('awaiting_full_authorization')
            if full_authorization:
                with edit_state(state_path) as s:
                    s['execution']['full_authorization'] = {'user_quote': full_authorization,
                                                            'binding': approval['binding']}
        stage_started = time.perf_counter()
        dependencies = ('analysis', 'design') if series and stage == 'full' else DEPS[stage]
        # Analysis normally depends on speech, not font measurements. Adapters that
        # consume audit output must still rebuild when that report changes.
        content_only = (stage == 'analysis' and not spec.get('depends_on_audit')
                        and '{audit.' not in json.dumps(spec, ensure_ascii=False))
        if stage == 'analysis' and not content_only:
            dependencies = ['roughcut', 'subtitles', 'audit']
        deps = {n: approval_binding(current[n]) for n in dependencies}
        if series and stage == 'full': deps['series'] = series['manifest_sha256']
        # Audit depends only on measurement settings, not colors/motion.
        settings = dict(c.get('audit', {}))
        if stage == 'audit' and c.get('design'):
            design_path = resolve(root, c['design'])
            design, fonts = load_design(design_path)
            caption = design.get('caption', {})
            for name in ('font_size', 'max_width'):
                if name in caption: settings[name] = caption[name]
            if caption.get('font'):
                settings['font'] = fonts[caption['font']]['path']
        tracked = {}
        if stage == 'analysis':
            tracked['av_review'] = av
        if stage == 'inspect': tracked['source'] = source_id
        if stage == 'audit':
            for name in ('font', 'alignment'):
                if settings.get(name): tracked[name] = identity(resolve(root, settings[name]))
        if stage == 'design': tracked['design'] = design_identity(resolve(root, c['design']))
        if spec:
            for pattern in spec.get('inputs', []):
                value = expand(pattern)
                paths = sorted(root.glob(value[5:])) if value.startswith('glob:') else [resolve(root, value)]
                if not paths: raise ValueError(f'Stage input glob has no matches: {value}')
                for path in paths:
                    tracked[str(path)] = identity(path)
        signature_data = {'version': 1, 'stage': stage, 'deps': deps, 'spec': spec,
                         'settings': settings if stage == 'audit' else {}, 'tracked': tracked,
                         'style': context.get('style_name') if stage in ('demo', 'full') else None}
        signature = key(signature_data)
        old = records.get(stage, {})
        matches = (old.get('signature') == signature or
                   (content_only and old.get('content_signature') == signature))
        if (content_only and not matches and valid(old)
                and legacy_content_matches(old, prior_audit, signature_data, current)):
            # Keep signature/artifacts stable so this upgrade alone doesn't
            # invalidate a user's style choice, Demo or already rendered video.
            old['content_signature'] = signature
            old['content_dependencies'] = deps
            with edit_state(state_path) as s:
                s['execution']['records'][stage] = old
            matches = True
        if matches and valid(old):
            if stage == 'subtitles':
                check_subtitle_timeline(old['artifacts']['srt']['path'], context['roughcut.base'])
            record = old; actions[stage] = 'cached'
            if stage in ('demo', 'full'):
                # Matching execution signature proves the style for legacy cache records.
                if record.get('style_name', context['style_name']) != context['style_name']:
                    raise ValueError('Cached render style record is inconsistent')
                if 'style_name' not in record:
                    record['style_name'] = context['style_name']
                    with edit_state(state_path) as s:
                        s['execution']['records'][stage]['style_name'] = context['style_name']
        else:
            folder = root/'.speech-build'/stage/(signature[:12]+'-'+uuid.uuid4().hex[:8])
            folder.mkdir(parents=True, exist_ok=False); context['stage_dir'] = str(folder)
            try:
                outputs, imported = {}, False
                if stage == 'inspect':
                    meta = probe(source)
                    if not any(s['codec_type'] == 'audio' for s in meta['streams']):
                        raise ValueError('Speech input has no original audio')
                    write_json(folder/'media.json', meta); outputs['media'] = folder/'media.json'
                elif stage == 'roughcut' and spec.get('preserve_source'):
                    outputs['base'] = source
                elif stage == 'audit':
                    meta = probe(context['roughcut.base'])
                    duration = float(meta['format']['duration'])
                    args = {**settings}
                    for name in ('font', 'alignment'):
                        if args.get(name): args[name] = resolve(root, args[name])
                    result = audit(context['subtitles.srt'], folder, duration,
                                   base=context['roughcut.base'], **args)
                    if result['errors']: raise ValueError('Subtitle audit has blocking timeline errors; see stage report')
                    outputs = {'report': folder/'subtitle-audit.json', 'notes': folder/'字幕与文案检查.md'}
                elif stage == 'design':
                    export_design(resolve(root, c['design']), folder)
                    outputs = {'json': folder/'design.json', 'css': folder/'design.css', 'js': folder/'design.js'}
                    for path in (folder/'fonts').glob('*'): outputs['font-'+path.stem] = path
                    for path in (folder/'portrait').glob('*'): outputs['portrait-'+path.stem] = path
                elif 'import' in spec:
                    imported = True
                    expected = ({'source': source_id['sha256']} if stage == 'roughcut' else
                                {'base': digest(context['roughcut.base'])})
                    if stage in ('analysis', 'styles', 'demo', 'full'):
                        expected['srt'] = digest(context['subtitles.srt'])
                        expected['av'] = av['sha256']
                    if stage in ('styles', 'demo', 'full'):
                        expected['design'] = read_json(context['design.json'])['signature']
                    if stage in ('demo', 'full'): expected['style'] = context['style_name']
                    if stage == 'full':
                        if series: expected['series'] = series['manifest_sha256']
                        else: expected['demo'] = digest(context['demo.video'])
                    if spec.get('bindings') != expected:
                        raise ValueError('Imported artifacts need current dependency bindings: ' + json.dumps(expected, ensure_ascii=False))
                    if not spec.get('provenance'): raise ValueError('Imports require provenance; do not claim a new ASR/render')
                    for name, a in spec['import'].items():
                        path = resolve(root, a['path'])
                        if digest(path) != a['sha256']: raise ValueError('Imported artifact hash mismatch')
                        outputs[name] = path
                else:
                    if stage == 'roughcut' and not c.get('roughcut', {}).get('enabled', False):
                        raise ValueError('Explicit roughcut request required to rebuild this existing cut; '
                                         'reuse a verified base or record roughcut.enabled and user_quote')
                    argv = spec.get('argv')
                    if not isinstance(argv, list) or not argv or not all(isinstance(x, str) for x in argv):
                        raise ValueError('A stage needs an argv list or verified import')
                    if not spec.get('tool_version'): raise ValueError('Record the actual tool/runtime version')
                    command = [expand(x) for x in argv]
                    write_json(folder/'command.json', {'argv': command, 'tool_version': spec['tool_version']})
                    with (folder/'execution.log').open('wb') as log:
                        result = subprocess.run(command_argv(command), cwd=resolve(root, spec.get('cwd', '.')),
                            stdout=log, stderr=subprocess.STDOUT, timeout=spec.get('timeout', 3600))
                    if result.returncode: raise RuntimeError(f'{stage} failed ({result.returncode}); log: {folder / "execution.log"}')
                    for name, output in spec.get('outputs', {}).items():
                        path = resolve(folder, output)
                        if folder not in path.parents: raise ValueError('Generated outputs must be inside stage_dir')
                        outputs[name] = path
                if stage in REQUIRED and REQUIRED[stage] not in outputs:
                    raise ValueError(f'{stage} requires output {REQUIRED[stage]}')
                if stage == 'subtitles':
                    check_subtitle_timeline(outputs['srt'], context['roughcut.base'])
                artifacts = {name: identity(path) for name, path in outputs.items()}
                if not artifacts or any(Path(a['path']).stat().st_size == 0 for a in artifacts.values()):
                    raise ValueError('Missing/empty stage output')
                if stage == 'analysis':
                    review = read_json(outputs['analysis'])
                    if review.get('av_sha256') != av['sha256'] or digest(evidence) != av['sha256']:
                        raise ValueError('Analysis must reference the current AV review')
                    if (review.get('srt_sha256') != digest(context['subtitles.srt']) or
                        not review.get('decisions') or not review.get('reviewed_by')):
                        raise ValueError('Analysis needs SRT-bound semantic decisions and reviewed_by')
                if stage in ('demo', 'full'):
                    meta = probe(outputs['video'])
                    if sum(s['codec_type'] == 'audio' for s in meta['streams']) != 1:
                        raise ValueError('Render must contain one original-voice audio track')
                    write_json(folder/'technical.json', meta)
                if stage in ('styles', 'demo', 'full'):
                    if 'design_binding' not in outputs:
                        raise ValueError('Visual stages must provide design_binding from speech_design.bind_design')
                    binding = read_json(outputs['design_binding'])
                    expected_role = 'preview' if stage == 'styles' else stage
                    if (binding.get('signature') != read_json(context['design.json'])['signature'] or
                        binding.get('role') != expected_role):
                        raise ValueError('Preview/Demo/full design binding mismatch')
                    # A manifest alone is insufficient: hash installed assets and
                    # pages, and verify that the pages actually load both assets.
                    from html import unescape
                    binding_dir = Path(outputs['design_binding']).parent
                    project_dir = binding_dir.parent.resolve()
                    for name, asset in current['design']['artifacts'].items():
                        original_asset = Path(asset['path'])
                        relative = original_asset.relative_to(Path(current['design']['folder']))
                        installed = binding_dir/relative
                        if digest(installed) != asset['sha256']:
                            raise ValueError('Installed design asset differs from shared configuration')
                        artifacts['design-asset-'+name] = identity(installed)
                    if not binding.get('pages'): raise ValueError('Design binding has no HTML pages')
                    installed_pages = []
                    for i, page in enumerate(binding['pages']):
                        page = resolve(project_dir, page)
                        if project_dir not in page.parents: raise ValueError('Design page outside project')
                        text = page.read_text(encoding='utf-8')
                        links = [resolve(page.parent, unescape(x)) for x in
                                 re.findall(r'(?:href|src)="([^"]+)"', text) if not re.match(r'[a-z]+:|#', x)]
                        if any((binding_dir/name).resolve() not in links for name in ('design.css', 'design.js')):
                            raise ValueError('HTML page does not load shared design CSS and JS')
                        artifacts['design-page-'+str(i)] = identity(page)
                        installed_pages.append(page)
                    check_portrait_pages(read_json(context['design.json']), installed_pages)
                record = {'status': 'complete', 'signature': signature, 'dependencies': deps,
                          'artifacts': artifacts, 'folder': str(folder),
                          'build_seconds': round(time.perf_counter()-stage_started, 4),
                          'action': ('source_reused' if stage == 'roughcut' and spec.get('preserve_source') else
                                     'imported_with_evidence' if imported else 'built')}
                if stage in ('demo', 'full'): record['style_name'] = context['style_name']
                actions[stage] = record['action']
            except Exception as exc:
                metrics['stages'][stage] = {'action': 'failed',
                    'elapsed_seconds': round(time.perf_counter()-stage_started, 4)}
                with edit_state(state_path) as s:
                    s['execution'].update(status='failed', failed_stage=stage,
                        failure={'message': str(exc), 'folder': str(folder)})
                raise
            with edit_state(state_path) as s:
                e = s['execution']
                if stage in e['records']: e.setdefault('history', []).append({stage: e['records'][stage]})
                e['records'][stage] = record
                e.pop('failure', None); e.pop('failed_stage', None)
            records[stage] = record
        metrics['stages'][stage] = {'action': actions[stage],
            'elapsed_seconds': round(time.perf_counter()-stage_started, 4)}
        current[stage] = record
        if through in ('analysis', 'styles', 'demo', 'full') and stage in ('inspect', 'roughcut', 'demo', 'full'):
            media = (source_id if stage == 'inspect' else
                     record['artifacts']['base' if stage == 'roughcut' else 'video'])
            checks = metrics.setdefault('noise_checks', {})
            if stage == 'roughcut' and media == source_id:
                checks[stage] = checks['inspect']
            else:
                checks[stage] = check_noise(media['path'], root/'.speech-build'/'noise')
            context[stage+'.noise_report'] = checks[stage]['report']
        for name, artifact in record['artifacts'].items(): context[stage+'.'+name] = artifact['path']
    if series and through in ('styles', 'demo'): return finish('series_style_reused')
    if through == 'styles':
        selection = style_choice(state_path, current['styles'])
        return finish('styles_ready' if selection.get('binding') == approval_binding(current['styles'])
                      else 'awaiting_style_selection')
    if through == 'demo': return finish('awaiting_demo_approval')
    if through == 'full': return finish('exported_review_required')
    return finish(through+'_ready')


def main():
    p = argparse.ArgumentParser(description=__doc__); p.add_argument('config', type=Path)
    p.add_argument('--status', action='store_true'); p.add_argument('--through', choices=ORDER, default='styles')
    p.add_argument('--brief', action='store_true', help='With --status, skip media hashing; not an integrity check')
    p.add_argument('--select-style'); p.add_argument('--approve-demo', action='store_true')
    p.add_argument('--quote'); p.add_argument('--full-authorized', action='store_true')
    p.add_argument('--full-authorization')
    p.add_argument('--export-series', type=Path)
    p.add_argument('--series-quote')
    p.add_argument('--delivery-root', type=Path)
    a = p.parse_args()
    if a.export_series:
        if not a.series_quote or not a.delivery_root:
            p.error('--export-series requires --series-quote and --delivery-root')
        result = export_series(a.config, a.export_series, a.series_quote, a.delivery_root)
    elif a.status: result = status(a.config, verify_artifacts=not a.brief)
    elif a.select_style or a.approve_demo:
        result = decide(a.config, 'style' if a.select_style else 'demo', a.quote,
                        a.select_style, a.full_authorized)
    else: result = execute(a.config, a.through, a.full_authorization)
    if a.status and a.brief:
        print(json.dumps(result, ensure_ascii=False, separators=(',', ':')))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    from platform_support import cli_errors
    cli_errors()
    main()
