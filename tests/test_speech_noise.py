import subprocess
import sys
import tempfile
import unittest
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'scripts'))
from media_common import digest, read_json
from speech_noise import check, clean


class NoiseTests(unittest.TestCase):
    def test_scan_and_local_filter(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            media = root/'原声.wav'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            'sine=frequency=55:sample_rate=48000:duration=2', media], check=True)
            before = digest(media)
            scan = check(media, root/'checks')
            self.assertEqual(scan['listening'], 'pending')
            self.assertIn('low_frequency', [r['kind'] for r in read_json(scan['report'])['candidates']])
            self.assertEqual(check(media, root/'checks'), scan)
            self.assertEqual(digest(media), before)
            with self.assertRaises(FileNotFoundError):
                clean(media, root/'absent', 'wind', root/'missing-deep-filter')
            self.assertFalse((root/'absent').exists())
            if (Path.home()/'.cache/two-alex-video/bin'/('deep-filter.exe' if sys.platform=='win32' else 'deep-filter')).is_file():
                for mode in ('wind', 'gentle'):
                    result = clean(media, root/mode, mode)
                    self.assertEqual(result['listening'], 'pending')
                    with wave.open(result['voice']['path']) as f:
                        self.assertEqual(f.getnframes(), 96000)
                    self.assertEqual(digest(media), before)
