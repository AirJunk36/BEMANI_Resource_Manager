"""Check the 640 × 480 score panel layout independently of native UI code."""
import io
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from PIL import Image

from iidxviewer.iidx_editions import detect
from iidxviewer.iidx_legacy_graph import append_legacy_graph
from iidxviewer.iidx_skin import build_skin
from iidxviewer.sdvx_hud import _Atlas


class GraphTests(unittest.TestCase):
    def atlas(self):
        atlas = _Atlas(io.BytesIO(), Path('.'))
        for side in ('1p', '2p', 'dp'):
            atlas.layout['movie_' + side] = [1, 2, 3, 4]
        for n in range(10):
            atlas.sprites['score_' + str(n)] = [n*32, 4, 2]
        return atlas

    def test_missing_pack_does_not_change_layout(self):
        atlas = self.atlas()
        before = atlas.layout.copy()
        package = SimpleNamespace(path=Path('graph.bin'), texture=lambda name: None)
        append_legacy_graph(atlas, package, 18)
        self.assertEqual(atlas.layout, before)
        self.assertNotIn('graph_panel', atlas.sprites)

    def test_both_naming_conventions_and_independent_plates(self):
        for version, file in ((12, 'system.idx'), (19, 'graph.bin')):
            with self.subTest(version=version):
                atlas = self.atlas()
                dp_size = (135, 418) if version == 12 else (143, 417)
                textures = {side + '_npane': Image.new('RGBA', dp_size if side == 'dp' else (240, 454))
                            for side in ('1p', '2p', 'dp')}
                if version == 12:
                    textures = {k.upper(): v for k, v in textures.items()}
                package = SimpleNamespace(path=Path(file), texture=textures.get)
                append_legacy_graph(atlas, package, version)
                self.assertEqual(atlas.sprites['graph_digit_5'], atlas.sprites['score_5'])
                self.assertNotEqual(atlas.sprites['graph_panel_1p'], atlas.sprites['graph_panel_2p'])
                self.assertEqual(atlas.layout['graph_dp'], [1491, 0, dp_size[0]*3, dp_size[1]*2.25])
                self.assertEqual(atlas.layout['movie_dp'], [1, 2, 3, 4])
                for side in ('1p', '2p', 'dp'):
                    x, y, w, h = atlas.layout['graph_' + side]
                    boxes = [b for key, b in atlas.layout.items()
                             if key.startswith('graph_') and key.endswith('_' + side)]
                    for bx, by, bw, bh in boxes:
                        self.assertTrue(x <= bx < bx+bw <= x+w)
                        self.assertTrue(y <= by < by+bh <= y+h)
                    left = atlas.layout['graph_bar_0_' + side][0]
                    right = atlas.layout['graph_bar_2_' + side][0]
                    self.assertEqual(left > right, side == '2p')
                    self.assertNotIn('graph_pace_' + side, atlas.layout)


@unittest.skipUnless(os.environ.get('IIDX_GAME_ROOT'), 'Local IIDX samples unavailable')
class LocalGraphTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtGui import QGuiApplication
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_local_idx_and_bin(self):
        for game in ('12_HAPPY_SKY', '14_GOLD', '16_EMPRESS',
                     '18_Resort_Anthem', '19_Lincle_cn/contents/modules'):
            with self.subTest(game=game), TemporaryDirectory() as cache:
                rows = detect(Path(os.environ['IIDX_GAME_ROOT']) / game / 'data/sound/05021.ifs')
                if not rows:
                    self.skipTest(f'{game} unavailable')
                row = rows[0]
                result = build_skin(row['directory'], Path(cache), row['version'], row['frame'], graph=True)
                for side in ('1p', '2p', 'dp'):
                    self.assertIn('graph_panel_' + side, result['sprites'])
                    self.assertIn('graph_score_' + side, result['layout'])
                    self.assertIn('graph_delta_2_' + side, result['layout'])
                self.assertIn('graph_digit_9', result['sprites'])
                self.assertIn('movie_1_dp', result['layout'])
                self.assertNotIn('movie_2_dp', result['layout'])
                self.assertNotIn('movie_3_dp', result['layout'])
