"""HUD layout, VOX-specific song labels and optional archive checks."""
from contextlib import closing
from io import BytesIO
import os
from pathlib import Path
import tempfile
import unittest
import wave
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtGui import QColor, QGuiApplication, QImage

from iidxviewer.sdvx_hud import Ending, Ready, TransitionSequence, _Atlas, _song, _ready_timing, build_hud
from iidxviewer.sdvx_profile import _cards, _choose, _crews, _draw_radar, _kit, _skill, _titles, _draw_title, build_profile, chart_radar
from iidxviewer.sdvx_skin import skin_catalog


class HudTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.data = self.tmp / 'data'
        self.audio = self.data / 'music/0001_song/0001_song.s3v'
        self.audio.parent.mkdir(parents=True)
        self.audio.touch()
        self.chart = self.audio.with_name('0001_song_5m.vox')
        self.db = self.data / 'others/music_db.xml'
        self.db.parent.mkdir()

    def test_preflight_can_deliver_the_first_frame_and_cue_together(self):
        from iidxviewer.service import ResourceService
        with closing(ResourceService(self.tmp)) as core, patch('iidxviewer.sdvx_hud.TransitionSequence') as factory:
            clip = factory.return_value
            clip.prepare.return_value = clip.sound.return_value = self.tmp / 'voice.wav'
            clip.duration, clip.picture_seconds, clip.fps = 3., 2., 120
            image = QImage(8, 6, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(QColor('teal'))
            clip.render.return_value = image
            request = dict(method='sdvx_end_frame', audio=str(self.audio), version=7,
                           prepare=True, crew=2, result='perfect')
            self.assertEqual(core.dispatch(request)['kind'], 'prepared')
            clip.render.assert_not_called()
            reply = core.dispatch(dict(request, seconds=0))
            self.assertEqual((reply['kind'], reply['width'], reply['height']), ('raw', 8, 6))
            self.assertEqual((reply['clip_seconds'], reply['clip_fps']), (3., 120))
            self.assertEqual(reply['audio_path'], str(self.tmp / 'voice.wav'))
            clip.prepare.assert_called_with(self.tmp, 2)
            clip.render.assert_called_once_with(0.)
            core.dispatch(dict(request, result='complete', crew=3, seconds=0))
            self.assertEqual(factory.call_count, 2)
            clip.prepare.assert_called_with(self.tmp, 3)

    def test_gauge_glyphs_have_their_own_font_metrics_and_baseline(self):
        stream = BytesIO()
        atlas = _Atlas(stream,self.tmp,7)
        atlas.layout['gauge_number'] = [8,8,38,14]
        atlas.digits()
        whole, dot, frac = atlas.layout['gauge_cells']
        self.assertLess(dot,frac)
        self.assertAlmostEqual(frac/whole,22/27)
        def ink(key):
            offset, w, h = atlas.sprites[key]
            image = QImage(stream.getvalue()[offset:offset+4*w*h], w, h,
                           QImage.Format.Format_ARGB32_Premultiplied).copy()
            pixels = [(y,c.red()) for y in range(h) for x in range(w)
                      if (c := image.pixelColor(x,y)).alpha() == 255 and c.red()>160]
            return min(y for y,_ in pixels),max(y for y,_ in pixels),max(v for _,v in pixels)
        top,bottom,color = ink('gauge_num_8')
        small,base,gray = ink('gauge_frac_8')
        self.assertGreater(small,top)
        self.assertLessEqual(abs(base-bottom),1)
        self.assertEqual((color,gray),(255,213))
        self.assertGreater(ink('gauge_num_dot')[0],small)
        self.assertIn('speed_dot',atlas.sprites)

    def test_track_typeface_and_overflow_are_separate_from_the_number_plate(self):
        from iidxviewer.sdvx_hud import _image, _paint
        font = self.tmp / 'DF-HeiSeiMaruGothic-W4.ttc'
        font.touch()
        with patch('iidxviewer.sdvx_hud._families',return_value=['Fixed','Proportional','Gothic']):
            atlas = _Atlas(BytesIO(),self.tmp,7)
            self.assertEqual(atlas.song_faces[0],'Proportional')
            self.assertEqual(atlas.text_faces[0],'Fixed')
        for version in (6,7):
            atlas = _Atlas(BytesIO(),self.tmp/'no-fonts',version)
            image = _image(320,32)
            with _paint(image) as painter:
                atlas._track_text(painter,'I / A',(10,1,290,28),version==7,120)
                self.assertNotIn('song_text',atlas.sprites)
                atlas._track_text(painter,'Long song name / Artist '*5,(10,1,290,28),version==7,120)
            self.assertGreater(atlas.sprites['song_text'][1],290)
            self.assertEqual(atlas.layout['song_window'],[10,1,290,28])
            self.assertEqual(atlas.layout['song_scroll'],[180,1.5,120])

    def test_difficulty_selects_jacket_and_fractional_levels(self):
        self.db.write_bytes(('<?xml version="1.0" encoding="shift-jis"?>'
                             '<mdb><music id="10"><info><title_name>Wrong</title_name></info></music>'
                             '<music id="1"><info><title_name>曲名</title_name><artist_name>A</artist_name>'
                             '<inf_ver>6</inf_ver></info><difficulty><maximum><difnum>206</difnum></maximum>'
                             '<infinite><difnum>180</difnum></infinite><novice><difnum>20</difnum></novice>'
                             '</difficulty></music></mdb>').encode('cp932'))
        jacket = self.audio.with_name('jk_0001_5_b.png')
        default = self.audio.with_name('jk_0001_1_s.png')
        jacket.touch()
        default.touch()
        for suffix, art, level in (('5m', jacket, 'MXM  20'), ('4i', default, 'XCD  18'),
                                   ('1n', default, 'NOV  02')):
            chart = self.audio.with_name(f'0001_song_{suffix}.vox')
            self.assertEqual(_song(self.audio, chart, self.data), ('曲名 / A', art, level))

    def test_whole_levels_and_missing_metadata(self):
        self.db.write_text("<mdb><music id='0001'><info><title_name>Demo</title_name></info>"
                           "<difficulty><maximum><difnum>18</difnum></maximum></difficulty></music></mdb>")
        self.assertEqual(_song(self.audio, self.chart, self.data), ('Demo', None, 'MXM  18'))
        self.db.write_text('<mdb><music id="1">incomplete')
        self.assertEqual(_song(self.audio, self.chart, self.data), ('0001_song', None, 'MXM'))

    def test_old_lane_does_not_borrow_newer_interface(self):
        for name in ('ver04/game_lane_.ifs', 'ver05/game_hud.ifs', 'ver06/ready.ifs'):
            path = self.data/'graphics'/name
            path.parent.mkdir(parents=True)
            path.touch()
        hud = build_hud(self.audio, self.chart, 4, self.tmp)
        self.assertEqual(hud['version'], 4)
        self.assertEqual(hud['ready_seconds'], 0)
        self.assertEqual(hud['end_seconds'], 0)
        self.assertEqual(hud['end_durations'], {})
        with self.assertRaises(ValueError):
            Ending(self.audio, 4)
        self.assertFalse(hud['sprites'])
        self.assertFalse(hud['layout'])
        self.assertEqual(Path(hud['path']).parent, self.tmp)

    def test_missing_or_incomplete_sound_bank_is_optional(self):
        from iidxviewer.sdvx import transition_sound
        for version in (5,6,7):
            self.assertIsNone(transition_sound(self.data,version,'ready',self.tmp,4))
        path = self.data/'sound/ver7/se_ver7_08_big.s3p'
        path.parent.mkdir(parents=True)
        path.write_bytes(b'S3P0'+bytes(32))
        self.assertIsNone(transition_sound(self.data,7,'ready',self.tmp,4))

    def test_voice_fallback_and_complete_share_one_clock(self):
        from iidxviewer.sdvx import _voices, transition_sound
        import numpy as np
        folder = self.data/'sound'
        for voice in (1,4,32):
            parent = folder/f'voice/vo{voice:03}_test'
            parent.mkdir(parents=True)
            (parent/f'vo{voice:03}_09_comp.s3p').write_bytes(bytes(20))
        def indices(edition,crew,award):
            return [(bank.name[:5],idx) for bank,_,idx in _voices(folder,edition,crew,award)]
        self.assertEqual(indices(7,1,'ultimate'),[('vo004',1),('vo032',1),('vo001',1)])
        self.assertEqual(indices(7,-1,'crash'),[('vo032',6),('vo001',6)])
        self.assertEqual(indices(6,0,'complete'),[('vo001',0)])
        self.assertEqual(indices(7,0,'ready'),[])
        calls=[]
        def voice(entries,folder,length):
            calls.append(entries[0][1])
            return np.full((length,2),.25,np.float32)
        with patch('iidxviewer.sdvx._audible',side_effect=voice):
            path=transition_sound(self.data,7,'perfect_s',self.tmp,1,1,followup=1)
            self.assertEqual(calls,[3,0])
            with wave.open(str(path)) as wav:
                rate=wav.getframerate()
                samples=np.frombuffer(wav.readframes(2*rate),dtype='<i2').reshape(-1,2)
            self.assertEqual(len(samples),2*rate)
            self.assertFalse(samples[:rate//2].any())
            self.assertTrue(samples[3*rate//4].any())
            self.assertFalse(samples[rate:rate+rate//4].any())
            self.assertTrue(samples[3*rate//2].any())
            for outcome in ('complete','crash'):
                path=transition_sound(self.data,7,outcome,self.tmp,2,1,cue_delay=.75)
                with wave.open(str(path)) as wav:
                    samples=np.frombuffer(wav.readframes(2*rate),dtype='<i2').reshape(-1,2)
                self.assertFalse(samples[:rate].any())
                self.assertTrue(samples[round(rate*1.1)].any())

    def test_missing_or_silent_navigator_uses_next_candidate(self):
        from iidxviewer.sdvx import _audible
        from unittest.mock import Mock
        import numpy as np
        entries=[]
        for i in range(3):
            path=self.tmp/f'voice{i}.s3p'
            path.write_bytes(bytes([i])*8)
            entries.append((path,0,8,0))
        def samples(data,name):
            if not data[0]:
                raise ValueError('bad bank')
            return [Mock(read=lambda: data)]
        def decode(data,folder,index):
            path=folder/f'{index}.f32'
            self.assertFalse(path.exists())
            np.full((16,2),data[0]-1,np.float32).tofile(path)
            return path,16
        with patch('iidxviewer.sdvx.audio_assets',side_effect=samples),patch('iidxviewer.sdvx.decode_sample',side_effect=decode):
            self.assertTrue((_audible(entries,self.tmp,12)==1).all())

    def test_truncated_optional_archives_are_unavailable(self):
        folder = self.data/'graphics/ver07'
        folder.mkdir(parents=True)
        for name in ('game_hud.ifs', 'ready.ifs', 'hantei.ifs'):
            (folder/name).touch()
        for transition in (Ready, Ending):
            with self.assertRaises(ValueError):
                transition(self.audio, 7)

    def test_atlas_offsets_and_premultiplied_bgra(self):
        output = BytesIO()
        atlas = _Atlas(output, self.tmp)
        image = QImage(2, 1, QImage.Format.Format_RGBA8888)
        image.fill(QColor(255, 0, 0, 128))
        atlas.add('base', image, (0, 1, 2, 3))
        atlas.add('absent', None)
        atlas.add('point', image)
        self.assertEqual(atlas.layout, {'base': [0, 1, 2, 3]})
        self.assertEqual(atlas.sprites, {'base': [0, 2, 1], 'point': [8, 2, 1]})
        self.assertEqual(output.getvalue(), bytes([0, 0, 128, 128])*4)

    def test_ready_skips_only_online_wait_and_leaves_two_seconds_of_scrolling(self):
        for end,rate,labels,cut,resume,lead in [
                (303,60,{},0,0,7.05),
                (720,120,dict(matching_in=70,matching_out=176,bg_out=223),70,176,6.5333),
                (723,120,dict(matching_in=53,matching_out=176,bg_out=360,start=723),53,360,5.4667)]:
            timing = _ready_timing(0,end,rate,labels)
            self.assertAlmostEqual(timing.duration-timing.cue_delay,lead,places=3)
            self.assertEqual(timing.duration-timing.picture_seconds,2)
            self.assertEqual(timing.frame((cut+.5)/rate),resume)
            self.assertEqual(timing.frame((cut-.5)/rate),max(0,cut-1))
            self.assertEqual(timing.frame(timing.duration),end-1)
            self.assertEqual(timing.frame(0),0)

    def test_unranked_uses_centered_badge(self):
        for prefix in ('skill_', 'skill_back_panel_'):
            art = {prefix+'none': 'centered', prefix+'00': 'legacy', prefix+'01': 'ranked'}
            self.assertEqual(_skill(art,0),'centered')
            self.assertEqual(_skill(art,1),'ranked')
            self.assertIsNone(_skill(art,-1))
            del art[prefix+'none']
            self.assertEqual(_skill(art,0),'legacy')

    def test_rank_plate_uses_authored_scale_and_empty_state(self):
        from iidxviewer.sdvx_hud import _image
        from iidxviewer.sdvx_profile import _player, _rank_image
        badge = _image(226,64)
        badge.fill(QColor('white'))
        for version,radar,x,y,w in ((5,None,172,129,102), (6,None,168,217,81),
                                   (7,None,235,258,95), (7,(),63,212,90)):
            with self.subTest(version=version,radar=radar):
                atlas = _Atlas(BytesIO(),self.tmp,version)
                prefix = 'skill_' if version == 5 else 'skill_back_panel_'
                art = {prefix+'none':badge}
                self.assertIs(_rank_image(atlas,art,0),badge)
                self.assertIsNone(_rank_image(atlas,art,-1))
                with patch.object(atlas,'add') as add:
                    _player(atlas,art,version,None,'',0,-1,radar=radar)
                card = add.call_args.args[1]
                row = [i for i in range(card.width()) if card.pixelColor(i,y).alpha()]
                self.assertEqual(len(row),w)
                self.assertAlmostEqual((row[0]+row[-1]+1)/2,x,delta=.5)

    def test_rank_ink_is_centered_on_its_own_plate_and_leaves_template_clean(self):
        from iidxviewer.sdvx_hud import _image
        from iidxviewer.sdvx_profile import _rank_image
        plate = _image(226,64)
        for edition,prefix,cx in ((5,'skill_',139), (6,'skill_back_panel_',132)):
            atlas = _Atlas(BytesIO(),self.tmp,edition)
            art = {f'{prefix}{i:02}':plate for i in (3,10,11,12)}
            for rank in (3,10,11,12):
                image = _rank_image(atlas,art,rank)
                ink = [x for x in range(226) if any(image.pixelColor(x,y).alpha() for y in range(64))]
                self.assertAlmostEqual((min(ink)+max(ink)+1)/2,cx,delta=1)
                self.assertGreater(min(ink),49)
                self.assertLess(max(ink),220)
        self.assertEqual(plate,_image(226,64))

    def test_akaname_picker_preserves_colour_runs_only_for_display(self):
        from iidxviewer.sdvx_hud import _image, _paint
        path = self.db.with_name('akaname_parts.xml')
        path.write_bytes(('<?xml version="1.0" encoding="Shift_JIS"?><parts>'
            '<part id="0"><word/></part><part id="9"><word>光[c:f00,ff0]色[/c]</word></part>'
            '<part id="10"><word> </word></part><part id="11"><word>青</word></part>'
            '<part id="9"><word>duplicate</word></part></parts>').encode('cp932'))
        raw, items = _titles(path,1)
        self.assertEqual(items,[dict(id=9,title='光色'),dict(id=11,title='青')])
        self.assertEqual(_choose(-1,items),-1)
        self.assertIn(_choose(-2,items),raw)
        out = _image(300,24)
        with _paint(out) as painter:
            _draw_title(painter,raw[9],(10,4,280,16),[])
        self.assertTrue(any(out.pixelColor(x,y).red()>out.pixelColor(x,y).blue()
                            for x in range(80) for y in range(24)))

    def test_player_radar_continues_above_reference_and_limits_each_axis(self):
        from iidxviewer.sdvx_hud import _image, _paint
        def height(value):
            image = _image(300,300)
            with _paint(image) as painter:
                _draw_radar(painter,{},[value,100,100,100,100,100])
            return 168.5-next(y for y in range(170) if image.pixelColor(205,y).alpha()>20)
        radii = [height(x) for x in (100,176,200,250,293)]
        self.assertEqual(radii[-1],radii[-2])
        for measured,factor in zip(radii,(1,1.76,2,2.5)):
            self.assertAlmostEqual(measured,70*140/240*factor,delta=1.6)

    def test_crew_choices_and_chart_radar_do_not_share_data(self):
        folder = self.data/'graphics/crew_icon'
        folder.mkdir(parents=True)
        for name in ('psd_crew_0007.png','psd_crew_o_0007.png','psd_crew_cpu.png','junk.png'):
            (folder/name).touch()
        files,items = _crews(folder,1)
        self.assertEqual([i['id'] for i in items], [7,10007])
        self.assertNotEqual(files[7],files[10007])
        self.assertIn('Nia & Noa',items[0]['title'])
        self.assertIn('Rasis',items[1]['title'])
        self.db.write_text('<mdb><music id="1"><difficulty><maximum><radar><notes>39</notes>'
                           '<one-hand>68</one-hand><hand-trip>42</hand-trip></radar></maximum>'
                           '</difficulty></music></mdb>')
        self.assertEqual(chart_radar(self.data,self.audio,5),(39,0,0,0,42,68))
        self.assertEqual(chart_radar(self.data,self.audio,1),())

    def test_profile_uses_metadata_id_and_local_card_files(self):
        cards = self.data/'graphics/ap_card'
        cards.mkdir(parents=True)
        for filename in ('ap_0001.png', 'ap_02_R0032.png', 'misc.png'):
            (cards/filename).touch()
        (self.db.parent/'appeal_card.xml').write_text(
            '<appeal_card_data><card id="1512"><info><texture>ap_02_R0032</texture>'
            '<title>試験</title></info></card><card id="9"><info><texture>../misc</texture>'
            '</info></card></appeal_card_data>', encoding='utf-8')
        files, menu = _cards(self.data, 1, 1)
        self.assertEqual(set(files), {1, 1512})
        self.assertEqual(menu[-1]['title'], '1512  試験')
        self.assertEqual(_choose(-1, menu), -1)
        self.assertIn(_choose(-2, menu), files)
        self.assertEqual(_choose(1512, menu), 1512)
        self.assertEqual(_choose(-2, []), -1)
        result = build_profile(self.audio, 0, self.tmp)
        self.assertEqual(result['sprites'], {})
        self.assertEqual(result['avatars'], [])

    @unittest.skipUnless(os.environ.get('SDVX_GAME_ROOT'), 'optional SDVX archives')
    def test_gachi_card_leaves_space_between_labels_and_backing(self):
        from iidxviewer.sdvx_hud import _image, _paint
        folder = Path(os.environ['SDVX_GAME_ROOT'])/'data/graphics/ver07'
        art = _kit(folder,7)
        if 'radar_player_bg' not in art:
            self.skipTest('no player radar')

        def mask(*keys):
            image = _image(300,300)
            with _paint(image) as painter:
                _draw_radar(painter,{k:art[k] for k in keys},())
            return {(x,y) for y in range(60,270) for x in range(100,300)
                    if image.pixelColor(x,y).alpha() > 24}

        backing = mask('radar_player_bg','radar_player_top_line')
        self.assertTrue(backing)
        for key in ('radar_player_top','radar_player_top_diff'):
            if key in art:
                labels = mask(key)
                self.assertTrue(labels)
                # Include the neighbours of antialiased glyphs in the check.
                self.assertTrue(backing.isdisjoint((x+dx,y+dy) for x,y in labels
                                for dx in (-1,0,1) for dy in (-1,0,1)),key)

    @unittest.skipUnless(os.environ.get('SDVX_GAME_ROOT'), 'optional SDVX archives')
    def test_optional_slam_archive_is_shared_by_inheriting_editions(self):
        from collections import OrderedDict
        from iidxviewer.sdvx_skin import read_skin
        data = Path(os.environ['SDVX_GAME_ROOT'])/'data'
        if not (data/'graphics/ver06/game_effect_hg.ifs').is_file():
            self.skipTest('optional high-grade effects')
        audio = data/'music/0001_song/0001_song.s3v'
        cache = OrderedDict()
        turns = read_skin(audio,self.tmp,6,cache,turns=True)
        self.assertFalse(turns['warnings'])
        self.assertLessEqual(Path(turns['path']).stat().st_size,80*1024*1024)
        self.assertEqual(turns['layout']['turn'][-2:],[120,80])
        for tone in range(4):
            sprites = [turns['sprites'][f'turn_{tone}_{i}'] for i in range(80)]
            self.assertNotEqual(sprites[3],sprites[9])
        if not (data/'graphics/ver07/game_effect_hg.ifs').exists():
            self.assertIs(read_skin(audio,self.tmp,7,cache,turns=True),turns)

    @unittest.skipUnless(os.environ.get('SDVX_GAME_ROOT'), 'optional SDVX archives')
    def test_local_gauges_progress_and_transition_seek(self):
        data = Path(os.environ['SDVX_GAME_ROOT']) / 'data'
        chart = next((data/'music').glob('1580*/*_5m.vox'), None)
        if not chart:
            self.skipTest('no MXM test chart')
        audio = chart.with_name(chart.stem.rsplit('_', 1)[0]+'.s3v')
        for theme in skin_catalog(audio):
            version = theme['id']
            if version not in (5,6,7) or not (data/f'graphics/ver{version:02}/game_hud.ifs').is_file():
                continue
            with self.subTest(version=version):
                hud = build_hud(audio, chart, version, self.tmp)
                layout, sprites = hud['layout'], hud['sprites']
                for word in ('early','late'):
                    pulse = layout[word+'_pulse']
                    self.assertEqual(pulse[0],120 if version >= 6 else 60)
                    self.assertEqual(len(pulse)-1,pulse[0]*3)
                    self.assertGreater(max(pulse[3::3]),1)
                    self.assertGreater(pulse[-3],0)
                size = Path(hud['path']).stat().st_size
                for offset, w, h in sprites.values():
                    self.assertLessEqual(offset+w*h*4, size)
                for name in ('base','title','bed','jacket','chain','digit_9','speed','gauge_excessive',
                             'gauge_fill_effective','gauge_tag','gauge_permissive','score','score_ex',
                             'score_only_ex','score_0','score_9','score_small_0','score_small_9'):
                    self.assertIn(name, sprites)
                x,y,w,h = layout['chain']
                offset,top,width,height = layout['timing_ms']
                self.assertAlmostEqual(offset+width,540)
                self.assertAlmostEqual(top+height/2,1050,delta=2)
                self.assertLess(top+height,y)
                right = layout['timing_ms_pair']
                self.assertAlmostEqual(right[0]+right[2],630)
                self.assertAlmostEqual(right[1]+right[3]/2,top+height/2)
                for word in ('early','late'):
                    solo = layout[word]
                    pair = layout[word+'_pair']
                    self.assertAlmostEqual(solo[0]+solo[2]/2,540,delta=1)
                    self.assertAlmostEqual(pair[0]+pair[2]/2,450,delta=1)
                    peak = max(layout[word+'_pulse'][3::3])
                    for _,ty,_,th in (solo,pair):
                        self.assertLessEqual(ty+th*(1+peak)/2,y-7.99)
                    self.assertLess(pair[0]+pair[2],right[0])
                    self.assertAlmostEqual(pair[1]+pair[3]/2,right[1]+right[3]/2,delta=1)
                for key in ('score_number','score_extra','score_chain'):
                    x,y,w,h = layout[key]
                    left,top,width,height = layout['score_ex']
                    self.assertTrue(left <= x < x+w <= left+width and top <= y < y+h <= top+height)
                if version == 5:
                    self.assertIn('score_tail_9', sprites)
                    self.assertEqual(layout['base'][-1], 401)
                    self.assertNotIn('gauge_excessive_ars', sprites)
                    self.assertIn('gauge_blastive', sprites)
                else:
                    self.assertEqual(layout['progress'], [210,262,660,30] if version==7 else [226,290,636,8])
                    if version == 7:
                        # Check actual ink inside the progress track, away from its frame.
                        x,y,w,h = layout['title']
                        pos,width,height = sprites['title']
                        with Path(hud['path']).open('rb') as atlas:
                            atlas.seek(pos)
                            plate = QImage(atlas.read(width*height*4),width,height,
                                           QImage.Format.Format_ARGB32_Premultiplied).copy()
                        def ink(left,right):
                            return {(i,j) for i in range(left,right) for j in range(264,290)
                                    if plate.pixelColor(int(i-x),int(j-y)).alpha() > 24}
                        track,title = ink(225,385),ink(385,832)
                        self.assertTrue(track and title)
                        self.assertGreaterEqual(min(i for i,j in title)-max(i for i,j in track),7)
                        for glyphs in (track,title):
                            ys = [j for i,j in glyphs]
                            self.assertAlmostEqual((max(ys)+min(ys))/2,277,delta=2)
                    self.assertIn('gauge_maxxive_ars', sprites)
                    if 'gauge_variative' in sprites:
                        lamps=[layout[f'rank_{i}'] for i in range(1,6)]
                        self.assertEqual(len({tuple(box) for box in lamps}),5)
                    self.assertIn('max_both',sprites)
                    self.assertIn('gauge_excessive_ars', sprites)
                profile = build_profile(audio,version,self.tmp,1,'TEST',10,16.001,'aaa_plus','on')
                for key in ('timer','timer_colon','timer_9','profile','challenge','retry'):
                    self.assertIn(key,profile['sprites'])
                option = profile['layout']['challenge']
                self.assertEqual(option[1]+option[3],profile['layout']['retry'][1])
                self.assertIn(10,[rank['id'] for rank in profile['ranks']])
                if version == 7:
                    custom = build_profile(audio,version,self.tmp,style='gachi',difficulty=5,
                                           values=(12.34,128,199,1,55,210))
                    auto = build_profile(audio,version,self.tmp,style='gachi',difficulty=5)
                    self.assertEqual(auto['chart_radar'],custom['chart_radar'])
                    self.assertNotEqual(Path(custom['path']).read_bytes(),Path(auto['path']).read_bytes())
                    if len(profile['crews']) >= 2:
                        left, right = [build_profile(audio,version,self.tmp,crew=i['id']) for i in profile['crews'][:2]]
                        self.assertNotEqual(Path(left['path']).read_bytes(),Path(right['path']).read_bytes())
                hidden = build_profile(audio,version,self.tmp,-1,'',-1,-1.0)
                self.assertNotIn('profile',hidden['sprites'])
                self.assertIn('timer',hidden['sprites'])
                with patch('iidxviewer.gpu.GpuDevice', side_effect=RuntimeError):
                    if hud['ready_seconds']:
                        self.check_seek(Ready(audio, version), hud['ready_seconds'])
                    if (data/f'graphics/ver{version:02}/hantei.ifs').is_file():
                        durations = hud['end_durations']
                        self.assertEqual(durations['complete'], hud['end_seconds'])
                        good = self.check_seek(Ending(audio, version), durations['complete'])
                        bad = self.check_seek(Ending(audio, version, 'crash'), durations['crash'])
                        self.assertNotEqual(good, bad)
                        for outcome in ('complete','crash'):
                            with closing(TransitionSequence(audio,version,outcome)) as seq:
                                self.assertAlmostEqual(seq.duration,.75+durations[outcome])
                                seq.prepare(self.tmp,0)
                                self.assertFalse(any(seq.render(0).constBits()))
                                self.assertIsNone(seq.render(.6))
                                self.assertFalse(any(seq.render(0).constBits()))
                                self.assertIsNotNone(seq.render(.75))
                                self.assertTrue(any(seq.render(1.35).constBits()))
                        if 'ultimate' in durations:
                            with closing(TransitionSequence(audio,version,'ultimate',size=(480,854))) as seq:
                                self.assertEqual(seq.fps,120 if version >= 6 else 60)
                                self.assertAlmostEqual(seq.duration,durations['ultimate']+1/3+durations['complete'])
                                seq.prepare(self.tmp,0)
                                opening=seq.render(0)
                                self.assertEqual((opening.width(),opening.height()),(480,854))
                                spacer = seq.render(seq.award_end+.05)
                                self.assertEqual(spacer.size(),opening.size())
                                self.assertFalse(any(spacer.constBits()))
                                self.assertIsNone(seq.render(seq.split-.01))
                                self.assertEqual(seq.render(seq.split).size(),opening.size())
                                self.assertEqual(seq.render(0),opening)
                                self.assertIsNotNone(seq.render(seq.split))
                        if version==5:
                            with closing(Ending(audio, version, 'perfect_s')) as clip:
                                self.assertEqual(clip.clip.name, 'perfect')

    def check_seek(self, clip, duration):
        with closing(clip):
            self.assertEqual(clip.timing.duration, duration)
            from iidxviewer.sdvx import _transition_cue
            bank = _transition_cue(clip.data/'sound',clip.version,clip.outcome)[0]
            if bank.is_file():
                sound = clip.sound(self.tmp)
                self.assertEqual(sound.parent, self.tmp)
                self.assertEqual(sound, clip.sound(self.tmp))
                with wave.open(str(sound)) as reader:
                    self.assertEqual(reader.getnchannels(), 2)
                    self.assertGreater(reader.getnframes(), 0)
                    self.assertLessEqual(reader.getnframes()/reader.getframerate(), duration+.001)
                    self.assertTrue(any(reader.readframes(reader.getnframes())))
            zero = clip.render(0, (180,320))
            self.assertIsNone(clip.render(0, (180,320)))
            frame = clip.render(2.1, (180,320))
            self.assertNotEqual(zero, frame)
            clip.render(duration + 1, (180,320))
            self.assertEqual(zero, clip.render(0, (180,320)))
            self.assertEqual(frame, clip.render(2.1, (180,320)))
            return frame
