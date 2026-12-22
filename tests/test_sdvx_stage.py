"""Independent camera, VOX visuals and local per-version rendering."""
import os
from pathlib import Path
import tempfile
import unittest

from iidxviewer.chart_preview import vox_timeline
from iidxviewer.sdvx_camera import camera_path
from iidxviewer.sdvx_chart import Chart, read_chart
from iidxviewer.sdvx_stage import Stage, stage_catalog
from tests.test_sdvx import VOX


def at(points, t, index=1):
    a = points[0]
    for b in points[1:]:
        if b[0] > t:
            return a[index] + (b[index]-a[index])*(t-a[0])/(b[0]-a[0])
        a = b
    return a[index]


class ActorLayoutTests(unittest.TestCase):
    def test_static_stage_still_advances_and_redraws_mask_changes(self):
        from unittest.mock import Mock
        from types import SimpleNamespace
        from iidxviewer.scene import Draw
        from iidxviewer.sdvx_stage import _Clip
        clip = _Clip.__new__(_Clip)
        clip.animation = SimpleNamespace(name='bg_all')
        renderer = clip.drawing = Mock()
        scene = renderer.scene
        scene.playback = None
        scene.masks = {}
        scene.draws.return_value = [Draw('sky',(),masks=(1,))]
        clip.last_frame = clip.image = None
        clip.render(0,(10,20))
        clip.render(1,(10,20))
        self.assertEqual((scene.draws.call_count,renderer.render.call_count),(2,1))
        scene.masks = {1:[Draw('door',())]}
        clip.render(2,(10,20))
        clip.render(2,(20,40))
        self.assertEqual(renderer.render.call_count,3)
        scene.draws.return_value = []
        clip.render(3,(20,40))
        self.assertEqual(renderer.render.call_count,4)

    def test_framing_ignores_invisible_mesh_and_resets_motion(self):
        import numpy as np
        from types import SimpleNamespace
        from iidxviewer.sdvx_stage import _rest_span
        # A hidden effect at either edge of a model canvas must not shrink its body.
        body = np.column_stack((np.zeros(101),np.linspace(.2,.8,101)))
        core = SimpleNamespace(positions=[body,body+4,body-4,body+8], visible=[1,0,1,1],
                               dynamic=[1,1,1,0], opacity=[1,1,.12,1], canvas=(100,100),
                               origin=(0,0),ppu=100)
        doc = SimpleNamespace(core=core,motion_state=object(),evaluate=lambda motion,time: None)
        actor = SimpleNamespace(package=SimpleNamespace(archive=doc),idle=SimpleNamespace(group='Idle_01'))
        np.testing.assert_allclose(_rest_span(actor),(.212,.788))
        self.assertIsNone(doc.motion_state)
        actor.idle.group = 'Entry'
        self.assertIsNone(_rest_span(actor))

    def test_framing_shares_scale_for_synchronized_actors(self):
        from iidxviewer.sdvx_stage import _actor_framing
        height,center = _actor_framing(1,[(.15,.68),(.31,.80)])
        self.assertAlmostEqual(center+height*(.15-.5),.175)
        self.assertAlmostEqual(center+height*(.80-.5),.61)
        self.assertEqual((height,center),_actor_framing(1,[(.15,.80)]))
        self.assertEqual(_actor_framing(.75,[]),(.69,.419))


class CameraTests(unittest.TestCase):
    def test_realize_maps_endpoints_before_interpolation(self):
        from iidxviewer.sdvx_camera import _controls
        chart = Chart(VOX + """#SPCONTROLER
001,01,00 Realize 3 0 10.12 60.12 220.12 0
001,01,00 Realize 4 0 0.55 0.72 1.57 0
001,01,00 CAM_Radi 2 48 0.25 -0.25 0 0
001,01,00 CAM_RotX 2 48 0 1 0 0
001,02,00 CAM_Radi 2 48 -0.25 -0.25 0 0
001,02,00 CAM_RotX 2 48 1 1 0 0
001,03,00 CAM_RotX 2 3 1 0 0 0
001,03,00 CAM_Radi 2 3 -0.25 0 0 0
#END
""")
        _, curves = _controls(chart)
        self.assertAlmostEqual(curves['CAM_Radi'][0][2],89.8075)
        self.assertAlmostEqual(curves['CAM_Radi'][0][3],37.3075)
        self.assertAlmostEqual(curves['CAM_RotX'][0][3],1.57)
        path = camera_path(chart, [], 2)
        self.assertAlmostEqual(at(path,.25,4),61.6197/(63.5575+1.4997),delta=.0003)
        self.assertGreater(at(path,.75,3),.995)
        self.assertGreater(.8*at(path,.75,4),1)
        self.assertGreater(.35*at(path,.75,5),1)
        self.assertLess(at(path,.75,6),.25)
        self.assertEqual(tuple(at(path,1.04,i) for i in range(3,7)),(.097928,1,1,1))

    def test_final_zoom_continues_with_result_without_delaying_score(self):
        # The radius key starts at END POSITION and runs four seconds.
        chart = Chart(VOX + """#SPCONTROLER
004,01,00 CAM_Radi 2 192 f40 f80
#END
""")
        preview = vox_timeline(chart)
        original = vox_timeline(Chart(VOX))
        for key in ('play_end','chain','clock','tail_bars'):
            self.assertEqual(preview[key],original[key])
        for elapsed in (0,1.5,2.5,4,8):
            width = at(preview['camera'],chart.end+elapsed,4)
            self.assertAlmostEqual(width,61.6197/(min(80,40+10*elapsed)+1.4997),delta=.0003)

    def test_disabled_vox_rows_do_not_end_a_control_section(self):
        chart = Chart(VOX + """#SPCONTROLER
001,01,00 Realize 4 0 .55 .72 1.57 0
#334,01,00 HudY 2 2 -800 0 0 0
#334,01,00 SpecialN 0 0 SIDE 1 0 0
001,01,00 CAM_RotX 2 48 0 1 0 0
# 001,01,00 CAM_RotX 2 48 0 -1 0 0
001,02,00 CAM_RotX 2 48 1 1 0 0
#OTHER
001,02,00 CAM_RotX 2 48 0 .2 0 0
#END
""")
        self.assertEqual(len(chart.camera_rows), 3)
        self.assertFalse(chart.effect_rows)
        self.assertGreater(at(camera_path(chart, [], 2), .75, 3), .995)

    @unittest.skipUnless(os.environ.get('SDVX_GAME_ROOT'),'optional local SDVX archives')
    def test_666_both_cuts_across_difficulties(self):
        music = Path(os.environ['SDVX_GAME_ROOT'])/'data/music'
        charts = {p.stem[-2:]:p for p in music.glob('1580*666*/*.vox')}
        if not charts:
            self.skipTest('666 unavailable')
        for difficulty in sorted(charts):
            with self.subTest(difficulty=difficulty):
                data = vox_timeline(read_chart(charts[difficulty]))
                first = next(cue['time'] for cue in data['cues']
                             if cue['name']=='EXBG' and cue['value']=='EX3_IN')
                camera = data['camera']
                for time in (first-.15, first, first+.4):
                    self.assertGreater(at(camera,time,3),.995)
                    self.assertGreater(at(camera,time,5),2.8)
                    self.assertLess(at(camera,time,6),.25)
                self.assertAlmostEqual(at(camera,first+1,3),.097928)
                self.assertAlmostEqual(at(camera,first+1,5),1)
                self.assertAlmostEqual(at(data['visuals'],86,3),.2)
                self.assertAlmostEqual(at(data['visuals'],117,3),0)

    @unittest.skipUnless(os.environ.get('SDVX_GAME_ROOT'),'optional local SDVX archives')
    def test_saihate_final_camera_uses_the_selected_chart(self):
        music = Path(os.environ['SDVX_GAME_ROOT'])/'data/music'
        charts = {p.stem[-2:]:p for p in music.glob('2406*saihate*/*.vox')}
        if not {'3e','5m'} <= charts.keys():
            self.skipTest('Saihate EXH and MXM unavailable')
        for difficulty in ('3e','5m'):
            with self.subTest(difficulty=difficulty):
                chart = read_chart(charts[difficulty])
                camera = vox_timeline(chart)['camera']
                final = chart.seconds(chart.tick('111,03,00'))
                stop = chart.seconds(chart.tick('111,03,12'))
                if difficulty == '3e':
                    self.assertAlmostEqual(at(camera,final,5),1.,places=4)
                    self.assertGreater(at(camera,stop,4),1.45)
                    self.assertTrue(.8 < at(camera,stop,5) < .9)
                else:
                    # The far end descends throughout the last two beats.
                    for t, height in ((119.016,.373),(119.216,.407),(119.416,.433)):
                        horizon = .7031 - .3517*at(camera,t,5)
                        self.assertAlmostEqual(horizon,height,delta=.012)
                    self.assertLess(at(camera,stop,4),.6)
                    self.assertAlmostEqual(at(camera,stop,5),0.,places=4)

    def test_camera_ranges_are_local_and_typed_keys_bypass_them(self):
        from iidxviewer.sdvx_camera import _controls
        chart = Chart(VOX + """#SPCONTROLER
001,01,00 Realize 3 0 20 60 210 0
001,01,00 CAM_Radi 2 48 -1 1 0 0
001,02,00 Realize 3 0 40 60 120 0
001,02,00 Realize 3 0 nan 0 1 0
001,02,00 CAM_Radi 2 48 -1 1 0 0
001,03,00 CAM_Radi 2 48 f60 f90 0 0
001,03,00 CAM_RotX 2 48 d90 f0.72 0 0
#END
""")
        _, curves = _controls(chart)
        self.assertEqual([r[2:] for r in curves['CAM_Radi']],[(20,210),(40,120),(60,90)])
        self.assertAlmostEqual(curves['CAM_RotX'][0][2],1.57079633)
        self.assertAlmostEqual(curves['CAM_RotX'][0][3],.72)
        neutral = Chart(VOX + "#SPCONTROLER\n001,01,00 CAM_Radi 2 0 0 0\n#END\n")
        self.assertEqual(camera_path(neutral,[],1)[0][3:],(.097928,1,1,1))
        self.assertFalse(camera_path(Chart(VOX + "#SPCONTROLER\n001,01,00 Realize 3 0 20 60 210 0\n#END\n"),[],1))

    def test_lane_bounds_match_portrait_camera(self):
        import math
        from iidxviewer.sdvx_camera import _projection
        for pitch, radius, width_px, rise_px in (
                (.72,60.12,845,675), (.775248,110.12,466,693)):
            far, width, rise, travel = _projection(pitch,radius)
            self.assertEqual(travel,1)
            self.assertAlmostEqual(1080*.782268514*width, width_px, delta=1)
            self.assertAlmostEqual(1920*.35167574*rise, rise_px, delta=1)
            self.assertAlmostEqual(1080*.782268514*width*far, 61*853.43284/(radius+1.4997+755*math.cos(pitch)), delta=.01)

    def test_projected_notes_keep_depth_when_the_horizon_is_outside_the_view(self):
        import math
        from iidxviewer.sdvx_camera import _projection, _PLANE_LENGTH, _BASE_RISE
        for angle in (0, .72, 1.57, math.pi/2, 2.03, math.pi, 4.03, 8.03):
            for distance in (17, 60.12, 220.12):
                ratio,width,height,travel = _projection(angle,distance)
                self.assertTrue(0 < ratio <= 3.00001 and 0 < travel <= 1)
                self.assertTrue(abs(height) <= 3.00001 and width > 0)
                for fraction in (.1, .5, .9):
                    z = fraction*travel*_PLANE_LENGTH
                    depth = distance+1.4997+z*math.cos(angle)
                    y = height*fraction/(ratio+(1-ratio)*fraction)
                    self.assertAlmostEqual(y, z*math.sin(angle)/depth/_BASE_RISE)

    def test_interrupted_locked_rotation_inherits_the_sampled_angle(self):
        from iidxviewer.sdvx_camera import _controls
        chart = Chart(VOX + """#LOCKED_SPCONTROLER
001,01,00 BIL_RotZ 2 96 d0 d90
001,02,00 BIL_RotZ 1 48 d0 d180
#END
""")
        _, graphs = _controls(chart)
        first, second = graphs['BIL_RotZ']
        self.assertAlmostEqual(second[0],.5)
        self.assertAlmostEqual(first[3],90)
        self.assertAlmostEqual(second[2],45)

    def test_stage_camera_projects_the_depth_of_child_planes(self):
        from struct import pack
        from iidxviewer.afp import Timeline
        from iidxviewer.afp_projection import camera_at_start, model, project
        from iidxviewer.scene import IDENTITY
        camera = camera_at_start(Timeline([(0,1)],[(136,pack('<HHiiii',3,0,10800,19200,-30000,30000))]))
        self.assertEqual(camera,(540,960,-1500,1500))
        flat = ((0,0,0,0),(10,0,1,0),(10,10,1,1))
        self.assertEqual(project(flat,model(None,IDENTITY,{}),camera),flat)
        parent = model(None,IDENTITY,dict(position=(540,960),basis=(1,0,0, 0,0,1, 0,-1,0)))
        child = model(parent,IDENTITY,dict(z=-87))
        points = project(flat,child,camera)
        self.assertEqual(points[0],(540,1047,0,0))
        self.assertLess(points[-1][1],points[0][1])
        self.assertEqual(project(flat,model(None,IDENTITY,dict(z=-2000)),camera),())

    def test_mirrored_submovie_has_a_local_camera(self):
        from struct import pack
        from iidxviewer.afp import Timeline
        from iidxviewer.afp_projection import local_camera, model, project
        from iidxviewer.scene import IDENTITY
        clip = Timeline([(0,1)],[(136,pack('<HHiiii',3,0,10800,19200,-30000,30000))])
        plain = Timeline([(0,0)],[])
        cache = {}
        matrix = (-1,0,0,1,1180,36)
        lens = local_camera(clip,matrix,cache)
        self.assertEqual(lens,(640,996,-1500,1500))
        self.assertIsNone(local_camera(plain,matrix,cache))
        spec = dict(position=(140,620),basis=(-.7,0,-.87, -.11,1,.12, .9,.17,-.72),z=-94)
        triangle = ((0,0,0,0),(300,0,1,0),(0,120,0,1))
        direct = project(triangle,model(None,IDENTITY,spec),local_camera(clip,IDENTITY,cache))
        flipped = project(triangle,model(None,matrix,spec),lens)
        self.assertEqual(len(direct),len(flipped))
        self.assertLess(flipped[1][1],flipped[0][1])
        for (x,y,*uv),(mx,my,*muv) in zip(direct,flipped):
            self.assertAlmostEqual(mx,1180-x)
            self.assertAlmostEqual(my,y+36)
            self.assertEqual(uv,muv)

    def test_tilted_masks_follow_the_mesh_across_the_near_plane(self):
        from math import isfinite
        from iidxviewer.afp_projection import model, project, projected_mask
        from iidxviewer.scene import IDENTITY, clip_edges, mask_edges
        camera = 0,0,-100,100
        corners = ((0,0),(10,0),(10,10),(0,10))
        triangle = ((0,0,0,0),(10,0,1,0),(10,10,1,1))
        for z in (0,-105,-120):
            plane = model(None,IDENTITY,dict(basis=(1,0,1,0,1,0,0,0,1),z=z))
            polygon = projected_mask(corners,plane,camera)
            vertices = project(triangle,plane,camera)
            if z==-120:
                self.assertEqual((polygon,vertices),((),()))
                continue
            self.assertEqual(len(polygon),4)
            self.assertTrue(all(isfinite(k) for p in polygon for k in p))
            for corner in polygon[:3]:
                self.assertIn(corner,[v[:2] for v in vertices])
            self.assertAlmostEqual(polygon[1][0],1000/(110+z))
            self.assertAlmostEqual(polygon[2][1],1000/(110+z))
            self.assertTrue(clip_edges(vertices[:3],mask_edges(polygon)))

    def test_stage_gate_stays_open_on_jumps_and_rewinds(self):
        from types import SimpleNamespace
        from iidxviewer.sdvx_stage import _drive_hatch
        from iidxviewer.afp import Timeline
        def part(name,length,loop):
            child=SimpleNamespace(name=name,frame=0,total=length,children={},
                timeline=Timeline([],[],[(1,'in'),(3,'loop'),(8,'in1'),(loop,'loop1')]))
            child.load=lambda i:setattr(child,'frame',i)
            return child
        hatch=part('usr_hatch',70,21)
        gate=part('usr_gate',27,18)
        hatch.children[3]=gate
        player=SimpleNamespace(_seek_children=lambda c:None)
        for frame,expected in [(60,(21,18)),(2,(2,2)),(7,(3,3)),(16,(16,16)),(58,(21,18))]:
            _drive_hatch(player,hatch,frame)
            self.assertEqual((hatch.frame,gate.frame),expected)

    def test_lasers_tilt_in_opposite_directions_and_return_to_level(self):
        for side, x in [(0, .75), (1, .25)]:
            points = camera_path(Chart(VOX), [(.5, 1, side, x, x)], 3)
            self.assertEqual(at(points, .4), 0)
            # A three-quarter throw settles at 7.5 degrees after a small
            # rebound, with a slower return when the knob is released.
            self.assertLess(abs(at(points, .51)), .22)
            self.assertAlmostEqual(abs(at(points, .6)), 3.5, delta=.12)
            self.assertTrue(7.5 < abs(at(points, .72)) < 7.9)
            self.assertAlmostEqual(at(points, .95), 7.5 if side == 0 else -7.5,delta=.01)
            self.assertAlmostEqual(abs(at(points, 1.25)), 5.2, delta=.1)
            self.assertAlmostEqual(at(points, 2.8), 0, delta=.006)
            self.assertLess(len(points), 60)
            self.assertTrue(all(a[0] < b[0] for a,b in zip(points,points[1:])))
            held = Chart(VOX + "#TILT MODE INFO\n001,01,00 2\n002,01,00 0\n#END\n")
            points = camera_path(held, [(.5, 1, side, x, x)], 3)
            self.assertAlmostEqual(abs(at(points, 1.9)), 7.5 * 2.375)
            self.assertAlmostEqual(at(points, 2.8), 0, delta=.006)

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
        self.assertAlmostEqual(at(points, .75), -11.875, delta=.006)
        self.assertAlmostEqual(at(points, .5, 2), -11.875, delta=.006)
        self.assertGreater(at(points, .5, 3), .097928)
        self.assertLess(at(points, .5, 4), 1.)
        self.assertAlmostEqual(at(points, 3.50)-at(points, 3.50, 2), 180, places=3)
        self.assertAlmostEqual(at(points, 4.0)-at(points, 4.0, 2), 360)
        self.assertAlmostEqual(at(points, 3.50, 2), 0, delta=.006)

    def test_camera_radius_jump_keeps_the_previous_view_until_the_written_key(self):
        chart = Chart(VOX + """#SPCONTROLER
001,02,00 CAM_Radi 2 0 0 2
001,03,00 CAM_RotX 2 0 0 1
#END
""")
        points = camera_path(chart, [], 2)
        self.assertEqual(at(points, .49, 4), 1.)
        self.assertLess(at(points, .50, 4), .85)
        self.assertEqual(at(points, .98, 4), at(points, 1., 4))
        self.assertGreater(at(points, 1., 5), at(points, .98, 5))
        self.assertEqual(at(points, 1.95, 5), at(points, 1., 5))

    def test_repeated_curve_samples_do_not_restart_a_turn(self):
        chart = Chart(VOX + """#TRACK1
001,01,00 0.00 1 0 0
001,01,00 0.25 0 3 0
001,01,03 0.26 0 3 0
001,01,06 0.27 0 3 0
001,02,00 0.75 0 3 0
001,02,00 0.50 2 0 0
001,03,00 0.25 1 3 0
001,04,00 0.75 2 0 0
#END
""")
        self.assertEqual(vox_timeline(chart)['spins'],
                         [(0,1.5,6,1), (.5,1.5,6,-1), (1,1.5,6,1)])

    def test_signed_lane_split_crosses_and_restores_without_changing_beats(self):
        split = vox_timeline(Chart(VOX + """#SPCONTROLER
001,01,00 Morphing2 1 0 0 0
001,02,00 Morphing2 2 24 0 .8
001,02,24 Morphing2 2 24 .8 0
001,03,00 Morphing2 2 48 0 -2.82
001,04,00 Morphing2 2 48 -2.82 0
#END
"""))
        self.assertEqual([round(key[3], 4) for key in split['visuals']],
                         [0, 0, .2, 0, -.705, 0])
        original = vox_timeline(Chart(VOX))
        for key in ('clock','bars','notes','lasers','chain'):
            self.assertEqual(split[key],original[key])

    def test_locked_turn_retains_follow_and_a_reset_does_not_spin_backwards(self):
        chart = Chart(VOX + """#LOCKED_SPCONTROLER
001,01,00 BIL_RotZ 2 48 d0 d360
001,02,00 BIL_RotZ 2 48 d0 d0
#END
""")
        points = camera_path(chart,[(0,1,0,.5,.5)],1.5)
        self.assertAlmostEqual(at(points,.25,2),5,delta=.02)
        self.assertAlmostEqual(at(points,.25)-at(points,.25,2),180,places=3)
        for time in (.5,.75):
            self.assertAlmostEqual(at(points,time)-at(points,time,2),360,places=3)

    def test_usagi_pilica_exit_fades_after_final_note_only(self):
        cues = """#LOCKED_SPCONTROLER
001,01,00 SpecialN 0 0 LIVE2D LIVE2D_V2026_USAGI_OUT_FRONT i0 0
001,01,00 SpecialN 0 0 LIVE2D LIVE2D_V2026_PILICA_OUT i1 0
001,01,00 SpecialN 0 0 LIVE2D LIVE2D_V2026_USAGI_OUT_BACK i2 0
#END
"""
        for camera in ('','#SPCONTROLER\n001,01,00 CAM_RotX 2 12 0 -1\n#END\n'):
            original = vox_timeline(Chart(VOX+camera))
            data = vox_timeline(Chart(VOX+camera+cues))
            start,end,hold,_ = data['blackouts'][0]
            self.assertEqual(start,original['play_end'])
            self.assertGreater(end,start)
            self.assertGreater(hold,start+60)
            for key in ('chain','clock','bars','notes','camera'):
                self.assertEqual(original[key],data[key])
            self.assertNotIn('blackouts',vox_timeline(Chart(VOX+camera+cues.replace('PILICA_OUT','PILICA_LAST'))))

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


@unittest.skipUnless(os.environ.get('SDVX_GAME_ROOT'),'optional local SDVX archives')
class BackgroundPlaybackTests(unittest.TestCase):
    def stage_for(self,number,background):
        data = Path(os.environ['SDVX_GAME_ROOT'])/'data'
        chart = next((data/'music').glob(f'{number}_*/*_3e.vox'),None)
        if not chart or not (data/'graphics/game_bg'/f'{background}.ifs').is_file():
            self.skipTest(f'{number} or {background} unavailable')
        audio = chart.with_name(chart.stem[:-3]+'.s3v')
        stage = Stage(dict(audio=audio,chart=chart,width=180,background=background,
                           visuals=True,renderer='cpu'))
        self.addCleanup(stage.close)
        return stage

    @staticmethod
    def child(parent,name):
        return next(c for c in parent.children.values() if c.name==name)

    def test_mixxion_continuous_loop_matches_direct_seek(self):
        from PySide6.QtCore import QRect
        stage = self.stage_for(1767,'gmbg_diver_mixx')
        def top(tick):
            return stage.bg._frame(QRect(0,0,180,320),'bg_top',tick/60,'in2')
        top(99)
        player = stage.bg.clips['bg_top'].drawing.scene.playback
        root = player.root
        across = top(100).copy()
        self.assertIs(player.root,root)
        self.assertEqual(root.frame,290)
        top(55)
        self.assertIsNot(player.root,root)
        self.assertEqual(top(100),across)

    def test_saihate_final_sky_keeps_both_clear_tracks_after_seek(self):
        stage = self.stage_for(2406,'gmbg_vn26_game')
        def tracks(t):
            stage.render(t)
            root = stage.bg.clips['bg_clea_all'].drawing.scene.playback.root
            return tuple(self.child(root,key).frame for key in ('usr_clea','usr_clea2'))
        late = tracks(119.61)
        self.assertTrue(all(f >= 360 for f in late))
        self.assertNotEqual(tracks(120.18),late)
        self.assertTrue(all(f < 300 for f in tracks(87)))
        self.assertEqual(tracks(119.61),late)

    def test_eclipse_stops_until_the_next_cue_and_controls_each_sprite(self):
        stage = self.stage_for(2161,'gmbg_bpls3_dream')
        def sample(t):
            stage.render(t)
            root = stage.bg.clips['bg_all'].drawing.scene.playback.root
            moon = self.child(root,'moon_usr')
            pilot = self.child(root,'riot_usr')
            body = self.child(pilot,'body_usr')
            wing = self.child(pilot,'wing_usr')
            blade = self.child(wing,'blade_usr')
            return root.frame,moon.frame,body.frame,wing.frame,blade.frame
        self.assertEqual(sample(10.2),(60,60,60,60,10))
        self.assertEqual(sample(59.04),(1162,1162,60,60,10))
        self.assertEqual(sample(71.4),(1793,2053,1793,1793,10))
        self.assertIn(sample(96)[-1],range(120,132))
        self.assertEqual(sample(59.04),(1162,1162,60,60,10))
        self.assertEqual(sample(71.4),(1793,2053,1793,1793,10))

    def test_suddendeath_monitor_commands_survive_parent_loops_and_seek(self):
        stage = self.stage_for(1938,'gmbg_bpl_grace')
        saved = {}
        for t in (0,.25,4.5,13.15,13.24,15.5,17.24,4.5,15.5):
            image = stage.render(t)
            root = stage.bg.clips['bg_all'].drawing.scene.playback.root
            stadium = self.child(root,'bg_bpl_usr')
            inset = self.child(stadium,'monitor_usr')
            if t==.25:
                self.assertEqual(stadium.frame,78)
            if 13.22 <= t < 17.22:
                self.assertEqual(inset.frame,120+int((t-13.220338983)*120))
            else:
                self.assertLess(inset.frame,40)
            if t in saved:
                self.assertEqual(image,saved[t])
            saved[t] = image.copy()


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
            '<root><default_id>7</default_id><info><id>7</id><texture_name>ocean.png</texture_name><name>Ocean</name></info></root>')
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
                     'ver05/game_effect_geo_ver05.ifs', 'ver06/game_effect.ifs', 'ver06/game_effect_hg.ifs',
                     'ver06/game_notes.ifs', 'ver06/game_hud.ifs', 'ver07/game_hud.ifs',
                     'ver09/game_hud_fake.ifs', 'ver10/unrelated.ifs'):
            p = self.folder/item
            p.parent.mkdir(exist_ok=True)
            p.write_bytes(b'archive')
        choices = stage_catalog(self.audio, self.chart)['themes']
        self.assertEqual([c['id'] for c in choices], [7, 6, 5, 4])
        self.assertTrue(choices[-1]['lane_only'])
        self.assertTrue(choices[0]['has_controller'])
        self.assertTrue(choices[0]['turn_key'])
        self.assertEqual(choices[0]['turn_key'],choices[1]['turn_key'])
        self.assertFalse(choices[2]['turn_key'])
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

    def test_laser_corner_keeps_original_texture_color_and_alpha(self):
        from PySide6.QtGui import QImage, QColor
        from iidxviewer.sdvx_skin import _corners
        for tint in ('#04cccc','#f404ac','#18ae18','#dacd18'):
            image=QImage(30,2,QImage.Format.Format_RGBA8888)
            image.fill(QColor(tint))
            image.setPixelColor(0,1,QColor(255,255,255,32))
            tiles={}
            _corners(image,'join_lp',lambda k,v:tiles.update({k:v.copy()}))
            for step in (16,35):
                tile=tiles[f'join_lp_R_{step}']
                self.assertEqual(tile.pixelColor(tile.width()//2,tile.height()//2),image.pixelColor(15,1))
            self.assertEqual(image.pixelColor(0,1).alpha(),32)
            self.assertEqual(image.pixelColor(15,1).name(),tint)

    def test_ribbon_and_holds_sample_the_middle_of_the_repeat_texture(self):
        from PySide6.QtGui import QImage
        from iidxviewer.sdvx_skin import _strip
        for w,h in ((120,24),(24,120),(136,50),(270,60)):
            source = QImage(w,h,QImage.Format.Format_ARGB32)
            for y in range(h):
                for x in range(w):
                    source.setPixel(x,y,0xff000000+x+y*w)
            end = .6 if min(w,h)==24 else .8
            strip = _strip(source,end)
            start = round(min(w,h)*.4)
            length = round(min(w,h)*end)-start
            self.assertEqual((strip.width(),strip.height()),(w,length) if w>h else (length,h))
            self.assertEqual(strip.pixel(0,0),source.pixel(0,start) if w>h else source.pixel(start,0))

    def test_laser_corner_keeps_open_edges_for_normal_and_wide_turns(self):
        from PySide6.QtGui import QImage
        from iidxviewer.sdvx_skin import _corners
        image = QImage(30, 2, QImage.Format.Format_RGBA8888)
        for i in range(30):
            image.setPixel(i, 1, 0xff223300+i)
        images = {}
        _corners(image, 'turn', lambda name, art: images.update({name:art.copy()}))
        self.assertEqual(len(images),36)
        for step in (0, 1, 3, 4, 16, 22, 26, 31, 35):
            right = images[f'turn_R_{step}']
            w = right.width()
            for x in range(30):
                # The input exits at the top right and enters at bottom left.
                self.assertEqual(right.pixel(x,29),image.pixel(x,1))
                self.assertEqual(right.pixel(w-30+x,0),image.pixel(x,1))

    def test_parallel_fx_holds_have_a_continuous_inner_edge(self):
        from PySide6.QtGui import QImage
        from iidxviewer.sdvx_skin import _project_lane
        image = QImage(272,768,QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0xffffad43)
        edge = _project_lane(image,origin=0)
        # Both FX strips use this vertical edge, one mirrored. No repeated
        # transparent pixels may appear down the seam as perspective changes.
        for y in range(1,767):
            self.assertEqual(edge.pixel(0,y),0xffffad43)
        self.assertEqual(edge.pixel(250,1),0)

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
        self.assertEqual(data['deck_titles']['ocean'],'Ocean')
        self.assertIn('TYPE DECAL',data['deck_titles']['nemsys_0001'])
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
