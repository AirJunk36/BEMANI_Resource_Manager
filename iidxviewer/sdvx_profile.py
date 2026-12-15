"""Optional SDVX player and Premium Time overlays drawn from local data."""
from bisect import bisect_right
from functools import lru_cache
from hashlib import blake2s
from pathlib import Path
from xml.etree import ElementTree
import math
import os
import random
import re

from PySide6.QtGui import QColor
from .sdvx_hud import (_Atlas, _archive, _edition, _image, _jacket, _open, _paint,
                       _place, _stamp, _text, _texture)


_RANKS = ('', '岳翔', '流星', '月衡', '瞬光', '天極', '烈風', '雷電', '麗華',
          '魔騎士', '剛力羅', '或帝滅斗', '暴龍天')
_GOALS = ('none', 'best', 'aaa', 'aaa_plus', 's', 'uc', 'puc')
_VF = (10, 12, 14, 15, 16, 17, 18, 19, 20)


def _time(path):
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


@lru_cache(maxsize=8)
def _cards(data, folder_stamp, db_stamp):
    """Index the installed AP images once. Never accept a texture path from XML."""
    folder = data/'graphics/ap_card'
    files, images, titles = {}, {}, {}
    if folder_stamp and folder.is_dir() and not folder.is_symlink():
        with os.scandir(folder) as paths:
            for entry in paths:
                if (re.fullmatch(r'ap_[a-z0-9_]+\.png', entry.name, re.I)
                        and entry.is_file(follow_symlinks=False)):
                    images[entry.name[:-4].lower()] = Path(entry.path)
    db = data/'others/appeal_card.xml'
    if images and db_stamp and not db.is_symlink() and db.stat().st_size < 32*1024*1024:
        try:
            raw = db.read_bytes()
            legacy = re.search(rb'shift[-_]?jis|cp932|sjis', raw[:120], re.I)
            root = ElementTree.fromstring(raw.decode('cp932' if legacy else 'utf-8', errors='replace'))
            for item in root.findall('card'):
                tex = item.findtext('info/texture', '').strip().lower()
                key = item.get('id','')
                if tex in images and key.isdecimal() and len(key) <= 8:
                    files[int(key)] = images[tex]
                    titles[int(key)] = item.findtext('info/title','').strip()[:100]
        except (OSError, ValueError, ElementTree.ParseError):
            pass
    # Keep local additions usable without inventing paths or modifying the DB.
    available = set(files.values())
    for name, path in images.items():
        if path in available:
            continue
        number = name[3:]
        index = int(number) if number.isdecimal() and len(number) <= 7 else 0
        if not index or index in files:
            index = 100_000_000 + int(blake2s(name.encode(),digest_size=3).hexdigest(),16)
        files[index] = path
        titles[index] = name
    menu = [dict(id=i, title=f'{i:04}  {titles.get(i,"")}'.strip() if i < 100_000_000
                 else titles[i]) for i in sorted(files)]
    return files, menu


def _choose(value, entries):
    if value == -1 or not entries:
        return -1
    if value == -2:
        return random.choice(entries)['id']
    return value if any(row['id'] == value for row in entries) else entries[0]['id']


@lru_cache(maxsize=24)
def _art(path, size, stamp, names):
    with _open(path) as package:
        return {k:img for k in names if (img := _texture(package,k)) is not None}


def _kit(folder, version):
    """Limit decoded art to the small UI parts. V7 inherits the V6 skill panel."""
    art = {}
    def read(name, keys, inherit=False):
        for v in range(version, 4 if inherit else version-1, -1):
            path = _archive(folder.parent/f'ver{v:02}',name)
            if path:
                art.update(_art(*_stamp(path), tuple(keys)))
                return
    if version == 5:
        read('game_nemsys_top', ['5pt_timer_win','5pt_option_win','5pt_option_b_on',
             '5pt_option_b_off','5pt_timer_num_colon','moni_flame01',
             *(f'5pt_timer_num_{i}' for i in range(10)),
             *('5pt_option_cha_'+g.replace('_plus','+') for g in _GOALS)])
        read('force', ['scouter_base_i_eab', *(f'emblem_{n:02}_i_eab' for n in range(1,11))])
    else:
        read('game_hud', ['pt_timer_win','pt_option_win', *('pt_result_icon_'+g for g in _GOALS)])
        read('force', ['font_force_s','waku_volforce_plate','star_silver_i_eab',
                       *(f'em6_s{n:02}_i_eab' for n in range(1,11))])
        if version == 6:
            read('play_data_small', ['stagemain_mine_base'])
        else:
            read('nameplate', ['base_player_info_bg','base_player_info_front'])
    read('psd_skill', [f'{prefix}{i:02}' for prefix in ('skill_','skill_back_panel_')
                       for i in range(len(_RANKS))], inherit=True)
    return art


def _goal(raw):
    if isinstance(raw, bool):
        return 'on' if raw else 'off'
    value = str(raw).strip().lower().replace('+','_plus')
    return value if value in _GOALS or value in ('on','off') else 'none'


def _premium(atlas, art, version, challenge, retry):
    # pt_timer, pt_option and the end_hud_in poses in hud_main.
    vivid = version == 5
    prefix = '5pt_' if vivid else 'pt_'
    timer = art.get(prefix+'timer_win')
    if timer is not None:
        x,y,w,h = ((20,595,172,62) if vivid else
                   (-9,573,222,62) if version == 6 else (19.5,673,212,28))
        atlas.add('timer',timer,(x,y,w,h))
        atlas.layout['timer_digits'] = ([x+45,y+30,108,28] if vivid else
                                        [113,601,90,22] if version == 6 else [133.5,675,96,24])
        for digit in (*'0123456789','colon'):
            symbol = art.get('5pt_timer_num_'+digit)
            if symbol is None:
                symbol = _image(40,52)
                with _paint(symbol) as painter:
                    _text(painter,':' if digit=='colon' else digit,(3,6,34,40),
                          atlas.number_faces,center=True)
            atlas.add('timer_'+digit,symbol)
    options = art.get(prefix+'option_win')
    if options is None:
        return
    panel = options.copy()
    with _paint(panel) as painter:
        for row,value in enumerate((_goal(challenge),_goal(retry))):
            if vivid:
                if row:
                    key = '5pt_option_b_'+('off' if value in ('off','none') else 'on')
                    rect = (171,48,56,18)
                else:
                    key = '5pt_option_cha_'+value.replace('_plus','+')
                    rect = (147,-1,70,48)
            else:
                key = 'pt_result_icon_'+value
                rect = (179,22+25*row,58,20) if version == 6 else (135,2+25*row,58,20)
            if key in art:
                _place(painter,art[key],rect)
            elif value != 'none':
                _text(painter,value.upper(),rect,atlas.number_faces,center=True,outline=True)
    x,y,split = (10,884,44) if vivid else (11,900,45) if version == 6 else (19,1005,25)
    for key,top,height in (('challenge',0,split),('retry',split,panel.height()-split)):
        atlas.add(key,panel.copy(0,top,panel.width(),height),(x,y+top,panel.width(),height))


def _skill(art, rank):
    return art.get(f'skill_back_panel_{rank:02}') or art.get(f'skill_{rank:02}')


def _rank_image(atlas, art, rank):
    frame = _skill(art,rank)
    if frame is not None and rank > 0:
        frame = frame.copy()
        with _paint(frame) as painter:
            _text(painter,_RANKS[rank],(52,11,160,42),atlas.text_faces,center=True,outline=True)
    return frame


def _force(atlas, art, vf, version):
    if not math.isfinite(vf) or vf < 0:
        return None
    vf = min(vf,99.999)
    group = 1+bisect_right(_VF,vf)
    if version == 5:
        image = _image(258,108)
        with _paint(image) as p:
            _place(p,art.get('scouter_base_i_eab'),(0,0,258,108))
            _place(p,art.get(f'emblem_{group:02}_i_eab'),(114,2,110,100))
            _text(p,f'{vf:.3f}',(10,24,108,27),atlas.number_faces,center=True,outline=True)
        return image
    modern = version >= 7
    image = _image(166,70) if modern else _image(100,44)
    with _paint(image) as p:
        if modern:
            _place(p,art.get('waku_volforce_plate'),(0,0,166,70))
        else:
            _place(p,art.get('font_force_s'),(40,6,56,12))
        _place(p,art.get(f'em6_s{group:02}_i_eab'),(3,3,62,52) if modern else (2,1,39,33))
        # force_playdate_s centers odd and even star counts independently.
        lo, hi = (0, *_VF, 21)[group-1:group+1]
        count = min(4, 1+int(4*(vf-lo)/(hi-lo)))
        center, y, step, size = (34,54.8,12.63,12.13) if modern else (22,33.63,8.06,7.74)
        for i in range(count):
            x = center+(i-(count-1)/2)*step-size/2
            _place(p,art.get('star_silver_i_eab'),(x,y,size,size))
        box = (69,50,94,16) if modern else (41,23,54,16)
        _text(p,f'{vf:.3f}',box,atlas.number_faces,center=True)
    return image


def _player(atlas, art, version, icon, name, rank, vf):
    card = _jacket(icon)
    badge = _rank_image(atlas,art,rank)
    force = _force(atlas,art,vf,version)
    if not (card or name or badge or force):
        return
    if version == 5:
        frame = (5,694,324,156)
        player = _image(324,156)
        name_box, picture = (117,27,200,23), (10,25,93,121)
        badge_box, vf_box = (112,59,202,56), (163,116,94,39)
    elif version == 6:
        frame = (0,680,336,212)
        player = _image(336,212)
        name_box, picture = (121,88,198,22), (10,64,98,124)
        badge_box, vf_box = (116,152,104,30), (223,146,102,45)
    else:
        frame = (14,710,285,285)
        player = _image(300,300)
        name_box, picture = (23,24,254,40), (7,79,147,188)
        badge_box, vf_box = (157,97,141,40), (157,156,141,60)
    with _paint(player) as p:
        if version == 5:
            _place(p,art.get('moni_flame01'),(0,0,324,156))
        elif version == 6:
            _place(p,art.get('stagemain_mine_base'),(0,0,336,212))
        else:
            for key in ('base_player_info_bg','base_player_info_front'):
                _place(p,art.get(key),(0,0,300,300))
        _place(p,card,picture)
        _place(p,badge,badge_box)
        _place(p,force,vf_box)
        _text(p,name,name_box,atlas.text_faces,outline=True)
    atlas.add('profile',player,frame)


def build_profile(audio, version, cache, avatar=1, player_id='PLAYER', rank=0, vf=0.0,
                  challenge='none', retry='none'):
    version, files = _edition(Path(audio),version)
    hud = files.get('game_hud')
    avatars, ranks, icons, art = [], [], {}, {}
    key = blake2s(str((audio,version,avatar,player_id,rank,vf,challenge,retry)).encode('utf8'),
                  digest_size=16).hexdigest()
    path = Path(cache)/('profile-'+key+'.bgra')
    if hud:
        data = hud.parents[2]
        art = _kit(hud.parent,version)
        icons, avatars = _cards(data,_time(data/'graphics/ap_card'),_time(data/'others/appeal_card.xml'))
        ranks = [dict(id=i,title=f'{i:02}  {name}'.strip()) for i,name in enumerate(_RANKS)
                 if _skill(art,i) is not None]
    avatar, rank = _choose(avatar,avatars), _choose(rank,ranks)
    with path.open('wb') as out:
        atlas = _Atlas(out,hud.parent.parent/'font' if hud else Path(cache))
        if hud:
            _premium(atlas,art,version,challenge,retry)
            _player(atlas,art,version,icons.get(avatar),str(player_id).strip()[:24],rank,vf)
    return dict(path=str(path),key=key,version=version,sprites=atlas.sprites,layout=atlas.layout,
                avatars=avatars,ranks=ranks,avatar=avatar,rank=rank)
