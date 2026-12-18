"""SDVX post movies, capture geometry and repeatability after a seek."""
from contextlib import closing
import os
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest

import numpy as np
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtGui import QGuiApplication, QImage

from iidxviewer.afp import AP2, apply_placement
from iidxviewer.sdvx_chart import Chart
from iidxviewer.sdvx_post import Glass, PostEffects
from iidxviewer.sdvx_stage import Stage, _foreground_frame, _loop_exits
from tests.test_sdvx import VOX


def pixels(image):
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.width(), 4)


class PostMovieTests(unittest.TestCase):
    def test_dynamic_contours_keep_their_anchor_and_tangents(self):
        reader = AP2.__new__(AP2)
        reader.warnings = set()
        base = struct.pack('<IHHIIHH6h',0x80000000,1,60,24,1,0x8008,3,
                           0,-20,400,0,400,600) + bytes(8)
        initial = reader.placement(base)
        self.assertEqual(initial['contour'],((0,-1),(20,0),(20,30)))
        points = (0,0,0,0,40,-10, 400,0,-10,15,0,0, 400,600,0,0,0,0)
        update = struct.pack('<IHHIIHH18i',0x80000001,1,60,8,1,0x8019,3,*points)
        moved = apply_placement(initial,reader.placement(update),12)
        self.assertEqual(moved['contour'][0],(0,0,0,0,2,-.5))
        self.assertEqual(moved['contour'][1][2:4],(-.5,.75))
        self.assertFalse(reader.warnings)
        for invalid in (base[:-1],update[:-4],update+b'x',base[:16]+b'\x08\x80\xff\xff'+base[20:]):
            self.assertNotIn('contour',reader.placement(invalid))
        self.assertTrue(reader.warnings)

    def test_unconditional_loop_skips_invisible_cleanup_frames(self):
        labels = {'cut':1, 'cut_end':3, 'cut_loop':3}
        # Synthetic AP2 command with a local string pool.
        strings = ['cut_loop','aeplib','gotoAndPlay']
        script = struct.pack('<BB4H',255,1,3,0,1,2) + bytes(
            [67,4,8,0,12,55,2,8,1,14,67,1,8,2,50,13,0])
        frames = [(0,0)]*12
        for i in (4,5,6):
            frames[i] = (i-4,1)
        tags = [(122,script[:-8]), (122,script.replace(bytes([12]),bytes([13]))), (122,script)]
        timeline = SimpleNamespace(frames=frames,tags=tags,labels=[(v,k) for k,v in labels.items()])
        movie = SimpleNamespace(string=strings.__getitem__)
        exits = _loop_exits(SimpleNamespace(timeline=timeline,movie=movie))
        self.assertEqual(exits,{'cut_loop':6})
        def sample(i):
            return _foreground_frame(labels,'cut',i/60,60,len(frames),exits)
        self.assertEqual([sample(i) for i in range(11)],[1,2,3,4,5,3,4,5,3,4,5])
        self.assertEqual(sample(602),3)

    def test_last_break_is_opaque_even_over_a_transparent_stage(self):
        background = QImage(180,320,QImage.Format.Format_ARGB32_Premultiplied)
        background.fill(0)
        glass = Glass()
        glass.layers = [(True,((0,0),(1080,0),(1080,960),(540,780),(0,960)),(1,0,0,1,0,0),1)]
        output = glass.compose(background,0,0)
        self.assertEqual(output.pixel(90,90),0xff000000)
        self.assertEqual(output.pixel(90,145),0)
        self.assertEqual(output.pixel(12,145),0xff000000)
        self.assertEqual(output.pixel(167,145),0xff000000)
        self.assertEqual(background.pixel(90,90),0)

    def test_vox_noise_is_local_and_repeatable_after_seek(self):
        fx = PostEffects(Chart(VOX+"""#POSTEFFECT
002,01,00 2 0 SimpleNoise 0 0 WholeNoiseStrength 0 32768
002,02,00 2 200ms SimpleNoise 0 0 WholeNoiseStrength 32768 0
#END
"""))
        frame = QImage(180,320,QImage.Format.Format_ARGB32_Premultiplied)
        raw = np.frombuffer(frame.bits(),np.uint8).reshape(320,180,4)
        raw[...,0] = np.arange(180)
        raw[...,1] = np.arange(320)[:,None]%255
        raw[...,2:] = 255
        glass = Glass()
        glass.layers = [(False,((0,0),(540,0),(540,1920),(0,1920)),(1,0,0,1,0,0),1)]
        def result(t):
            overlay = fx.apply(frame.copy(),t,glass)
            return pixels(overlay).copy()
        noisy = result(2.12)
        self.assertGreater(np.count_nonzero(result(2.16) != noisy),20000)
        self.assertTrue(np.array_equal(result(2.12),noisy))
        self.assertTrue(np.array_equal(noisy[:,:90,1:],raw[:,:90,1:]))
        self.assertFalse(noisy[:,90:].any())
        self.assertTrue(np.array_equal(result(1.95),result(2.9)))

    def test_filter_preserves_premultiplied_channels_after_resize(self):
        fx = PostEffects(Chart(VOX+"""#POSTEFFECT
001,01,00 2 0 CrtMonitorEffect 0 0 Active 0 1
001,01,00 2 0 CrtMonitorEffect 0 0 ScanLineStrength 0 0.2
001,01,00 2 0 ChromaticAbberation 0 0 Strength 0 0.025
#END
"""))
        for width in (128,181):
            frame = QImage(width,96,QImage.Format.Format_ARGB32_Premultiplied)
            raw = np.frombuffer(frame.bits(),np.uint8).reshape(96,width,4)
            raw[:] = np.arange(width)[None,:,None]
            expected = raw[...,3].copy()
            self.assertIsNone(fx.apply(frame,1.5))
            filtered = pixels(frame)
            self.assertTrue(np.array_equal(filtered[...,3],expected))
            self.assertTrue(np.all(filtered[...,:3]<=expected[...,None]))
            self.assertLess(filtered[1,:,1].sum(),filtered[0,:,1].sum())

    @unittest.skipUnless(os.environ.get('SDVX_GAME_ROOT'),'optional local SDVX archives')
    def test_mixxion_full_stage_ending_and_effect_switch(self):
        data = Path(os.environ['SDVX_GAME_ROOT'])/'data'
        folder = data/'music/1767_mixxon_misoilepunch'
        audio = folder/(folder.name+'.s3v')
        chart = folder/(folder.name+'_5m.vox')
        if not all(p.is_file() for p in (audio,chart,data/'graphics/game_bg/gmbg_diver_mixx.ifs')):
            self.skipTest('MIXxION MXM unavailable')
        self.app = QGuiApplication.instance() or QGuiApplication([])
        request = dict(chart=str(chart),audio=str(audio),visuals=True,
                       background='gmbg_diver_mixx',width=180,renderer='cpu')
        with closing(Stage(request)) as stage:
            self.assertTrue(stage.bg,stage.warnings)
            self.assertLess(stage.bg.loop_exits['in2_loop'],len(stage.bg.roots['mixxion'].timeline.frames))
            stage.render(63.95)
            self.assertIsNotNone(stage.foreground)
            self.assertGreater(stage.post.value('noise',63.95),0)
            self.assertGreater(stage.bg.clips['mixxion'].image.whole,0)
            stage.render(67.4)
            self.assertIsNone(stage.foreground)
            for t in (115.94,117.60,118.23,119.28,121.36,117.65):
                stage.render(t)
                overlay = pixels(stage.foreground)
                self.assertTrue(np.all(overlay[108:129,82:98,3]==255),t)
                self.assertLess(overlay[192:211,82:98,3].mean(),110,t)
            stage.visuals = False
            stage.render(117.65)
            self.assertIsNone(stage.foreground)
            stage.visuals = True
            stage.render(117.65)
            self.assertTrue(np.all(pixels(stage.foreground)[108:129,82:98,3]==255))
