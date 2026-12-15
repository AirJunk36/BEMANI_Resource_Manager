"""HUD layout, VOX-specific song labels and optional archive checks."""
from contextlib import closing
from io import BytesIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtGui import QColor, QGuiApplication, QImage

from iidxviewer.sdvx_hud import Ending, Ready, _Atlas, _song, build_hud
from iidxviewer.sdvx_profile import _cards, _choose, build_profile
from iidxviewer.sdvx_skin import skin_catalog


class HudTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.data = self.tmp / 'data'
        self.audio = self.data / 'music/0001_song/0001_song.s3v'
        self.audio.parent.mkdir(parents=True)
        self.audio.touch()
        self.chart = self.audio.with_name('0001_song_5m.vox')
        self.db = self.data / 'others/music_db.xml'
        self.db.parent.mkdir()

    def test_difficulty_selects_jacket_and_fractional_levels(self):
        self.db.write_bytes(('<?xml version="1.0" encoding="shift-jis"?>'
                             '<mdb><music id="10"><info><title_name>Wrong</title_name></info></music>'
                             '<music id="1"><info><title_name>曲名</title_name><artist_name>A</artist_name>'
                             '<inf_ver>6</inf_ver></info><difficulty><maximum><difnum>206</difnum></maximum>'
                             '<infinite><difnum>180</difnum></infinite><novice><difnum>20</difnum></novice>'
                             '</difficulty></music></mdb>').encode('cp932'))
        jacket = self.audio.with_name('jk_0001_5_b.png')
        default = self.audio.with_name('jk_0001_1_s.png')
        jacket.touch()
        default.touch()
        for suffix, art, level in (('5m', jacket, 'MXM  20'), ('4i', default, 'XCD  18'),
                                   ('1n', default, 'NOV  02')):
            chart = self.audio.with_name(f'0001_song_{suffix}.vox')
            self.assertEqual(_song(self.audio, chart, self.data), ('曲名 / A', art, level))

    def test_whole_levels_and_missing_metadata(self):
        self.db.write_text("<mdb><music id='0001'><info><title_name>Demo</title_name></info>"
                           "<difficulty><maximum><difnum>18</difnum></maximum></difficulty></music></mdb>")
        self.assertEqual(_song(self.audio, self.chart, self.data), ('Demo', None, 'MXM  18'))
        self.db.write_text('<mdb><music id="1">incomplete')
        self.assertEqual(_song(self.audio, self.chart, self.data), ('0001_song', None, 'MXM'))

    def test_old_lane_does_not_borrow_newer_interface(self):
        for name in ('ver04/game_lane_.ifs', 'ver05/game_hud.ifs', 'ver06/ready.ifs'):
            path = self.data/'graphics'/name
            path.parent.mkdir(parents=True)
            path.touch()
        hud = build_hud(self.audio, self.chart, 4, self.tmp)
        self.assertEqual(hud['version'], 4)
        self.assertEqual(hud['ready_seconds'], 0)
        self.assertEqual(hud['end_seconds'], 0)
        self.assertEqual(hud['end_durations'], {})
        with self.assertRaises(ValueError):
            Ending(self.audio, 4)
        self.assertFalse(hud['sprites'])
        self.assertFalse(hud['layout'])
        self.assertEqual(Path(hud['path']).parent, self.tmp)

    def test_truncated_optional_archives_are_unavailable(self):
        folder = self.data/'graphics/ver07'
        folder.mkdir(parents=True)
        for name in ('game_hud.ifs', 'ready.ifs', 'hantei.ifs'):
            (folder/name).touch()
        for transition in (Ready, Ending):
            with self.assertRaises(ValueError):
                transition(self.audio, 7)

    def test_atlas_offsets_and_premultiplied_bgra(self):
        output = BytesIO()
        atlas = _Atlas(output, self.tmp)
        image = QImage(2, 1, QImage.Format.Format_RGBA8888)
        image.fill(QColor(255, 0, 0, 128))
        atlas.add('base', image, (0, 1, 2, 3))
        atlas.add('absent', None)
        atlas.add('point', image)
        self.assertEqual(atlas.layout, {'base': [0, 1, 2, 3]})
        self.assertEqual(atlas.sprites, {'base': [0, 2, 1], 'point': [8, 2, 1]})
        self.assertEqual(output.getvalue(), bytes([0, 0, 128, 128])*4)

    def test_profile_uses_metadata_id_and_local_card_files(self):
        cards = self.data/'graphics/ap_card'
        cards.mkdir(parents=True)
        for filename in ('ap_0001.png', 'ap_02_R0032.png', 'misc.png'):
            (cards/filename).touch()
        (self.db.parent/'appeal_card.xml').write_text(
            '<appeal_card_data><card id="1512"><info><texture>ap_02_R0032</texture>'
            '<title>試験</title></info></card><card id="9"><info><texture>../misc</texture>'
            '</info></card></appeal_card_data>', encoding='utf-8')
        files, menu = _cards(self.data, 1, 1)
        self.assertEqual(set(files), {1, 1512})
        self.assertEqual(menu[-1]['title'], '1512  試験')
        self.assertEqual(_choose(-1, menu), -1)
        self.assertIn(_choose(-2, menu), files)
        self.assertEqual(_choose(1512, menu), 1512)
        self.assertEqual(_choose(-2, []), -1)
        result = build_profile(self.audio, 0, self.tmp)
        self.assertEqual(result['sprites'], {})
        self.assertEqual(result['avatars'], [])

    @unittest.skipUnless(os.environ.get('SDVX_GAME_ROOT'), 'optional SDVX archives')
    def test_local_gauges_progress_and_transition_seek(self):
        data = Path(os.environ['SDVX_GAME_ROOT']) / 'data'
        chart = next((data/'music').glob('1580*/*_5m.vox'), None)
        if not chart:
            self.skipTest('no MXM test chart')
        audio = chart.with_name(chart.stem.rsplit('_', 1)[0]+'.s3v')
        for theme in skin_catalog(audio):
            version = theme['id']
            if version not in (5,6,7) or not (data/f'graphics/ver{version:02}/game_hud.ifs').is_file():
                continue
            with self.subTest(version=version):
                hud = build_hud(audio, chart, version, self.tmp)
                layout, sprites = hud['layout'], hud['sprites']
                size = Path(hud['path']).stat().st_size
                for offset, w, h in sprites.values():
                    self.assertLessEqual(offset+w*h*4, size)
                for name in ('base','title','bed','jacket','chain','digit_9','speed','gauge_excessive',
                             'gauge_fill_effective','gauge_tag','gauge_permissive','score','score_ex',
                             'score_only_ex','score_0','score_9','score_small_0','score_small_9'):
                    self.assertIn(name, sprites)
                for key in ('score_number','score_extra','score_chain'):
                    x,y,w,h = layout[key]
                    left,top,width,height = layout['score_ex']
                    self.assertTrue(left <= x < x+w <= left+width and top <= y < y+h <= top+height)
                if version == 5:
                    self.assertIn('score_tail_9', sprites)
                    self.assertEqual(layout['base'][-1], 401)
                    self.assertNotIn('gauge_excessive_ars', sprites)
                    self.assertIn('gauge_blastive', sprites)
                else:
                    self.assertEqual(layout['progress'], [210,262,660,30] if version==7 else [226,290,636,8])
                    self.assertIn('gauge_maxxive_ars', sprites)
                    self.assertIn('gauge_excessive_ars', sprites)
                profile = build_profile(audio,version,self.tmp,1,'TEST',10,16.001,'aaa_plus','on')
                for key in ('timer','timer_colon','timer_9','profile','challenge','retry'):
                    self.assertIn(key,profile['sprites'])
                option = profile['layout']['challenge']
                self.assertEqual(option[1]+option[3],profile['layout']['retry'][1])
                self.assertIn(10,[rank['id'] for rank in profile['ranks']])
                hidden = build_profile(audio,version,self.tmp,-1,'',-1,-1.0)
                self.assertNotIn('profile',hidden['sprites'])
                self.assertIn('timer',hidden['sprites'])
                with patch('iidxviewer.gpu.GpuDevice', side_effect=RuntimeError):
                    if hud['ready_seconds']:
                        self.check_seek(Ready(audio, version), hud['ready_seconds'])
                    if (data/f'graphics/ver{version:02}/hantei.ifs').is_file():
                        durations = hud['end_durations']
                        self.assertEqual(durations['complete'], hud['end_seconds'])
                        good = self.check_seek(Ending(audio, version), durations['complete'])
                        bad = self.check_seek(Ending(audio, version, 'crash'), durations['crash'])
                        self.assertNotEqual(good, bad)
                        if version==5:
                            with closing(Ending(audio, version, 'perfect_s')) as clip:
                                self.assertEqual(clip.clip.name, 'perfect')

    def check_seek(self, clip, duration):
        with closing(clip):
            self.assertEqual((clip.end-clip.start)/clip.fps, duration)
            zero = clip.render(0, (180,320))
            self.assertIsNone(clip.render(0, (180,320)))
            frame = clip.render(2.1, (180,320))
            self.assertNotEqual(zero, frame)
            clip.render(duration + 1, (180,320))
            self.assertEqual(zero, clip.render(0, (180,320)))
            self.assertEqual(frame, clip.render(2.1, (180,320)))
            return frame
