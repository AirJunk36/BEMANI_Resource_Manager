"""Pre-tricoro PG and combo placement, in 1920 × 1080 preview coordinates."""
from pathlib import Path
import os
import tempfile
import unittest

from iidxviewer.iidx_editions import detect
from iidxviewer.iidx_skin import _legacy_info, _legacy_judges, build_skin


class ClassicJudgeTests(unittest.TestCase):
    def test_early_great_and_first_digit_move_independently(self):
        for version in (12, 14, 16):
            layout = {}
            _legacy_judges(layout, version)
            self.assertEqual(layout['judge_1p_1'], [138, 528.75, 393, 48])
            self.assertEqual(layout['judge_1p_4'], [75, 528.75, 312, 48])
            self.assertEqual(layout['judge_2p_4'], [1413, 528.75, 1650, 48])
            self.assertEqual(layout['judge_dp_l_3'], [480, 528.75, 723, 48])
            self.assertEqual(layout['judge_dp_r_3'], [1050, 528.75, 1293, 48])
            if version in (14, 16):
                self.assertEqual(layout['judge_2p_5'][0], 1398 if version == 14 else 1392)

    def test_later_pre_hd_great_uses_combined_width(self):
        for version in (18, 19):
            layout = {}
            _legacy_judges(layout, version)
            self.assertEqual(layout['judge_1p_1'], [147, 528.75, 390, 48])
            self.assertEqual(layout['judge_1p_4'], [75, 528.75, 318, 48])
            self.assertEqual(layout['judge_2p_4'], [1410, 528.75, 1653, 48])
            self.assertEqual(layout['judge_dp_l_3'], [483, 528.75, 726, 48])
            self.assertEqual(layout['judge_dp_r_3'], [1050, 528.75, 1293, 48])

    def test_difficulty_stays_in_the_right_info_panel(self):
        for version, sp, dp in ((12, (443, 433), (443, 433)),
                                (14, (445, 447), (445, 447)),
                                (16, (443, 450), (447, 452)),
                                (18, (448, 449), (448, 449)),
                                (19, (448, 450), (448, 450))):
            with self.subTest(version=version):
                layout = {}
                _legacy_info(layout, version)
                for side, (cx, cy) in (('1p', sp), ('2p', sp), ('dp', dp)):
                    x, y, w, h = layout['difficulty_' + side]
                    self.assertEqual((x + w / 2, y + h / 2), (cx * 3, cy * 2.25))
                    if version > 12:
                        _, top, _, height = layout['speed_' + side]
                        self.assertLessEqual(top + height, y)
                    else:
                        self.assertNotIn('speed_' + side, layout)

    @unittest.skipUnless(os.environ.get('IIDX_GAME_ROOT'), 'Local IIDX samples unavailable')
    def test_installed_classic_frames_include_all_pg_colours(self):
        from PySide6.QtGui import QGuiApplication
        app = QGuiApplication.instance() or QGuiApplication([])
        root = Path(os.environ['IIDX_GAME_ROOT'])
        for item in ('12_HAPPY_SKY', '14_GOLD', '16_EMPRESS', '18_Resort_Anthem',
                     '19_Lincle_cn/contents/modules'):
            with self.subTest(item=item), tempfile.TemporaryDirectory() as tmp:
                themes = detect(root / item / 'data/sound/05021.2dx')
                if not themes or not themes[0]['frame']:
                    self.skipTest(f'{item} unavailable')
                theme = themes[0]
                atlas = build_skin(theme['directory'], Path(tmp), theme['version'], theme['frame'])
                self.assertTrue({'normal', 'hyper', 'another', 'beginner'} <= atlas['sprites'].keys())
                if theme['version'] <= 16:
                    x, _, w, _ = atlas['layout']['difficulty_hyper_dp']
                    left, _, width, _ = atlas['layout']['difficulty_dp']
                    self.assertEqual(x + w / 2, left + width / 2)
                    self.assertEqual(w, 56 * 3)
                for color in ('white', 'pink', 'blue'):
                    self.assertEqual(atlas['sprites']['judge_' + color][1:], [77, 35])
                for digit in range(10):
                    for suffix in 'grb':
                        self.assertEqual(atlas['sprites'][f'combo_{digit}{suffix}'][1:], [17, 35])
                for side in ('1p', '2p', 'dp_l', 'dp_r'):
                    self.assertEqual(atlas['layout'][f'judge_{side}_4'][3], 48)
