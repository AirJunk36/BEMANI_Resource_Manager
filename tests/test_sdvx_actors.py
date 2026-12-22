"""Chart-driven stage transitions, independent of Cubism and a GPU."""
from types import SimpleNamespace
import unittest

from iidxviewer.playback import Playback
from iidxviewer.sdvx_stage import (
    _ACTORS, _Actor, _Backdrop, _cast_framing, _child_time, _cue_frame, _cue_time, _find_model,
    _motion_names, _movie_label, _movie_jumps, _placement, _pose, _slot, _sync_children,
)


def actor(groups, events, slot=0):
    result = _Actor.__new__(_Actor)
    result.motions = {name: SimpleNamespace(group=name, length=60) for name in groups}
    result.idle = result.motions.get('idle', SimpleNamespace(group='', length=1))
    result._schedule(events, slot)
    return result


class ActorTests(unittest.TestCase):
    def test_concert_models_take_priority_over_result_models(self):
        for key,alternative in [(_ACTORS[1580][0],'kureha_666'),(_ACTORS[1766][1],'rasis_xhrono')]:
            choices = [f'{s}/{s}_0101.model3.json' for s in (alternative,key)]
            self.assertEqual(_find_model(choices,key),choices[1])
            self.assertEqual(_find_model(choices[:1],key),choices[0])

    def test_kureha_uses_both_post_attack_loops(self):
        for ken,last in [('LIVE2D_KUREHA_KEN','LIVE2D_KUREHA_LAST'),('i10','i11')]:
            a = actor(['idle','ken','idle2','last','idle3'], [(1,ken),(4,last)])
            self.assertEqual([a.sample(t,True)[0].group for t in (1,2,4,5,2)],
                             ['ken','idle2','last','idle3','idle2'])

    def test_duet_anchor_keeps_the_local_model_offset_after_seeking(self):
        path = SimpleNamespace(name='mion_10thkac_0101.model3.json')
        a = SimpleNamespace(placement=_placement(path),exit=None,scene=SimpleNamespace(),
                            package=SimpleNamespace(archive=SimpleNamespace(path=path)))
        a.framing = _cast_framing((0,2880,0,3000),[a])
        for group,x,y,s in [('Meet_idle',624,502,.725),('Idle',560,560,1),('Meet_in',624,502,.725)]:
            a.scene.animation = SimpleNamespace(group=group)
            height,cx,cy = _pose(a,0,True)
            self.assertAlmostEqual(cx*1080,x)
            self.assertAlmostEqual(cy*1920,y)
            self.assertAlmostEqual(height*1920,1024*.65*s*3000/2880)

    def test_three_layer_exit_is_seekable_and_disabled_with_effects(self):
        a = SimpleNamespace(framing=(.56,450/1920),placement=(.9,0,-510),
                            scene=SimpleNamespace(animation=SimpleNamespace(group='In3')))
        for travel in (1500,2000,3000):
            a.exit = (10,travel)
            self.assertIsNone(_pose(a,11.2,True))
            self.assertAlmostEqual(_pose(a,11.2,False)[2]*1920,450)
            self.assertAlmostEqual(_pose(a,10,True)[2]*1920,450)
            self.assertAlmostEqual(_pose(a,10+5/6,True)[2]*1920,450-int(travel*(.5-.9659)))

    def test_sudden_death_uses_the_game_viewport_even_during_entrance(self):
        doc = SimpleNamespace(path=SimpleNamespace(name='grace_sudden_game.model3.json'))
        grace = SimpleNamespace(package=SimpleNamespace(archive=doc))
        for w,h in [(2800,4200),(1400,2100)]:
            height,center = _cast_framing((0,w,0,h),[grace])
            self.assertAlmostEqual(height,.512)
            self.assertAlmostEqual(center*1920,750)

    def test_second_shot_resumes_flight_until_the_written_final(self):
        a = actor(['idle', 'idle3', 'gun2', 'final'],
                  [(10, 'LIVE2D_GRACE_GUN2'), (24, 'LIVE2D_GRACE_FINAL')])
        a.periods = {'gun2': 603, 'idle3': 498}
        self.assertEqual(a.sample(20.04, True), (a.motions['gun2'], 602))
        self.assertEqual(a.sample(20.05, True), (a.motions['idle3'], 0))
        self.assertEqual(a.sample(23.55, True), (a.motions['idle3'], 210))
        self.assertEqual(a.sample(24, True), (a.motions['final'], 0))
        self.assertEqual(a.sample(26, True), (a.motions['final'], 59))
        self.assertEqual(a.sample(21.05, True), (a.motions['idle3'], 60))

    def test_hidden_motion_keeps_its_clock_until_enabled(self):
        a = actor(['in3b'], [(0, 'LIVE2D_OFF'), (2, 'LIVE2D_V2026_USAGI_LAST_BACK'),
                            (2.5, 'LIVE2D_ON'), (4, 'LIVE2D_V2026_USAGI_OUT_BACK')], 2)
        self.assertEqual(a.sample(2.4, True), (None, 0))
        self.assertEqual(a.sample(2.5, True), (a.motions['in3b'], 30))
        self.assertEqual(a.sample(3.5, True), (a.motions['in3b'], 59))
        self.assertEqual(a.sample(4, True), (None, 0))
        self.assertEqual(a.sample(2.5, True), (a.motions['in3b'], 30))

    def test_out_displays_named_exit_or_cuts_unfinished_take(self):
        cues = [(1,'LIVE2D_V2026_PILICA_LAST'),(1.7,'LIVE2D_V2026_PILICA_OUT')]
        combined = actor(['in3'],cues)
        self.assertEqual(combined.sample(1.6,True),(combined.motions['in3'],36))
        self.assertEqual(combined.sample(1.7,True),(None,0))
        separate = actor(['in3','out'],cues)
        self.assertEqual(separate.sample(1.9,True),(separate.motions['out'],12))
        self.assertEqual(separate.sample(2.7,True),(None,0))
        hidden = actor(['in3','out'],[(0,'LIVE2D_ON'),*cues,(1.8,'LIVE2D_OFF')])
        self.assertEqual(hidden.sample(1.9,True),(None,0))

    def test_idle_loops_keep_subframe_phase_and_ignore_duplicate_switches(self):
        a = actor(['idle','idle2'], [(0,'LIVE2D_ON'), (0,'LIVE2D_IDLE2'),
                                    (.2,'LIVE2D_ON'), (.4,'LIVE2D_IDLE2')])
        a.periods = {'idle2': 59.5}
        pose = a.motions['idle2']
        self.assertEqual(a.sample(.5,True),(pose,30))
        self.assertEqual(a.sample(10,True),(pose,5))
        a.non_looping={'idle2'}
        self.assertEqual(a.sample(10,True),(pose,59))
        self.assertEqual(a.sample(.5,True),(pose,30))

    def test_legacy_cues_do_not_start_an_early_idle(self):
        a = actor(['idle','in','r_good','out'], [(0,'i0'), (2,'i1'), (3,'i9'),
                                                (5,'i10'), (7,'i5')])
        self.assertEqual(a.sample(2.5, True), (None, 0))
        self.assertEqual(a.sample(3, True), (a.motions['in'], 0))
        self.assertEqual(a.sample(4.25, True), (a.idle, 15))
        self.assertEqual(a.sample(5, True), (a.motions['r_good'], 0))
        self.assertEqual(a.sample(8, True), (None, 0))

    def test_left_right_and_center_have_distinct_exits_and_finales(self):
        left = actor(['change1b','idle2','last1b'],
                     [(0,'LIVE2D_BPL3_LEFT_CHANGE1'), (4,'LIVE2D_BPL3_LEFT_LAST')], 2)
        right = actor(['change1a','idle2','last1a'],
                      [(0,'LIVE2D_BPL3_RIGHT_CHANGE1'), (4,'LIVE2D_BPL3_RIGHT_LAST')], 1)
        center = actor(['change1','change4','idle5','idle7'],
                       [(0,'LIVE2D_BPL3_RASIS_CHANGE1'), (4,'LIVE2D_BPL3_RASIS_CHANGE4')])
        self.assertTrue(left.mirror)
        self.assertFalse(right.mirror)
        self.assertEqual(left.sample(2, True), (None, 0))
        self.assertEqual(right.sample(2, True), (right.motions['idle2'], 0))
        self.assertEqual(center.sample(2, True), (None, 0))
        self.assertEqual(center.sample(5, True), (center.motions['idle5'], 0))
        self.assertEqual(left.sample(4, True)[0].group, 'last1b')
        self.assertEqual(right.sample(4, True)[0].group, 'last1a')

    def test_motion_aliases_and_slot_encodings(self):
        self.assertEqual([_slot(n) for n in ('0','i0','i1','2')], [0,0,1,2])
        self.assertEqual(_motion_names('LIVE2D_MION_IN2')[0], 'meet_in')
        self.assertEqual(_motion_names('LIVE2D_BPL2_1STEND'), ('eg1_out',))
        self.assertEqual(_motion_names('LIVE2D_AKASHA_INVERTION')[0], 'in2')


class BackgroundTests(unittest.TestCase):
    def test_intro_and_exit_have_separate_loops(self):
        marks = {'non':0, 'in':4, 'loop':55, 'out':96, 'loop2':203}
        self.assertEqual(_cue_frame(marks,'in',0,60,240),4)
        self.assertEqual(_cue_frame(marks,'in',92/60,60,240),55)
        self.assertEqual(_cue_frame(marks,'out',0,60,240),96)
        self.assertIsNone(_cue_frame(marks,'out',2,60,240))
        self.assertIsNone(_cue_frame(marks,'off',0,60,240))

    def test_change_marker_does_not_truncate_entrance(self):
        marks = {'in1':180,'change_0to5':210,'loop1':240,'loop1_end':299}
        self.assertEqual(_cue_frame(marks,'in1',1,60,300), 240)
        self.assertEqual(_cue_frame(marks,'in1',2,60,300), 241)

    def test_movie_labels_use_per_package_numbering(self):
        self.assertEqual(_movie_label(0,'bg_main',False),'non')
        self.assertEqual(_movie_label(0,'bg_main',True),'in1')
        self.assertEqual(_movie_label(4,'bg_under',True),'in5')
        self.assertEqual(_movie_label(5,'bg_on',True),'in7')
        self.assertEqual(_movie_label(7,'bg_main',True),'in8')

    def test_i_has_independent_character_blackout_and_skyline_channels(self):
        bg = _Backdrop.__new__(_Backdrop)
        bg.main = 'bg_all'
        bg.overlay = None
        bg.roots = {'bg_all','bg_rasis','bg_top','bg_puchun'}
        bg.labels = []
        bg.events = [(60.8,'IN',''), (87.5,'EX2_IN',''), (88.5,'EX3_IN2',''),
                     (88.5,'IN2',''), (89.6,'EX2_OUT',''), (122.7,'OUT','')]
        seen = []
        bg._draw = lambda p,r,key,t,cue='normal': seen.append((key,round(t,2),cue))
        bg.draw(None,None,89,True)
        self.assertEqual(seen, [('bg_top',.5,'in2'),
                                ('bg_rasis',.5,'in2'), ('bg_puchun',1.5,'in')])
        seen.clear()
        bg.draw(None,None,90,True)
        self.assertEqual(seen[-1], ('bg_puchun',.4,'out'))
        seen.clear()
        bg.draw(None,None,89,False)
        self.assertEqual(seen,[('bg_top',89,'in')])

    def test_sudden_death_level_badge_sits_between_grace_and_the_highway(self):
        bg = _Backdrop.__new__(_Backdrop)
        bg.main = 'bg_all'
        bg.roots = {'bg_all','bg_grace_un','bg_grace_on'}
        bg.marks = {'bg_all':{'in':0}}
        bg.overlay = bg.actor = None
        bg.events = [(98,'IN3',''), (99,'EX2_IN3',''), (114,'EX2_OUT3','')]
        bg.labels = []
        seen = []
        bg._draw = lambda p,r,key,t,cue: seen.append((key,t,cue))
        bg._frame = lambda r,key,t,cue: (key,t,cue)
        for time,cue,age in [(106,'in3',7), (115,'out3',1), (100,'in3',1)]:
            seen.clear()
            self.assertEqual(bg.draw(None,None,time,True), ('bg_grace_on',age,cue))
            self.assertEqual(seen,[('bg_all',time,'in'),('bg_grace_un',time-98,'in3')])
            self.assertIsNone(bg.foreground)
        self.assertIsNone(bg.draw(None,None,98,True))
        self.assertIsNone(bg.draw(None,None,106,False))

    def test_0404_beams_are_independent_of_the_dark_sky(self):
        bg = _Backdrop.__new__(_Backdrop)
        bg.main = 'bg_all'
        bg.roots = {'bg_all','beam_bg','beam_bg_moto'}
        bg.events = bg.labels = []
        seen = []
        bg._draw = lambda p,r,key,t,cue: seen.append((key,t,cue))
        bg.draw(None,None,4,True)
        self.assertEqual(seen,[('bg_all',4,'normal'),('beam_bg',4,'normal')])

    def test_slash_plays_once_above_lane_and_seeks_independently(self):
        bg = _Backdrop.__new__(_Backdrop)
        bg.main = 'bg_all'
        bg.overlay = 'bg_kureha_eff'
        bg.actor = None
        bg.roots = dict.fromkeys(('bg_all','bg_top','bg_kureha_eff'))
        bg.marks = {'bg_all':{'normal_loop':0},'bg_top':{'in':0}}
        bg.roots['cutline'] = SimpleNamespace(movie=SimpleNamespace(fps=60),
                                             timeline=SimpleNamespace(frames=range(300)))
        bg.marks = {'cutline':{'non':0,'in':60,'in_end':130,'in1':163,'in1_end':239}}
        bg.clips = {'cutline':SimpleNamespace(render=lambda frame,size,extra:frame)}
        bg.events = [(2,'EX3_IN',''), (5,'EX3_IN1',''), (5.25,'IN1',''), (5.25,'EX2_IN2','')]
        bg.labels = []
        seen = []
        bg._draw = lambda p,r,key,t,cue: seen.append((key,t,cue))
        rect = SimpleNamespace(width=lambda:180,height=lambda:320)
        for t,frame in [(1,None),(2,60),(2.5,90),(4,None),(5.5,193),(8,None),(5,163)]:
            seen.clear()
            bg.draw(None,rect,t,True)
            self.assertEqual(bg.foreground,frame)
            if t==5.5:
                self.assertIn(('bg_top',.25,'in1'),seen)
                self.assertIn(('bg_kureha_eff',.25,'in2'),seen)
            if t==2.5:
                self.assertIn(('bg_top',2.5,'in'),seen)
        bg.draw(None,rect,5.5,False)
        self.assertIsNone(bg.foreground)

    def test_mixxion_cutin_omen_and_shatter_follow_independent_cues(self):
        from iidxviewer.sdvx_chart import Chart
        from iidxviewer.sdvx_stage import _events, _mixxion_labels
        from tests.test_sdvx import VOX

        chart = Chart(VOX + """#SPCONTROLER
001,02,00 SpecialN 0 0 EXBG EX3_IN1 0 0
001,03,00 SpecialN 0 0 EXBG EX2_IN 0 0
002,02,00 SpecialN 0 0 EXBG IN1 0 0
002,04,00 SpecialN 0 0 EXBG EX2_OUT 0 0
#END
#POSTEFFECT
bad       0 0 SetFrameLabel 0 0 in 0.0f 0.0f
001,02,00 0 0 SetFrameLabel 1 0 in 0.0f 0.0f
002,01,00 0 0 SetFrameLabel 0 0 in 1.3f 0.0f
002,01,00 0 0 SetFrameLabel 0 0 unknown 0.0f 0.0f
003,01,00 0 0 SetFrameLabel 0 0 in1 0.0f 0.0f
#END
""")
        bg = _Backdrop.__new__(_Backdrop)
        bg.main = 'bg_all'
        bg.overlay = 'bg_mixxion_eff'
        bg.roots = dict.fromkeys(('bg_all','bg_top','bg_mixxion_eff'))
        bg.marks = {'bg_all':{'normal_loop':0},'bg_top':{'in':0},
                    'cutin':{'in1':10,'in1_end':40},
                    'mixxion':{'non':0,'in':20,'in_end':56,'in1':68,
                               'in1_end':80,'in1_loop':80,'in3':92}}
        for key in ('cutin','mixxion'):
            bg.roots[key] = SimpleNamespace(movie=SimpleNamespace(fps=60),
                                            timeline=SimpleNamespace(frames=range(100)))
        bg.clips = {key:SimpleNamespace(render=lambda frame,size,extra,key=key:(key,frame))
                    for key in ('cutin','mixxion')}
        bg.actor = None
        bg.labels = list(_mixxion_labels(chart,bg.marks['mixxion']))
        self.assertEqual(bg.labels,[(2,'mixxion','in'),(3.25,'mixxion','in1')])
        bg.events = list(_events(chart,'EXBG'))
        seen = []
        bg._draw = lambda p,r,key,t,cue='normal': seen.append((key,t,cue))
        rect = SimpleNamespace(width=lambda:180,height=lambda:320)

        for t,expected in ((.75,('cutin',25)),(1,None),(2.25,('mixxion',35)),
                           (2.625,None),(3.75,('mixxion',86)),(2,('mixxion',20)),(.25,None)):
            seen.clear()
            bg.draw(None,rect,t,True)
            self.assertEqual(bg.foreground,expected)
            if 1 <= t < 3.25:
                self.assertIn(('bg_mixxion_eff',t-1,'in'),seen)
        bg.draw(None,rect,2.25,False)
        self.assertIsNone(bg.foreground)

    def test_root_wraps_independently_of_longer_sprites(self):
        bg = _Backdrop.__new__(_Backdrop)
        bg.roots = {'fx':SimpleNamespace(movie=SimpleNamespace(fps=120), length=7200,
                                         timeline=SimpleNamespace(frames=range(1560)))}
        bg.marks = {'fx':{'non':0,'in3':480,'loop3':540}}
        bg.clips = {'fx':SimpleNamespace(render=lambda frame,size,extra:frame)}
        frames = []
        painter = SimpleNamespace(drawImage=lambda rect,frame:frames.append(frame))
        rect = SimpleNamespace(width=lambda:216,height=lambda:384)
        bg._draw(painter,rect,'fx',15,'in3')
        self.assertEqual(frames,[1260])

    def test_entrance_uses_jump_before_unused_frames(self):
        marks = {'non':0, 'in':40, 'loop':100, 'in1':220}
        jumps = ((30,'non',0), (130,'loop',100), (260,'non',0))
        def clock(cue,tick):
            return _cue_time(marks,cue,tick/60,60,300,jumps=jumps)
        self.assertEqual(clock('in',89),(129,None))
        self.assertEqual(clock('in',90),(100,(100,130,30)))
        self.assertEqual(clock('in',154),(104,(100,130,90)))
        self.assertEqual(clock('in1',39),(259,None))
        self.assertEqual(clock('in1',40),(None,None))

    def test_normal_loop_can_precede_the_transition_back_from_clear(self):
        marks = {'loop_normal':0, 'end_normal':143, 'clear':149,'normal':293}
        self.assertEqual(_cue_frame(marks,'normal',1,60,353),60)
        self.assertEqual(_cue_frame(marks,'normal',144/60,60,353),1)

    def test_stop_holds_parent_but_passes_elapsed_time_to_children(self):
        import struct
        # aeplib.stop(this), followed later by a separately addressed scene.
        script = struct.pack('<BB3H',255,1,2,0,1)+bytes(
            [67,3,12,55,1,8,0,14,67,1,8,1,50,13,0])
        frames = [(0,0)]*16
        frames[4] = (0,1)
        timeline = SimpleNamespace(frames=frames,tags=[(122,script)],labels=[(0,'non'),(8,'in1')])
        movie = SimpleNamespace(string=['aeplib','stop'].__getitem__,fps=60)
        clip = SimpleNamespace(movie=movie,timeline=timeline,total=16)
        marks,jumps = _movie_jumps(clip)
        self.assertEqual(jumps,[(5,None,4)])
        self.assertEqual(_cue_time(marks,'intro',1,60,16,jumps=jumps),(4,(4,5,56)))
        self.assertEqual(_child_time(clip,0,(1,'non')),(4,(4,5,56)))
        self.assertEqual(_child_time(clip,0,(1/60,'in1')),(9,None))

    def test_monitor_entrance_plays_once_then_returns_to_standby(self):
        labels = {'non':0,'in':120}
        jumps = [(40,'non',0),(600,'non',0)]
        screen = SimpleNamespace(timeline=SimpleNamespace(_sdvx_jumps=(labels,jumps)),
                                 movie=SimpleNamespace(fps=120), total=3509)
        self.assertEqual(_child_time(screen,588,(588/120,'non'))[0],28)
        for elapsed,frame in ((0,120),(3.99,598),(4,0),(4.25,30),(9,0)):
            self.assertEqual(_child_time(screen,0,(elapsed,'in'))[0],frame)

    def test_placement_lifetime_survives_shorter_ancestor_loops(self):
        def sprite(frames, tags=()):
            return SimpleNamespace(frames=frames,tags=tags,labels=[])
        def place(depth,character):
            return 127,dict(depth=depth,character=character,flags=2)
        # The same movie appears at three depths. Only the first placement
        # survives the jump from 6 to 2. The third is removed at frame 5.
        root = sprite([(0,2),(2,0),(2,0),(2,1),(3,0),(3,1)],
                      [place(1,1),place(3,1),place(2,1),(128,3)])
        movies = {1:sprite([(0,1)]+[(1,0)]*7,[place(1,2)]),
                  2:sprite([(0,0)]*17)}
        movie = SimpleNamespace()
        movie.definition = lambda i: (movie,('sprite',movies[i]))
        engine = Playback(None,SimpleNamespace(timeline=root,movie=movie),set())
        self.addCleanup(engine.close)
        engine.driven = True
        for elapsed in (0,4,5,6,7,8,24,52,4,24):
            frame,loop = _cue_time({'in':0,'loop':2},'in',elapsed/60,60,6)
            scene = engine.frame(frame)
            _sync_children(scene,loop,{})
            first = scene.children[1]
            self.assertEqual(first.frame,elapsed%8)
            self.assertEqual(first.children[1].frame,elapsed%17)
            if frame>=3:
                self.assertEqual(scene.children[2].frame,frame-3)
            if frame<5:
                self.assertEqual(scene.children[3].frame,frame)
        self.assertFalse(engine.issues)

    def test_driven_seek_ages_existing_child_and_resets_stale_state(self):
        child = SimpleNamespace(frames=[(0,0)]*7,tags=[])
        placement = dict(character=1, depth=1, flags=2)
        root = SimpleNamespace(frames=[(0,0)]*3+[(0,1)]+[(1,0)]*60, tags=[(127,placement)])
        movie = SimpleNamespace()
        movie.definition = lambda _: (movie,('sprite',child))
        engine = Playback(None, SimpleNamespace(timeline=root,movie=movie), set())
        self.addCleanup(engine.close)
        engine.driven = True
        engine.root.playing = False
        self.assertEqual(engine.frame(2).frame,2)
        old = engine.frame(26).children[1]
        self.assertEqual(old.frame,(26-3)%7)
        engine.frame(50)
        new = engine.frame(26).children[1]
        self.assertIsNot(old,new)
        self.assertEqual(new.frame,old.frame)
        self.assertFalse(engine.issues)


if __name__ == '__main__':
    unittest.main()
