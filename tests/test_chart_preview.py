"""The viewer follows the audio clock for IIDX, SDVX and pending BMS imports."""
import os
from pathlib import Path
import tempfile
import unittest
import wave

from iidxviewer.chart_preview import iidx_timeline, vox_timeline, scroll_clock
from iidxviewer.sdvx_chart import Chart
from iidxviewer.service import ResourceService
from iidxviewer.song import judgement_timing, source
from tests.test_sdvx import VOX
from tests.test_song import chart_file, pcm


class ChartPreviewTests(unittest.TestCase):
    def test_beat_axis_tracks_tempo_and_preserves_initial_or_dominant_bpm(self):
        tempos = [(0, 120), (1, 180), (4, 120)]
        iidx = scroll_clock(tempos, 5)
        self.assertEqual(iidx['clock'], [(0, 0, 120, 2), (1, 2, 180, 3), (4, 11, 120, 2)])
        self.assertEqual(iidx['reference'], 120)
        self.assertEqual(scroll_clock(tempos, 5, sdvx=True)['reference'], 180)
        self.assertEqual(scroll_clock(tempos, 9, sdvx=True)['reference'], 120)
        self.assertEqual(scroll_clock([], 10)['clock'], [(0, 0, 120, 2)])
        self.assertEqual(len(iidx['normal']), 20)
        self.assertEqual(iidx['normal'][17], 300)

    def test_iidx_distinguishes_both_decks_scratch_hcn_and_autoplay(self):
        data = chart_file([(-1,0,3,0), (0,4,2,255), (0,12,0,0), (0,12,1,0), (0,2,0,1),
                           (0,7,0,7), (100,0,107,400), (200,0,6,0), (200,1,0,100),
                           (400,1,7,0), (500,0,8,0), (3000,6,0,0)])
        result = iidx_timeline(data, 1, '33_test/song.ifs')
        self.assertEqual(result['layout'], 'dp')
        self.assertEqual(result['notes'], [(.1,.5,0), (.2,.2,7), (.2,.3,8), (.4,.4,15)])
        self.assertEqual(result['bars'], [0])
        self.assertEqual(result['tempos'], [(0,127.5)])

    def test_legacy_chart_uses_frame_clock(self):
        data = chart_file([(0,4,1,120), (60,0,0,60)])
        result = iidx_timeline(data, 1, '12_test/song.2dx')
        self.assertEqual(result['layout'], 'sp')
        self.assertEqual(result['notes'], [(60/59.94,120/59.94,1)])
        with self.assertRaisesRegex(ValueError, '没有可预览'):
            iidx_timeline(chart_file([(0,7,0,1)]), 1, '12_test/song.2dx')

    def test_sampled_fx_taps_keep_the_bt_hold_and_sheet_coordinates(self):
        chart = Chart(VOX + """#TRACK6
001,01,00 96 0
#END
#TRACK7
001,01,00 0 0
001,02,00 0 3
001,03,00 0 255
#END
""")
        live = vox_timeline(chart)
        self.assertEqual(live['fx_sounds'],[[],[.5]])
        self.assertEqual(live['notes'],[(0,0,5),(0,1,3),(.5,.5,5),(.5,1,4),(1,1,5)])
        sheet = vox_timeline(chart,static=True)
        self.assertEqual(sheet['notes'],live['notes'])
        self.assertNotIn('fx_sounds',sheet)

    def test_wide_vol_uses_the_same_span_for_curves_slams_and_release(self):
        from iidxviewer.chart_sheet import Sheet
        track = """#TRACK1
001,01,00 0.0 1 0 0 2 4
001,02,00 0.5 0 0 0 2 0
001,03,00 1.0 0 0 0 2 0
001,03,00 0.0 2 0 0 1 0
001,04,00 0.0 1 0 0 1 0
002,01,00 1.0 2 0 0 1 0
#END
#TRACK8
001,01,00 0.25 1 0 0 2 0
001,03,00 0.75 2 0 0 2 0
#END
"""
        chart = Chart(VOX+track)
        data = vox_timeline(chart)
        normal = vox_timeline(Chart(VOX+track.replace('0 0 2 ', '0 0 1 ')))
        self.assertEqual([p.position for p in chart.lasers[0]], [0,.5,1,0,0,1])
        for k in ('camera', 'chain', 'laser_starts', 'notes', 'play_end'):
            self.assertEqual(data[k], normal[k])
        left = [s for s in data['lasers'] if s[2] == 0]
        self.assertEqual(left[0][3], -.5)
        self.assertTrue(all(a[4] == b[3] for a,b in zip(left,left[1:]) if a[1]==b[0]))
        self.assertEqual(left[-2], (1,1,0,1.5,-.5))
        self.assertEqual(left[-1], (1.5,2,0,0,1))
        self.assertIn((0,1,1,0,1), data['lasers'])
        self.assertEqual(data['laser_ends'], [[[1,-.5],[2,1]],[[1,1]]])
        sheet = Sheet(vox_timeline(chart,static=True))
        self.assertEqual(sheet.gutter,108)
        self.assertGreaterEqual((1344-40)/sheet.cols, 240+68+2*sheet.gutter)
        self.assertEqual(Sheet(normal).cols,4)

    def test_vol_scale_uses_whole_chain_and_channel_at_its_head(self):
        chart = Chart(VOX + """#SPCONTROLER
001,01,00 AIRR_ScaX 1 0 0 2 0 0
001,02,00 AIRR_ScaX 1 0 0 3 0 0
001,02,24 AIRR_ScaX 1 0 0 nan 0 0
001,03,00 AIRL_ScaX 1 0 0 5 0 0
#END
#TRACK1
001,01,00 0 1 0 0 1
001,02,00 0.5 0 0 0 2
001,02,24 1 2 0 0 2
001,03,00 1 1 0 0 1
001,03,00 0 2 0 0 2
#END
#TRACK8
001,02,00 0 1 0 0 2
001,03,00 0.25 0 0 0 1
001,04,00 1 2 0 0 1
002,01,00 0 1 0 0 1
002,01,00 1 2 0 0 1
#END
""")
        left,right = chart.lasers
        self.assertEqual([p.lane_x for p in left], [-.5,.5,1.5,2,-1])
        self.assertEqual([p.lane_x for p in right], [0,.25,1,-2,3])
        self.assertEqual([p.position for p in left], [0,.5,1,1,0])

    def test_wide_vol_reads_old_integer_positions_without_changing_filter_input(self):
        chart = Chart(VOX.replace('13\n','10\n')+"""#TRACK8
001,01,00 127 1 0 2 2 0
001,01,00 0 2 0 2 1 0
#END
""")
        self.assertEqual(vox_timeline(chart)['lasers'], [(0,0,1,1.5,-.5)])
        self.assertEqual([(p.position,p.filter) for p in chart.lasers[1]], [(1,2),(0,2)])

    def test_vox_buttons_lasers_stops_and_tempo(self):
        chart = Chart(VOX + """#TRACK3
002,01,00 48 0
#END
#TRACK6
003,01,00 0 0
#END
#TRACK7
003,02,00 24 0
#END
#TRACK1
001,01,00 0.1 1 0 0 1 4
001,02,00 0.9 0 0 0
001,02,00 0.2 2 0 0
002,01,00 0.8 1 0 0
002,03,00 0.8 2 0 0
#END
#TRACK8
001,02,00 0.0 1 0 0
001,03,00 1.0 2 0 0
#END
""")
        result = vox_timeline(chart)
        self.assertEqual(result['layout'], 'sdvx')
        self.assertEqual(result['notes'], [(.5,1,4), (2,2.75,0), (3.25,3.25,3), (4.25,4.75,5)])
        self.assertEqual(result['bars'], [0,2,3.25,7.25])
        self.assertEqual(result['play_end'],4.75)
        self.assertEqual(result['tail_bars'][:2],[11.25,15.25])
        self.assertEqual(result['tempos'], [(0,120), (2.25,60)])
        self.assertEqual(len(result['lasers']), 15)
        # Curved segments and a same-tick slam share their chain's warning.
        self.assertEqual(result['laser_starts'], [[0, 2], [.5]])
        self.assertEqual(result['chain'], sorted(result['chain']))
        # A left slam and right laser begin together. Neither increment is lost.
        self.assertEqual(result['chain'][:6], [0, .125, .25, .375, .5, .5])
        self.assertIn(.625, result['chain'])
        self.assertIn(3.25, result['chain'])
        self.assertIn((.5,.5,0,.9,.2), result['lasers'])
        self.assertIn((.5,1,1,0,1), result['lasers'])
        self.assertLess(result['lasers'][5][-1], .5)
        self.assertFalse(any(t < 2 < u or t < 1.5 < u for t,u,*_ in result['lasers']))

    def test_count_in_has_no_zero_or_scoring_events(self):
        chart = Chart(VOX)
        live = vox_timeline(chart)
        sheet = vox_timeline(chart,static=True)
        self.assertEqual(live['lead_bars'][-3:],[-6,-4,-2])
        self.assertEqual(live['bars'],sheet['bars'])
        self.assertNotIn('lead_bars',sheet)
        self.assertNotIn('tail_bars',sheet)
        self.assertGreater(live['tail_bars'][0],live['bars'][-1])
        self.assertGreater(live['tail_bars'][-1],live['play_end']+30)
        self.assertGreaterEqual(min(live['chain']),0)
        alternate = Chart(VOX.replace('001,01,00 4 4','001,01,00 3 4'))
        self.assertEqual(vox_timeline(alternate)['lead_bars'][-1],-1.5)

    def test_vox_stops_and_manual_speed_preserve_audio(self):
        original = Chart(VOX)
        flagged = Chart(VOX.replace('001,01,00 120.0 4', '001,01,00 120.0 4\n001,03,00 120 4-') + """
#LOCKED_SPCONTROLER
001,04,00 ManualSpeed 0 0 f0.50 0 0 0
003,01,00 ManualSpeed 0 0 f1.0 0 0 0
#END
""")
        timeline = vox_timeline(flagged)
        self.assertEqual(timeline['clock'], [(0,0,120,2),(1,2,120,0),(1.5,2,120,0),
                                            (2.25,2,60,.5),(3.25,2.5,60,1)])
        self.assertEqual(timeline['notes'],vox_timeline(original)['notes'])
        self.assertEqual(flagged.end,original.end)

    def test_vox_authored_constant_scroll_uses_representative_bpm(self):
        chart = Chart(VOX + """
#BPM OPTION
ConstantScroll 1
RepresentativeBpm 180.0000
#END
#SPCONTROLER
003,01,00 ManualSpeed 2147483648 0 f0.0 0 0 0
003,02,00 ManualSpeed 0 0 f1.25 0 0 0
#END
""")
        timeline = vox_timeline(chart)
        self.assertEqual(timeline['reference'],180)
        self.assertEqual(timeline['clock'],[(0,0,120,3),(2.25,6.75,60,3),(3.25,9.75,60,0),(4.25,9.75,60,3.75)])
        self.assertEqual(timeline['bars'],[0,2,3.25,7.25])

    def test_sdvx_audio_selects_requested_difficulty_or_external_vox(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            audio = root/'track.wav'
            audio.write_bytes(pcm(100))
            (root/'track_1n.vox').write_text(VOX)
            other = root/'track_3e.vox'
            other.write_text(VOX.replace('TRACK2', 'TRACK7'))
            svc = ResourceService(root)
            try:
                svc.open(audio)
                request = dict(method='chart_preview', chart=1)
                self.assertEqual(svc.dispatch(request)['notes'][0][2], 4)
                alt = svc.dispatch(dict(request, chart=3))
                self.assertEqual(alt['notes'][0][2], 5)
                self.assertEqual(alt, svc.dispatch(dict(request, chart_path=str(other))))
                with self.assertRaisesRegex(ValueError, '有效谱面'):
                    svc.dispatch(dict(request, chart=2))
            finally:
                svc.close()

    def test_bms_import_preview_mixes_bgm_and_keys_without_writing_into_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            cache = Path(directory)
            root = cache/'import'
            root.mkdir()
            path = root/'test.bme'
            path.write_text("""#TITLE Preview
#BPM 120
#WAV01 key.wav
#STOP01 48
#00001:01
#00016:01
#00061:00010001
#00109:01
#00111:0001
""")
            (root/'key.wav').write_bytes(pcm(200))
            snapshot = {p.name:p.read_bytes() for p in root.iterdir()}
            svc = ResourceService(cache)
            try:
                result = svc.dispatch(dict(method='bms_chart_preview', path=str(path)))
                self.assertEqual(result['layout'], 'dp')
                self.assertEqual(result['notes'], [(0,0,0), (.5,1.5,8), (3.5,3.5,1)])
                self.assertEqual(result['tempos'], [(0,120), (2.5,120)])
                self.assertEqual(result['clock'], [(0,0,120,2), (2,4,120,0), (2.5,4,120,2)])
                reply = svc.dispatch(dict(method='prepare_bms_preview', path=str(path)))
                self.assertEqual((reply['kind'],reply['events'],reply['samples']), ('audio',4,1))
                with wave.open(reply['path'], 'rb') as wav:
                    for at, amplitude in [(0,400), (.5,200), (1.5,0), (3.5,200)]:
                        wav.setpos(round(at * wav.getframerate()))
                        self.assertEqual(int.from_bytes(wav.readframes(1)[:2], 'little'), amplitude)
                self.assertEqual(snapshot, {p.name:p.read_bytes() for p in root.iterdir()})
            finally:
                svc.close()

    def test_real_iidx_banks_match_each_judgement_including_releases(self):
        root = Path(os.environ.get('IIDX_GAME_ROOT',''))
        paths = [root/'20_tricoro/data/sound/20032/20032.2dx',
                 root/'16_EMPRESS/data/sd_data/1523/1523.2dx',
                 root/'22_PENDUAL/data/sound/15023.ifs',
                 root/'33_Sparkle_Shower/data/sound/15023.ifs']
        if not any(p.is_file() for p in paths):
            self.skipTest('IIDX fixture unavailable')
        for path in paths:
            if path.is_file():
                with self.subTest(package=path.name, version=path.relative_to(root).parts[0]):
                    self.check_iidx_bank(path)

    def check_iidx_bank(self, path):
        with tempfile.TemporaryDirectory() as directory:
            svc = ResourceService(directory)
            try:
                svc.open(path)
                charts = svc.dispatch(dict(method='song_info'))['charts']
                layouts = set()
                for choice in charts:
                    chart = choice['id']
                    args = dict(chart=chart, bank=choice.get('bank'))
                    result = svc.dispatch(dict(method='chart_preview', **args))
                    _, _, data = source(svc.package, path, **args)
                    times, _, _ = judgement_timing(data,chart,path)
                    visible = sorted(t for a,b,_ in result['notes'] for t in ((a,b) if a != b else (a,)))
                    self.assertEqual(visible, times)
                    anchors = result['clock']
                    if path.stem in ('1523','15023'):  # ICARUS
                        bpms = [s[2] for s in anchors]
                        self.assertEqual((min(bpms),max(bpms)), (126,251))
                    for (t,beat,bpm,slope), (u,next_beat,*_) in zip(anchors,anchors[1:]):
                        self.assertAlmostEqual(slope,bpm/60)
                        self.assertAlmostEqual(next_beat,beat+(u-t)*slope)
                    layouts.add(result['layout'])
                self.assertEqual(layouts, {'sp', 'dp'})
            finally:
                svc.close()
