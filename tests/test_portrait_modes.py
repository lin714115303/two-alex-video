"""Synthetic fixtures. No production permission or review is created here."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from media_common import digest, key, read_json, write_json
from speech_design import PORTRAIT, bind_design, design_identity, export_design


class PortraitModes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root/'design.json'
        self.data = dict(canvas=dict(width=1080,height=1920,fps=30))

    def test_old_real_signature_unchanged(self):
        write_json(self.path,self.data)
        out = self.root/'old'
        self.assertEqual(export_design(self.path,out)['signature'],key(dict(config=self.data,fonts={})))
        self.assertFalse((out/'portrait').exists())
        write_json(self.path,dict(self.data,portrait_mode='real'))
        self.assertNotIn('portrait_assets',design_identity(self.path))

    def test_invalid_mode(self):
        for fields in [dict(portrait_mode='cartoon'),dict(portrait_nameplate='false'),dict(portrait_nameplate=True)]:
            write_json(self.path,dict(self.data,**fields))
            with self.assertRaises(ValueError):
                design_identity(self.path)

    def test_missing_and_wrong_slot(self):
        write_json(self.path,dict(self.data,portrait_mode='alex_comic'))
        for s in ['','<!-- <div data-speech-portrait="alex_comic"></div> -->',
                  '<video data-speech-portrait="real"></video>','<img data-speech-portrait="alex_comic">']:
            (self.root/'index.html').write_text('<head></head>'+s, encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'portrait'):
                bind_design(self.path,self.root,'preview')

    def test_stages_and_plate(self):
        signs = set()
        for role in ('preview','demo','full','no-plate'):
            target = self.root/role
            target.mkdir()
            (target/'index.html').write_text("<head></head><div data-speech-portrait='alex_comic'></div>", encoding='utf-8')
            write_json(self.path,dict(self.data,portrait_mode='alex_comic',portrait_nameplate=role!='no-plate'))
            result = bind_design(self.path,target,'full' if role=='no-plate' else role)
            out=target/'speech-design'
            self.assertEqual(digest(out/'portrait/alex.png'),digest(PORTRAIT/'alex.png'))
            self.assertEqual((out/'portrait/nameplate.png').exists(),role!='no-plate')
            self.assertEqual('::after' in (out/'design.css').read_text(encoding='utf-8'),role!='no-plate')
            self.assertEqual(result['signature'],key(design_identity(self.path)))
            signs.add(result['signature'])
            self.assertEqual(len(signs),2 if role=='no-plate' else 1)
