import os
from pathlib import Path
import tempfile
import unittest
import wave
from unittest.mock import patch

from iidxviewer.resources import scan
from iidxviewer.sdvx_chart import Chart
from iidxviewer.service import ResourceService
from tests.test_replacements import two_tracks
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
            self.assertNotIn(chart, {entry.path for entry in scan(root)})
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

    def test_audio_bank_uses_a_complete_track_and_applies_the_vox(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            game=root/'game'
            game.mkdir()
            path=game/'song.2dx'
            raw=two_tracks(pcm(2500,4410),pcm(8000,88200))
            path.write_bytes(raw)
            chart=game/'song_3e.vox'
            chart.write_text(VOX)
            with patch('iidxviewer.preview_cache.ROOT',root/'cache'):
                svc=ResourceService(root)
                try:
                    for source in (path,chart):
                        self.assertTrue(svc.open(source)['sdvx_song'])
                        reply=svc.dispatch(dict(method='prepare_song',chart=3))
                        self.assertEqual(reply['effects'],1)
                        self.assertEqual(reply['seconds'],2)
                        dry=svc.dispatch(dict(method='prepare_song',chart=3,sdvx_fx=False))
                        self.assertNotEqual(Path(reply['path']).read_bytes(),Path(dry['path']).read_bytes())
                    target=root/'export.wav'
                    svc.dispatch(dict(method='export_song',chart=3,target=str(target)))
                    self.assertEqual(target.read_bytes(),Path(reply['path']).read_bytes())
                    self.assertEqual(path.read_bytes(),raw)
                finally:
                    svc.close()

    def test_sdvx_search_indexes_audio_vox_and_cover_with_overlay_credits(self):
        def catalog(path, slug, title, artist, reading):
            path.parent.mkdir(parents=True)
            path.write_bytes(f'''<?xml version="1.0" encoding="shift-jis"?>
<mdb><music id="35"><info><ascii>{slug}</ascii><title_name>{title}</title_name>
<artist_name>{artist}</artist_name><artist_yomigana>{reading}</artist_yomigana>
</info></music></mdb>'''.encode('cp932'))
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder).resolve()
            base=root/'data'
            mod=root/'data_mods/omnimix'
            catalog(base/'others/music_db.xml','test','本編タイトル','本編作曲家','ﾎﾝﾍﾟﾝ')
            catalog(mod/'others/music_db.merged.xml','overlay','復刻タイトル','ＤＪ 音楽','ｵﾝｶﾞｸ')
            originals=[base/'music/0035_test/0035_test.s3v', mod/'music/0035_test/0035_test.s3v']
            charts=[mod/'music/0035_test/0035_test_3e.vox', mod/'music/0035_overlay/0035_overlay_3e.vox']
            overlay=[mod/'music/0035_overlay'/name for name in
                     ('0035_overlay.2dx','jk_0035_3.png')]
            unrelated=base/'sound/0035_test.s3v'
            for path in (*originals,*overlay,*charts,unrelated):
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_text(VOX) if path.suffix == '.vox' else path.touch()
            svc=ResourceService(root)
            try:
                results=svc.dispatch(dict(method='scan',root=str(root)))['files']
                indexed={Path(item['path']):item['song_title'] for item in results}
                for path in originals:
                    self.assertIn('本編タイトル 本編作曲家',indexed[path])
                self.assertTrue(all(path not in indexed for path in charts))
                for path in overlay:
                    for term in ('復刻タイトル','ＤＪ 音楽','DJ 音楽','オンガク'):
                        self.assertIn(term,indexed[path])
                self.assertEqual(indexed[unrelated],'')
                self.assertEqual(svc.open(charts[1])['song_artist'],'ＤＪ 音楽')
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
                visual = svc.dispatch(dict(method='chart_preview',chart=5))
                self.assertEqual({n[2] for n in visual['notes']}, set(range(6)))
                self.assertEqual({n[2] for n in visual['lasers']}, {0,1})
                self.assertGreater(len(visual['bars']), 200)
                reply = svc.dispatch(dict(method='prepare_song',chart=5))
                self.assertGreater(reply['effects'],500)
                self.assertAlmostEqual(reply['seconds'],188.8,places=1)
                self.assertFalse(reply['warnings'])
            finally:
                svc.close()
