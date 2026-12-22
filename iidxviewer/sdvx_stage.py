"""Read-only SDVX stage assets from the selected song's own installation."""
from bisect import bisect_right
from functools import lru_cache
from pathlib import Path
from xml.etree import ElementTree
import math
import re
import struct

from .sdvx_chart import read_chart
from .sdvx_metadata import Catalog, deck_title
from .sdvx_skin import _data_root, skin_catalog


# music_db's bg_no addresses a scene, not an archive ordinal. Several early
# variants share a movie, and some later songs select a special via EXMC.
_BACKGROUNDS = {
    0:'0101_bridge', 1:'0102_dome', 2:'0103_space', 3:'0104_pop', 4:'0105_moon',
    5:'0102_dome', 6:'0103_space', 7:'0104_pop', 8:'0105_moon', 9:'0106_domered', 10:'0106_domered',
    **{11+3*i+j:name for i,name in enumerate(('0107_moon2','0108_moon3','0109_kac01','0110_blaster',
            '0111_maxma','0112_iseki','0301_star','2015_kac01','0302_kac02')) for j in range(3)},
    38:'2015_summer', 39:'303boss', 40:'nishinippori', 41:'beach', 42:'tenkaichi', 43:'kac5th_small',
    44:'tenkaichi02', 45:'edp2016', 46:'superstarmitsuru', 47:'304_aprilfool', 48:'grace_vs_rasis',
    49:'kac5th_rasis', 50:'jomanda', 51:'0401_sea', 52:'0402_sky', 53:'kac6th_nianoa_s',
    54:'kac6th_reigure_s', **dict.fromkeys(range(55,59),'0403_tunnel'), 59:'0404_beam',
    60:'0404_beam', 61:'0405_sakura', 62:'0403_city', 63:'0408_pop2', 64:'0406_twilight',
    65:'omega_arashi', 66:'omega_hiyuki', 67:'omega_nianoa', 68:'omega_maxma', 69:'kac7th_rasis_s',
    70:'tenkaichi03', 71:'omega_cyberspace', 72:'aprilfool2018', 73:'omega18_tama', 74:'omega18_maxma',
    75:'0501_stage', 76:'automation_01', 77:'kac8th_lefrigh_s', 78:'kac8th_kanade_s',
    79:'omega_shinwa', 80:'omega_inoten', 81:'omega_capsaicin', 82:'diver_basic01',
    83:'kac9th_kureha', 84:'diver_02_rishna', 85:'megamix', 86:'beach_night', 87:'diver_03_noisya',
    88:'exg_1', 89:'aprilfool2021', 90:'grace_challenge', 91:'diver_basic02', 92:'diver_xhrono',
    93:'diver_mixx', 94:'exg_2', 95:'diver_04_pilica', 96:'undertale', 97:'diver_05_haruka',
    98:'yambr_redbull', 99:'bpl_grace', 100:'bpl_nomal', 101:'japan_01', 102:'diver_06_shion',
    103:'diver_07_nana', 104:'diver_basic03', 105:'diver_akasha', 106:'bpls3_final', 107:'bpls3_nomal',
    108:'bpls3_dream', 109:'diver_soul', 110:'planet', 111:'planet_yusha', 112:'exgate',
    113:'exgate_kannagi', 114:'diver_basic04', 115:'diver_09_rasisdeth', 116:'bpls5_final',
    117:'bpls5_nomal', 118:'exgate_alive', 119:'vn2026_medley', 120:'vn26_game',
    121:'vn2026', 122:'vn2026_ehon',
}
_ACTORS = {
    1580:('kureha_9thkac',), 1766:('mion_10thkac','rasis_10thkac'),
    1767:('grace_mixxion_game',), 1902:('rasis_redbull5g',), 1938:('grace_sudden_game',),
    2085:('ortlinde_akasha_game',),
    2152:('rasis_hexathlon_game','left_right_hexathlon_game','left_right_hexathlon_game',
          'effect_hexathlon_game','effect_hexathlon_game'),
    2330:('konoha_kiskil_game','konoha_kiskil_effect_game'),
    2406:('usagi_saihate_game','pilica_saihate_game','usagi_saihate_game')
}
_ALTERNATES = {'kureha_9thkac':'kureha_666', 'rasis_10thkac':'rasis_xhrono'}

# Stage model scale and center offsets in a 1080 x 1920 viewport. Effect
# layers use the same coordinates, even if their idle mesh is invisible.
_PLACEMENT = {
    'kureha_9thkac_0101': (.68, 0, -160),
    'mion_10thkac_0101': (.65, 20, -400),
    'rasis_10thkac_0101': (.98, -50, -225),
    'grace_mixxion_game': (.75, 0, -305),
    'rasis_redbull5g': (.75, 0, -295),
    'grace_sudden_game': (.64, 0, -210),
    'ortlinde_akasha_game': (.95, 0, -275),
    **dict.fromkeys(('rasis_hexathlon_game','left_right_hexathlon_game','effect_hexathlon_game'), (.88, 0, -198)),
    **dict.fromkeys(('konoha_kiskil_game','konoha_kiskil_effect_game'), (1.4, 0, -330)),
    **dict.fromkeys(('usagi_saihate_game','pilica_saihate_game'), (.9, 0, -510)),
}
_EXIT_TRAVEL = {'LIVE2D_V2026_PILICA_OUT':2000, 'LIVE2D_V2026_USAGI_OUT_FRONT':1500,
                'LIVE2D_V2026_USAGI_OUT_BACK':3000}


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
    labels = {name:deck_title(name) for name in sorted(skins)}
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
                for field in ('display_name','nemsys_name','item_name','title','name'):
                    if text := row.findtext(field,'').strip():
                        labels[name] = text
                        break
                if row.findtext('is_default', '') == '1':
                    default_id = code
    except (OSError, ValueError, ElementTree.ParseError):
        pass
    for name in sorted(skins):
        if match := re.fullmatch(r'nemsys_(\d+)', name):
            decks.setdefault(str(int(match[1])), name)
    default = decks.get(default_id) or decks.get('0') or next(iter(sorted(skins)), '')
    return dict(backgrounds=backgrounds, models=models, decks=sorted(skins), deck_titles=labels, default_deck=default, ids=decks)


def _find_model(names, target):
    for key in (target, _ALTERNATES.get(target)):
        if key:
            exact = next((name for name in names if name.endswith('/'+key+'.model3.json')), '')
            match = exact or next((name for name in names if name.startswith(key+'/')), '')
            if match:
                return match
    return ''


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
    gate = {271:'exgate_vallisneria',636:'exgate_everlast'}.get(number)
    if gate and f'gmbg_{gate}' in choices and any('EXMC_LABEL' in row for row in read_chart(chart).effect_rows):
        key = gate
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
    difficulty = re.search(r'_([1-6])[a-z]$',chart.stem,re.I)
    label = ' / '.join(v for v in (song.title, song.artist) if v) if song else audio.stem
    return dict(audio=str(audio), chart=str(chart), title=label, background=background, actors=[m for m in actors if m],
                deck_dir=str(graphics/'game_nemsys'), deck_events=sorted(commands, key=lambda e: e['time']),
                themes=themes, actor_slots=actor_slots, difficulty=int(difficulty[1]) if difficulty else 0,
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


def _cycle(tick, first, stop):
    """Local frame and the elapsed time hidden by a parent loop."""
    if tick < stop or stop <= first:
        return tick, None
    frame = first + (tick-first) % (stop-first)
    return frame, (first, stop, tick-frame)


def _child_time(clip, age, command):
    labels, jumps = _movie_jumps(clip)
    start = 0
    if command is not None:
        elapsed, label = command
        start = labels.get(label,0)
        age = int(elapsed*clip.movie.fps+1e-7)
    tick = start+age
    for end, _, target in jumps:
        if end <= start:
            continue
        if tick < end:
            break
        if target < start:
            # The inset returns to the normal feed, never back to IN.
            return _cycle(target+tick-end, target, next(
                (f for f,_,dest in jumps if dest==target), end))
        return _cycle(tick,target,end)
    return _cycle(tick,0,clip.total)


def _sync_children(parent, loop, commands):
    """Reconstruct nested clocks after playback, looping or a direct seek."""
    from .afp import display_list
    prior = None
    changed = False
    for depth, child in parent.children.items():
        if not child.timeline or getattr(child,'dynamic',False) or child.name=='usr_hatch':
            continue
        start = child.spec.get('start',parent.frame)
        age = max(0,parent.frame-start)
        if loop and start <= loop[0]:
            # Carry only a placement that survives the jump. A particle
            # created inside the loop must start fresh on each pass.
            if prior is None:
                prior = display_list(parent.timeline,loop[1]-1)
            previous = prior.get(depth)
            if previous and previous.get('start')==start and previous.get('character')==child.spec.get('character'):
                age += loop[2]
        subloop = None
        command = commands.get(child.name)
        if child.playing or command is not None:
            target, subloop = _child_time(child,age,command)
            if target != child.frame:
                child.load(target)
                changed = True
        if child.children and _sync_children(child,subloop,commands):
            changed = True
    return changed


class _Clip:
    elapsed = -1
    reuse_loop = False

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
            self.drawing.scene.stage_cameras = {}

        self.commands = {}
        self.last_frame = self.image = None

    def render(self, frame, size, loop=None):
        playback = self.drawing.scene.playback
        if playback and self.animation.name not in ('cutline','cutin','mixxion'):
            # A normal wrap is a continuous playhead. A seek still rebuilds
            # the scene from its timeline, including all script state.
            if (self.reuse_loop and loop and self.elapsed >= 0 and frame < playback.tick
                    and loop[0] <= playback.tick < loop[1]):
                delta = frame + loop[2] - self.elapsed
                if 0 < delta <= 12 and playback.tick+delta == frame+loop[1]-loop[0]:
                    playback.wrap(frame)
            self.elapsed = frame + (loop[2] if loop else 0)
            root = playback.frame(frame)
            if _sync_children(root,loop,self.commands):
                playback.settle(root)
            if self.animation.name == 'bg_main':
                # The door is driven separately. Wrapping at its own length
                # would close it over the sky on later cues.
                for child in root.children.values():
                    if child.name == 'usr_hatch':
                        _drive_hatch(playback,child,frame)
                        break
        # Keep advancing the timeline (including children of a held root).
        # A static layer in the read-only backdrop needs no new GPU readback.
        scene = self.drawing.scene
        draws = [d for d in scene.draws(frame)
                 if d.multiply[3] or d.add[3] or d.blend == 11]
        if self.animation.name == 'mixxion':
            from .sdvx_post import Glass
            if self.image is None:
                self.image = Glass()
            return self.image.prepare(self.drawing,frame,size,draws)
        state = size,draws,scene.masks
        if self.last_frame != state:
            self.image = self.drawing.render(frame,size,draws=draws)
            self.last_frame = state
        return self.image

    def close(self):
        self.image = self.last_frame = None
        self.drawing.close()


def _drive_hatch(playback, hatch, frame):
    for node in [hatch, *(v for v in hatch.children.values() if v.name=='usr_gate')]:
        if not node.timeline:
            continue
        starts = [(i,name[2:]) for i,name in node.timeline.labels if name.startswith('in') and i<=frame]
        if not starts:
            continue
        start,suffix = max(starts)
        loop = next((i for i,label in node.timeline.labels if label=='loop'+suffix and i>=start),None)
        # Run the initial movement through the start of its held pose.
        target = min(frame,loop if loop is not None else node.total-1)
        if target != node.frame:
            node.load(target)
            playback._seek_children(node)
        node.playing = target != loop


def _cue_frame(marks, cue, elapsed, fps, length, returns=None):
    return _cue_time(marks,cue,elapsed,fps,length,returns)[0]


def _cue_time(marks, cue, elapsed, fps, length, returns=None, jumps=()):
    """Run an entrance once, then wrap its own authored loop, never the exit."""
    if cue in ('off','non') or length <= 0:
        return None, None
    if cue=='intro' and 'non' in marks:
        cue='non'
    if cue == 'normal':
        if 'normal_loop' in marks:
            cue = 'normal_loop'
        elif 'loop_normal' in marks:
            cue = 'loop_normal'
    if cue not in marks:
        if 'non' in marks:
            return None, None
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
    frame=start+int(max(0,elapsed)*fps+1e-7)
    for end, name, target in jumps:
        if start < end <= stop:
            if name is None:
                # STOP holds this frame while independent children still run.
                return _cycle(frame,target,end)
            if name=='non' and cue!='non' and frame>=end:
                return None,None
            if start<=target:
                repeat,stop = target,end
            break
    if frame>=stop:
        if cue.startswith('out'):
            if returns and cue in returns and marks.get(cue+'_end')==stop:
                first,last = returns[cue]
                return _cycle(first+frame-stop,first,last)
            return None,None
        if not loops and cue.startswith('in') and cue+'_end' in marks and 'non' in marks:
            repeat=max(start,stop-1)
    return _cycle(frame,repeat,stop)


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



def _background_root(roots, name):
    # A long spark or window-effect movie is not a complete stage.
    gate = name.removeprefix('gmbg_exgate_')
    candidates = ('bg_all','bg_main','bg_all_sp','bg_back','bg_' + gate,
                  'bg_vnmxm','bg_planet20','bg_all_sub','normal')
    return next((k for k in candidates if k in roots), None) or max(
        (k for k in roots if k.startswith('bg_')), key=lambda k:roots[k].length,
        default=max(roots,key=lambda k:roots[k].length))


def _first_scene(marks):
    return next((k for k in ('normal_loop','normal','nomal','in','in1','loop','loop1')
                 if k in marks), 'normal')


def _gate_channels(main):
    # EXMC identifies an object and a local movie slot. Numbering changes
    # with the set of independent foreground movies in each archive.
    parts = {
        'bg_kannagi': ('kn', ('eff_on','maingate','gate','sethu')),
        'bg_everlast': ('elm', ('eff_on','maingate','gate',None,'rasis')),
        'bg_vallisneria': ('vn', ('',None,'eff_on','maingate','gate')),
        'bg_alive': ('alive', ('eff_on','maingate','gate')),
    }
    if main not in parts:
        return {}
    prefix, layers = parts[main]
    group = '0001' if main == 'bg_alive' else '0000'
    slots = {f'x{group}{i:04x}':f'bg_{prefix}_{layer}' if layer else main
             for i,layer in enumerate(layers) if layer is not None}
    if main == 'bg_alive':
        slots['x00020000'] = 'bg_alive_satan'
    return slots


# EXMC slots address different sprites. In the eclipse scene the moon
# starts IN2 at a different frame from the sky, body and wings.
_DREAM_SCENES = ('non','in1','in2','in3','out')
_DREAM_SLOTS = {
    'x00000000': ('bg_all',_DREAM_SCENES),
    'x00000001': ('body_usr',_DREAM_SCENES[2:]),
    'x00000002': ('wing_usr',_DREAM_SCENES[2:]),
    'x00000003': ('moon_usr',_DREAM_SCENES),
    'x00000004': ('blade_usr',('stop','loop')),
}


def _dream_scene(main,marks):
    return main=='bg_all' and all(k in marks[main] for k in _DREAM_SCENES)


def _background_labels(chart,main,marks):
    bpl = 'bg_hatch' in marks
    channels = _gate_channels(main)
    dream = _dream_scene(main,marks)
    if main=='bg_main':
        channels = {'x00010000':'bg_on','x00020000':'bg_center',
                    'x00030000':'bg_main','x00040000':'bg_clea_all'}
        if bpl:
            channels = {'x00010000':'bg_main','x00020000':'bg_on','x00030000':'bg_under'}
    for t,slot,label in _events(chart,'EXMC_LABEL'):
        if not re.fullmatch(r'i[0-9]{1,3}',label):
            continue
        index = int(label[1:])
        if dream:
            key,scenes = _DREAM_SLOTS.get(slot.lower(),('',()))
            if index < len(scenes):
                # NON is a visible sky on the stage, not a hide command.
                cue = scenes[index]
                yield t,key,'intro' if key==main and cue=='non' else cue
            continue
        key = channels.get(slot.lower())
        if key not in marks:
            continue
        if main=='bg_main':
            cue = _movie_label(index,key,bpl)
        else:
            cue = f'in{index}' if index else 'in'
        if cue in ('non','intro') or cue in marks[key]:
            yield t,key,cue


def _mixxion_labels(chart, marks):
    for row in chart.post_effect_rows:
        fields = row.split()
        # The MixxioN archive binds post-effect movie slot 0,0 to `mixxion`.
        if len(fields) < 7 or fields[3:6] != ['SetFrameLabel','0','0']:
            continue
        cue = fields[6].casefold()
        if cue in marks:
            try:
                yield chart.seconds(chart.tick(fields[0])), 'mixxion', cue
            except (ValueError, OverflowError):
                continue


def _frame_control(anim, frame):
    """Read literal calls on this clip only. A stop holds its current frame."""
    from .actions import Program, Ref
    timeline = anim.timeline
    if not 0 <= frame < len(timeline.frames):
        return None
    first,count = timeline.frames[frame]
    for tag,data in timeline.tags[first:first+count]:
        if tag != 122:
            continue
        try:
            ops = list(Program(data,anim.movie.string).actions.values())
        except (ValueError,TypeError,IndexError,KeyError,OverflowError,RecursionError,struct.error):
            continue
        if len(ops)<4 or [op for op,_,_ in ops[:4]] != [67,14,67,50]:
            continue
        args = ops[0][1]
        if ops[2][1]==['stop'] and args==[Ref('this'),1,'aeplib']:
            return frame
        if (ops[2][1]==['gotoAndPlay'] and len(args)==4 and
                args[1:]==[Ref('this'),2,'aeplib'] and isinstance(args[0],str)):
            return args[0].casefold()
    return None


def _movie_jumps(anim):
    """Index exclusive loop ends and STOP holds once per labelled timeline."""
    timeline = anim.timeline
    cached = getattr(timeline,'_sdvx_jumps',None)
    if cached is None:
        labels = {name.casefold(): f for f,name in getattr(timeline,'labels',())}
        jumps = []
        if labels:
            for frame,(_,count) in enumerate(timeline.frames):
                if not count:
                    continue
                target = _frame_control(anim,frame)
                if isinstance(target,int):
                    jumps.append((frame+1,None,frame))
                elif target in labels and labels[target]<frame:
                    jumps.append((frame,target,labels[target]))
        cached = timeline._sdvx_jumps = labels,jumps
    return cached


def _loop_exits(anim):
    """A driven post movie can jump back before its unused cleanup frames."""
    exits = {}
    for frame,name,_ in _movie_jumps(anim)[1]:
        if name and name.endswith('_loop'):
            exits.setdefault(name,frame)
    return exits


def _return_loops(anim, marks):
    """Some OUT animations return to an earlier scene instead of disappearing."""
    loops = {}
    for label,frame in marks.items():
        if not label.startswith('out') or not label.endswith('_end'):
            continue
        target = _frame_control(anim,frame)
        if isinstance(target,str):
            first = marks.get(target)
            stop = marks.get(target+'_end')
            if first is not None and stop is not None and 0<=first<stop<=frame:
                loops[label[:-4]] = (first,stop)
    return loops


def _foreground_frame(marks, cue, elapsed, fps, length, exits=None):
    if cue not in marks:
        return None
    start = marks[cue]
    loop = marks.get(cue+'_loop')
    boundaries = [i for label,i in marks.items() if i>start and not label.endswith('_end')]
    stop = marks.get(cue+'_end',min(boundaries,default=length))
    frame = start+int(max(0,elapsed)*fps+1e-7)
    if frame < min(stop,length):
        return frame
    if loop is not None:
        # Keep cycling inside the matching hold, never back to the impact.
        end = min((i for i in boundaries if loop<i<length),default=length)
        if exits:
            end = min(end,exits.get(cue+'_loop',end))
        if loop < end:
            return loop + (frame-loop) % (end-loop)
    return None


class _Backdrop:
    gpu = None
    loop_exits = None
    child_channels = ()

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
        self.foreground = None
        self.gpu = gpu
        self.events = sorted(_events(chart, 'EXBG'), key=lambda e: e[0])
        self.roots = {a.name.casefold(): a for a in self.package.animations if ' / ' not in a.name}
        if not self.roots:
            self.package.close()
            raise ValueError('未找到背景动画')
        self.marks = {k: {name.casefold(): f for f, name in v.timeline.labels} for k, v in self.roots.items()}
        self.returns = {k:_return_loops(v,self.marks[k]) for k,v in self.roots.items() if self.marks[k]}
        self.main = _background_root(self.roots,path.stem)
        self.commands = {}
        if 'bg_monitor' in self.roots and 'bg_bpl' in self.roots:
            self.child_channels = (('bg_bpl_usr','bpl2_monitor','non'),
                                   ('monitor_usr','bpl2_monitor_grace','non'))
        elif _dream_scene(self.main,self.marks):
            self.child_channels = tuple((key,key,'stop' if key=='blade_usr' else 'non')
                                        for key,_ in _DREAM_SLOTS.values() if key!=self.main)
        self.labels = list(_background_labels(chart,self.main,self.marks))
        if 'mixxion' in self.marks:
            self.loop_exits = _loop_exits(self.roots['mixxion'])
            self.labels.extend(_mixxion_labels(chart,self.marks['mixxion']))
            # The first fracture and the later bullet holes share one movie.
            # Queue its sprites on the archive reader before their first cue.
            if self.labels and (resolver := self.package.afp_resolver):
                movies = [self.roots[k] for k in ('mixxion','bg_mixxion_eff','cutin') if k in self.roots]
                for movie in movies:
                    resolver.prepare(movie.movie)
                resolver.prefetch(*movies)
        self.labels.sort(key=lambda e:e[0])
        self.underlay = None
        # Planet 20 is an EXBG overlay. Its NON segment is transparent,
        # and the planets in IN1 are cued partway through the music.
        if self.main == 'bg_planet20' and path.stem == 'gmbg_planet_yusha':
            base = path.with_name('gmbg_planet.ifs')
            if base.is_file() and not base.is_symlink():
                try:
                    self.underlay = _Backdrop(base,chart,gpu)
                except (ValueError,OSError,RuntimeError):
                    pass
        self.actor = next((n for n in ('bg_rasis','bg_grace','bg_kanade','bg_rishna','bg_noisya',
                                      'bg_pilica','bg_rasisdeth','bg_maxma','bg_maxima','bg_all_sp','bg_chara',
                                      'bg_hiyuki','bg_tama','bg_inoten')
                           if n in self.roots and n!=self.main), None)
        self.overlay = next((n for n in self.roots if n.startswith('bg_') and n.endswith('_eff')),None)

    def _draw(self, painter, rect, key, when, cue='normal'):
        image = self._frame(rect, key, when, cue)
        if image is not None:
            if key == 'bg_clea_all':
                # Stars and petals are both authored with additive blending.
                from PySide6.QtGui import QPainter
                painter.save()
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
                painter.drawImage(rect, image)
                painter.restore()
            else:
                painter.drawImage(rect, image)

    def _frame(self, rect, key, when, cue):
        if key not in self.roots or cue in ('non','off'):
            return
        anim = self.roots[key]
        # Published duration may include nested sprites which outlive the
        # controlled root (e.g. 7,200 vs 1,560 frames in VN26's clear FX).
        marks, fps, length = self.marks[key], anim.movie.fps, len(anim.timeline.frames)
        loop = None
        if key in ('cutline','cutin','mixxion'):
            exits = self.loop_exits if key == 'mixxion' else None
            frame = _foreground_frame(marks, cue, when, fps, length, exits)
        else:
            returns = self.returns.get(key) if cue.startswith('out') else None
            frame,loop = _cue_time(marks,cue,when,fps,length,returns,_movie_jumps(anim)[1])
        if frame is None:
            return
        if key not in self.clips:
            self.clips[key] = _Clip(self.package, anim, self.gpu)
            # Other movies can retain script variables across the boundary.
            self.clips[key].reuse_loop = key=='bg_top' and 'mixxion' in self.roots
            if (self.child_channels and key==self.main) or key=='bg_clea_all':
                self.clips[key].commands = self.commands
        return self.clips[key].render(frame, (rect.width(), rect.height()),loop)

    def draw(self, painter, rect, t, events):
        # Replay the latest command *per channel*. A blackout, character and
        # skyline can run concurrently and must not restart one another.
        self.foreground = None
        if self.gpu and self.package.afp_resolver and self.package.afp_resolver.warming:
            self.gpu.stage_texture(self.package.afp_resolver)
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

        for child,channel,initial in self.child_channels:
            elapsed,cue = active.get(channel,(t,initial))
            self.commands[child] = (elapsed,initial if cue=='off' else cue)

        def show(key, channel, default=None):
            if not key:
                return
            if channel in active:
                self._draw(painter,rect,key,*active[channel])
            elif default:
                self._draw(painter,rect,key,t,default)

        if self.main=='bg_main':
            show('bg_under','bg_under')
            show('bg_main','bg_main','in')
            # VN26 keeps its perspective streaks in two child timelines.
            # Both must leave normal_loop during the final sky sequence.
            elapsed,cue = active.get('bg_main',(0,''))
            for child in ('usr_clea','usr_clea2'):
                if cue == 'in6':
                    self.commands[child] = (elapsed,'clear')
                else:
                    self.commands.pop(child,None)
            show('bg_clea_all','bg_clea_all')
            show('bg_center','bg_center')
            show('bg_on','bg_on')
            return
        if self.main=='bg_back':
            show('bg_back','base','in')
            show('bg_bpls3_on','','in')
            return
        if 'beam_bg' in self.roots:
            # 0404 stores the animated beams separately from the dark sky.
            show(self.main,'','normal')
            show('beam_bg','','normal')
            return
        if 'bg_kureha_eff' in self.roots and 'cutline' in self.roots:
            show('bg_top','','in')
            show(self.main,self.main,'normal')
            show('bg_kureha_eff','ex2')
            if 'ex3' in active:
                self.foreground = self._frame(rect,'cutline',*active['ex3'])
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
        if self.main in ('bg_kannagi','bg_alive','bg_everlast','bg_vallisneria'):
            show(self.main,self.main,'in')
            for layer in _gate_channels(self.main).values():
                if layer!=self.main:
                    show(layer,layer)
            if self.main=='bg_vallisneria':
                show('bg_vn_vallis','')
            return
        if 'bg_space' in self.roots and 'bg_tama' in self.roots:
            show('bg_space','','in1')
            show('bg_tama','','in1')
            return
        if self.main=='bg_planet20':
            if self.underlay:
                # Keep the base under the authored fade, then avoid rendering
                # it under the opaque sky for the rest of the scene.
                if '' not in active or active[''][0] < 1:
                    self.underlay.draw(painter,rect,t,False)
                show(self.main,'')
            else:
                show(self.main,'','in1')
            return
        if 'bg_ue' in self.roots and 'in2' in self.marks[self.main]:
            show(self.main,'','in')
            show('bg_ue','','in')
            return
        if 'bg_top' in self.roots and self.main!='bg_top':
            channel = 'base' if 'base' in active or self.actor else ''
            show('bg_top',channel,_first_scene(self.marks['bg_top']))
        initial = 'intro' if _dream_scene(self.main,self.marks) else _first_scene(self.marks[self.main])
        show(self.main,self.main,initial)
        if 'bg_haruka_main' in self.roots:
            for key in ('bg_effect','bg_haruka_1','bg_haruka_2','bg_haruka_3','bg_effect_on'):
                show(key,'haruka')
        if 'bg_nana' in self.roots:
            show('bg_nana','ex2')
            show('bg_on_raindrop','')
        show(self.actor,'')
        show(self.overlay,'ex2')
        if self.overlay=='bg_mixxion_eff':
            if 'mixxion' in active:
                self.foreground = self._frame(rect,'mixxion',*active['mixxion'])
            if self.foreground is None and 'ex3' in active:
                self.foreground = self._frame(rect,'cutin',*active['ex3'])
        if 'bg_1and2' in self.roots:
            show('bg_1and2','ex2')
        if 'bg_grace_on' in self.roots:
            show('bg_grace_un','')
            # The level badges and beams cover Grace's arms, but sit
            # below the notes. Keep them out of the over-lane foreground.
            if 'ex2' in active:
                return self._frame(rect,'bg_grace_on',*active['ex2'])
        if 'bg_blind' in self.roots:
            show('bg_blind','ex2')
            show('bg_blind_ue','ex3')
            show('bg_on','')

    def close(self):
        for clip in self.clips.values():
            clip.close()
        if self.underlay:
            self.underlay.close()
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
    if suffix in ('i10','ken'):
        return ('ken','r_good')
    name = {'i9':'in','i11':'last','i5':'out',
            'i40':'in1','i41':'in2','i42':'last',
            'invertion':'in2'}.get(suffix, suffix)
    return (name, name+'1', 'r_'+name, 'r_verygood' if name == 'last' else '')


def _following(name):
    if name in ('eg1_in','eg2_in','eg3_in'):
        return name[:-3]
    if name in ('gun1','drink','eg1_out','ken'):
        return 'idle2'
    if name in ('fly','eg2_out','last'):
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
    periods = None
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
        doc = self.package.archive
        self.placement = _placement(doc.path)
        self.exit = None
        self.non_looping = set()
        self.periods = {}
        for name,anim in self.motions.items():
            file = doc.refs['Motions'][anim.group][anim.motion]['File']
            meta = doc.json_files[file].get('Meta',{})
            # Motion files may run at 120 Hz. Do not round every loop up to
            # a whole preview frame or paired foreground/effect actors drift.
            self.periods[name] = max(1,float(meta.get('Duration',1))*60)
            if meta.get('Loop') is False:
                self.non_looping.add(name)
        self.scene = LiveScene(self.package, self.idle)
        self._schedule(events, slot)
        self.last_time = self.empty = None

    def _schedule(self, events, slot):
        self.commands, self.switches = [], []
        self.mirror = any(label.startswith('LIVE2D_BPL3_LEFT_') for _,label in events)
        for when, label in events:
            if label in ('LIVE2D_ON','i1','LIVE2D_OFF','i0'):
                on = label in ('LIVE2D_ON','i1')
                if not self.switches or self.switches[-1][1] != on:
                    self.switches.append((when,on))
                continue
            candidates = _motion_names(label,slot)
            anim = next((self.motions[k] for k in candidates if k in self.motions),None)
            if anim or candidates[0].startswith('out'):
                if self.commands and self.commands[-1][0] == when:
                    self.commands[-1] = (when,anim)
                elif not (self.commands and anim and anim is self.commands[-1][1]
                          and anim.group.casefold().startswith(('idle','loop'))):
                    self.commands.append((when,anim))
        # An unmatched OUT is a visibility cut, even if the last motion
        # contains unused frames. A named exit keeps its own playback clock.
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
        frame = (t-at)*60+1e-7
        periods = self.periods or {}
        # Some effect and background models have only In/In2/In3, with
        # Loop=true even on entrances. The first file isn't an idle pose.
        key = anim.group.casefold()
        idle = self.idle.group.casefold().startswith(('idle','loop'))
        length = periods.get(key,anim.length)
        if frame >= length and not key.startswith(('idle','loop')):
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
            # MixxioN's second shot returns to the flying pose. The final
            # shot is a separate cue, several seconds after Gun2 finishes.
            if not loop and key == 'gun2':
                loop = self.motions.get('idle3')
            if not loop and (key.startswith(('last','final','in3','gun2','eg4_')) or not idle):
                return anim, max(0,anim.length-1)
            frame -= length
            anim = loop or self.idle
            length = periods.get(anim.group.casefold(),anim.length)
        if anim.group.casefold() in getattr(self,'non_looping',()):
            return anim, min(int(frame),max(0,anim.length-1))
        return anim, int(frame % max(1,length))

    def draws(self,t,events):
        anim,frame=self.sample(t,events)
        if anim is None:
            self.last_time = self.empty = None
            return []
        continuous = self.last_time is not None and 0 <= t-self.last_time < .3
        if continuous and (anim.name,frame)==self.empty:
            return []
        self.scene.animation = anim
        self.last_time = t
        draws = self.scene.draws(frame,continuous=continuous)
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


def _rest_span(actor):
    """Measure the idle pose once, not the first visible frame of an entrance."""
    import numpy as np
    doc = actor.package.archive
    if not actor.idle.group or not actor.idle.group.casefold().startswith(('idle','loop')):
        return None
    try:
        doc.evaluate(actor.idle,0)
        core = doc.core
        ys = [p[:,1] for i,p in enumerate(core.positions) if len(p) and core.visible[i]
              and core.dynamic[i] & 1 and core.opacity[i] > .24]
        if not ys:
            return None
        # Mesh vertices include sparse controls beyond the opaque artwork.
        # Discard the outer 2% instead of sizing a person from a wing or spark.
        height = core.canvas[1]
        y = (height-core.origin[1]-np.concatenate(ys)*core.ppu)/height
        top,bottom = map(float,np.percentile(y,(2,98)))
        return (top,bottom) if -.25 <= top < bottom <= 1.25 and bottom-top > .2 else None
    finally:
        # Let the first authored motion start cleanly without reloading Cubism.
        doc.motion_state = None


def _actor_framing(aspect, spans):
    """Normalized canvas height and center for a group sharing one coordinate space."""
    height = min(.69,1.1*9/16/aspect)
    if not spans:
        return height,.419
    top = min(a for a,_ in spans)
    bottom = max(b for _,b in spans)
    # Keep the body above the judgment line, leaving room for the upper HUD.
    fitted = min(height*1.22,max(height*.87,.435/(bottom-top)))
    center = .175 + (.5-top)*fitted
    return fitted,min(.50,max(.26,center))


def _placement(path):
    return _PLACEMENT.get(path.name.casefold().removesuffix('.model3.json'))


def _cast_framing(rect, actors):
    aspect = (rect[1]-rect[0])/(rect[3]-rect[2])
    if placement := _placement(actors[0].package.archive.path):
        size,_,dy = placement
        return 1024*size/aspect/1920, .5+dy/1920
    return _actor_framing(aspect,[span for a in actors if (span := _rest_span(a))])


def _pose(actor, t, events):
    height,cy = actor.framing
    cx = .5 + actor.placement[1]/1080 if actor.placement else .5
    # The duet resets the model's base anchor to (604,902), preserving
    # its local offset. Solo and duet take the same path on a direct seek.
    if actor.scene.animation.group.casefold().startswith('meet_'):
        cx += 64/1080
        cy -= 58/1920
        height *= .725
    if events and actor.exit:
        start,distance = actor.exit
        elapsed = t-start
        if elapsed >= 1.166:
            return None
        if elapsed >= 0:
            # The three layers move independently while In3 keeps playing.
            cy -= int(distance*(math.cos(elapsed*math.pi/2-math.pi/12)-.9659))/1920
    return height,cx,cy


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
        # Uncatalogued models retain the shared rest-pose fit. Equal canvas
        # dimensions alone do not imply equal anchor points.
        groups = {}
        for actor in actors:
            groups.setdefault((actor.idle.movie.rect,actor.placement),[]).append(actor)
        for (rect,_),group in groups.items():
            framing = _cast_framing(rect,group)
            for actor in group:
                actor.framing = framing
        if not gpu:
            from .render import SceneRenderer
            self.renderer = SceneRenderer(actors[0].package,self.animation,self)

    def draws(self, frame):
        return self.layers

    def draw(self,painter,t,events,scale,offset=0.):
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
            pose = _pose(actor,t,events)
            if pose is None:
                continue
            x0,x1,y0,y1 = actor.idle.movie.rect
            height,cx,cy = pose
            k = h*height*scale/(y1-y0)
            # Scale about the upper torso, independently of lane tilt.
            # Left and right share a right-facing model.
            sx = -k if actor.mirror else k
            matrix = sx,0,0,k,w*cx-sx*(x0+x1)/2,h*(.236+(cy-.236)*scale+offset)-k*(y0+y1)/2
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
    def __init__(self, request, *, movie=False):
        from .sdvx_chart import song_source
        self.bg = self.gpu = self.cast = None
        self.actors, self.warnings = [], []
        self.frame_key = None
        self.actor_scale = 1.0
        self.actor_offset = 0.0
        audio, chart = Path(request['audio']), Path(request['chart'])
        if chart.suffix.casefold()!='.vox' or not song_source(audio):
            raise ValueError('请选择有效谱面')
        catalog = stage_catalog(audio,chart)
        if not catalog:
            raise ValueError('未找到配套素材')
        root = _data_root(audio)/'graphics'
        vox = read_chart(chart)
        self.visuals = bool(request.get('visuals',True))
        self.post = None
        self.width = min(1080 if movie else 720,max(180,int(request.get('width',432))))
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
                if self.bg.overlay == 'bg_mixxion_eff':
                    from .sdvx_post import PostEffects
                    self.post = PostEffects(vox)
            except Exception as exc:
                self.warnings.append(str(exc))
        self.cast_exit = None
        if model:
            from .sdvx_camera import exit_window, VN_EXIT
            exits = {}
            names = catalog['actors'] if model=='auto' else [model]
            commands = sorted(_events(vox,'LIVE2D'),key=lambda row:row[0])
            if model=='auto':
                self.cast_exit = exit_window(vox,((t,name) for t,name,_ in commands))
                if self.cast_exit:
                    exits = {_slot(raw):(t,_EXIT_TRAVEL[label]) for t,label,raw in commands if label in VN_EXIT}
                    commands = [row for row in commands if row[1] not in VN_EXIT]
            for idx, name in enumerate(names):
                if name not in catalog['models']:
                    continue
                try:
                    slot = catalog['actor_slots'][idx] if model=='auto' else 0
                    events = [(t,label) for t,label,raw in commands if model=='auto' and _slot(raw)==slot]
                    if model=='auto' and commands and not events and len(names)>1:
                        continue
                    actor = _Actor(root/'live2d'/name,events,slot)
                    actor.exit = exits.get(slot)
                    self.actors.append(actor)
                except Exception as exc:
                    self.warnings.append(str(exc))

            if self.actors:
                if model=='auto' and audio.stem.startswith('2406_'):
                    self.actors.reverse()  # back, Pilica, front
                self.cast = _Cast(self.actors,self.gpu,self.width,self.height)

    @property
    def foreground(self):
        return self.bg.foreground if self.bg else None

    def info(self):
        return dict(still=not self.bg and not self.actors, background=bool(self.bg),
                    models=len(self.actors), warnings=self.warnings)

    def render(self, seconds, poor_seconds=None, live_gauge=None, seek=False):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QImage, QPainter
        if not math.isfinite(seconds):
            return None
        t = max(0,seconds)
        key = (self.visuals, self.actor_scale, self.actor_offset, int(t*60+1e-7))
        if self.frame_key==key:
            return None
        w,h=self.width,self.height
        out = QImage(w,h,QImage.Format.Format_ARGB32_Premultiplied)
        out.fill(Qt.GlobalColor.transparent)
        painter = QPainter(out)
        try:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            over_cast = self.bg.draw(painter,out.rect(),t,self.visuals) if self.bg else None
            if self.cast:
                if self.visuals and self.cast_exit:
                    start,end = self.cast_exit
                    painter.setOpacity(max(0,min(1,(end-t)/(end-start))))
                if painter.opacity() > 0:
                    self.cast.draw(painter,t,self.visuals,self.actor_scale,self.actor_offset)
            if over_cast is not None:
                painter.setOpacity(1.)
                painter.drawImage(out.rect(),over_cast)
            if self.visuals and self.bg and 'bg_grace_on' in self.bg.roots:
                # Keep the combined BPL2 artwork behind the highway. A
                # single exposure adjustment preserves the AP2 transitions
                # and leaves the separately drawn notes and HUD untouched.
                painter.setOpacity(1.)
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
                painter.fillRect(out.rect(),QColor(0,0,0,102))
        finally:
            painter.end()
        if self.visuals and self.post:
            self.bg.foreground = self.post.apply(out,t,self.bg.foreground)
        self.frame_key=key
        return out

    def close(self):
        for item in [self.bg,self.cast,*self.actors,self.gpu]:
            if item:
                item.close()
