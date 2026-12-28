"""Behavioral regressions for speech stages, design consistency and choice safety."""
import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]/'scripts'
sys.path.insert(0, str(SCRIPTS))
from media_common import digest, key, read_json, write_json
from speech_design import bind_design, design_identity
from speech_workflow import update_preview
from subtitle_audit import audit, read_srt
from run_speech_pipeline import execute, decide, status, export_series, DEPS


class SpeechTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='speech-regression-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.video = self.root/'original.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
            'color=c=navy:size=160x240:rate=25:duration=1', '-f', 'lavfi', '-i',
            'sine=frequency=330:duration=1', '-c:v', 'libx264', '-threads', '1',
            '-c:a', 'aac', '-shortest', str(self.video)], check=True)
        self.av = self.root/'av-review.json'
        write_json(self.av,dict(source_sha256=digest(self.video),method='test fixture',
            reviewed_by='synthetic',audio_heard=True,frames_seen=True,
            windows=[dict(start=0,end=1,heard='tone',seen='navy',decision='hold')]))
        self.srt = self.root/'original.srt'
        self.srt.write_text('1\n00:00:00,000 --> 00:00:01,000\n可能是15度\n', encoding='utf-8')
        self.design = self.root/'speech-design.json'
        write_json(self.design, {'canvas': {'width': 1080, 'height': 1920, 'fps': 30},
            'tokens': {'accent': '#ff9500', 'caption-size': '54px'},
            'css_bindings': {'.speech-caption': {'font-size': 'caption-size', 'color': 'accent'}}})
        self.config = self.root/'speech-project.json'
        def generated(stage):
            spec = {'argv': [sys.executable, str(Path(__file__).parent/'speech_fixture_builder.py'),
                '--stage', stage, '--av', '{av.review}', '--out', '{stage_dir}', '--source', '{roughcut.base}',
                '--srt', '{subtitles.srt}', '--design', str(self.design), '--scripts', str(SCRIPTS)],
                'tool_version': 'offline FFmpeg fixture', 'inputs': [str(Path(__file__).parent/'speech_fixture_builder.py')],
                'outputs': {'analysis': 'analysis.json'} if stage == 'analysis' else
                    {'html': 'index.html', 'design_binding': 'speech-design/binding.json'}}
            if stage in ('demo', 'full'): spec['outputs']['video'] = 'video.mp4'
            return spec
        self.c = {'workflow': 'speech_graphics', 'source': str(self.video), 'design': str(self.design),
            'stages': {
                'roughcut': {'import': {'base': {'path': str(self.video), 'sha256': digest(self.video)}},
                            'bindings': {'source': digest(self.video)}, 'provenance': 'user already edited'},
                'subtitles': {'import': {'srt': {'path': str(self.srt), 'sha256': digest(self.srt)}},
                              'bindings': {'base': digest(self.video)}, 'provenance': 'synthetic SRT, not WhisperX'},
                **{s: generated(s) for s in ('analysis', 'styles', 'demo', 'full')}}}
        write_json(self.config, self.c)

    def test_av_required_before_creative_work(self):
        obs=read_json(self.av)
        self.av.unlink()
        files = set(self.root.iterdir())
        self.assertEqual(execute(self.config,'styles')['status'],'awaiting_av_review')
        self.assertEqual(files, set(self.root.iterdir()))
        self.assertEqual(execute(self.config,'subtitles')['status'],'subtitles_ready')
        for change in (dict(audio_heard=False),dict(source_sha256='stale'),
                       dict(windows=[dict(obs['windows'][0],start=.4)])):
            write_json(self.av,{**obs,**change})
            with self.assertRaises(ValueError): execute(self.config,'analysis')
        write_json(self.av,obs)
        execute(self.config,'analysis')
        obs['windows'][0]['decision']='new visual'
        write_json(self.av,obs)
        actions=execute(self.config,'analysis')['actions']
        self.assertEqual(actions['analysis'],'built')
        self.assertEqual(actions['subtitles'],'cached')

    def record(self, stage): return read_json(self.root/'workflow.json')['execution']['records'][stage]

    def demo(self):
        execute(self.config, 'styles')
        decide(self.config, 'style', '使用混合', '混合')
        return execute(self.config, 'demo')

    def series_follower(self):
        self.demo(); decide(self.config, 'demo', '这个 Demo 确认')
        manifest = self.root/'series.json'
        result = export_series(self.config, manifest, '后续视频沿用这套风格制作完整版', self.root/'deliveries')
        child = self.root/'next-video'; child.mkdir()
        source = child/'next.mp4'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(self.video), '-vf', 'hflip',
            '-metadata', 'title=another input', '-c:a', 'copy', str(source)], check=True)
        write_json(child/'av-review.json',dict(read_json(self.av),source_sha256=digest(source)))
        c = copy.deepcopy(self.c); c['source'] = str(source)
        for stage in ('roughcut', 'styles', 'demo'): c['stages'].pop(stage)
        c['stages']['subtitles']['bindings']['base'] = digest(source)
        c['series_style'] = {k: result[k] for k in ('path', 'sha256')}
        path = child/'speech-project.json'; write_json(path, c)
        return path, c, result

    def test_series_export_requires_real_demo_approval(self):
        self.demo()
        with self.assertRaisesRegex(ValueError, 'approved'):
            export_series(self.config, self.root/'series.json', '后续沿用', self.root/'deliveries')

    def test_series_reselecting_style_cannot_approve_old_style_demo(self):
        self.demo(); decide(self.config, 'demo', '确认混合 Demo')
        decide(self.config, 'style', '改选清爽', '清爽')
        with self.assertRaisesRegex(ValueError, 'not made with the selected style'):
            export_series(self.config, self.root/'series.json', '后续沿用', self.root/'deliveries')

    def test_series_legacy_style_record_is_verified_by_cached_execution(self):
        self.demo(); decide(self.config, 'demo', '确认这个 Demo')
        state = read_json(self.root/'workflow.json')
        state['execution']['records']['demo'].pop('style_name')
        write_json(self.root/'workflow.json', state)
        with self.assertRaisesRegex(ValueError, 'selected style'):
            export_series(self.config, self.root/'series.json', '后续沿用', self.root/'deliveries')
        self.assertEqual(execute(self.config, 'demo')['actions']['demo'], 'cached')
        result = export_series(self.config, self.root/'series.json', '后续沿用', self.root/'deliveries')
        self.assertTrue(Path(result['path']).is_file())

    def test_series_followers_keep_individual_content_without_repeated_demo(self):
        path, c, series = self.series_follower()
        result = execute(path, 'full')
        self.assertEqual(result['status'], 'exported_review_required')
        records = read_json(path.parent/'workflow.json')['execution']['records']
        self.assertNotIn('styles', records); self.assertNotIn('demo', records)
        self.assertEqual(records['roughcut']['artifacts']['base']['path'], str(Path(c['source']).resolve()))
        self.assertEqual(records['full']['dependencies']['series'], series['sha256'])
        self.assertEqual(Path(series['delivery_directory']), (self.root/'deliveries'/'混合').resolve())
        self.assertEqual(execute(path, 'full')['actions']['full'], 'cached')
        # A later video's own subtitle changes must rebuild its content, with no new Demo.
        local_srt = path.parent/'next.srt'; local_srt.write_text(self.srt.read_text(encoding='utf-8').replace('15', '16'), encoding='utf-8')
        c['stages']['subtitles']['import']['srt'] = {'path': str(local_srt), 'sha256': digest(local_srt)}
        write_json(path, c)
        changed = execute(path, 'full')
        self.assertEqual(changed['status'], 'exported_review_required')
        self.assertEqual(changed['actions']['full'], 'built')
        self.assertNotIn('demo', changed['actions'])

    def test_series_changed_style_or_evidence_cannot_reuse_approval(self):
        path, c, _ = self.series_follower()
        altered = path.parent/'altered.json'; d = read_json(self.design)
        d['tokens']['accent'] = '#000000'; write_json(altered, d)
        c['design'] = str(altered); write_json(path, c)
        with self.assertRaisesRegex(ValueError, 'differs'): execute(path, 'full')
        c['design'] = str(self.design); write_json(path, c)
        Path(self.record('demo')['artifacts']['video']['path']).write_bytes(b'corrupt')
        with self.assertRaisesRegex(ValueError, 'evidence changed'): execute(path, 'full')

    def test_series_manifest_changes_require_explicit_rebinding(self):
        path, c, result = self.series_follower()
        manifest = read_json(result['path']); manifest['style_name'] = 'another'
        write_json(result['path'], manifest)
        with self.assertRaisesRegex(ValueError, 'manifest hash mismatch'): execute(path, 'full')

    def test_resume_and_real_render_without_automatic_full(self):
        one = execute(self.config, 'demo')
        self.assertEqual(one['status'], 'awaiting_style_selection')
        self.assertNotIn('demo', read_json(self.root/'workflow.json')['execution']['records'])
        decide(self.config, 'style', '使用混合', '混合')
        self.assertEqual(execute(self.config, 'demo')['status'], 'awaiting_demo_approval')
        video = self.record('demo')['artifacts']['video']['path']
        subprocess.run(['ffmpeg', '-v', 'error', '-i', video, '-f', 'null', '-'], check=True, capture_output=True)
        again = execute(self.config, 'demo')
        self.assertTrue(all(a == 'cached' for a in again['actions'].values()))
        self.assertEqual(self.record('demo')['artifacts']['video']['path'], video)
        self.assertEqual(execute(self.config, 'full')['status'], 'awaiting_demo_approval')
        decide(self.config, 'demo', '这个 Demo 可以')
        self.assertEqual(execute(self.config, 'full')['status'], 'awaiting_full_authorization')
        self.assertEqual(execute(self.config, 'full', '继续制作完整版')['status'], 'exported_review_required')
        self.assertEqual(execute(self.config, 'full')['actions']['full'], 'cached')

    def test_color_change_retains_audio_and_srt_but_invalidates_visual_approval(self):
        self.demo(); base = self.record('roughcut'); sub = self.record('subtitles'); old_demo = self.record('demo')
        decide(self.config, 'demo', '认可此版', authorize_full=True)
        d = read_json(self.design); d['tokens']['accent'] = '#ff2200'; write_json(self.design, d)
        changed = execute(self.config, 'full')
        self.assertEqual(changed['status'], 'awaiting_style_selection')
        self.assertEqual(self.record('roughcut'), base); self.assertEqual(self.record('subtitles'), sub)
        self.assertEqual(changed['actions']['audit'], 'cached')
        self.assertEqual(digest(old_demo['artifacts']['video']['path']), old_demo['artifacts']['video']['sha256'])
        decide(self.config, 'style', '新版颜色可以', '混合')
        execute(self.config, 'demo')
        self.assertEqual(execute(self.config, 'full')['status'], 'awaiting_demo_approval')

    def test_caption_measurements_reuse_content_but_refresh_audit_and_visuals(self):
        execute(self.config, 'styles')
        analysis = self.record('analysis')
        d = read_json(self.design)
        d['caption'] = {'font_size': 60, 'max_width': 800}
        write_json(self.design, d)
        result = execute(self.config, 'styles')
        self.assertEqual(result['actions']['audit'], 'built')
        self.assertEqual(result['actions']['analysis'], 'cached')
        self.assertEqual(result['actions']['styles'], 'built')
        self.assertEqual(self.record('analysis'), analysis)
        self.srt.write_text(self.srt.read_text(encoding='utf-8').replace('15度', '十五度'), encoding='utf-8')
        self.c['stages']['subtitles']['import']['srt']['sha256'] = digest(self.srt)
        write_json(self.config, self.c)
        self.assertEqual(execute(self.config, 'styles')['actions']['analysis'], 'built')

    def test_analysis_using_audit_still_rebuilds(self):
        self.c['stages']['analysis']['depends_on_audit'] = True
        write_json(self.config, self.c)
        execute(self.config, 'styles')
        self.c['audit'] = {'max_width': 800}
        write_json(self.config, self.c)
        result = execute(self.config, 'styles')
        self.assertEqual(result['actions']['audit'], 'built')
        self.assertEqual(result['actions']['analysis'], 'built')

    def test_legacy_analysis_cache_migrates_without_invalidating_demo(self):
        with patch.dict(DEPS, {'analysis': ['audit']}):
            self.demo()
        before = self.record('demo')
        result = execute(self.config, 'demo')
        self.assertTrue(all(v == 'cached' for v in result['actions'].values()))
        self.assertIn('content_signature', self.record('analysis'))
        self.assertEqual(self.record('demo'), before)
        self.c['audit'] = {'max_width': 800}
        write_json(self.config, self.c)
        result = execute(self.config, 'demo')
        self.assertEqual(result['actions']['audit'], 'built')
        self.assertEqual(result['actions']['analysis'], 'cached')
        self.assertEqual(result['actions']['demo'], 'cached')

    def test_legacy_migration_rejects_changed_analysis_inputs(self):
        with patch.dict(DEPS, {'analysis': ['audit']}):
            execute(self.config, 'styles')
        self.c['stages']['analysis']['tool_version'] = 'changed analysis adapter'
        write_json(self.config, self.c)
        self.assertEqual(execute(self.config, 'styles')['actions']['analysis'], 'built')

    def test_brief_status_does_not_hash_or_claim_integrity(self):
        execute(self.config, 'styles')
        decide(self.config, 'style', '使用混合', '混合')
        before = (self.root/'workflow.json').read_bytes()
        with patch('run_speech_pipeline.digest', side_effect=AssertionError('Unexpected hash read')):
            result = status(self.config, verify_artifacts=False)
        output = subprocess.check_output([sys.executable, str(SCRIPTS/'run_speech_pipeline.py'),
                                          str(self.config), '--status', '--brief'], text=True)
        self.assertEqual(json.loads(output), result)
        self.assertLess(len(output), len(json.dumps(result, ensure_ascii=False, indent=2)))
        self.assertFalse(result['integrity_checked'])
        self.assertTrue(all(r['artifacts_intact'] is None for r in result['stages'].values()))
        self.assertEqual(result['resume']['recorded_decisions']['style']['name'], '混合')
        self.assertEqual(result['stages']['styles']['artifacts']['html'], self.record('styles')['artifacts']['html']['path'])
        self.assertEqual((self.root/'workflow.json').read_bytes(), before)
        self.assertFalse(Path(result['resume']['review_path']).exists())
        self.assertTrue(status(self.config)['stages']['styles']['artifacts_intact'])

    def test_timing_preserves_cached_records_and_approval_bindings(self):
        self.demo()
        decide(self.config, 'demo', '可以，继续完整版', authorize_full=True)
        previous = read_json(self.root/'workflow.json')['execution']
        self.assertGreaterEqual(previous['records']['demo']['build_seconds'], 0)
        execute(self.config, 'demo')
        current = read_json(self.root/'workflow.json')['execution']
        self.assertEqual(previous['records'], current['records'])
        self.assertEqual(previous['approvals'], current['approvals'])
        metrics = current['last_run']
        self.assertEqual(metrics['scope'], 'executor_only')
        self.assertGreaterEqual(metrics['elapsed_seconds'], 0)
        self.assertTrue(all(v['action'] == 'cached' and v['elapsed_seconds'] >= 0
                            for v in metrics['stages'].values()))
        self.assertEqual(execute(self.config, 'full')['status'], 'exported_review_required')

    def test_noise_checks_cover_cached_demo_and_full(self):
        self.demo()
        decide(self.config, 'demo', '确认', authorize_full=True)
        execute(self.config, 'full')
        checks = status(self.config)['last_run']['noise_checks']
        self.assertEqual(set(checks), {'inspect', 'roughcut', 'demo', 'full'})
        self.assertEqual(checks['inspect'], checks['roughcut'])
        for item in checks.values():
            self.assertEqual(item['listening'], 'pending')
            self.assertTrue(Path(item['report']).is_file())
        Path(checks['full']['report']).unlink()
        self.assertEqual(execute(self.config, 'full')['actions']['full'], 'cached')
        self.assertTrue(Path(checks['full']['report']).is_file())

    def test_timing_does_not_write_into_another_workflow(self):
        state = self.root/'workflow.json'
        write_json(state, {'workflow': 'unrelated', 'keep': True})
        before = state.read_bytes()
        with self.assertRaisesRegex(ValueError, 'different workflow'):
            execute(self.config, 'inspect')
        self.assertEqual(state.read_bytes(), before)

    def test_failed_stage_is_not_completed_and_resumes_upstream_cache(self):
        marker = self.root/'failed-once'
        self.c['stages']['demo']['argv'] += ['--fail-once', str(marker)]
        write_json(self.config, self.c)
        execute(self.config, 'styles'); decide(self.config, 'style', '选这一套', '清爽')
        with self.assertRaisesRegex(RuntimeError, 'failed'): execute(self.config, 'demo')
        self.assertNotIn('demo', read_json(self.root/'workflow.json')['execution']['records'])
        failed = status(self.config, verify_artifacts=False)
        self.assertEqual(failed['last_run']['status'], 'failed')
        self.assertEqual(failed['last_run']['stages']['demo']['action'], 'failed')
        self.assertIn('failed', failed['resume']['failure']['message'])
        result = execute(self.config, 'demo')
        self.assertEqual(result['actions']['subtitles'], 'cached')
        self.assertEqual(result['status'], 'awaiting_demo_approval')

    def test_corrupt_output_cannot_keep_old_approval(self):
        self.demo(); decide(self.config, 'demo', '确认', authorize_full=True)
        old_demo = self.record('demo')['artifacts']['video']['path']
        Path(self.record('styles')['artifacts']['html']['path']).write_text('tampered', encoding='utf-8')
        self.assertFalse(status(self.config)['stages']['styles']['artifacts_intact'])
        self.assertEqual(execute(self.config, 'full')['status'], 'awaiting_style_selection')
        decide(self.config, 'style', '重新确认这版', '混合')
        self.assertNotEqual(execute(self.config, 'demo')['actions']['demo'], 'cached')
        self.assertNotEqual(old_demo, self.record('demo')['artifacts']['video']['path'])

    def test_import_rejects_old_source_binding_and_wrong_hash(self):
        self.c['stages']['subtitles']['bindings']['base'] = 'wrong'; write_json(self.config, self.c)
        with self.assertRaisesRegex(ValueError, 'bindings'): execute(self.config, 'subtitles')
        self.c['stages']['subtitles']['bindings']['base'] = digest(self.video)
        self.c['stages']['subtitles']['import']['srt']['sha256'] = 'wrong'; write_json(self.config, self.c)
        with self.assertRaisesRegex(ValueError, 'hash mismatch'): execute(self.config, 'subtitles')

    def test_srt_correction_reuses_base_and_does_not_touch_audio(self):
        self.demo(); original = digest(self.video)
        self.srt.write_text(self.srt.read_text(encoding='utf-8').replace('15度', '十五度'), encoding='utf-8')
        self.c['stages']['subtitles']['import']['srt']['sha256'] = digest(self.srt); write_json(self.config, self.c)
        result = execute(self.config, 'demo')
        self.assertEqual(result['actions']['roughcut'], 'cached')
        self.assertNotEqual(result['actions']['audit'], 'cached')
        self.assertEqual(result['status'], 'awaiting_style_selection')
        self.assertEqual(digest(self.video), original)

    def test_preview_reruns_preserve_choices_histories_unknown_fields_and_notes(self):
        path = self.root/'legacy.json'
        old = {'style_selection': {'name': '混合', 'user_quote': '我选择混合'},
            'demo_approval': {'version': 'v2', 'user_quote': '这个可以'},
            'creative': {'user_confirmed_style': 'mixed'}, 'demo_history': [{'version': 'v1'}],
            'stages': {'styles': 'selected', 'demo': 'exported_review_required'},
            'status': 'awaiting_demo_approval', 'extra': {'keep': True}}
        write_json(path, old)
        initial = {'style_selection': None, 'demo_approval': None,
            'creative': {'user_confirmed_style': None}, 'stages': {'styles': 'not_started'}, 'status': 'awaiting_style_selection'}
        update_preview(path, initial, {'srt': self.srt}); first = read_json(path)
        update_preview(path, initial, {'srt': self.srt}); self.assertEqual(first, read_json(path))
        for field in ('style_selection', 'demo_approval', 'demo_history', 'stages', 'status', 'extra'):
            self.assertEqual(first[field], old[field])
        self.srt.write_text(self.srt.read_text(encoding='utf-8')+'\n', encoding='utf-8')
        changed = update_preview(path, initial, {'srt': self.srt})
        self.assertTrue(changed['preview_build']['needs_review'])
        self.assertEqual(changed['demo_approval'], old['demo_approval'])

    def test_shared_configuration_identical_for_preview_demo_and_full(self):
        signatures = []
        css = []
        for role in ('preview', 'demo', 'full'):
            target = self.root/role; target.mkdir(); (target/'index.html').write_text('<html><head></head><body></body></html>', encoding='utf-8')
            bind_design(self.design, target, role); before = (target/'index.html').read_bytes()
            bind_design(self.design, target, role)
            self.assertEqual(before, (target/'index.html').read_bytes())
            signatures.append(read_json(target/'speech-design/binding.json')['signature'])
            css.append(digest(target/'speech-design/design.css'))
        self.assertEqual(len(set(signatures)), 1); self.assertEqual(len(set(css)), 1)

    def test_comic_source_scope_and_mode_change(self):
        write_json(self.design,dict(read_json(self.design),portrait_mode='alex_comic'))
        for ref in (None, dict(source_sha256='wrong',reference='synthetic'),dict(source_sha256=digest(self.video),reference=' ')):
            write_json(self.config, dict(self.c,portrait_permission=ref))
            with self.assertRaisesRegex(ValueError,'portrait_permission'):
                execute(self.config,'styles')
        write_json(self.config,dict(self.c,portrait_permission=dict(source_sha256=digest(self.video),reference='synthetic fixture only')))
        execute(self.config,'styles')
        records=read_json(self.root/'workflow.json')['execution']['records']
        self.assertIn('design-asset-portrait-alex',records['styles']['artifacts'])
        self.assertNotIn('synthetic fixture only',Path(records['design']['artifacts']['json']['path']).read_text(encoding='utf-8'))
        decide(self.config,'style','synthetic','style')
        write_json(self.design,dict(read_json(self.design),portrait_mode='real'))
        with self.assertRaisesRegex(ValueError,'current portrait design'):
            decide(self.config,'style','synthetic stale choice','style')
        execute(self.config,'design')
        with self.assertRaisesRegex(ValueError,'current portrait design'):
            decide(self.config,'style','synthetic stale choice','style')
        result=execute(self.config,'demo')
        self.assertNotIn('demo',result['actions'])
        self.assertEqual(result['actions']['styles'],'built')

    def test_wrong_design_binding_blocks_stage(self):
        self.c['stages']['styles']['outputs'].pop('design_binding'); write_json(self.config, self.c)
        with self.assertRaisesRegex(ValueError, 'design_binding'): execute(self.config, 'styles')

    def test_timeline_errors_block_styles(self):
        self.srt.write_text('1\n00:00:00,000 --> 00:00:02,000\n超出视频\n', encoding='utf-8')
        self.c['stages']['subtitles']['import']['srt']['sha256'] = digest(self.srt); write_json(self.config, self.c)
        with self.assertRaisesRegex(ValueError, 'blocking timeline'): execute(self.config, 'styles')
        self.assertNotIn('styles', read_json(self.root/'workflow.json')['execution']['records'])

    def test_audit_measures_font_preserves_qualifiers_and_never_guesses_times(self):
        from platform_support import default_font
        font = Path(os.environ.get('ALEX_TEST_FONT') or default_font()).expanduser()
        if not font.is_file(): self.skipTest('请设置 ALEX_TEST_FONT 为中文字体路径以测试字体')
        before = digest(self.srt)
        one = audit(self.srt, self.root/'audit', 1, font=font, max_width=40)
        self.assertTrue(any(f['code'] == 'overflow' for f in one['findings']))
        self.assertIn('可能', one['protected_terms'][0]['terms']); self.assertIn('15度', one['protected_terms'][0]['terms'])
        self.assertEqual(one['split_proposals'][0]['candidate_times'], [])
        alignment = self.root/'aligned.json'
        write_json(alignment, {'source_sha256': digest(self.video), 'word_segments': [
            {'word': '15度', 'start': .5, 'end': .9, 'score': .1}]})
        two = audit(self.srt, self.root/'audit2', 1, font=font, max_width=40,
                    alignment=alignment, base=self.video, min_hold=.2)
        self.assertEqual(two['split_proposals'][0]['candidate_times'], [.5])
        self.assertTrue(any(f['code'] == 'alignment_uncertain' for f in two['findings']))
        self.assertEqual(digest(self.srt), before); self.assertEqual(two['listening_review'], 'pending')

    def test_alignment_from_other_video_rejected(self):
        path = self.root/'alignment.json'; write_json(path, {'source_sha256': 'other'})
        with self.assertRaisesRegex(ValueError, 'matching base'):
            audit(self.srt, self.root/'audit', 1, alignment=path, base=self.video)

    def test_old_project_read_only_even_with_existing_review(self):
        path = self.root/'workflow.json'
        write_json(path, {'workflow': 'speech_graphics', 'execution': {'status': 'exported_review_required'},
                          'style_selection': {'name': '历史风格'}, 'custom': 7})
        for present in (True, False):
            if not present: self.av.unlink()
            before = {p: (p.stat().st_mtime_ns, digest(p)) for p in self.root.iterdir()}
            info = status(self.config, False)
            self.assertTrue(info['resume']['av_review']['legacy_read_only'])
            self.assertEqual(info['resume']['recorded_decisions']['style']['name'], '历史风格')
            self.assertEqual(info['status'], 'exported_review_required')
            self.assertEqual(execute(self.config,'full')['status'],
                             'legacy_project_read_only' if present else 'awaiting_av_review')
            self.assertEqual(execute(self.config,'subtitles')['status'],'legacy_project_read_only')
            with self.assertRaisesRegex(ValueError, '旧工程只读'):
                decide(self.config, 'style', '测试', '新风格')
            with self.assertRaisesRegex(ValueError, '旧工程只读'):
                export_series(self.config, self.root/'series.json', '测试', self.root/'out')
            self.assertEqual(before, {p: (p.stat().st_mtime_ns, digest(p)) for p in self.root.iterdir()})

    def test_stale_review_cannot_approve(self):
        execute(self.config,'styles')
        path = self.root/'workflow.json'
        before = path.read_bytes()
        obs = read_json(self.av)
        obs['windows'][0]['decision'] = 'revised'
        write_json(self.av, obs)
        with self.assertRaisesRegex(ValueError, 'current AV review'):
            decide(self.config, 'style', '测试', '混合')
        self.assertEqual(path.read_bytes(), before)

    def test_legacy_selection_migrates_without_approving_unseen_demo(self):
        # Carry a verified quote into an isolated, newly initialized project.
        execute(self.config, 'subtitles')
        fresh = read_json(self.root/'workflow.json')
        write_json(self.root/'workflow.json', {**fresh,
            'style_selection': {'name': '混合', 'user_quote': '我选择混合'}, 'demo_approval': None,
            'demo_history': [{'version': 'approved-v2'}]})
        self.assertEqual(execute(self.config, 'styles')['status'], 'styles_ready')
        self.assertEqual(execute(self.config, 'demo')['status'], 'awaiting_demo_approval')
        self.assertEqual(execute(self.config, 'full')['status'], 'awaiting_demo_approval')
        self.assertEqual(read_json(self.root/'workflow.json')['demo_history'], [{'version': 'approved-v2'}])

    def test_caption_metrics_drive_both_audit_and_exported_css(self):
        from platform_support import default_font
        font = Path(os.environ.get('ALEX_TEST_FONT') or default_font()).expanduser()
        if not font.is_file(): self.skipTest('请设置 ALEX_TEST_FONT 为中文字体路径以测试字体')
        d = read_json(self.design)
        d.update(fonts={'display': str(font)}, caption={'font': 'display', 'font_size': 66, 'max_width': 700})
        write_json(self.design, d)
        execute(self.config, 'styles')
        report = read_json(self.record('audit')['artifacts']['report']['path'])
        css = Path(self.record('design')['artifacts']['css']['path']).read_text(encoding='utf-8')
        self.assertEqual(report['metrics']['font_size'], 66)
        self.assertEqual(report['metrics']['max_width'], 700)
        self.assertIn('--speech-caption-size:66px', css)
        self.assertIn('--speech-caption-width:700px', css)
        old_subtitles = self.record('subtitles')
        d['caption']['font_size'] = 72; write_json(self.design, d)
        result = execute(self.config, 'styles')
        self.assertEqual(self.record('subtitles'), old_subtitles)
        self.assertEqual(result['actions']['audit'], 'built')

    def test_only_requested_subtitles_stage_requires_no_design_or_tts(self):
        self.c.pop('design'); write_json(self.config, self.c)
        self.assertEqual(execute(self.config, 'subtitles')['status'], 'subtitles_ready')
        self.assertEqual(set(read_json(self.root/'workflow.json')['execution']['records']),
                         {'inspect', 'roughcut', 'subtitles'})

    def test_missing_creative_adapter_returns_a_concrete_preparation_stop(self):
        self.c['stages'].pop('analysis'); write_json(self.config, self.c)
        result = execute(self.config, 'full')
        self.assertEqual(result['status'], 'awaiting_analysis_preparation')
        self.assertNotIn('demo', read_json(self.root/'workflow.json')['execution']['records'])

    def test_missing_or_modified_shared_asset_invalidates_cached_styles(self):
        execute(self.config, 'styles')
        record = self.record('styles')
        asset = Path(record['artifacts']['design-asset-css']['path'])
        asset.write_text('wrong design', encoding='utf-8')
        self.assertFalse(status(self.config)['stages']['styles']['artifacts_intact'])
        self.assertEqual(execute(self.config, 'styles')['actions']['styles'], 'built')

    def test_stage_style_assets_are_rejected_when_builder_omits_page_binding(self):
        execute(self.config, 'styles')
        old = self.record('styles')
        html = Path(old['artifacts']['html']['path'])
        html.write_text('<html><head></head><body>unbound</body></html>', encoding='utf-8')
        design = read_json(self.record('design')['artifacts']['json']['path'])['signature']
        self.c['stages']['styles'] = {'import': {
            'html': {'path': str(html), 'sha256': digest(html)},
            'design_binding': old['artifacts']['design_binding']},
            'bindings': {'base': digest(self.video), 'srt': digest(self.srt), 'av': digest(self.av), 'design': design},
            'provenance': 'test of missing asset references'}
        write_json(self.config, self.c)
        with self.assertRaisesRegex(ValueError, 'does not load'): execute(self.config, 'styles')

    def supplied_srt(self):
        return {'path': str(self.srt), 'sha256': digest(self.srt),
                'base_sha256': digest(self.video), 'provenance': 'User supplied accurate fixture SRT'}

    def cutting_command(self):
        return {'argv': ['ffmpeg', '-v', 'error', '-y', '-i', '{source}', '-t', '0.6',
            '-c:v', 'libx264', '-threads', '1', '-c:a', 'aac', '{stage_dir}/cut.mp4'],
            'tool_version': 'installed FFmpeg, offline trim test', 'outputs': {'base': 'cut.mp4'}}

    def test_default_source_passthrough_and_srt_reuse_without_encoder_or_asr(self):
        self.c['stages'].pop('roughcut'); self.c['stages'].pop('subtitles')
        self.c['reuse_srt'] = self.supplied_srt(); write_json(self.config, self.c)
        original_video, original_srt = digest(self.video), digest(self.srt)
        real_run = subprocess.run
        def probes_only(argv, *args, **kwargs):
            self.assertEqual(Path(str(argv[0])).name, 'ffprobe')
            return real_run(argv, *args, **kwargs)
        with patch('subprocess.run', side_effect=probes_only):
            one = execute(self.config, 'audit'); two = execute(self.config, 'audit')
        self.assertEqual(one['actions']['roughcut'], 'source_reused')
        self.assertEqual(one['actions']['subtitles'], 'imported_with_evidence')
        self.assertTrue(all(a == 'cached' for a in two['actions'].values()))
        self.assertEqual(self.record('roughcut')['artifacts']['base']['path'], str(self.video.resolve()))

        self.assertEqual(execute(self.config, 'subtitles')['actions']['roughcut'], 'cached')
        self.assertEqual((digest(self.video), digest(self.srt)), (original_video, original_srt))

    def test_unrequested_new_cut_command_is_skipped(self):
        self.c['stages']['roughcut'] = {'argv': ['must-not-cut'], 'inputs': ['nonexistent-cut-model']}
        write_json(self.config, self.c)
        result = execute(self.config, 'subtitles')
        self.assertEqual(result['actions']['roughcut'], 'source_reused')
        self.assertEqual(self.record('roughcut')['artifacts']['base']['path'], str(self.video.resolve()))

        self.assertEqual(execute(self.config, 'subtitles')['actions']['roughcut'], 'cached')

    def test_explicit_cut_request_runs_and_original_srt_cannot_follow_new_axis(self):
        self.c['roughcut'] = {'enabled': True, 'user_quote': '请去掉结尾停顿，先粗剪'}
        self.c['stages']['roughcut'] = self.cutting_command()
        self.c['reuse_srt'] = self.supplied_srt(); write_json(self.config, self.c)
        before = digest(self.video)
        self.assertEqual(execute(self.config, 'roughcut')['actions']['roughcut'], 'built')
        output = self.record('roughcut')['artifacts']['base']['path']
        from media_common import probe
        self.assertLess(float(probe(output)['format']['duration']), .8)
        self.assertEqual(digest(self.video), before)
        with self.assertRaisesRegex(ValueError, 'bindings'): execute(self.config, 'subtitles')

    def test_enabled_cut_needs_actual_request_and_adapter(self):
        self.c['roughcut'] = {'enabled': True}; self.c['stages']['roughcut'] = self.cutting_command()
        write_json(self.config, self.c)
        with self.assertRaisesRegex(ValueError, 'actual user_quote'): execute(self.config, 'roughcut')
        self.c['roughcut']['user_quote'] = '先粗剪'; self.c['stages'].pop('roughcut'); write_json(self.config, self.c)
        self.assertEqual(execute(self.config, 'roughcut')['status'], 'awaiting_roughcut_preparation')

    def test_supplied_srt_takes_priority_over_existing_asr_recipe(self):
        self.c['reuse_srt'] = self.supplied_srt()
        self.c['stages']['subtitles'] = {'argv': ['must-not-run-whisperx'], 'inputs': ['missing-model']}
        write_json(self.config, self.c)
        self.assertEqual(execute(self.config, 'audit')['actions']['subtitles'], 'imported_with_evidence')
        self.assertEqual(self.record('subtitles')['artifacts']['srt']['path'], str(self.srt.resolve()))

    def test_invalid_supplied_srt_stops_without_falling_back_to_asr(self):
        self.c['reuse_srt'] = self.supplied_srt()
        self.c['stages']['subtitles'] = {'argv': ['must-not-run-whisperx']}
        self.c['reuse_srt']['base_sha256'] = 'other-video'; write_json(self.config, self.c)
        with self.assertRaisesRegex(ValueError, 'bindings'): execute(self.config, 'subtitles')
        self.c['reuse_srt']['base_sha256'] = digest(self.video)
        self.srt.write_text('1\n00:00:00,000 --> 00:00:02,000\n超出当前视频\n', encoding='utf-8')
        self.c['reuse_srt']['sha256'] = digest(self.srt); write_json(self.config, self.c)
        with self.assertRaisesRegex(ValueError, 'blocking timeline'): execute(self.config, 'subtitles')
        self.assertNotIn('subtitles', read_json(self.root/'workflow.json')['execution']['records'])

    def test_existing_cut_command_cache_survives_but_cannot_rerun_implicitly(self):
        self.c['roughcut'] = {'enabled': True, 'user_quote': '先粗剪'}
        self.c['stages']['roughcut'] = self.cutting_command(); write_json(self.config, self.c)
        execute(self.config, 'roughcut'); old = self.record('roughcut')
        self.c.pop('roughcut'); write_json(self.config, self.c)
        self.assertEqual(execute(self.config, 'roughcut')['actions']['roughcut'], 'cached')
        self.assertEqual(self.record('roughcut'), old)
        self.c['stages']['roughcut']['argv'][7] = '0.4'; write_json(self.config, self.c)
        with self.assertRaisesRegex(ValueError, 'Explicit roughcut request required'):
            execute(self.config, 'roughcut')
        self.assertEqual(digest(old['artifacts']['base']['path']), old['artifacts']['base']['sha256'])

    def test_without_srt_prepares_transcription_instead_of_roughcut(self):
        self.c['stages'].pop('roughcut'); self.c['stages'].pop('subtitles'); write_json(self.config, self.c)
        result = execute(self.config, 'styles')
        self.assertEqual(result['status'], 'awaiting_subtitles_preparation')
        self.assertEqual(result['actions']['roughcut'], 'source_reused')


if __name__ == '__main__': unittest.main()
