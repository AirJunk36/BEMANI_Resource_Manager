"""Read-only SDVX stage assets from the selected song's own installation."""
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree
import math
import re

from .sdvx_chart import read_chart
from .sdvx_metadata import Catalog
from .sdvx_skin import _data_root, skin_catalog


# Only filenames are stored here. Later editions reuse earlier background numbers.
_BACKGROUNDS = {
    0:'0101_bridge', 1:'0102_dome', 2:'0103_space', 3:'0104_pop', 4:'0105_moon',
    5:'0106_domered', 6:'0107_moon2', 7:'0108_moon3', 8:'0109_kac01',
    9:'0110_blaster', 10:'0111_maxma', 11:'0112_iseki', 12:'0301_star', 13:'0302_kac02',
    34:'2015_kac01', 36:'exgate_everlast', 39:'303boss', 40:'nishinippori', 43:'kac5th_small',
    44:'tenkaichi02', 46:'superstarmitsuru', 47:'304_aprilfool', 48:'grace_vs_rasis',
    50:'jomanda', 68:'omega_maxma', 69:'kac7th_rasis_s', 72:'aprilfool2018',
    76:'automation_01', 77:'kac8th_lefrigh_s', 78:'kac8th_kanade_s', 83:'kac9th_kureha',
    87:'diver_03_noisya', 89:'aprilfool2021', 90:'grace_challenge', 92:'diver_xhrono',
    93:'diver_mixx', 95:'diver_04_pilica', 97:'diver_05_haruka', 98:'yambr_redbull',
    99:'bpl_grace', 102:'diver_06_shion', 103:'diver_07_nana', 105:'diver_akasha',
    106:'bpls3_final', 108:'bpls3_dream', 109:'diver_soul', 111:'planet_yusha',
    113:'exgate_kannagi', 115:'diver_09_rasisdeth', 116:'bpls5_final', 117:'bpls5_nomal', 118:'exgate_alive',
    120:'vn26_game', 121:'vn2026'
}
_ACTORS = {
    1580:('kureha_666',), 1766:('mion_10thkac','rasis_xhrono'),
    1767:('grace_mixxion_game',), 1902:('rasis_redbull5g',), 1938:('grace_sudden_game',),
    2085:('ortlinde_akasha_game',),
    2152:('rasis_hexathlon_game','left_right_hexathlon_game','left_right_hexathlon_game',
          'effect_hexathlon_game','effect_hexathlon_game'),
    2330:('konoha_kiskil_game','konoha_kiskil_effect_game'),
    2406:('usagi_saihate_game','pilica_saihate_game','usagi_saihate_game')
}


def _stamp(path):
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


@lru_cache(maxsize=6)
def _catalog(root, stamps):
    graphics = root/'graphics'
    backgrounds = sorted(p.stem for p in (graphics/'game_bg').glob('*.ifs')
                         if p.is_file() and not p.is_symlink() and '_tex' not in p.stem)
    models = sorted(p.relative_to(graphics/'live2d').as_posix() for p in (graphics/'live2d').glob('*/*.model3.json')
                    if p.is_file() and not p.is_symlink())
    skins = {p.stem for p in (graphics/'game_nemsys').glob('*.png') if p.is_file() and not p.is_symlink()}
    decks = {}
    default_id = '0'
    try:
        raw = (root/'others/custom_nemsys.xml').read_bytes()
        try:
            tree = ElementTree.fromstring(raw.decode('utf-8-sig'))
        except UnicodeDecodeError:
            tree = ElementTree.fromstring(raw.decode('cp932', errors='replace'))
        default_id = tree.findtext('default_id', '0').strip()
        for row in tree.findall('info'):
            name, code = row.findtext('texture_name', '').strip().removesuffix('.png'), row.findtext('id', '').strip()
            if name in skins and code.isdecimal():
                decks[code] = name
                if row.findtext('is_default', '') == '1':
                    default_id = code
    except (OSError, ValueError, ElementTree.ParseError):
        pass
    for name in sorted(skins):
        if match := re.fullmatch(r'nemsys_(\d+)', name):
            decks.setdefault(str(int(match[1])), name)
    default = decks.get(default_id) or decks.get('0') or next(iter(sorted(skins)), '')
    return dict(backgrounds=backgrounds, models=models, decks=sorted(skins), default_deck=default, ids=decks)


def _find_model(names, target):
    exact = next((name for name in names if name.split('/')[1].removesuffix('.model3.json') == target), '')
    return exact or next((name for name in names if name.split('/')[0] == target), '')


def stage_catalog(audio, chart):
    audio, chart = Path(audio), Path(chart)
    root = _data_root(audio)
    if not root:
        return None
    graphics = root/'graphics'
    stamps = tuple(_stamp(graphics/key) for key in ('game_nemsys','game_bg','live2d')) + (_stamp(root/'others/custom_nemsys.xml'),)
    assets = _catalog(root, stamps)
    name = audio.stem.partition('_')[0]
    number = int(name) if name.isdecimal() else -1
    song = Catalog().song(audio)
    bg = song.background if song else ''
    choices = assets['backgrounds']
    key = _BACKGROUNDS.get(int(bg),'') if bg.isdecimal() else bg.removesuffix('.ifs').removeprefix('gmbg_')
    if number == 271 and 'gmbg_exgate_vallisneria' in choices and any(
            'EXMC_LABEL' in row for row in read_chart(chart).effect_rows):
        key = 'exgate_vallisneria'
    background = next((v for v in (f'gmbg_{key}',f'gmbg_{bg}',f'gmbg_{audio.stem}') if v in choices),'')
    actors = [_find_model(assets['models'], token) for token in _ACTORS.get(number, (audio.stem,))]
    # The BPL5 effect and its foreground model share the same cue channel.
    actor_slots = [0 if number==2330 else slot for slot, model in enumerate(actors) if model]
    # Send only filenames from this version's catalog. Native decoders can
    # display a static controller immediately, independent of the scene worker.
    themes = skin_catalog(audio)
    commands = [dict(time=t, name=assets['ids'][value.removeprefix('i')])
                for t, value, _ in _events(read_chart(chart), 'NEMSYS')
                if value.removeprefix('i') in assets['ids']]
    label = ' / '.join(v for v in (song.title, song.artist) if v) if song else audio.stem
    return dict(audio=str(audio), chart=str(chart), title=label, background=background, actors=[m for m in actors if m],
                deck_dir=str(graphics/'game_nemsys'), deck_events=sorted(commands, key=lambda e: e['time']),
                themes=themes, actor_slots=actor_slots,
                **{k: v for k, v in assets.items() if k != 'ids'})


def _events(chart, event):
    for row in chart.effect_rows:
        fields = row.split()
        if len(fields) < 6 or fields[1] != 'SpecialN' or fields[4] != event:
            continue
        try:
            t = chart.seconds(chart.tick(fields[0]))
        except (ValueError, OverflowError):
            continue
        yield t, fields[5], (fields[6] if len(fields)>6 else 'i0')


class _Clip:
    def __init__(self, package, animation, gpu):
        from .render import SceneRenderer
        self.animation = animation
        if gpu is None:
            self.drawing = SceneRenderer(package, animation)
        else:
            from .gpu import GpuSceneRenderer
            self.drawing = GpuSceneRenderer(package, animation, gpu)
        if self.drawing.scene.playback is not None:
            self.drawing.scene.playback.driven = True

    def render(self, frame, size):
        return self.drawing.render(frame,size)

    def close(self):
        self.drawing.close()


def _cue_frame(marks, cue, elapsed, fps, length):
    """Run an entrance once, then wrap its own authored loop, never the exit."""
    if cue in ('off','non') or length <= 0:
        return None
    if cue == 'normal' and 'normal_loop' in marks:
        cue='normal_loop'
    if cue not in marks:
        if 'non' in marks:
            return None
        cue = 'normal_loop' if 'normal_loop' in marks else 'loop'
    start=marks.get(cue,0)
    # Some backgrounds use in -> loop1, others in1 -> loop2. Find
    # the next authored loop *inside* this scene by timeline position.
    stops = [v for k,v in marks.items() if v>start and not k.startswith('change_')
             and not re.fullmatch(r'loop\d*',k)]
    stop=min(stops,default=length)
    loops = [v for k,v in marks.items() if start<v<stop and re.fullmatch(r'loop\d*',k)]
    repeat=min(loops,default=start)
    stop=min([stop]+[v for v in loops if v>repeat])
    if cue.startswith('out') and loops:
        stop=repeat
    frame=start+int(max(0,elapsed)*fps)
    if frame>=stop:
        if cue.startswith('out'):
            return None
        frame=repeat+(frame-repeat)%max(1,stop-repeat)
    return min(length-1,frame)


def _movie_label(index,key,bpl):
    if not bpl:
        return 'non' if index==0 else 'in' if index==1 else f'in{index-1}'
    # BPL5 starts on the intro. Its main/foreground tracks skip in7/in6
    # respectively, while the numbered cues share the same final in8.
    if (key,index)==('bg_on',5):
        return 'in7'
    if (key,index)==('bg_main',6):
        return 'in6'
    return f'in{index+1}'


class _Backdrop:
    def __init__(self, path, chart, gpu):
        from .resources import open_package
        patterns = ['gmbg_diver_tex*.ifs']
        if path.name.startswith('gmbg_vn'):
            patterns[:0] = ['gmbg_vn26_final.ifs', 'gmbg_vn2026.ifs']
        siblings = [p for pattern in patterns for p in sorted(path.parent.glob(pattern))
                    if p != path and not p.is_symlink()]
        settings = dict(mode='manual', paths=siblings) if siblings else dict(mode='off')
        self.package = open_package(path, external=settings)
        self.clips = {}
        self.gpu = gpu
        self.events = sorted(_events(chart, 'EXBG'), key=lambda e: e[0])
        self.roots = {a.name.casefold(): a for a in self.package.animations if ' / ' not in a.name}
        if not self.roots:
            self.package.close()
            raise ValueError('未找到背景动画')
        self.marks = {k: {name.casefold(): f for f, name in v.timeline.labels} for k, v in self.roots.items()}
        self.main = next((k for k in ('bg_all','bg_main','bg_all_sp','bg_back','normal') if k in self.roots),
                         max(self.roots,key=lambda k:self.roots[k].length))
        # On newer charts each movie gets an independent EXMC channel. Labels
        # are local numbers, so the same value is not a universal scene name.
        self.labels = []
        if self.main=='bg_main':
            channels = {'x00010000':'bg_on','x00020000':'bg_center',
                        'x00030000':'bg_main','x00040000':'bg_clea_all'}
            bpl = 'bg_hatch' in self.roots
            if bpl:
                channels = {'x00010000':'bg_main','x00020000':'bg_on','x00030000':'bg_under'}
            for t,slot,label in _events(chart,'EXMC_LABEL'):
                key = channels.get(slot.lower())
                if key not in self.roots or not re.fullmatch(r'i[0-9]{1,3}',label):
                    continue
                cue = _movie_label(int(label[1:]),key,bpl)
                if cue=='non' or cue in self.marks[key]:
                    self.labels.append((t,key,cue))
            self.labels.sort(key=lambda e:e[0])
        self.actor = next((n for n in ('bg_rasis','bg_grace','bg_kanade','bg_rishna','bg_noisya',
                                      'bg_pilica','bg_rasisdeth','bg_maxma','bg_maxima','bg_all_sp','bg_chara')
                           if n in self.roots and n!=self.main), None)
        self.overlay = next((n for n in self.roots if n.startswith('bg_') and n.endswith('_eff')),None)

    def _draw(self, painter, rect, key, when, cue='normal'):
        if key not in self.roots or cue in ('non','off'):
            return
        anim = self.roots[key]
        # Published duration may include nested sprites which outlive the
        # controlled root (e.g. 7,200 vs 1,560 frames in VN26's clear FX).
        frame = _cue_frame(self.marks[key], cue, when, anim.movie.fps, len(anim.timeline.frames))
        if frame is None:
            return
        if key not in self.clips:
            self.clips[key] = _Clip(self.package, anim, self.gpu)
        painter.drawImage(rect, self.clips[key].render(frame, (rect.width(), rect.height())))

    def draw(self, painter, rect, t, events):
        # Replay the latest command *per channel*. A blackout, character and
        # skyline can run concurrently and must not restart one another.
        active = {}
        if events:
            for start,label,_ in self.events:
                if start>t:
                    break
                family,_,name=label.casefold().rpartition('_')
                # EX2_ON often shares a timestamp with EX2_IN3. It enables
                # that motion, rather than replacing its timeline label.
                if name != 'on':
                    active[family]=(t-start,name)
            for start,key,cue in self.labels:
                if start>t:
                    break
                active[key]=(t-start,cue)

        def show(key, channel, default=None):
            if channel in active:
                self._draw(painter,rect,key,*active[channel])
            elif default:
                self._draw(painter,rect,key,t,default)

        if self.main=='bg_main':
            show('bg_under','bg_under')
            show('bg_main','bg_main','in')
            show('bg_clea_all','bg_clea_all')
            show('bg_center','bg_center')
            show('bg_on','bg_on')
            return
        if self.main=='bg_back':
            show('bg_back','base','in')
            show('bg_bpls3_on','','in')
            return
        if 'bg_puchun' in self.roots:
            # KAC 7: IN/IN2/OUT belong to Rasis, EX2 controls the flash
            # and blackout, and EX3 switches the distant background.
            # bg_all contains the separate gauge glow. Displaying it under
            # the sky leaves its tips sticking out into the title area.
            show('bg_top','ex3','in')
            show('bg_rasis','')
            show('bg_puchun','ex2')
            return
        if 'bg_ue' in self.roots and 'in2' in self.marks[self.main]:
            show(self.main,'','in')
            show('bg_ue','','in')
            return
        if 'bg_top' in self.roots and self.main!='bg_top':
            channel = 'base' if 'base' in active or self.actor else ''
            show('bg_top',channel,'loop')
        self._draw(painter,rect,self.main,t)
        show(self.actor,'')
        show(self.overlay,'ex2')
        if 'bg_1and2' in self.roots:
            show('bg_1and2','ex2')
        if 'bg_grace_on' in self.roots:
            show('bg_grace_un','')
            show('bg_grace_on','ex2')
        if 'bg_blind' in self.roots:
            show('bg_blind','ex2')
            show('bg_blind_ue','ex3')
            show('bg_on','')

    def close(self):
        for clip in self.clips.values():
            clip.close()
        self.package.close()


def _slot(raw):
    token = raw.removeprefix('i')
    return int(token) if token.isdecimal() and len(token) <= 2 else 0


def _motion_names(label, slot=0):
    """VOX commands select motion groups, not necessarily the last word of a name."""
    key = label.casefold().removeprefix('live2d_')
    suffix = key.split('_')[-1]
    if 'v2026_usagi_' in key:
        return {'in': ('in2',), 'last_front': ('in3a',), 'last_back': ('in3b',)}.get(
            key.split('usagi_')[-1], ('out',))
    if 'v2026_pilica_' in key and suffix == 'last':
        return ('in3',)
    if 'bpl3_' in key and slot in (1, 2):
        if suffix == 'last':
            suffix = 'last1'
        return (suffix+('a' if slot == 1 else 'b'), suffix)
    if 'bpl2_' in key:
        return ({'1st':'eg1_in','1stend':'eg1_out','2nd':'eg2_in','2ndend':'eg2_out',
                 'full':'eg3_in','ex':'eg4_in','out':'eg4_out'}.get(suffix, suffix),)
    if key == 'mion_in2':
        return ('meet_in', 'in2', 'in')
    if key == 'mion_out2':
        return ('meet_out','out2','out')
    if key == 'mion_out':
        return ('out1','out')
    name = {'i9':'in','i10':'r_good','i11':'r_verygood','i5':'out',
            'i40':'in1','i41':'in2','i42':'last','ken':'r_good',
            'invertion':'in2'}.get(suffix, suffix)
    return (name, name+'1', 'r_'+name, 'r_verygood' if name == 'last' else '')


def _following(name):
    if name in ('eg1_in','eg2_in','eg3_in'):
        return name[:-3]
    if name in ('gun1','drink','eg1_out'):
        return 'idle2'
    if name in ('fly','eg2_out'):
        return 'idle3'
    if name == 'meet_in':
        return 'meet_idle'
    if name.startswith('change'):
        stem = name.removeprefix('change')
        if stem[-1:] in ('a', 'b') and stem[:-1].isdigit():
            return 'idle'+str(int(stem[:-1])+1)+stem[-1]
        return 'idle'+stem
    if name.startswith('in'):
        return 'idle'+name[2:]
    return name+'_loop'


class _Actor:
    def __init__(self, path, events, slot=0):
        from .resources import open_package
        from .live2d import LiveScene
        self.package = open_package(path)
        self.motions = {}
        for anim in self.package.animations:
            if anim.group:
                self.motions.setdefault(anim.group.casefold(), anim)
        self.idle = next((self.motions[k] for k in ('idle','idle1','loop','idle1a','idle1b')
                          if k in self.motions), self.package.animations[0])
        self.scene = LiveScene(self.package, self.idle)
        self._schedule(events, slot)
        self.last_time = self.empty = None

    def _schedule(self, events, slot):
        self.commands, self.switches = [], []
        self.mirror = any(label.startswith('LIVE2D_BPL3_LEFT_') for _,label in events)
        self.rasis = any(label.startswith('LIVE2D_RASIS_I_') for _,label in events)
        for when, label in events:
            if label in ('LIVE2D_ON','i1','LIVE2D_OFF','i0'):
                self.switches.append((when,label in ('LIVE2D_ON','i1')))
                continue
            candidates = _motion_names(label,slot)
            anim = next((self.motions[k] for k in candidates if k in self.motions),None)
            if anim or candidates[0].startswith('out'):
                self.commands.append((when,anim))
        self.times = [row[0] for row in self.commands]
        self.switch_times = [row[0] for row in self.switches]

    def sample(self,t,events):
        at, anim = 0,self.idle
        if events and self.switches:
            i = bisect_right(self.switch_times,t)-1
            if i<0 or not self.switches[i][1]:
                return None,0
            at = self.switch_times[i]
        if self.commands and events:
            # VOX can trigger a motion in a hidden slot, then enable it
            # part way through. Keep the motion's original clock.
            i = bisect_right(self.times,t)-1
            if i<0:
                return None,0
            at, anim = self.commands[i]
        if anim is None:
            return None,0
        frame = int((t-at)*60+1e-7)
        if anim is not self.idle and frame >= anim.length:
            key = anim.group.casefold()
            if key.startswith('out') or key in ('eg4_out','meet_out'):
                return None,0
            # Hexathlon has solo sections. A missing idle after a change
            # means the performer has exited, not a return to idle 1.
            if key in ('change1b','change3a') or key=='change4' and self.mirror:
                return None,0
            if key.startswith('change') and 'idle7' in self.motions and key[-1].isdigit():
                follow = 'idle'+str(int(key[-1])+1)
                if follow not in self.motions:
                    return None,0
            else:
                follow = _following(key)
            loop = self.motions.get(follow) or self.motions.get(follow.rstrip('ab'))
            if not loop and (key.startswith(('last','final','in3','gun2','eg4_')) or not self.idle.group):
                return anim, max(0,anim.length-1)
            frame -= anim.length
            anim = loop or self.idle
        return anim, frame % max(1, anim.length)

    def draws(self,t,events):
        anim,frame=self.sample(t,events)
        if anim is None or (anim.name,frame)==self.empty:
            return []
        doc = self.package.archive
        # The editor reloads the whole model on a seek. For continuous
        # playback restart only motions, leaving Cubism's physics alive.
        if (self.last_time is not None and t >= self.last_time and
                (anim is not self.scene.animation or t-self.last_time < .3 and frame < doc.last_frame)):
            doc.motion_state = None
        self.scene.animation = anim
        self.last_time = t
        draws = self.scene.draws(frame)
        self.empty = None if draws else (anim.name,frame)
        return draws

    def close(self):
        self.scene.close()
        self.package.close()
        self.owner = None


def _decode_texture(path, limit):
    from PIL import Image
    with Image.open(path) as src:
        if limit:
            src.thumbnail((limit,limit),Image.Resampling.LANCZOS)
        return src.convert('RGBA')


class _Textures:
    """Share atlas decoding across slots without sharing any character state."""
    def __init__(self,pool,paths,limit):
        self.images = [pool.submit(_decode_texture,p,limit) for p in paths]

    def texture(self,name):
        return self.images[int(name.rpartition('/')[-1])].result()


class _Cast:
    """Composite the active Cubism models in one pass in preview coordinates."""
    def __init__(self,actors,gpu,width,height):
        from concurrent.futures import ThreadPoolExecutor
        self.actors, self.gpu = actors, gpu
        self.size = width,height
        self.rect = 0,width,0,height
        self.animation = actors[0].idle
        self.issues, self.masks, self.layers = set(), {}, []
        self.pool = ThreadPoolExecutor(max_workers=2,thread_name_prefix='sdvx-atlas')
        owners = {}
        self.warm = []
        for actor in actors:
            paths = tuple(actor.package.archive.textures)
            if paths not in owners:
                # Cap atlas size in the small stage preview only. A full set of
                # unscaled 4K atlases can exceed the device's 256 MiB cache.
                owner = owners[paths] = _Textures(self.pool,paths,max(2048,width*4) if gpu else 2048)
                if gpu:
                    self.warm.extend((owner,i) for i in range(len(paths)))
            actor.owner = owners[paths]
        if not gpu:
            from .render import SceneRenderer
            self.renderer = SceneRenderer(actors[0].package,self.animation,self)

    def draws(self, frame):
        return self.layers

    def draw(self,painter,t,events,scale):
        from .scene import compose
        # Queue one completed texture per frame in the render thread, where
        # QRhi lives. On direct seeks, an active actor waits for its atlases.
        if self.warm:
            owner,i = self.warm[0]
            if owner.images[i].done():
                self.warm.pop(0)
                self.gpu.texture(owner,f'live2d/{i}')
        w,h = self.size
        self.layers.clear()
        self.masks.clear()
        for idx,actor in enumerate(self.actors):
            draws = actor.draws(t,events)
            if not draws:
                continue
            x0,x1,y0,y1 = actor.idle.movie.rect
            k = min(w*1.10/(x1-x0),h*.69/(y1-y0))*scale
            # Scale about the upper torso, independently of lane tilt.
            # Left and right share a right-facing model. The paired Meet
            # motion needs room beside Rasis instead of behind her torso.
            sx = -k if actor.mirror else k
            cx = .27 if actor.scene.animation.group.lower().startswith('meet_') else .58 if actor.rasis else .5
            matrix = sx,0,0,k,w*cx-sx*(x0+x1)/2,h*(.236+.183*scale)-k*(y0+y1)/2
            for key,mask in actor.scene.masks.items():
                self.masks[idx,key] = mask
                for draw in mask:
                    draw.package = actor.owner
                    draw.matrix = compose(matrix,draw.matrix)
            for draw in draws:
                draw.package = actor.owner
                draw.matrix = compose(matrix,draw.matrix)
                if draw.masks:
                    draw.masks = tuple((idx,key) for key in draw.masks)
                self.layers.append(draw)
        if self.layers:
            if self.gpu:
                image = self.gpu.render(self.actors[0].package,self,0,self.size)
            else:
                image = self.renderer.render(0,self.size)
            painter.drawImage(0,0,image)
        elif self.gpu and self.gpu.pending:
            # No background is required to flush the pending QRhi upload.
            self.gpu.render(self.actors[0].package,self,0,self.size)

    def close(self):
        self.pool.shutdown(wait=False,cancel_futures=True)
        self.layers.clear()
        self.masks.clear()
        self.warm.clear()
        if self.gpu is None:
            self.renderer.images.clear()
            self.renderer = None


class Stage:
    """One dedicated preview worker. Never writes to the game tree."""
    def __init__(self, request):
        from .sdvx_chart import song_source
        self.bg = self.gpu = self.cast = None
        self.actors, self.warnings = [], []
        self.frame_key = None
        self.actor_scale = 1.0
        audio, chart = Path(request['audio']), Path(request['chart'])
        if chart.suffix.casefold()!='.vox' or not song_source(audio):
            raise ValueError('请选择有效谱面')
        catalog = stage_catalog(audio,chart)
        if not catalog:
            raise ValueError('未找到配套素材')
        root = _data_root(audio)/'graphics'
        vox = read_chart(chart)
        self.visuals = bool(request.get('visuals',True))
        self.width = min(720,max(180,int(request.get('width',432))))
        self.height = round(self.width*16/9)
        bg, model = request.get('background',''), request.get('model','')
        if (bg or model) and request.get('renderer','gpu') == 'gpu':
            try:
                from .gpu import GpuDevice
                self.gpu = GpuDevice()
            except Exception:
                pass
        if bg in catalog['backgrounds']:
            try:
                self.bg = _Backdrop(root/'game_bg'/(bg+'.ifs'),vox,self.gpu)
            except Exception as exc:
                self.warnings.append(str(exc))
        if model:
            names = catalog['actors'] if model=='auto' else [model]
            commands = sorted(_events(vox,'LIVE2D'),key=lambda row:row[0])
            for idx, name in enumerate(names):
                if name not in catalog['models']:
                    continue
                try:
                    slot = catalog['actor_slots'][idx] if model=='auto' else 0
                    events = [(t,label) for t,label,raw in commands if model=='auto' and _slot(raw)==slot]
                    if model=='auto' and commands and not events and len(names)>1:
                        continue
                    self.actors.append(_Actor(root/'live2d'/name,events,slot))
                except Exception as exc:
                    self.warnings.append(str(exc))

            if self.actors:
                if model=='auto' and audio.stem.startswith('2406_'):
                    self.actors.reverse()  # back, Pilica, front
                self.cast = _Cast(self.actors,self.gpu,self.width,self.height)

    def info(self):
        return dict(still=not self.bg and not self.actors, background=bool(self.bg),
                    models=len(self.actors), warnings=self.warnings)

    def render(self, seconds, poor_seconds=None, live_gauge=None, seek=False):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage, QPainter
        if not math.isfinite(seconds):
            return None
        t = max(0,seconds)
        key = (self.visuals, self.actor_scale, int(t*60))
        if self.frame_key==key:
            return None
        w,h=self.width,self.height
        out = QImage(w,h,QImage.Format.Format_ARGB32_Premultiplied)
        out.fill(Qt.GlobalColor.transparent)
        painter = QPainter(out)
        try:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            if self.bg:
                self.bg.draw(painter,out.rect(),t,self.visuals)
            if self.cast:
                self.cast.draw(painter,t,self.visuals,self.actor_scale)
        finally:
            painter.end()
        self.frame_key=key
        return out

    def close(self):
        for item in [self.bg,self.cast,*self.actors,self.gpu]:
            if item:
                item.close()
