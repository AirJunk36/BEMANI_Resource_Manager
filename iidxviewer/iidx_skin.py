"""Local IIDX play screen atlas, in 1920 × 1080 coordinates.

Keep the native AFP geometry for the static art. The host replaces the AFP's
sample numbers, character and labels with live chart data. No song or external
edition is consulted when resolving a texture.
"""
from collections import defaultdict
from contextlib import closing
from functools import lru_cache
from hashlib import blake2s
import os
import re
import struct
from pathlib import Path
from tempfile import NamedTemporaryFile

from .engines import PE
from .resources import open_package
from .sdvx_hud import (_Atlas, _bounds, _image, _movies, _open, _paint, _stamp,
                       _texture, SceneRenderer, qimage)


_DIFFICULTIES = ('beginner', 'normal', 'hyper', 'another', 'leggendaria')
_DIGITS = dict(score='playm_sco', bpm='playm_bpm', speed='playm_hs_', percent='playm_gg_')
_FRAME = {
    'marker': 'playm_music_point', 'speed_dot': 'playm_hs_dot', 'level_prefix': 'txt_lv_dot',
    **{f'{name}_{n}': f'{stem}{n:02}' for name, stem in _DIGITS.items() for n in range(10)},
    **{f'level_{n}': f'lvlnum_{n:02}' for n in range(1, 13)},
    **{name + suffix: 'playm_' + name + suffix
       for name in _DIFFICULTIES for suffix in ('', '_dp')},
}
_KEYS = {'white': 'siro', 'black': 'ao', 'turn': 'turn'}
_JUDGES = {'white': 'w', 'pink': 'p', 'blue': 'b'}
_COMBO = {'g': 'w', 'r': 'p', 'b': 'b'}
_PACKS = {
    'gameparts': dict(red_line='playm_red_line', line='playm_line',
                      gauge_1p='playm_gauge_normal_1p', gauge_2p='playm_gauge_normal_2p'),
    'notes00': {'note_' + key: 'notes_' + key for key in _KEYS},
    'notes_cn00': {
        f'hold_{key}_{part}': ('notes_bss_' if key == 'turn' else f'notes_cn_{key}_') + part
        for key in _KEYS for part in ('start', 'end', 'beam0', 'beam1', 'beam2')
    },
    'beam00': {'beam_' + key: 'playm_bar_' + key for key in _KEYS},
    'judge': {
        **{'judge_' + key: 'judge_p_great_' + key for key in _JUDGES},
        **{f'combo_{n}{c}': f'judge_combo_{n}{c}' for c in _COMBO for n in range(10)},
    },
    'exp00': {f'exp_{n}': f'exp00_{n:02}' for n in range(9)},
}
_OLD_PARTS = {
    'line': 'line', 'red_line': 'red_line',
    'beginner': 'm_begin', 'normal': 'm_normal', 'hyper': 'm_hyper', 'another': 'm_ano',
    'gauge_1p': 'gauge_normal_1p', 'gauge_2p': 'gauge_normal_2p',
    **{'note_' + key: 'obj_' + stem for key, stem in _KEYS.items()},
    **{'beam_' + key: 'bar_' + stem for key, stem in _KEYS.items()},
    **{'judge_' + key: 'great_' + stem for key, stem in _JUDGES.items()},
    **{f'combo_{n}{c}': f'combo_{n}{stem}' for c, stem in _COMBO.items() for n in range(10)},
}

# Only these fields use placeholder textures. Other text in the frame is static.
_FIELDS = {
    'usr_l_music': 'title', 'usr_artist_name': 'artist', 'usr_turn00': 'turn', 'turn00': 'turn',
    'usr_gg_1p': 'gauge', 'usr_gg_2p': 'gauge', 'lvlnum_12': 'level',
    'playm_music_point': 'progress', 'playm_hs_dot': 'speed',
    'playm_gg_01': 'percent',
    **{stem + '00': key for key, stem in _DIGITS.items()},
    'txt_lv_dot': 'level_prefix',
    **{'playm_' + d + suffix: 'difficulty' for d in _DIFFICULTIES for suffix in ('', '_dp')},
}
_LANES = {'lane_1p', 'lane_2p', 'sp_lane_1p', 'sp_lane_2p'}
_MOVIES = {'1p_frame', '2p_frame', 'center_frame_sp', 'center_frame_wide_1p',
           'center_frame_wide_2p', 'center_frame_2pp', 'center_frame_dp_1p',
           'center_frame_dp', 'dp_frame_1p', 'dp_frame', 'center_frame_dp_2p', 'dp_frame_2p'}


def _union(rects):
    x, y = min(r[0] for r in rects), min(r[1] for r in rects)
    return [x, y, max(r[0] + r[2] for r in rects) - x, max(r[1] + r[3] for r in rects) - y]


def _layer(package, anim, mode, fields):
    """Render the start of the idle loop. 720p editions have separate wide
    backgrounds. The newer centered SP movie shifts by half a player's deck.
    """
    _, width, _, height = anim.movie.rect
    if (width, height) not in ((1920, 1080), (1280, 720)):
        raise ValueError('Unexpected IIDX frame size')
    # Only the centered AFP needs translation. The wide layouts already
    # include their offset and must stay in their original coordinates.
    offset = 0
    if anim.name in ('center_frame_sp','center_frame_2pp'):
        amount = 52.5 if width == 1280 else 63 if anim.name == 'center_frame_2pp' else 271
        offset = amount if mode == '1p' else -amount
    scale = 1920 / width
    frame = next((n for n, label in anim.timeline.labels if label == 'loop'), 0)
    with closing(SceneRenderer(package, anim)) as renderer:
        renderer.scene.playback.driven = True
        renderer.scene.export_rect = (0, width, 0, height)
        draws = []
        for draw in renderer.scene.draws(frame):
            if not draw.vertices or draw.multiply[-1] <= 0:
                continue
            name = draw.texture
            x, y, w, h = _bounds(draw)
            rect = [x * scale + offset, y * scale, w * scale, h * scale]
            if not name:
                if anim.name.startswith('center_frame_') and w > 200 and abs(w * .75 - h) < 1:
                    fields['movie'].append(rect)
                continue
            if name == 'txt_music_progress_e':
                fields['marker_end'].append(rect)
            if mode == 'dp' and name in ('qpr_bg', 'qpro_bg', 'qpro_usr'):
                continue
            if name in _LANES:
                fields['lane'].append(rect)
            elif name in _FIELDS:
                fields[_FIELDS[name]].append(rect)
                continue
            elif name.startswith('usr_') or name in ('qpro_usr', 'playm_gg_hyphen'):
                continue
            elif offset and name in ('score','maxcombo','playm_score','playm_maxcombo',
                                     'sco_waku_1p','sco_waku_2p') and (x < width / 2) != (mode == '1p'):
                continue
            draws.append(draw)
        if width == 1280 and not anim.name.startswith('center_'):
            # In tricoro and PENDUAL the artwork is external, but the
            # deck's named clips still carry the exact three anchors.
            need_percent = not fields.get('percent')
            for clip in renderer.scene.playback.frame(frame).children.values():
                name = clip.name or ''
                if name in ('diff_1p', 'diff_2p') and not fields.get('difficulty'):
                    # tricoro supplies this sprite at runtime. The opposite
                    # deck measures from its right edge (a 161 px cell).
                    cx, cy = clip.spec['position']
                    ox, oy = clip.spec.get('origin', (0, 0))
                    fields['difficulty'].append([(cx-ox)*scale, (cy-oy)*scale, 161*scale, 25*scale])
                if not need_percent or not (re.fullmatch(r'percent_[12]p_[012]', name) or name in ('gg_bar_1p', 'gg_bar_2p')):
                    continue
                cx, cy = clip.spec.get('position', (0, 0))
                ox, oy = clip.spec.get('origin', (0, 0))
                if name.startswith('percent'):
                    w, h = (29, 22) if oy == 11 else (2 * ox, 2 * oy)
                    if w > 0 and h > 0:
                        fields['percent'].append([(cx-ox)*scale, (cy-oy)*scale, w*scale, h*scale])
                else:
                    fields['gauge'] = [[(cx-ox)*scale, (cy-oy)*scale, 300*scale, 21*scale]]
        return renderer.render(frame, (1920, 1080), draws=draws), offset


def _layout(mode, fields, hd, graph=False, tricoro=False):
    """Collapse sample digit cells, preserving distinct decks and movies."""
    dp = mode == 'dp'
    result = {}
    markers = fields.pop('marker_end',[])
    for key, rects in fields.items():
        if key == 'progress':
            # PENDUAL and HEROIC VERSE mark only the first position.
            # The sprite's own height is not the length of the track.
            def track(x, y, w, h):
                end = 720
                if markers:
                    stop = min(markers, key=lambda r: abs(r[0] - x))
                    end = stop[1] + stop[3] / 2
                return [x, y, w, max(h, end - y)]
            rects = [track(*r) for r in rects]
        rects = sorted(rects)
        if key == 'percent' and len(rects) == 3:
            # The hundreds slot is closer to the tens slot. Preserve each
            # percent node's placement, including transparent glyph padding.
            for i, cell in enumerate(rects):
                result[f'percent_{i}_{mode}'] = cell
        if dp and key in ('lane', 'turn', 'progress'):
            result[key + '_dp_l'] = rects[0]
            result[key + '_dp_r'] = rects[-1]
            if key == 'lane':
                continue
        if key in ('title', 'artist') and dp:
            rect = [*rects[0][:2], min(rects[0][2], 350, 1920-rects[0][0]), rects[0][3]]
        elif key in ('level', 'level_prefix', 'difficulty', 'movie', 'progress', 'turn'):
            rect = rects[-1 if mode == '2p' else 0]
        elif not hd and key in ('score', 'bpm'):
            # Some legacy AFP files mark only cell zero of the counter.
            if key == 'score' and mode == '2p':
                rects.reverse()
            if key == 'score' and graph and not dp:
                rects = sorted(rects[:2],key=lambda r:r[1])
            x, y, w, h = rects[0]
            if key == 'score':
                result['maxcombo_' + mode] = [*rects[-1][:2], w * 4, h]
            rect = [x, y, w * (4 if key == 'score' else 3), h]
        else:
            rect = _union(rects)
        result[key + '_' + mode] = rect

    if dp:
        result.setdefault('lane_dp_l', [455, 0, 440, 728])
        result.setdefault('lane_dp_r', [1025, 0, 440, 728])
        if len(fields.get('movie', ())) == 4:
            windows = sorted(fields['movie'])
        elif hd:
            windows = [[x, y, 345.59, 259.19] for x in (23, 1551) for y in (253, 547)]
        else:
            # The original 720p stage repeats the movie every 1026 × 320
            # logical pixels and crops the same frame to each opening.
            # BISTROVER has a title strip below the lower pair of videos.
            stop = result.get('title_dp', [0, 0])[1]
            height = stop - 547.5 if 547.5 < stop < 1012.5 else 465
            windows = [[x, y, 345, height if y > 500 else 465]
                       for x in (18, 1557) for y in (67.5, 547.5)]
        _dp_movies(result, windows)
    else:
        result.setdefault('lane_' + mode, [71 if mode == '1p' else 1409, 0, 440, 728])
    if not hd:
        _sd_fields(result, mode, graph, tricoro)
    return {key: [round(v, 2) for v in rect] for key, rect in result.items()}


def _dp_movies(layout, windows):
    layout['movie_dp'] = windows[0]
    for index, window in enumerate(windows[1:], 1):
        layout[f'movie_{index}_dp'] = window


def _sd_fields(result, mode, graph, tricoro):
    # 20–24 store blank panels without any sample digits.
    if mode == 'dp':
        result.setdefault('progress_dp_l', [388.5, 12, 99, 708])
        result.setdefault('progress_dp_r', [1432.5, 12, 99, 708])
        result.setdefault('turn_dp_l',[467,768,37.5,37.5])
        result.setdefault('turn_dp_r',[1418,768,37.5,37.5])
        defaults = dict(gauge=(735, 888, 450, 31), bpm=(895, 958, 132, 33),
                        score=(453, 964, 180, 33), maxcombo=(1260,964,180,33), speed=(1352, 909, 105, 21),
                        percent=(902, 775, 89, 27), difficulty=(448, 878, 208, 35))
    else:
        left = mode == '1p'
        center = (1012.5 if left else 907.5) if graph else (1222 if left else 698)
        defaults = dict(progress=(0 if left else 1821, 12, 99, 708),
                        difficulty=(278 if left else 1420, 981, 210, 42),
                        gauge=(49 if left else 1421, 896, 450, 31),
                        percent=(371 if left else 34 + 1400, 854, 105, 26),
                        speed=(398 if left else 1558, 942, 93, 27),
                        bpm=(center - 66, 964, 132, 33),
                        turn=(83 if left else 1800, 768, 37.5, 37.5),
                        score=(center + (-504 if left else 327), 977, 180, 33),
                        maxcombo=(center + (327 if left else -504), 977, 180, 33))
        if graph:
            defaults.update(score=(719 if left else 1041, 111, 174, 28),
                            maxcombo=(747 if left else 1008, 156, 174, 28))
    if tricoro:
        if mode == 'dp':
            defaults.update(score=(411,940,171,30),maxcombo=(1312,940,171,30),
                            bpm=(894,928,132,32),percent=(903,837,105,26),
                            speed=(1349,1016,105,24),gauge=(736,878,449,30))
        else:
            defaults.update(gauge=(50 if left else 1422,916,449,30),
                            percent=(371 if left else 1440,881,105,26),
                            speed=(398 if left else 1423,994,93,21),
                            difficulty=(60 if left else 1670,995,185,30))
            if graph:
                defaults.update(score=(637 if left else 1119, 75, 160, 28),
                                maxcombo=(701 if left else 1055, 132, 160, 28),
                                bpm=(center - 63, 1028, 126, 28))
            else:
                defaults.update(score=(1209 if left else 507, 990, 160, 28),
                                maxcombo=(1701 if left else 182, 990, 160, 28),
                                bpm=(972 if left else 1090, 990, 125, 28))
    for key, rect in defaults.items():
        result.setdefault(key + '_' + mode, rect)


def _frames(package, atlas, graph=False):
    movies = _movies(package, _MOVIES)
    tricoro = 'center_frame_dp' in movies and 'center_frame_dp_1p' not in movies
    for mode in ('1p', '2p', 'dp'):
        if mode == 'dp':
            center = movies.get('center_frame_dp_1p') or movies.get('center_frame_dp')
            deck = movies.get('dp_frame_1p') or movies.get('dp_frame')
        else:
            wide = movies.get('center_frame_wide_' + mode)
            center = movies.get('center_frame_2pp') if graph and not wide else None
            center = center or (wide if not graph else None) or movies.get('center_frame_sp') or wide
            deck = movies.get(mode + '_frame')
        if not center or not deck:
            continue
        hd = center.movie.rect[1] == 1920
        fields = defaultdict(list)
        canvas = _image(1920, 1080)
        with _paint(canvas) as painter:
            image, dx = _layer(package, center, mode, fields)
            if graph and mode != 'dp':
                # Keep the movie bezel separate: when switching sides, it
                # slides behind the score panel but not the player's deck.
                direction = 1 if mode == '1p' else -1
                width = 961 if hd else 975
                x = (541 if hd else 525) if direction > 0 else (418 if hd else 420)
                shift = 417 if hd else 420
                atlas.layout['graph_motion_'+mode] = [x, width, direction*shift, -direction*width]
                atlas.add('center_'+mode, image.copy(round(x-dx), 0, width, 1080))
            else:
                painter.drawImage(round(dx), 0, image)
            image, dx = _layer(package, deck, mode, fields)
            painter.drawImage(round(dx), 0, image)
        atlas.add('frame_' + mode, canvas)
        atlas.layout.update(_layout(mode, fields, hd, graph, tricoro))
    if graph and 'center_frame_dp_2p' in movies and 'dp_frame_2p' in movies:
        fields = defaultdict(list)
        canvas = _image(1920, 1080)
        with _paint(canvas) as painter:
            for key in ('center_frame_dp_2p', 'dp_frame_2p'):
                image, dx = _layer(package, movies[key], 'dp', fields)
                painter.drawImage(round(dx), 0, image)
        atlas.add('frame_dp_right', canvas)
        hd = movies['center_frame_dp_2p'].movie.rect[1] == 1920
        for key, rect in _layout('dp', fields, hd, graph, tricoro).items():
            if not key.startswith('movie') and key.endswith('_dp'):
                atlas.layout[key+'_right'] = rect


# 640×480 decks bake the % sign into the frame. The digit strips share
# one size per generation, but each bezel has its own origin.
_LEGACY_PERCENT = {
    12: (530, 1281, 795, 904, 748),
    14: (525, 1246, 799, 904, 748),
    16: (537, 1244, 811, 904, 757),
    18: (510, 1229, 784, 894, 752),
    19: (508, 1231, 783, 896, 752),
}


def _legacy_percent(atlas, version):
    x1, x2, y, xd, yd = _LEGACY_PERCENT.get(version, _LEGACY_PERCENT[16])
    for side, left, top in (('1p', x1, y), ('2p', x2, y), ('dp', xd, yd)):
        if version >= 18:
            offsets = (0, 30, 70) if side == 'dp' else (0, 36, 84) if version == 19 else (0, 39, 87)
            width, height = (50 if side == 'dp' else 60), 40.5
        else:
            offsets, width, height = (0, 27, 66), 39, 38.25
        for i, dx in enumerate(offsets):
            atlas.layout[f'percent_{i}_{side}'] = [left+dx, top, width, height]
        atlas.layout['percent_'+side] = [left, top, offsets[-1]+width, height]


def _legacy_gauge(atlas, package):
    # Early releases store a single lit cell of each colour.
    cells = [package.texture(key) for key in ('GAUGE_G', 'GAUGE_R')]
    if not all(cells):
        return
    normal, clear = map(qimage, cells)
    strip = _image(200, 15)
    with _paint(strip) as painter:
        for i in range(50):
            painter.drawImage(4*i, 0, normal if i < 39 else clear)
    atlas.add('gauge_1p', strip)
    atlas.add('gauge_2p', strip.mirrored(True, False))


def _legacy_judges(layout, version):
    # The original 640×480 stage stretches independently in X and Y.
    # On IDX-era screens the two origins move by different amounts as the
    # count grows. The BIN-era renderer centres the combined run instead.
    for side, left, centre in (('1p', 46, 97), ('2p', 492, 542),
                               ('dp_l', 174, 225), ('dp_r', 364, 414)):
        for count in range(1, 6):
            if version >= 18:
                great = centre - (77 + 4 + 16 * count) // 2
                first = great + 81
            else:
                great = left - 7 * (count - 1)
                first = left + 85 - 9 * (count - 1)
                if version == 14 and side == '2p' and count == 5:
                    great = 466
            layout[f'judge_{side}_{count}'] = [great * 3, 235 * 2.25, first * 3, 16 * 3]


def _legacy_info(layout, version):
    # On pre-HD decks STAGE stays on the left and the difficulty stays
    # on the right, including SP on the 1P side. IDX anchors are centres.
    for side in ('1p', '2p', 'dp'):
        dp = side == 'dp'
        if version >= 18:
            x, y, w, h = 412, 442 if version == 19 else 441, 72, 16
            hx = (208 if version == 19 else 207) if side == '1p' else 459
            speed = (hx, y - 19, 26, 10)
        elif version <= 12:
            x, y, w, h = 408, 426, 70, 14
            speed = None
        elif version <= 15:
            x, y, w, h = 410, 440, 70, 14
            speed = (158 if side == '1p' else 412, 415, 70, 9)
        else:
            x, y, w, h = (412, 445, 70, 14) if dp else (408, 443, 70, 14)
            speed = (466, 419, 16, 7) if dp else (212 if side == '1p' else 465, 417, 16, 7)
        layout['difficulty_' + side] = [3*x, 2.25*y, 3*w, 2.25*h]
        if speed:
            sx, sy, sw, sh = speed
            layout['speed_' + side] = [3*sx, 2.25*sy, 3*sw, 2.25*sh]


def _legacy_frames(package, atlas, version):
    _legacy_percent(atlas, version)
    _legacy_judges(atlas.layout, version)
    _legacy_info(atlas.layout, version)
    # Pre-HD frames draw both decks together on a 640 × 480 logical stage.
    for anim in package.animations:
        name = anim.name.lower()
        if name not in ('single', 'double'):
            continue
        with closing(SceneRenderer(package, anim)) as renderer:
            if renderer.scene.playback:
                renderer.scene.playback.driven = True
            renderer.scene.export_rect = (0, 640, 0, 480)
            frame = (next((i for i,label in anim.timeline.labels if label == 'loop'),0)
                     if hasattr(anim,'timeline') else max(0,anim.length-1))
            draws = [d for d in renderer.scene.draws(frame)
                     if d.texture and not d.texture.lower().endswith(('key_white_blue','key_brack_blue'))]
            image = renderer.render(frame, (1920, 1080), draws=draws)
        if name == 'double':
            atlas.add('frame_dp', image)
            _dp_movies(atlas.layout, [[x, y, 348, 400.5] for x in (54, 1518) for y in (65.25, 497.25)])
            atlas.layout.update(lane_dp_l=[456, 0, 438, 729], lane_dp_r=[1026, 0, 438, 729],
                                turn_dp_l=[454,755,48,45], turn_dp_r=[1418,755,48,45],
                                gauge_dp=[672, 855, 576, 30],
                                score_dp=[162, 951, 184, 26], maxcombo_dp=[1528,951,184,26],
                                bpm_dp=[909, 992, 102, 25])
        else:
            atlas.add('frame_1p', image)
            atlas.sprites['frame_2p'] = atlas.sprites['frame_1p']
            for side in ('1p', '2p'):
                left = side == '1p'
                layout = dict(lane=[72 if left else 1410, 0, 438, 729],
                              turn=[70 if left else 1802,755,48,45],
                              movie=[516, 112, 888, 666], gauge=[73 if left else 1252, 858, 594, 30],
                              score=[180 if left else 1556, 938, 184, 26],
                              maxcombo=[230 if left else 1506, 972, 184, 26],
                              bpm=[909, 994, 102, 25])
                atlas.layout.update({k + '_' + side: v for k, v in layout.items()})


def _source(folder, name):
    for filename in (name + '.ifs', name + '.bin', name + '/system.idx'):
        file = folder / filename
        if not file.parent.is_symlink() and not file.is_symlink() and file.is_file():
            return file


def _names(data):
    """Read only the three play customization label tables from the local PE."""
    pe = PE(data)
    if pe.arch != 'x64':
        return {}
    sections = {name:(rva,offset,size) for name,rva,_,offset,size in pe.sections}
    rva, offset, size = sections['.rdata']
    base = struct.unpack('<Q', pe.read(pe.u32(60)+48,8))[0] + rva - offset
    _, start, length = sections['.data']
    pointers = pe.read(start,length)
    # Each category's first two entries uniquely identify its pointer array.
    # Neither their positions nor the number of labels is fixed across releases.
    names = {}
    for part, first, second, limit in (('judge','デジタル','スマート',100),
                                       ('turn','トラン','JOJO',100),
                                       ('lane','SigSig','内部フレーム',1000)):
        labels = ['デフォルト',first,second]
        addresses = [data.find(b'\0'+s.encode('cp932')+b'\0',offset,offset+size)+1 for s in labels]
        if not all(addresses):
            continue
        at = pointers.find(struct.pack('<QQQ',*(base+p for p in addresses)))
        if at < 0:
            continue
        result = []
        for pos in range(at, min(at+8*limit,len(pointers)-7), 8):
            point = struct.unpack_from('<Q',pointers,pos)[0] - base
            if not offset <= point < offset+size:
                break
            end = data.find(b'\0',point,min(point+192,offset+size))
            if end <= point:
                break
            title = data[point:end].decode('cp932','replace').replace('\t',' ')
            if not title.isprintable() or title == '通常ノーツ' or (result and title == 'デフォルト'):
                break
            result.append(title)
        names[part] = result
    return names


@lru_cache(maxsize=8)
def _labels(path, size, stamp, slot):
    if size > 64*1024*1024:
        return {}
    data = path.read_bytes()
    if f'/data/info/{slot}/'.encode() not in data or b'playcus_list_01' not in data:
        return {}
    return _names(data)


def _custom_names(folder, slot):
    if slot not in ('0','1'):
        return {}
    from .iidx_editions import _catalog
    version = _catalog(folder.parent,slot)
    game = folder.parent.parent
    for name in dict.fromkeys((f'bm2dx{version}', 'bm2dx', 'bm2dx1', 'bmiidx')):
        dll = game/(name+'.dll')
        try:
            if dll.is_file() and not dll.is_symlink():
                if result := _labels(*_stamp(dll), slot):
                    return result
        except (OSError,ValueError,KeyError,struct.error,OverflowError):
            continue
    return {}


@lru_cache(maxsize=8)
def _inventory(folder, modified):
    files = {'judge':{}, 'turn':{}, 'lane':{}}
    with os.scandir(folder) as entries:
        for file in entries:
            match = re.fullmatch(r'((?:judge|turn)(\d{2})|lane(\d{3})(_anim)?)\.(ifs|bin)',file.name)
            if not match or not file.is_file(follow_symlinks=False):
                continue
            kind = 'lane' if match[3] else match[1][:-2]
            files[kind][int(match[2] or match[3])] = bool(match[4])
    return files


@lru_cache(maxsize=8)
def _index_covers(path, size, stamp):
    # Older games store all lane covers in gameparts. Only the cell names
    # are needed for the picker, so leave the texture pages compressed.
    from .legacy_idx import parse_index
    if size > 16 * 1024 * 1024:
        return {}
    try:
        names = parse_index(path.read_bytes()).cell_names
    except (ValueError, IndexError, OSError, struct.error):
        return {}
    covers = {int(name[4:]): name for name in names if re.fullmatch(r'LANE\d{2}', name)}
    if 'LANE_COVER' in names:
        covers[0] = 'LANE_COVER'
    return covers


def choices(directory: Path):
    """Index filenames once per local art folder. Only the selected pack is opened."""
    directory = Path(directory)
    folder = directory.parent if directory.name in ('0','1') else directory
    result = dict(judge=[], turn=[], lane=[])
    if folder.is_symlink() or directory.is_symlink():
        return result
    try:
        files = _inventory(folder,folder.stat().st_mtime_ns)
        labels = _custom_names(folder,directory.name)
        if not files['lane'] and directory.name not in ('0', '1'):
            source = _source(directory, 'gameparts')
            if source and source.suffix == '.idx':
                files = dict(files, lane=dict.fromkeys(_index_covers(*_stamp(source)), False))
    except OSError:
        return result
    for kind, items in files.items():
        names = labels.get(kind,())
        for index, animated in sorted(items.items()):
            label = f'{index:03}' if kind == 'lane' else f'{index:02}'
            if index < len(names):
                label += ' · ' + names[index]
            item = dict(id=index, label=label)
            if animated:
                item['still'] = True
            result[kind].append(item)
    return result


def _sources(directory, version, frame, *, judge=0, turn=0, lane=0, graph=False):
    split = directory.name in ('0', '1')
    root = directory.parent if split else directory
    if directory.is_symlink() or root.is_symlink() or not directory.is_dir():
        return {}
    if split and not version:
        from .iidx_editions import _catalog
        version = _catalog(root.parent, directory.name)
    result = {}
    if not split or (version and version % 2 == int(directory.name)):
        name = f'gmframe{version:02}' if split else 'gmframe0'
        path = _source(root, name)
        if path and (not frame or Path(frame) == path):
            result['frame'] = path
    # Pendual's variants contain both the label artwork and the coordinates
    # for that artwork. Mixing them with the blank frame displaces the level.
    if not split and version == 22 and 'frame' in result:
        alt = _source(root, 'gmframe0_00') or _source(root, 'gmframe0_01')
        if alt:
            result['frame'] = alt
            result['fallback_frame'] = path
    for name in _PACKS:
        if name == 'judge':
            continue
        if path := _source(directory if name == 'gameparts' else root, name):
            result[name] = path
    for name, number in (('judge',judge),('turn',turn),('lane',lane)):
        if name == 'lane' and number == -1:
            continue
        stem = f'lane{int(number):03}' if name == 'lane' else f'{name}{int(number):02}'
        path = _source(root,stem)
        if not path and name == 'lane':
            path = _source(root,stem+'_anim')
        if not path and number:
            path = _source(root,'lane000' if name == 'lane' else name+'00')
        if path:
            result[name] = path
    if graph and (path := _source(directory,'graph')):
        result['graph'] = path
        if path.suffix == '.ifs':
            # Some games already carry their default labels inside graph.ifs.
            # An optional regional pack should only supply missing labels.
            for suffix in ('j', 'a', 'k'):
                labels = _source(directory, 'graph_'+suffix)
                if labels is not None:
                    result['graph_labels'] = labels
                    break
            folder = root.parent/'font'
            hd = version >= 27
            font = folder/('df-gokubutogothic-w12.ttc' if hd else 'df-heiseigothic-w7.ttc')
            if not folder.is_symlink() and not font.is_symlink() and font.is_file():
                result['graph_font'] = font
    return result


def _animated_cover(package, name):
    anim = _movies(package,{name}).get(name)
    if not anim:
        return None
    with closing(SceneRenderer(package,anim)) as renderer:
        renderer.scene.playback.driven = True
        start = next((i for i,label in anim.timeline.labels if label == 'loop'),0)
        return renderer.render(min(start+30,len(anim.timeline.frames)-1),(432,724))


def _append(atlas, name, path, *, version=0, graph=False, lane=0):
    if name == 'graph_font':
        from .iidx_graph import _graph_font
        _graph_font(atlas, path, path.name == 'df-gokubutogothic-w12.ttc')
        return
    old = path.suffix != '.ifs'
    source = closing(open_package(path, external={'mode': 'off'})) if old else _open(path)
    with source as package:
        if name == 'graph_labels':
            from .iidx_graph import append_graph_labels
            append_graph_labels(atlas, package)
            return
        if name == 'graph':
            if old:
                from .iidx_legacy_graph import append_legacy_graph
                append_legacy_graph(atlas, package, version)
            else:
                from .iidx_graph import append_graph
                append_graph(atlas, package, version)
            if 'graph_dp' in atlas.layout:
                for original, alternate in (('movie_2_dp', 'movie_right_dp'),
                                            ('movie_3_dp', 'movie_right_1_dp')):
                    if original in atlas.layout:
                        atlas.layout[alternate] = atlas.layout.pop(original)
            return
        if name == 'frame':
            if old:
                _legacy_frames(package, atlas, version)
                return
            _frames(package, atlas,graph)
            names = _FRAME
        elif name == 'lane':
            if path.stem.endswith('_anim'):
                atlas.add('cover',_animated_cover(package,path.stem))
                return
            names = {'cover':path.stem}
        elif name == 'turn':
            names = {'turn':path.stem+('_01' if old else '')}
        elif name == 'gameparts' and old:
            indexed = path.suffix == '.idx'
            if indexed:
                _legacy_gauge(atlas, package)
            names = {**_OLD_PARTS, **{f'{key}_{n}': stem + (str(n) if indexed and key == 'score' else f'{n:02}')
                     for key, stem in (('score', 'sco'), ('bpm', 'bpm'), ('percent', 'par')) for n in range(10)}}
            if path.suffix == '.idx' and lane != -1:
                covers = _index_covers(*_stamp(path))
                if tex := covers.get(lane, covers.get(0)):
                    names = dict(names, cover=tex)
        else:
            names = _PACKS[name]
            # tricoro stores shared counters and the progress point here.
            if name == 'gameparts' and 'tex/playm_music_point.png' in package.files:
                names = {**_FRAME, **names}
                if version == 20:
                    names.update({f'percent_dp_{n}': f'playm_gg_dp_{n:02}' for n in range(10)})
        for key, tex in names.items():
            if key in atlas.sprites:
                continue
            if old:
                if name == 'gameparts':
                    tex = tex.upper() if path.suffix == '.idx' else '_' + tex
                source_image = package.texture(tex)
                if source_image:
                    atlas.add(key, qimage(source_image))
            else:
                atlas.add(key, _texture(package, tex))


def _difficulty_cells(atlas, version):
    # Some packs use different widths for each badge. Keep the original
    # alignment point when replacing the AFP's sample with the chosen chart.
    legacy = 'judge_1p_1' in atlas.layout
    for side in ('1p', '2p', 'dp', 'dp_right'):
        cell = atlas.layout.get('difficulty_' + side)
        if not cell:
            continue
        x, y, width, height = cell
        if version == 20:
            anchor = 1 if side == '2p' else 0
        elif legacy or (version == 27 and side in ('1p', '2p')):
            anchor = .5
        else:
            anchor = 0
        for name in _DIFFICULTIES:
            sprite = atlas.sprites.get(name + '_dp') if side.startswith('dp') else None
            sprite = sprite or atlas.sprites.get(name)
            if not sprite:
                continue
            actual = sprite[1] * (3 if legacy else height / sprite[2])
            if abs(actual - width) > .01:
                atlas.layout[f'difficulty_{name}_{side}'] = [x + (width - actual) * anchor, y, actual, height]


def build_skin(directory: Path, cache: Path, version=0, frame=None, *, judge=0, turn=0, lane=0, graph=False) -> dict:
    """Build from one selected game and slot, using only its own shared packs."""
    files = _sources(Path(directory),version,frame,judge=judge,turn=turn,lane=lane,graph=graph)
    if not files:
        return {}
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    stamps = [_stamp(p) for p in files.values()]
    if 'gameparts' in files and files['gameparts'].suffix == '.idx':
        stamps.append(('cover', lane))
    key = blake2s(str((version, stamps)).encode('utf-8'), digest_size=16).hexdigest()
    path = cache / f'iidx-{key}.bgra'
    with NamedTemporaryFile(dir=cache, suffix='.part', delete=False) as out:
        temp = Path(out.name)
        try:
            atlas = _Atlas(out, cache)
            for name, source in files.items():
                if name == 'fallback_frame':
                    if 'frame_1p' in atlas.sprites:
                        continue
                    name = 'frame'
                try:
                    _append(atlas, name, source, version=version, graph='graph' in files, lane=lane)
                except (ValueError, OSError, RuntimeError, KeyError, IndexError):
                    # Optional or damaged archives must not disable other parts.
                    continue
            out.close()
            if not atlas.sprites:
                return {}
            _difficulty_cells(atlas, version)
            temp.replace(path)
            return dict(key=key, path=str(path), sprites=atlas.sprites, layout=atlas.layout)
        finally:
            out.close()
            temp.unlink(missing_ok=True)
