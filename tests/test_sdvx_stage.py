"""Independent camera, VOX visuals and local per-version rendering."""
from pathlib import Path
import tempfile
import unittest

from iidxviewer.chart_preview import vox_timeline
from iidxviewer.sdvx_camera import camera_path
from iidxviewer.sdvx_chart import Chart
from iidxviewer.sdvx_stage import Stage, stage_catalog
from tests.test_sdvx import VOX


def at(points, t, index=1):
    a = points[0]
    for b in points[1:]:
        if b[0] > t:
            return a[index] + (b[index]-a[index])*(t-a[0])/(b[0]-a[0])
        a = b
    return a[index]


class CameraTests(unittest.TestCase):
    def test_lasers_tilt_in_opposite_directions_and_return_to_level(self):
        for side, x in [(0, .75), (1, .25)]:
            points = camera_path(Chart(VOX), [(.5, 1, side, x, x)], 3)
            self.assertEqual(at(points, .4), 0)
            self.assertAlmostEqual(at(points, .85), 7.5 if side == 0 else -7.5)
            self.assertEqual(at(points, 2.8), 0)
            self.assertLess(len(points), 20)
            held = Chart(VOX + "#TILT MODE INFO\n001,01,00 2\n002,01,00 0\n#END\n")
            points = camera_path(held, [(.5, 1, side, x, x)], 3)
            self.assertAlmostEqual(abs(at(points, 1.9)), 7.5 * 2.375)
            self.assertAlmostEqual(at(points, 2.8), 0)

    def test_manual_tilt_zoom_and_locked_spin_do_not_modify_audio_time(self):
        chart = Chart(VOX + """#SPCONTROLER
001,01,00 Tilt 2 96 .5 .5 1
001,01,00 CAM_RotX 2 48 0 .5
001,01,00 CAM_Radi 2 96 0 1
001,01,00 CAM_Radi 2 96 nan nan
#END
#LOCKED_SPCONTROLER
003,01,00 BIL_RotZ 2 24 d0 d360
#END
""")
        result = vox_timeline(chart)
        self.assertEqual(result['clock'], vox_timeline(Chart(VOX))['clock'])
        points = result['camera']
        self.assertAlmostEqual(at(points, .75), -11.875)
        self.assertAlmostEqual(at(points, .5, 2), .38)
        self.assertAlmostEqual(at(points, .5, 3), .925)
        self.assertAlmostEqual(at(points, 3.50), 180, places=3)
        self.assertAlmostEqual(at(points, 4.0), 360)

    def test_effects_belong_to_one_difficulty(self):
        original = vox_timeline(Chart(VOX))
        alternate = vox_timeline(Chart(VOX + """#SPCONTROLER
001,01,00 BAROFF 0 0 ON
001,02,00 BAR 0 0
001,02,00 SpecialN 0 0 LANECOL x80202020
001,02,00 SpecialN 0 0 EXBG EX2_IN i1
001,02,00 LaneY 0 48 0 128
001,02,00 HudY 0 48 0 400
001,02,00 Morphing2 0 48 0 1
001,02,00 SpecialN 0 0 LANECLEARCOL xBADC0FFEE
002,01,00 BAROFF 0 0 OFF
002,01,00 SpecialN 0 0 LIVE2D LIVE2D_ON i0
bad SpecialN 0 0 EXBG EX3_OUT
#END
"""))
        self.assertEqual(original['clock'], alternate['clock'])
        self.assertEqual(original['notes'], alternate['notes'])
        self.assertEqual(original['bars'], alternate['bars'])
        self.assertNotIn('cues', original)
        self.assertNotIn('visuals', original)
        self.assertNotIn(0, alternate['effect_bars'])
        self.assertIn(.5, alternate['effect_bars'])
        self.assertIn(2, alternate['effect_bars'])
        self.assertEqual(alternate['visuals'][-1], (1, .125, .5, .25, 0x80202020, 0))
        self.assertEqual([row['name'] for row in alternate['cues']], ['EXBG', 'LIVE2D'])


class StageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        data = Path(tmp.name)/'first'/'data'
        self.audio = data/'music'/'0001_demo'/'0001_demo.wav'
        self.audio.parent.mkdir(parents=True)
        self.audio.touch()
        self.chart = self.audio.with_name('0001_demo_3e.vox')
        self.chart.write_text(VOX + "#SPCONTROLER\n001,02,00 SpecialN 0 0 NEMSYS i1 i0\n#END\n")
        (data/'others').mkdir()
        (data/'others/music_db.xml').write_text(
            '<mdb><music id="1"><info><bg_no>2</bg_no><ascii>demo</ascii></info></music></mdb>')
        (data/'others/custom_nemsys.xml').write_text(
            '<root><default_id>7</default_id><info><id>7</id><texture_name>ocean.png</texture_name></info></root>')
        self.folder = data/'graphics'
        for name in ('game_bg/gmbg_0103_space.ifs', 'game_bg/gmbg_diver_tex.ifs',
                     'live2d/actor/actor.model3.json', 'game_nemsys/ocean.png',
                     'game_nemsys/nemsys_0001.png', 'game_nemsys/nemsys_0000.png'):
            path = self.folder/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()
        other = Path(tmp.name)/'second/data/graphics/game_nemsys'
        other.mkdir(parents=True)
        (other/'different_version.png').touch()

    def test_installed_interfaces_follow_the_song_and_only_inherit_older_assets(self):
        from iidxviewer.sdvx_skin import skin_catalog, skin_files
        for item in ('ver04/game_lane_.ifs', 'ver05/game_nemsys01.ifs', 'ver05/lane_00.ifs',
                     'ver05/game_effect_geo_ver05.ifs', 'ver06/game_effect.ifs',
                     'ver06/game_notes.ifs', 'ver06/game_hud.ifs', 'ver07/game_hud.ifs',
                     'ver09/game_hud_fake.ifs', 'ver10/unrelated.ifs'):
            p = self.folder/item
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(b'archive')
        choices = stage_catalog(self.audio, self.chart)['themes']
        self.assertEqual([c['id'] for c in choices], [7, 6, 5, 4])
        self.assertTrue(choices[-1]['lane_only'])
        self.assertTrue(choices[0]['has_controller'])
        files = skin_files(self.audio)
        self.assertEqual(files['game_hud'].parent.name, 'ver07')
        self.assertEqual(files['game_notes'].parent.name, 'ver06')
        self.assertEqual(files['game_nemsys'].name, 'game_nemsys01.ifs')
        self.assertEqual(skin_files(self.audio, 100), files)
        self.assertNotIn('game_notes', skin_files(self.audio, 5))
        self.assertIn('game_effect_geo', skin_files(self.audio, 5))
        self.assertNotIn('game_effect_geo', files)
        (self.folder/'ver07/game_hud.ifs').write_bytes(b'a newer archive')
        refreshed = skin_catalog(self.audio)
        self.assertNotEqual(choices[0]['key'], refreshed[0]['key'])
        self.assertEqual(choices[1:], refreshed[1:])

    def test_cursor_light_retains_premultiplied_color_without_black_matte(self):
        from PySide6.QtGui import QImage
        from iidxviewer.sdvx_skin import _light_alpha
        image = QImage(3, 1, QImage.Format.Format_ARGB32_Premultiplied)
        for i, color in enumerate((0xff000000, 0xff803c60, 0xff02fc20)):
            image.setPixel(i, 0, color)
        _light_alpha(image)
        self.assertEqual([image.pixel(i, 0) for i in range(3)], [0, 0x80803c60, 0xfc02fc20])

    def test_laser_corner_keeps_both_open_edges_and_mirrors_cleanly(self):
        from PySide6.QtGui import QImage
        from iidxviewer.sdvx_skin import _corners
        image = QImage(30, 2, QImage.Format.Format_RGBA8888)
        for i in range(30):
            image.setPixel(i, 1, 0xff223300+i)
        images = {}
        _corners(image, 'turn', lambda name, art: images.update({name:art.copy()}))
        for step in (0, 1, 3, 4, 16, 22):
            left, right = (images[f'turn_{side}_{step}'] for side in 'LR')
            w = right.width()
            for x in range(30):
                # The input exits at the top right and enters at bottom left.
                self.assertEqual(right.pixel(x,29),image.pixel(x,1))
                self.assertEqual(right.pixel(w-30+x,0),image.pixel(x,1))
                self.assertEqual(left.pixel(w-1-x,29),right.pixel(x,29))

    def test_lane_preserves_source_and_projects_smoothly(self):
        from PySide6.QtGui import QImage
        from iidxviewer.sdvx_skin import _project_lane
        image = QImage(200, 400, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0xffabcdef)
        lane = _project_lane(image)
        self.assertEqual(image.pixel(5, 1), 0xffabcdef)
        self.assertEqual(lane.pixel(5, 1), 0)
        self.assertEqual(lane.pixel(100, 1), 0xffabcdef)
        self.assertEqual(lane.pixel(5, 398), 0xffabcdef)

    def test_catalog_stays_in_version_and_uses_version_default(self):
        data = stage_catalog(self.audio, self.chart)
        self.assertEqual(data['background'], 'gmbg_0103_space')
        self.assertEqual(data['models'], ['actor/actor.model3.json'])
        self.assertEqual(data['backgrounds'], ['gmbg_0103_space'])
        self.assertEqual(data['default_deck'], 'ocean')
        self.assertEqual(data['decks'], ['nemsys_0000', 'nemsys_0001', 'ocean'])
        self.assertIsNone(stage_catalog(self.audio.parent.parent.parent/'song.wav', self.chart))

    def test_per_chart_controller_events_use_only_indexed_skins(self):
        data = stage_catalog(self.audio, self.chart)
        self.assertEqual(data['deck_events'], [dict(time=.5, name='nemsys_0001')])
        self.assertEqual(Path(data['deck_dir']), self.folder/'game_nemsys')
        other = self.chart.with_name('0001_demo_5m.vox')
        other.write_text(VOX + "#SPCONTROLER\n001,01,00 SpecialN 0 0 NEMSYS i99 i0\n#END\n")
        self.assertEqual(stage_catalog(self.audio, other)['deck_events'], [])
        # The scene worker must not load any controller PNG or require it to
        # be present while the user changes controllers in the native view.
        stage = Stage(dict(audio=self.audio, chart=self.chart, width=180))
        self.addCleanup(stage.close)
        self.assertTrue(stage.info()['still'])
        self.assertEqual(stage.render(1).pixel(90, 300), 0)
        self.assertIsNone(stage.render(1))
