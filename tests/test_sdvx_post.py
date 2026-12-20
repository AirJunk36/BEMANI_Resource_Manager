"""SDVX post movies, capture geometry and repeatability after a seek."""
from contextlib import closing
import math
import os
from pathlib import Path
import struct
from types import SimpleNamespace
import unittest

import numpy as np
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PySide6.QtGui import QGuiApplication, QImage

from iidxviewer.afp import AP2, apply_placement
from iidxviewer.scene import clip_sprite
from iidxviewer.sdvx_chart import Chart
from iidxviewer.sdvx_post import Glass, PostEffects
from iidxviewer.sdvx_stage import Stage, _cue_frame, _foreground_frame, _loop_exits, _return_loops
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

    def test_glass_art_clips_the_texture_without_stretching_it(self):
        reader = AP2.__new__(AP2)
        reader.warnings = set()
        # L-shaped image mask with the lower-right quarter removed.
        data = struct.pack('<IHHIIHH12h4H',0x80000000,1,60,40,1,0x8008,6,
                           0,0,200,0,200,100,100,100,100,200,0,200,165,10,10,0)
        initial = reader.placement(data)
        self.assertEqual(initial['contour_texture'],165)
        vertices = ((0,0,0,0),(10,0,1,0),(0,10,0,1),(0,10,0,1),(10,0,1,0),(10,10,1,1))
        for outline in (initial['contour'],initial['contour'][::-1]):
            clipped = clip_sprite(vertices,outline)
            total = 0
            for x,y,u,v in clipped:
                self.assertAlmostEqual(10*u,x)
                self.assertAlmostEqual(10*v,y)
                self.assertTrue(x<=5 or y<=5)
            for a,b,c in zip(clipped[::3],clipped[1::3],clipped[2::3]):
                area = (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
                self.assertGreater(abs(area),0)
                total += abs(area)/2
            self.assertAlmostEqual(total,75)
        key = struct.pack('<IHHIIHH6h',0x80000001,1,60,8,1,0x8008,3,0,0,200,0,200,200)
        moved = apply_placement(initial,reader.placement(key),12)
        self.assertEqual(moved['contour_texture'],165)
        self.assertNotEqual(moved['contour'],initial['contour'])
        self.assertFalse(reader.warnings)
        self.assertNotIn('contour_texture',reader.placement(data[:-1]))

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

        # Only a real jump from out_end keeps the background behind the glass.
        for end in (4,5,6):
            marks = {'cut_loop':0,'cut_loop_end':2,'out':3,'out_end':end}
            loops = _return_loops(SimpleNamespace(timeline=timeline,movie=movie),marks)
            playback = [_cue_frame(marks,'out',i/60,60,12,loops) for i in range(8)]
            if end==6:
                self.assertEqual(playback,[3,4,5,0,1,0,1,0])
            else:
                self.assertIsNone(playback[3])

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
            background = frame.copy()
            overlay = fx.apply(background,t,glass)
            self.assertTrue(np.array_equal(pixels(background),raw))
            return pixels(overlay).copy()
        noisy = result(2.12)
        self.assertGreater(np.count_nonzero(result(2.16) != noisy),20000)
        self.assertTrue(np.array_equal(result(2.12),noisy))
        self.assertTrue(np.array_equal(noisy[:,:90,1:],raw[:,:90,1:]))
        self.assertFalse(noisy[:,90:].any())
        self.assertTrue(np.array_equal(result(1.95),result(2.9)))
        # The first full-screen burst still affects the background. Later
        # captures can reveal a sharp area above the highway at the same gain.
        glass.whole = 1
        background = frame.copy()
        fx.apply(background,2.12,glass)
        self.assertFalse(np.array_equal(pixels(background),raw))
        glass.whole = 0
        glass.layers[0] = (True,*glass.layers[0][1:])
        self.assertTrue(np.array_equal(result(2.12)[:,:90],raw[:,:90]))

    def test_clipped_bullet_holes_match_full_height_capture(self):
        frame = QImage(181,321,QImage.Format.Format_ARGB32_Premultiplied)
        raw = np.frombuffer(frame.bits(),np.uint32).reshape(321,181)
        raw[:] = np.arange(raw.size,dtype=np.uint32).reshape(raw.shape) | 0xff000000
        glass = Glass()
        glass.layers = [(False,((0,0),(620,30),(450,462),(0,411)),(1,0,0,1,0,0),1),
                        (False,((720,90),(1100,0),(1040,954),(812,680)),(1,0,0,1,0,0),.7)]
        for t in (95.25,98.75,116.33):
            glass.whole = 0.
            holes = glass.compose(frame.copy(),t,32768)
            glass.whole = 1.
            full = glass.compose(frame.copy(),t,32768)
            self.assertTrue(np.array_equal(pixels(holes),pixels(full)))
            self.assertTrue(pixels(holes)[120,:,3].any())
            self.assertFalse(pixels(holes)[162:,:,3].any())

    def test_shake_and_chroma_sample_original_pixels_at_clamped_coordinates(self):
        fx = PostEffects(Chart(VOX+"""#POSTEFFECT
001,01,00 2 0 RandomShake 0 0 none 0 33
001,01,00 2 0 ChromaticAbberation 0 0 Strength 0 0.025
#END
"""))
        w,h = 181,97
        frame = QImage(w,h,QImage.Format.Format_ARGB32_Premultiplied)
        raw = np.frombuffer(frame.bits(),np.uint8).reshape(h,w,4)
        raw[:] = np.random.default_rng(31).integers(256,size=raw.shape,dtype=np.uint8)
        np.minimum(raw[...,:3],raw[...,3:],out=raw[...,:3])
        x,y = np.arange(w),np.arange(h)[:,None]
        spread = np.rint((x-(w-1)/2)*.025).astype(int)
        for tick in (0,1,2,5,9):
            angle = tick*2.39996323
            xx = x+round(math.sin(angle)*33*w/1080)
            yy = (y+round(math.cos(angle*1.73)*33*w/1080)).clip(0,h-1)
            expected = raw[yy,xx.clip(0,w-1)]
            for channel,source in ((0,xx-spread),(2,xx+spread)):
                expected[...,channel] = np.minimum(raw[yy,source.clip(0,w-1),channel],expected[...,3])
            sample = frame.copy()
            fx.apply(sample,tick/60)
            self.assertTrue(np.array_equal(pixels(sample),expected),tick)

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
            self.assertIn('out',stage.bg.returns['bg_top'])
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
                if t>116.5:
                    # The blue orb returns behind the opening. A missing
                    # loop is black here, an unclipped glass quad is white.
                    b,_,r,_ = overlay[71:100,77:103].mean(axis=(0,1))
                    self.assertGreater(b-r,100,t)
            stage.visuals = False
            stage.render(117.65)
            self.assertIsNone(stage.foreground)
            stage.visuals = True
            stage.render(117.65)
            self.assertTrue(np.all(pixels(stage.foreground)[108:129,82:98,3]==255))
