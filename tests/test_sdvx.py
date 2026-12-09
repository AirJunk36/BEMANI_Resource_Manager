import os
from pathlib import Path
import tempfile
import unittest
import wave
from unittest.mock import patch

from iidxviewer.resources import scan
from iidxviewer.sdvx_chart import Chart
from iidxviewer.service import ResourceService
from tests.test_song import pcm


VOX = """#FORMAT VERSION
13
#END
#BEAT INFO
001,01,00 4 4
002,01,00 3 8
003,01,00 4 4
#END
#BPM INFO
001,01,00 120.0 4
002,02,00 60.0 4
#END
#FXBUTTON EFFECT INFO
2,100,8,2
0,0,0,0
#END
#TRACK2
001,02,00 48 2
#END
#END POSITION
004,01,00
#END
"""


class SDVXTests(unittest.TestCase):
    def test_vox_timing_counts_denominator_and_tempo_change(self):
        chart = Chart(VOX)
        self.assertEqual(chart.seconds(chart.tick('002,02,00')),2.25)
        self.assertEqual(chart.seconds(chart.tick('003,01,00')),3.25)
        self.assertEqual(chart.end,7.25)

    def test_vox_can_open_and_render_dry_wet_and_export(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            game = root/'game'
            game.mkdir()
            song = game/'song.wav'
            chart = game/'song_3e.vox'
            raw = pcm(12500,88200)
            song.write_bytes(raw)
            chart.write_text(VOX)
            cache = root/'worker'
            cache.mkdir()
            self.assertTrue(any(entry.path == chart for entry in scan(root)))
            with patch('iidxviewer.preview_cache.ROOT',root/'cache'):
                svc = ResourceService(cache)
                try:
                    package = svc.open(chart)
                    self.assertTrue(package['sdvx_song'])
                    self.assertTrue(package['song_preview'])
                    self.assertEqual(svc.asset(0)['text'],VOX)
                    song_info = svc.dispatch({'method':'song_info'})
                    self.assertEqual(song_info['default_chart'],3)
                    query = dict(method='prepare_song',chart=3)
                    wet = svc.dispatch(query)
                    dry = svc.dispatch(dict(query,sdvx_fx=False))
                    self.assertEqual(wet['effects'],1)
                    self.assertEqual(dry['effects'],0)
                    self.assertEqual(wet['seconds'],dry['seconds'])
                    with wave.open(wet['path'],'rb') as a, wave.open(dry['path'],'rb') as b:
                        self.assertEqual(a.readframes(22050),b.readframes(22050))
                        self.assertNotEqual(a.readframes(22050),b.readframes(22050))
                        self.assertEqual(a.readframes(44100),b.readframes(44100))
                    self.assertEqual(wet,svc.dispatch(query))
                    target = root/'export.wav'
                    svc.dispatch(dict(query,method='export_song',target=str(target)))
                    self.assertEqual(target.read_bytes(),Path(wet['path']).read_bytes())
                    self.assertEqual(song.read_bytes(),raw)
                    self.assertEqual(chart.read_text(),VOX)
                finally:
                    svc.close()

    def test_standalone_vox_does_not_require_game_audio(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'chart.vox'
            path.write_text(VOX)
            svc=ResourceService(folder)
            try:
                self.assertFalse(svc.open(path)['song_preview'])
                self.assertEqual(svc.asset(0)['text'],VOX)
            finally:
                svc.close()

    def test_real_sdvx_voice_bank_and_high_resolution_chart(self):
        root = os.environ.get('SDVX_GAME_ROOT')
        if not root:
            self.skipTest('SDVX_GAME_ROOT is not configured')
        path = Path(root)/'data/music/2414_kacchronicle_floorlegends/2414_kacchronicle_floorlegends_5m.vox'
        if not path.is_file():
            self.skipTest('SDVX VOX fixture unavailable')
        with tempfile.TemporaryDirectory() as folder, patch('iidxviewer.preview_cache.ROOT',Path(folder)/'cache'):
            svc = ResourceService(folder)
            try:
                self.assertTrue(svc.open(path)['sdvx_song'])
                reply = svc.dispatch(dict(method='prepare_song',chart=5))
                self.assertGreater(reply['effects'],500)
                self.assertAlmostEqual(reply['seconds'],188.8,places=1)
                self.assertFalse(reply['warnings'])
            finally:
                svc.close()
