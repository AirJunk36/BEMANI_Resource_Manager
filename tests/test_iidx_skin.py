"""Exercise local IIDX play screen selection and AFP layout."""
import os
from pathlib import Path
import tempfile
import unittest

from iidxviewer.iidx_editions import detect
from iidxviewer.iidx_skin import _layout, _sources, build_skin, choices


class SkinTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.art = Path(tmp.name) / 'data' / 'graphic'
        self.slot = self.art / '1'
        self.slot.mkdir(parents=True)
        for name in ('gameparts', 'graph'):
            (self.slot / f'{name}.ifs').touch()
        for name in ('gmframe33', 'judge00', 'judge07', 'judge123', 'turn00', 'turn08',
                     'lane000', 'lane123_anim', 'lane012', 'lane012_copy', 'lane9999'):
            (self.art / f'{name}.ifs').touch()

    def test_choices_only_scan_shared_packs_and_flag_static_animation(self):
        (self.slot / 'judge02.ifs').touch()
        self.assertEqual(choices(self.slot), dict(
            judge=[dict(id=0, label='00'), dict(id=7, label='07')],
            turn=[dict(id=0, label='00'), dict(id=8, label='08')],
            lane=[dict(id=0, label='000'), dict(id=12, label='012'),
                  dict(id=123, label='123', still=True)]))

    def test_selected_packs_only_and_missing_option_fallback(self):
        files = _sources(self.slot, 33, None, judge=7, turn=8, lane=123, graph=True)
        self.assertEqual(files, dict(
            frame=self.art / 'gmframe33.ifs', gameparts=self.slot / 'gameparts.ifs',
            judge=self.art / 'judge07.ifs', turn=self.art / 'turn08.ifs',
            lane=self.art / 'lane123_anim.ifs', graph=self.slot / 'graph.ifs'))
        files = _sources(self.slot, 33, None, judge=6, turn=9, lane=-1)
        self.assertNotIn('lane', files)
        self.assertNotIn('graph', files)
        self.assertEqual(files['judge'].name, 'judge00.ifs')
        self.assertEqual(files['turn'].name, 'turn00.ifs')

    @unittest.skipIf(os.name == 'nt', 'Symlink creation may require privileges')
    def test_symlink_is_never_offered_or_opened(self):
        (self.art / 'lane247.ifs').symlink_to(self.art / 'lane012.ifs')
        self.assertNotIn(247, [v['id'] for v in choices(self.slot)['lane']])
        files = _sources(self.slot, 33, None, lane=247)
        self.assertEqual(files['lane'].name, 'lane000.ifs')

    def test_groove_gauge_keeps_independent_digit_slots(self):
        cells = [[x, 865, 42, 28] for x in (386, 411, 449)]
        for side in ('1p', '2p', 'dp'):
            layout = _layout(side, {'percent': cells[::-1]}, True)
            self.assertEqual([layout[f'percent_{i}_{side}'] for i in range(3)], cells)

    def test_progress_uses_full_vertical_range_per_deck(self):
        fields = dict(progress=[[426, 49, 22, 30], [1472, 49, 22, 30]],
                      marker_end=[[1480, 693, 6, 6], [434, 692, 6, 6]])
        layout = _layout('dp', fields, True)
        self.assertEqual(layout['progress_dp_l'], [426, 49, 22, 646])
        self.assertEqual(layout['progress_dp_r'], [1472, 49, 22, 647])

    def test_720p_fields_are_driven_by_the_frame(self):
        for side in ('1p', '2p', 'dp'):
            layout = _layout(side, {'progress': [[3, 13.5, 99, 108]]}, False)
            self.assertNotIn('title_' + side, layout)
            self.assertNotIn('artist_' + side, layout)
            self.assertEqual(layout['progress_' + side], [3, 13.5, 99, 706.5])
        fields = {'title': [[31.5, 877.5, 810, 39]], 'artist': [[31.5, 918, 648, 28.8]]}
        layout = _layout('dp', fields, False)
        self.assertEqual(layout['title_dp'], [31.5, 877.5, 350, 39])
        self.assertEqual(layout['artist_dp'][0], 31.5)
        self.assertEqual(layout['movie_1_dp'][1] + layout['movie_1_dp'][3], layout['title_dp'][1])
        self.assertEqual(_layout('dp', {'title': [[1570.5, 877.5, 810, 39]]}, False)['title_dp'][2], 349.5)

    def test_double_play_keeps_four_movie_slots_in_column_order(self):
        boxes = [[x, y, 346, 259] for y in (253, 547) for x in (23, 1551)]
        layout = _layout('dp', {'movie': boxes[::-1]}, True)
        self.assertEqual([layout[k] for k in ('movie_dp','movie_1_dp','movie_2_dp','movie_3_dp')], sorted(boxes))
        legacy = _layout('dp', {}, False)
        self.assertEqual(legacy['movie_3_dp'], [1557, 547.5, 345, 465])

    def test_720p_right_side_score_precedes_combo(self):
        for fields in ({}, dict(score=[[276, 962, 45, 33], [1005, 962, 45, 33]])):
            layout = _layout('2p', fields, False)
            self.assertGreater(layout['score_2p'][0], layout['maxcombo_2p'][0])
        locations = [[690, 120, 45, 33], [771, 155, 45, 33],
                     [975, 120, 45, 33], [975, 155, 45, 33]]
        layout = _layout('2p', dict(score=locations), False, graph=True)
        self.assertEqual(layout['score_2p'], [975, 120, 180, 33])
        self.assertEqual(layout['maxcombo_2p'], [975, 155, 180, 33])


@unittest.skipUnless(os.environ.get('IIDX_GAME_ROOT'), 'Local IIDX samples unavailable')
class LocalSkinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtGui import QGuiApplication
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def load(self, game, **options):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        rows = detect(Path(os.environ['IIDX_GAME_ROOT']) / game / 'data/sound/05021.ifs')
        if not rows:
            self.skipTest(f'{game} unavailable')
        row = rows[0]
        result = build_skin(row['directory'], Path(tmp.name), row['version'], row['frame'], **options)
        self.assertTrue({'frame_1p', 'frame_2p', 'frame_dp'} <= result['sprites'].keys())
        return result

    def test_hd_graph_and_alternate_art(self):
        result = self.load('33_Sparkle_Shower', judge=1, turn=1, lane=306, graph=True)
        sprites, layout = result['sprites'], result['layout']
        for name in ('judge_white', 'combo_9g', 'turn', 'graph_panel', 'marker'):
            self.assertIn(name, sprites)
        self.assertEqual(sprites['cover'][1:], [432, 724])
        self.assertIn('title_1p', layout)
        self.assertIn('artist_dp', layout)
        self.assertEqual(layout['difficulty_1p'], [703, 111, 186, 26])
        self.assertEqual(layout['difficulty_2p'], [1031, 111, 186, 26])
        self.assertEqual(layout['percent_1_1p'], [411, 865, 42, 28])
        self.assertEqual(layout['percent_2_2p'], [1470, 865, 42, 28])
        self.assertEqual(layout['percent_0_dp'], [897.75, 833, 42, 28])
        self.assertNotIn('movie_2_dp', layout)
        self.assertIn('movie_1_dp', layout)
        self.assertIn('movie_right_1_dp', layout)
        self.assertIn('graph_digit_9', sprites)
        self.assertIn('graph_minus_-', sprites)
        self.assertEqual(layout['graph_tag_1p'], [1512, 949, 196, 38])
        self.assertEqual(layout['graph_heading_1p'], [1510, 113, 170, 28])
        for key in ('pacemaker', 'jiko', 'alave', 'loave', 'danav', 'ghost', 'rival_average'):
            self.assertEqual(sprites['graph_heading_'+key][1:], [170, 28])
        for tag in ('you', 'mybest', 'alave', 'loave', 'danav', 'ghost', 'rival_average'):
            self.assertIn('graph_text_' + tag, sprites)
        self.assertIn('graph_char_65', sprites)
        self.assertNotIn('graph_value_0_1p', layout)
        self.assertEqual(layout['graph_label_0_1p'], [1512, 873, 196, 38])
        self.assertEqual(layout['graph_label_1_1p'], [1713, 873, 196, 38])
        self.assertEqual(layout['graph_delta_1_1p'][1], 845)
        self.assertEqual(layout['graph_delta_2_1p'][1], 823)
        self.assertEqual(layout['graph_motion_1p'], [541, 961, 417, -961])
        self.assertEqual(layout['graph_motion_2p'], [418, 961, -417, 961])
        self.assertAlmostEqual(layout['movie_1p'][0], 552, delta=1)
        self.assertGreater(layout['graph_bar_0_2p'][0], layout['graph_bar_2_2p'][0])
        for side in ('1p', '2p'):
            x, _, width, _ = layout['graph_' + side]
            mx, _, mw, _ = layout['movie_' + side]
            self.assertTrue(x + width <= mx or mx + mw <= x)

    def test_song_fields_start_with_bistrover(self):
        graphic = Path(os.environ['IIDX_GAME_ROOT']) / '33_Sparkle_Shower/data/graphic'
        for version in (27, 28, 29, 33):
            frame = graphic / f'gmframe{version}.ifs'
            if not frame.is_file():
                self.skipTest(f'{frame} unavailable')
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                result = build_skin(graphic / str(version % 2), Path(tmp), version, frame)
                layout = result['layout']
                for side in ('1p', '2p', 'dp'):
                    self.assertEqual('title_' + side in layout, version >= 28)
                    self.assertEqual('artist_' + side in layout, version >= 28)
                    self.assertIn('difficulty_' + side, layout)
                if version == 33:
                    self.assertEqual(layout['difficulty_1p'], [650, 38, 186, 26])
                if version == 29:
                    self.assertAlmostEqual(layout['movie_3_dp'][3], 259.2, delta=.1)

    def test_rootage_keeps_default_tags_when_a_regional_pack_is_installed(self):
        from iidxviewer.sdvx_hud import _open, _texture
        from PySide6.QtGui import QImage
        result = self.load('26_ROOTAGE', graph=True)
        row = detect(Path(os.environ['IIDX_GAME_ROOT']) / '26_ROOTAGE/data/sound/05021.ifs')[0]
        with _open(row['directory'] / 'graph.ifs') as package:
            expected = _texture(package, 'gr_p_nowsc').convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        start, width, height = result['sprites']['graph_text_you']
        with open(result['path'], 'rb') as f:
            f.seek(start)
            self.assertEqual(f.read(width*height*4), bytes(expected.constBits()))
        self.assertEqual(result['layout']['graph_delta_1_1p'][1], 777)
        self.assertIn('graph_char_65', result['sprites'])

    def test_tricoro_double_play_and_disabled_cover(self):
        result = self.load('20_tricoro', lane=-1, graph=True)
        layout = result['layout']
        self.assertLess(layout['graph_bar_0_2p'][0], layout['graph_bar_2_2p'][0])
        self.assertNotIn('title_1p', layout)
        self.assertEqual(layout['difficulty_1p'], [46.5, 990, 241.5, 37.5])
        self.assertEqual(layout['difficulty_2p'], [1630.5, 990, 241.5, 37.5])
        self.assertEqual(layout['difficulty_dp'], [453, 1011, 241.5, 37.5])
        self.assertEqual(layout['difficulty_hyper_dp'], [453, 1011, 165, 37.5])
        self.assertEqual(layout['difficulty_normal_2p'], [1659, 990, 213, 37.5])
        self.assertEqual(layout['percent_0_1p'], [345, 846, 69, 66])
        self.assertEqual(layout['percent_0_dp'], [898.5, 750, 48, 57])
        self.assertEqual(result['sprites']['percent_dp_0'][1:], [32, 38])
        self.assertNotIn('cover', result['sprites'])
        self.assertIn('movie_dp', result['layout'])
        self.assertIn('marker', result['sprites'])
        self.assertIn('score_0', result['sprites'])

    def test_pendual_counters_and_right_side_layout(self):
        result = self.load('22_PENDUAL')
        layout = result['layout']
        self.assertIn('marker', result['sprites'])
        self.assertIn('score_0', result['sprites'])
        self.assertGreater(layout['score_2p'][0], layout['maxcombo_2p'][0])
        self.assertGreater(layout['progress_2p'][3], 600)
        self.assertEqual(layout['difficulty_1p'], [39, 970.5, 240, 48])
        self.assertEqual(layout['level_prefix_1p'], [184.5, 985.5, 42, 18])
        self.assertEqual(layout['level_1p'], [226.5, 985.5, 30, 18])
        self.assertEqual(layout['difficulty_dp'], [408, 879, 288, 60])
        self.assertIn('normal_dp', result['sprites'])
        self.assertIn('level_prefix', result['sprites'])

    def test_pre_hd_embedded_cover(self):
        result = self.load('16_EMPRESS', lane=1)
        self.assertEqual(result['sprites']['cover'][1:], [144, 321])
        self.assertNotIn('title_1p', result['layout'])
        self.assertNotIn('artist_dp', result['layout'])
