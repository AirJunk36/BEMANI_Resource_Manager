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
                    missed = dict(query,sdvx_run=dict(mode="custom",weights=[0,0,0,100],seed=1))
                    muted = svc.dispatch(missed)
                    self.assertEqual(muted["effects"],0)
                    self.assertEqual(Path(muted["path"]).read_bytes(),Path(dry["path"]).read_bytes())
                    self.assertEqual(wet,svc.dispatch(query))
                    target = root/"missed.wav"
                    svc.dispatch(dict(missed,method="export_song",target=str(target)))
                    self.assertEqual(target.read_bytes(),Path(dry["path"]).read_bytes())
                    target = root/'export.wav'
                    svc.dispatch(dict(query,method='export_song',target=str(target)))
                    self.assertEqual(target.read_bytes(),Path(wet['path']).read_bytes())
                    self.assertEqual(song.read_bytes(),raw)
                    self.assertEqual(chart.read_text(),VOX)
                finally:
                    svc.close()

    def test_vol_shots_follow_turns_judgement_and_the_available_sample_bank(self):
        import struct
        import numpy as np
        from iidxviewer.sdvx import RATE
        from tests.test_s3p_song import s3p
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            music, sound, cache = root/'data/music', root/'data/sound', root/'worker'
            for path in (music,sound,cache):
                path.mkdir(parents=True)
            (music/'song.wav').write_bytes(pcm(0,2*RATE))
            chart = music/'song_3e.vox'
            chart.write_text(VOX.replace('001,02,00 48 2','') + """#TRACK1
001,02,00 0.50 1 0 6
001,02,00 0.52 2 0 6
#END
#TRACK8
001,03,00 1 1 0 6
001,03,00 0 2 0 6
#END
""")
            (sound/'sys_sd_shotfx.2dx').write_bytes(two_tracks(pcm(5000),pcm(-5000)))
            turns = sound/'sys_sd_virtical.2dx'
            with patch('iidxviewer.preview_cache.ROOT',root/'cache'):
                svc = ResourceService(cache)
                try:
                    svc.open(chart)
                    query = dict(method='prepare_song',chart=3)

                    def check(left,right):
                        reply = svc.dispatch(query)
                        self.assertEqual(reply['effects'],2)
                        with wave.open(reply['path'],'rb') as data:
                            samples = np.frombuffer(data.readframes(2*RATE),dtype='<i2').reshape(-1,2)
                        for t,value in ((RATE//2,left),(RATE,right)):
                            self.assertEqual(samples[t-1,0],0)
                            self.assertAlmostEqual(samples[t,0],value,delta=1)
                        return Path(reply['path']).read_bytes()

                    check(5000,-5000)
                    turns.write_bytes(two_tracks(pcm(10000),pcm(-7000)))
                    wet = check(10000,-7000)
                    target = root/'with-turns.wav'
                    svc.dispatch(dict(query,method='export_song',target=str(target)))
                    self.assertEqual(wet,target.read_bytes())
                    dry = svc.dispatch(dict(query,sdvx_fx=False))
                    missed = svc.dispatch(dict(query,sdvx_run=dict(mode='custom',weights=[0,0,0,100])))
                    self.assertEqual(missed['effects'],0)
                    self.assertEqual(Path(dry['path']).read_bytes(),Path(missed['path']).read_bytes())
                    turns.write_bytes(b'S3P0')
                    check(5000,-5000)
                    # On a partial S3P, use the first sample with its own gain
                    # and fall back for the second slot only.
                    (sound/'ver5').mkdir()
                    sample = bytearray(s3p(pcm(12000)))
                    offset, = struct.unpack_from('<I',sample,8)
                    struct.pack_into('<h',sample,offset+20,-6*256)
                    (sound/'ver5/virtical_shot.s3p').write_bytes(sample)
                    check(12000 * 10**(-6/20),-5000)
                finally:
                    svc.close()

    def test_two_turns_and_fx_chip_keep_their_own_gain(self):
        import numpy as np
        from iidxviewer.sdvx import _mix_shots
        from tests.test_s3p_song import s3p
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder)
            bank = cache/'general_sampler.s3p'
            bank.write_bytes(s3p(pcm(10000),pcm(6000),pcm(20000)))
            mix = np.zeros((256,2),dtype=np.float32)
            self.assertEqual(_mix_shots(mix,cache,bank,None,{(0,0),(0,1),(0,2)}),(3,{}))
            np.testing.assert_allclose(mix*32768,10000+6000+.7*20000,atol=1)

    def test_vol_restarts_do_not_cause_phantom_turns(self):
        from iidxviewer.sdvx import laser_control, RATE
        from iidxviewer.sdvx_run import chain_events
        chart = Chart(VOX + """#TRACK1
001,01,00 0 1 0 6
001,01,00 1 1 0 6
001,02,00 1 2 0 6
001,03,00 1 1 0 6
001,03,00 0 2 0 6
#END
""")
        # The first incoming head supersedes an orphan, the last turn is past EOF.
        self.assertFalse(laser_control(chart,RATE)[-1])
        self.assertEqual(laser_control(chart,2*RATE)[-1],{(RATE,0)})
        self.assertEqual(chain_events(chart,[]).count((0,6,False)),1)

    def test_missed_fx_preserves_the_song_and_resumes_on_the_next_good_tick(self):
        import numpy as np
        from iidxviewer.sdvx import apply_timeline, RATE
        chart = Chart(VOX)
        gates = [[] for _ in range(8)]
        gates[4] = [.625,.875]
        pcm = np.ones((RATE,2),dtype=np.float32)
        with patch("iidxviewer.sdvx.effect",lambda data,_,start,stop,*args: data.__setitem__(slice(start,stop),.25)):
            apply_timeline(chart,pcm,None,None,gates)
            for t,value in [(.25,1),(.56,.25),(.8,1),(.94,.25)]:
                self.assertEqual(pcm[int(RATE*t),0],value)
            # Both sides on the same FX slot still play if one succeeds.
            chart.fx_tracks[1] = chart.fx_tracks[0]
            pcm.fill(1)
            apply_timeline(chart,pcm,None,None,gates)
            self.assertEqual(pcm[int(RATE*.8),0],.25)

    def test_missed_laser_and_slam_are_independent_from_the_other_side(self):
        from iidxviewer.sdvx import laser_control, RATE
        chart = Chart(VOX + """
#TRACK1
001,01,00 0.5 1 0 1
001,02,00 0.5 0 0 1
001,02,00 1.0 0 0 1
001,03,00 1.0 2 0 1
#END
#TRACK8
001,01,00 0.9 1 0 2
001,02,00 0.9 0 0 2
001,02,00 0.6 0 0 2
001,03,00 0.6 2 0 2
#END
""")
        misses = [[] for _ in range(8)]
        misses[6] = [.25,.75]
        step,_,filters,slams = laser_control(chart,RATE,misses)
        self.assertEqual(slams,{(RATE//2,1)})
        self.assertEqual([filters[int(t*RATE/step)] for t in (.1,.6,.9)],[1,2,1])
        misses[7] = [0.]
        _,_,filters,slams = laser_control(chart,RATE,misses)
        self.assertFalse(slams)
        self.assertEqual(filters[int(.6*RATE/step)],-1)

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
