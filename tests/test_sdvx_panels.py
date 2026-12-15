"""SDVX chart-specific artwork, level plates and numeric glyphs."""
from io import BytesIO
import os
from pathlib import Path
import tempfile
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtGui import QGuiApplication

from iidxviewer.sdvx_hud import _Atlas, _image, _open, _paint, _song, _text, _texture


class PanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_difficulty_and_jacket_follow_the_chart_and_selected_edition(self):
        with tempfile.TemporaryDirectory() as temp:
            data = Path(temp)/'data'
            folder = data/'music/0001_sample'
            folder.mkdir(parents=True)
            audio = folder/'0001_sample.s3v'
            jacket = folder/'jk_0001_4_b.png'
            default = folder/'jk_0001_1.png'
            jacket.touch()
            default.touch()
            (data/'others').mkdir()
            (data/'others/music_db.xml').write_text(
                '<mdb><music id="1"><info><title_name>Sample</title_name><inf_ver>7</inf_ver></info>'
                '<difficulty><advanced><difnum>150</difnum></advanced><infinite><difnum>184</difnum>'
                '</infinite><maximum><difnum>206</difnum></maximum></difficulty></music></mdb>')
            chart = folder/'0001_sample_4i.vox'
            self.assertEqual(_song(audio,chart,data,tenths=True),('Sample',jacket,'NBL  18.4'))
            chart = folder/'0001_sample_5m.vox'
            self.assertEqual(_song(audio,chart,data,tenths=True),('Sample',default,'MXM  20.6'))
            self.assertEqual(_song(audio,chart,data),('Sample',default,'MXM  20'))
            chart = folder/'0001_sample_2a.vox'
            self.assertEqual(_song(audio,chart,data,tenths=True),('Sample',default,'ADV  15'))

    def test_long_title_stays_inside_its_slot(self):
        image = _image(260,50)
        with _paint(image) as painter:
            _text(painter,'Long title / Artist '*5,(10,8,240,30),[])
        pixels = [(x,y) for y in range(50) for x in range(260) if image.pixel(x,y)>>24]
        self.assertTrue(pixels)
        self.assertTrue(all(9 <= x <= 250 and 7 <= y <= 38 for x,y in pixels))

    @unittest.skipUnless(os.environ.get('SDVX_GAME_ROOT'),'optional local SDVX archives')
    def test_installed_plates_keep_the_original_label_pixels(self):
        graphics = Path(os.environ['SDVX_GAME_ROOT'])/'data/graphics'
        found = False
        for edition in (5,6,7):
            folder = graphics/f'ver{edition:02}'
            hud_file = folder/'game_hud.ifs'
            levels_file = folder/'psd_level.ifs'
            if not hud_file.is_file() or edition>5 and not levels_file.is_file():
                continue
            found = True
            with self.subTest(edition=edition), _open(hud_file) as hud:
                atlas = _Atlas(BytesIO(),graphics/'font')
                plate = atlas._level(hud,'MXM  20.6' if edition==7 else 'MXM  20',edition)
                if edition==5:
                    raw = _texture(hud,'lv_07maxi')
                    atlas.vivid(hud,None,'Sample',None,'MXM  20',6)
                    atlas.digits()
                    self.assertEqual(atlas.sprites['speed_6'][1:], [21,24])
                    self.assertNotEqual(atlas.sprites['speed_6'], atlas.sprites['gauge_num_6'])
                else:
                    with _open(levels_file) as levels:
                        raw = _texture(levels,'level_small_mxm')
                width = {5:85,6:70,7:98}[edition]
                self.assertEqual(plate.size(),raw.size())
                self.assertEqual(plate.copy(0,0,width,plate.height()),raw.copy(0,0,width,raw.height()))
                self.assertNotEqual(plate,raw)
        if not found:
            self.skipTest('no supported local interfaces')


if __name__ == '__main__':
    unittest.main()
