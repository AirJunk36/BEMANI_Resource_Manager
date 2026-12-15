"""Controller overlays use local animations and the current deck's geometry."""
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtGui import QGuiApplication

from iidxviewer.sdvx_deck import _bounds, _samples, _styles, load_deck_effects
from iidxviewer.sdvx_hud import _open


class DeckTests(unittest.TestCase):
    def test_per_edition_frame_rate_and_loop_offsets(self):
        fast = list(_samples({'btn_hit':274,'btn_push':306},120,False))
        legacy = list(_samples({'btn_hit':137,'btn_push':153},60,False))
        self.assertEqual(fast,list(range(274,282))+[306,310,314,318,322])
        self.assertEqual(legacy,[f//2 for f in fast])
        vol = list(_samples({'vol_hit_in':274,'vol_loop':306,'vol_notice':330},120,True))
        self.assertEqual(vol,list(range(274,366,4)))
        self.assertEqual(list(_samples({},120,False)),[None]*13)

    def test_boxes_include_mirrored_and_offscreen_motion(self):
        quad = [(0,0,0,0),(10,5,1,1)]
        layer = SimpleNamespace(matrix=(-2,0,0,1,15.5,10.5),vertices=quad)
        self.assertEqual(_bounds([[layer],[]]),[-5,10,21,6])
        self.assertIsNone(_bounds([[]]))

    def test_xml_drives_style_and_missing_assets_do_not_borrow_guesses(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            self.assertEqual(_styles(data),{})
            (data/'others').mkdir()
            path = data/'others/custom_nemsys.xml'
            path.write_text('<data><info><texture_name>nemsys_0100.png</texture_name>'
                            '<io_type_suffix>III</io_type_suffix></info>'
                            '<info><texture_name>nemsys_0002</texture_name>'
                            '<io_type_suffix>invalid</io_type_suffix></info></data>')
            self.assertEqual(_styles(data),{'nemsys_0100':'iii'})
            path.write_text('<data>')
            self.assertEqual(_styles(data),{})

    @unittest.skipUnless(os.environ.get('SDVX_GAME_ROOT'),'optional local SDVX archives')
    def test_local_hit_hold_spin_and_notice_frames(self):
        app = QGuiApplication.instance() or QGuiApplication([])
        graphics = Path(os.environ['SDVX_GAME_ROOT'])/'data/graphics'
        found = False
        for version in (5,6,7):
            name = 'game_nemsys01' if version==5 else 'game_nemsys'
            path = graphics/f'ver{version:02}'/(name+'.ifs')
            if not path.is_file():
                continue
            found = True
            with self.subTest(version=version), _open(path) as package:
                sprites = {}
                boxes,styles = load_deck_effects(package,lambda key,img:sprites.__setitem__(key,img))
                self.assertLessEqual(sum(i.sizeInBytes() for i in sprites.values()),20*1024*1024)
                self.assertEqual(styles.get('nemsys_0000','v'),'v')
                for slot in range(8):
                    key = f'deck_v_{slot}'
                    x,y,w,h = boxes[key]
                    self.assertTrue(0 < w < 500 and 0 < h < 400)
                    self.assertTrue(0 < x+w/2 < 1200 and 0 < y+h/2 < 600)
                    for i in ([4,9] if slot<6 else [4,8,15]):
                        image = sprites[f'{key}_{i}']
                        self.assertGreater(image.width(),1)
                        self.assertTrue(any(image.constBits()))
                    if slot<6:
                        self.assertEqual(sprites[key+'_12'].width(),1)
        if not found:
            self.skipTest('no compatible decks')


if __name__=='__main__':
    unittest.main()
