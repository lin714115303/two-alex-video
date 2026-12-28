"""Observable safety, geometry, timeline and real FFmpeg cache tests."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import visual_recut as v
from media_common import digest, identity, write_json, probe, run, tool


class PlanTests(unittest.TestCase):
    def plan(self):
        return {'fps':30,'total_frames':90,'display_size':[720,1280],'source_duration':3,
          'segments':[{'id':'one','start_frame':0,'end_frame':90,'crop':{'x':100,'y':200,'width':400,'height':600},
          'action':'crop','review':{'status':'pending'}}]}

    def test_gaps_overlaps_and_duplicate_ids_rejected(self):
        for start in [1,-1,False]:
            p=self.plan();p['segments'][0]['start_frame']=start
            with self.assertRaises(ValueError):v.validate_plan(p)
        p=self.plan();p['segments'][0]['id']='../outside'
        with self.assertRaises(ValueError):v.validate_plan(p)
        p=self.plan();p['segments'][0]['end_frame']=89
        with self.assertRaises(ValueError):v.validate_plan(p)
        p=self.plan();p['segments'].append(copy.deepcopy(p['segments'][0]))
        with self.assertRaises(ValueError):v.validate_plan(p)

    def test_detection_is_never_approval(self):
        p=self.plan();p['segments'][0]['confidence']=.9999
        with self.assertRaisesRegex(ValueError,'Unreviewed'):v.validate_plan(p,reviewed=True)

    def test_crop_clamps_extremes_without_stretch(self):
        boxes=[{'x':-4,'y':5,'width':70,'height':90},{'x':40,'y':50,'width':50,'height':90}]
        crop=v.crop_envelope(boxes,100,160,.9);v.validate_rect(crop,100,160)
        self.assertLessEqual(crop['x'],0);self.assertGreaterEqual(crop['x']+crop['width'],90)
        self.assertGreaterEqual(crop['y']+crop['height'],140)
        with self.assertRaises(ValueError):v.validate_rect({'x':0,'y':0,'width':102,'height':160},100,160)

    def test_rotation_and_sar_are_display_coordinates(self):
        meta={'streams':[{'codec_type':'video','width':100,'height':60,'sample_aspect_ratio':'2:1','side_data_list':[{'rotation':90}]}]}
        self.assertEqual(v.dimensions(meta),(60,200,90))
        meta['streams'][0]['side_data_list'][0]['rotation']=17
        with self.assertRaises(ValueError):v.dimensions(meta)

    def test_sparse_vfr_frame_covers_multiple_windows(self):
        frame={'index':0,'time':0,'faces':[],'change':0,'local_change':0,'dark':False,'blur':100}
        scan={'frames':[frame],'source_duration':20,'display_size':[100,160],'source':{},'signature':'x','pts_origin':0,'rotation':0}
        p=v.make_plan(scan,30,(90,100));v.validate_plan(p)
        self.assertEqual(len(p['segments']),2)
        self.assertTrue(all(s['representative_source_frames']==[0] for s in p['segments']))

    def test_no_face_and_multiple_faces_become_exceptions(self):
        frames=[]
        for i in range(30):
            faces=[] if 10<=i<15 else [{'box':{'x':20,'y':20,'width':30,'height':40}}]
            if i==20:faces=faces*2
            frames.append({'index':i,'time':i/10,'faces':faces,'change':0,'local_change':0,'dark':False,'blur':100})
        scan={'frames':frames,'source_duration':3,'display_size':[100,160],'source':{},'signature':'test','pts_origin':0,'rotation':0}
        p=v.make_plan(scan,30,(90,100));v.validate_plan(p)
        self.assertTrue(any('face_not_detected' in s['reasons'] for s in p['segments']))
        self.assertTrue(any('multiple_faces_identity_review' in s['reasons'] for s in p['segments']))
        self.assertTrue(all(s['review']['status']=='pending' for s in p['segments']))


class RenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='visual 裁切 ');self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name)
        self.source=self.root/'source.mp4'
        run([tool('ffmpeg'),'-v','error','-y','-f','lavfi','-i','testsrc2=size=96x160:rate=10:duration=1.2',
             '-vf',"setpts='PTS+if(gte(N,5),0.2/TB,0)'",'-fps_mode','vfr','-c:v','libx264','-crf','12',str(self.source)])
        self.evidence=self.root/'review.txt';self.evidence.write_text('Test fixture review, not production evidence', encoding='utf-8')
        self.plan={'schema_version':1,'source':identity(self.source),'source_duration':1.4,'source_pts_origin':0,
          'display_size':[96,160],'rotation':0,'fps':10,'total_frames':14,'portrait_size':[96,160], 'segments':[]}
        for i,(a,b) in enumerate([(0,7),(7,14)]):
            self.plan['segments'].append({'id':f's{i}','start_frame':a,'end_frame':b,'crop':{'x':0,'y':0,'width':96,'height':160},
             'action':'crop','identity_confirmed':True,'review':{'status':'approved','reviewer':'synthetic-test','evidence':[str(self.evidence)],'note':'Synthetic timing fixture'}})
        self.path=self.root/'plan.json';self.approve()

    def approve(self):
        for segment in self.plan['segments']:
            segment['review']['visual_signature']=v.visual_signature(self.plan,segment)
        write_json(self.path,self.plan)

    def test_vfr_segments_keep_frame_counts_and_cache_locally(self):
        pts,origin,duration=v.source_timeline(self.source,probe(self.source))
        self.assertGreater(max(b-a for a,b in zip(pts,pts[1:])),.15)
        first=v.render_assets(self.path,self.root/'assets',2);self.assertEqual(first['built'],2)
        for asset in first['assets']:
            meta=probe(asset['path']);self.assertEqual(int(meta['streams'][0]['nb_frames']),7)
            self.assertEqual(len(meta['streams']),1)
        with patch.object(v,'source_timeline',side_effect=AssertionError('Cached export must not decode source')):
            again=v.render_assets(self.path,self.root/'assets',2)
        self.assertEqual(again['cached'],2)
        # Independent whole-source CFR reference catches segment-local resampling drift.
        import numpy as np
        def pixels(path,filters):
            raw=subprocess.check_output([tool('ffmpeg'),'-v','error','-i',str(path),'-vf',filters,'-pix_fmt','rgb24','-f','rawvideo','-'])
            return np.frombuffer(raw,np.uint8).reshape(-1,160,96,3).astype(float)
        expected=pixels(self.source,'fps=10:round=near')
        actual=np.concatenate([pixels(a['path'],'null') for a in first['assets']])
        self.assertEqual(actual.shape,expected.shape)
        self.assertLess(np.abs(actual-expected).mean(),4)
        self.plan['segments'][1]['crop']={'x':2,'y':0,'width':94,'height':160};self.approve()
        changed=v.render_assets(self.path,self.root/'assets',2);self.assertEqual((changed['built'],changed['cached']),(1,1))
        Path(changed['assets'][0]['path']).write_bytes(b'corrupted')
        repaired=v.render_assets(self.path,self.root/'assets',2);self.assertEqual((repaired['built'],repaired['cached']),(1,1))

    def test_source_hash_and_override_binding_prevent_stale_results(self):
        override=self.root/'override.json';write_json(override,{'source_sha256':'wrong','plan_sha256':digest(self.path),'changes':{}})
        with self.assertRaises(ValueError):v.apply_review(self.path,override,self.root/'new.json')
        self.source.write_bytes(b'changed source')
        with self.assertRaisesRegex(ValueError,'Source hash'):v.render_assets(self.path,self.root/'assets')

    def test_freeze_requires_label_and_emits_manifest_label(self):
        s=self.plan['segments'][1];s.update(action='freeze',freeze_time=.2)
        with self.assertRaises(ValueError):v.validate_plan(self.plan,reviewed=True)
        s['label']='人物定格';self.approve()
        report=v.render_assets(self.path,self.root/'assets')
        frozen=next(a for a in report['assets'] if a['kind']=='freeze');self.assertEqual(frozen['label'],'人物定格')
        self.assertEqual(int(probe(frozen['path'])['streams'][0]['nb_frames']),7)

    def test_incompatible_scan_folder_is_unchanged(self):
        model=v.MODEL_HOME/v.MODEL_NAME
        if not model.exists():self.skipTest('Run visual_recut.py setup for model-cache test')
        folder=self.root/'scan';folder.mkdir();write_json(folder/'visual-plan.json',{'scan_signature':'other'})
        (folder/'scan.json').write_text('prior evidence', encoding='utf-8')
        with self.assertRaises(FileExistsError):v.scan_video(self.source,folder,model)
        self.assertEqual((folder/'scan.json').read_text(encoding='utf-8'),'prior evidence')

    def test_changed_crop_invalidates_old_review(self):
        override=self.root/'override.json'
        write_json(override,{'source_sha256':self.plan['source']['sha256'],'plan_sha256':digest(self.path),
            'changes':{'s0':{'crop':{'x':2,'y':0,'width':94,'height':160}}}})
        result=v.apply_review(self.path,override,self.root/'changed.json')
        self.assertEqual(result['status'],'review_required')
        with self.assertRaises(ValueError):v.render_assets(result['plan'],self.root/'assets')

    def test_last_displayed_frame_can_be_frozen(self):
        s=self.plan['segments'][1];s.update(action='freeze',freeze_time=1.39,label='Still');self.approve()
        result=v.render_assets(self.path,self.root/'assets',segment_ids=['s1'])
        self.assertEqual(len(result['assets']),1)
        partial_manifest=Path(result['manifest']);v.render_assets(self.path,self.root/'assets',segment_ids=['s0'])
        self.assertEqual(json.loads(partial_manifest.read_text(encoding='utf-8'))['selected_segments'],['s1'])
        self.assertEqual(int(probe(result['assets'][0]['path'])['streams'][0]['nb_frames']),7)

    def test_rotated_source_uses_display_coordinates(self):
        rotated=self.root/'rotated.mp4'
        run([tool('ffmpeg'),'-v','error','-y','-i',str(self.source),'-c','copy','-metadata:s:v:0','rotate=90',str(rotated)])
        self.plan.update(source=identity(rotated),display_size=[160,96],rotation=90,portrait_size=[160,96])
        for s in self.plan['segments']:s['crop']={'x':0,'y':0,'width':160,'height':96}
        self.approve();result=v.render_assets(self.path,self.root/'assets',segment_ids=['s0'])
        video=probe(result['assets'][0]['path'])['streams'][0]
        self.assertEqual((video['width'],video['height']),(160,96))

    def test_offset_pts_preserves_local_segment_duration(self):
        offset=self.root/'offset.mp4'
        run([tool('ffmpeg'),'-v','error','-y','-i',str(self.source),'-c','copy','-output_ts_offset','5',str(offset)])
        pts,origin,duration=v.source_timeline(offset,probe(offset));self.assertAlmostEqual(origin,5)
        self.plan.update(source=identity(offset),source_pts_origin=origin);self.approve()
        result=v.render_assets(self.path,self.root/'assets',segment_ids=['s1'])
        self.assertEqual(int(probe(result['assets'][0]['path'])['streams'][0]['nb_frames']),7)


if __name__=='__main__':unittest.main()
