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

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QGuiApplication, QLinearGradient, QPainterPath, QPen, QPolygonF
from .render import label_font
from .sdvx_metadata import crew_title
from .sdvx_hud import (_Atlas, _archive, _edition, _image, _jacket, _open, _paint,
                       _place, _stamp, _text, _texture, _fonts, _song_data)


_RANKS = ('', '岳翔', '流星', '月衝', '瞬光', '天極', '烈風', '雷電', '麗華',
          '魔騎士', '剛力羅', '或帝滅斗', '暴龍天')
_RANK_INK = (
    (0xADF2F2F2, 0xDA9B9B9B, 0xF4ECECEC, 0xF0C2C2C2),
    (0xFFFFC89B, 0xFFFFC89B, 0xFFFBD8C5, 0xFFDC956E),
    (0xFFF8F7CB, 0xFFFFFFFF, 0xFFCDB11F, 0xFFFFFF6B),
)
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


_TITLE_TAG = re.compile(r'\[(/?)(ds|dsc|ol|olc|c)(?::([0-9a-f,]+))?\]',re.I)


@lru_cache(maxsize=8)
def _titles(path, stamp):
    """Akaname entries are display strings, some with nested colour tags."""
    raw, menu = {}, []
    if not stamp or path.is_symlink():
        return raw, menu
    try:
        if path.stat().st_size > 8*1024*1024:
            return raw, menu
        data = path.read_bytes()
        legacy = re.search(rb'shift[-_]?jis|cp932|sjis',data[:120],re.I)
        doc = ElementTree.fromstring(data.decode('cp932' if legacy else 'utf-8-sig',errors='replace'))
        for entry in doc.findall('part'):
            key = entry.get('id','')
            if not key.isdecimal() or len(key)>8 or not int(key) or int(key) in raw:
                continue
            word = entry.findtext('word','').strip()[:512]
            label = _TITLE_TAG.sub('',word).strip()
            if label:
                raw[int(key)] = word
                menu.append(dict(id=int(key),title=label))
    except (OSError, ValueError, ElementTree.ParseError):
        pass
    return raw, menu


def _draw_title(painter, word, rect, faces):
    from PySide6.QtGui import QBrush, QFontMetricsF
    if not word:
        return
    if not _TITLE_TAG.search(word):
        _text(painter,word,rect,faces,outline=True)
        return
    font = label_font(faces)
    font.setPixelSize(64)
    metrics = QFontMetricsF(font)
    colors, runs, bounds = ['fff'], [], QPainterPath()
    outline, weight, shadow = '000', 0, ''
    start, advance = 0, 0.0
    for tag in [*_TITLE_TAG.finditer(word),None]:
        part = word[start:tag.start() if tag else None]
        if part:
            path = QPainterPath()
            path.addText(advance,0,font,part)
            advance += metrics.horizontalAdvance(part)
            runs.append((path,colors[-1]))
            bounds.addPath(path)
        if not tag:
            break
        close,key,arg = tag.groups()
        start = tag.end()
        if key=='c':
            if close and len(colors)>1: colors.pop()
            elif arg: colors.append(arg)
        elif not close and arg:
            if key=='olc': outline=arg
            if key=='ol' and arg.isdecimal(): weight=min(4,int(arg[:2]))
            if key=='dsc': shadow=arg
    box = bounds.boundingRect()
    if box.isEmpty():
        return
    x,y,w,h = rect
    sy = min(h/box.height(), w/box.width()/.68)
    sx = min(w/box.width(),sy)

    def brush(code):
        stops = code.split(',')[:6]
        gradient = QLinearGradient(0,box.top(),0,box.bottom())
        for i,value in enumerate(stops):
            if len(value) in (3,4): value = ''.join(c*2 for c in value)
            color = QColor('#'+value) if len(value) in (6,8) else QColor('black')
            gradient.setColorAt(i/max(1,len(stops)-1),color)
        return QBrush(gradient)

    painter.save()
    painter.translate(x,y+(h-box.height()*sy)/2)
    painter.scale(sx,sy)
    painter.translate(-box.left(),-box.top())
    if shadow:
        painter.fillPath(bounds.translated(1/sx,1/sy),brush(shadow))
    if weight:
        pen = QPen(brush(outline),weight/sy)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.strokePath(bounds,pen)
    for path,color in runs:
        painter.fillPath(path,brush(color))
    painter.restore()


@lru_cache(maxsize=8)
def _crews(folder, stamp):
    """Only list player-card cutouts. Alternate poses have their own ID space."""
    icons = {}
    if stamp and folder.is_dir() and not folder.is_symlink():
        with os.scandir(folder) as paths:
            for entry in paths:
                match = re.fullmatch(r'psd_crew_(o_)?(\d{4})\.png',entry.name,re.I)
                if match and entry.is_file(follow_symlinks=False):
                    key = int(match[2]) + (10000 if match[1] else 0)
                    icons[key] = Path(entry.path)
    choices = [dict(id=i,title=crew_title(i)) for i in sorted(icons)]
    return icons,choices


def chart_radar(data, audio, difficulty):
    ident = Path(audio).stem.partition('_')[0]
    if not ident.isdecimal() or not 1 <= difficulty <= 6:
        return ()
    for name in ('music_db.merged.xml','music_db.xml'):
        path = data/'others'/name
        if not path.is_file() or path.is_symlink():
            continue
        try:
            values = _song_data(*_stamp(path),int(ident),radar=difficulty)
            if values:
                return values
        except (ValueError,OSError,ElementTree.ParseError):
            continue
    return ()


# The card displays PLAYER RADAR, not a chart's EFFECT RADAR. Each axis
# combines the best 50 chart values (up to 500) divided by 100.
_PLAYER_RADAR_MAX = 250.0


def _draw_radar(p, art, values):
    # Keep the 140px reference ring and spokes on the same scale. The compact
    # nameplate uses the two-line player labels outside that ring.
    cx,cy = 205.5,168.5
    slot = (cx-70,cy-70,140,140)
    radius = 70*140/240
    def polygon(factors):
        return QPolygonF([QPointF(cx+math.sin(i*math.pi/3)*radius*r,
                                 cy-math.cos(i*math.pi/3)*radius*r)
                          for i,r in enumerate(factors)])
    p.setPen(Qt.PenStyle.NoPen)
    _place(p,art.get('radar_player_bg'),slot)
    if len(values)==6:
        # 100 is the circular reference ring, not a clipping mask. The
        # player card uses warm ink even when all values are below 100.
        fill = QLinearGradient(cx,cy-100,cx,cy+100)
        fill.setColorAt(0,QColor(214,48,5,223))
        fill.setColorAt(1,QColor(209,99,5,225))
        p.setBrush(fill)
        p.drawPolygon(polygon(min(_PLAYER_RADAR_MAX,max(0,v))/100 for v in values))
    _place(p,art.get('radar_player_top_line'),slot)
    labels = art.get('radar_player_top')
    if labels is not None:
        _place(p,labels,(cx-96,cy-96,192,192))
    else:
        _place(p,art.get('radar_player_top_diff'),(cx-90,cy-83,180,180))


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
            read('play_data_small', ['stagemain_mine_base','stagemain_crew_base','stagemain_crew_i_feb'])
        else:
            read('nameplate', ['base_player_info_bg','base_player_info_front'])
            read('radar', ['radar_player_bg','radar_player_top_line','radar_player_top','radar_player_top_diff'],inherit=True)
    read('psd_skill', [f'{prefix}{i:02}' for prefix in ('skill_','skill_back_panel_')
                       for i in range(len(_RANKS))] + ['skill_none','skill_back_panel_none'], inherit=True)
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
                   (-9,573,222,62) if version == 6 else (19.5,664,212,28))
        atlas.add('timer',timer,(x,y,w,h))
        atlas.layout['timer_digits'] = ([x+45,y+30,108,28] if vivid else
                                        [113,601,90,22] if version == 6 else [141,668,74,20])
        for digit in (*'0123456789','colon'):
            symbol = art.get('5pt_timer_num_'+digit)
            if symbol is None:
                symbol = _image(40,52)
                with _paint(symbol) as painter:
                    _text(painter,':' if digit=='colon' else digit,(11,13,18,26) if digit=='colon' else (3,8,34,36),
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
    x,y,split = (10,884,44) if vivid else (11,900,45) if version == 6 else (19,994,25)
    for key,top,height in (('challenge',0,split),('retry',split,panel.height()-split)):
        atlas.add(key,panel.copy(0,top,panel.width(),height),(x,y+top,panel.width(),height))


def _skill(art, rank):
    if rank == 0:
        unranked = art.get('skill_back_panel_none') or art.get('skill_none')
        if unranked is not None:
            return unranked
    return art.get(f'skill_back_panel_{rank:02}') or art.get(f'skill_{rank:02}')


def _rank_image(atlas, art, rank):
    frame = _skill(art,rank)
    if frame is None or rank <= 0 or not isinstance(QGuiApplication.instance(),QGuiApplication):
        return frame
    # V's skill_base has skill_name_usr at (139,32). VI's skill_panel
    # centers text_usr at (169,85), offset (37,53) from the panel texture.
    modern = frame is art.get(f'skill_back_panel_{rank:02}')
    cx, width, height = (132,160,42) if modern else (139,156,40)
    frame = frame.copy()
    font = label_font(_fonts(atlas.font_dir,('0004',)) + atlas.text_faces)
    font.setPixelSize(40)
    word = _RANKS[rank]
    path = QPainterPath()
    path.addText(0,0,font,' '.join(word) if len(word)==2 else word)
    box = path.boundingRect()
    if box.isEmpty():
        return frame
    gradient = QLinearGradient(0,box.top(),0,box.bottom())
    for i,rgba in enumerate(_RANK_INK[max(0,rank-10)]):
        gradient.setColorAt(i/3,QColor.fromRgba(rgba))
    with _paint(frame) as painter:
        painter.translate(cx,32)
        painter.scale(min(1,width/box.width()),min(1,height/box.height()))
        painter.translate(-box.center())
        painter.strokePath(path,QPen(QColor(0,0,0,182),2,Qt.PenStyle.SolidLine,
                                    Qt.PenCapStyle.RoundCap,Qt.PenJoinStyle.RoundJoin))
        painter.fillPath(path,gradient)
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
        box = (68,48,92,16) if modern else (41,23,54,13)
        _text(p,f'{vf:.3f}',box,atlas.number_faces,center=True)
    return image


def _crew_panel(p, art, navigator):
    # stagemain_mine uses a hexagonal mask for the dynamic crew slot. Its
    # placeholder bounds include the shoulders, outside the visible bezel.
    frame = (75,-9,184,200)
    _place(p,art.get('stagemain_crew_base'),frame)
    mask = QPainterPath()
    mask.addPolygon(QPolygonF([QPointF(x,y) for x,y in (
        (84,91),(126,13),(208,13),(250,91),(208,169),(126,169))]))
    mask.closeSubpath()
    p.save()
    p.setClipPath(mask)
    # Fit the 520×360 cutout to the authored 311×234 slot around its own
    # centre, which is offset from the mask. Never stretch the face.
    scale = min(311/navigator.width(),234/navigator.height())
    w,h = navigator.width()*scale,navigator.height()*scale
    _place(p,navigator,(179-w/2,111-h/2,w,h))
    p.restore()
    _place(p,art.get('stagemain_crew_i_feb'),frame)


def _player(atlas, art, version, icon, name, rank, vf, crew=None, radar=None, title=""):
    card, navigator = _jacket(icon), _jacket(crew)
    badge = _rank_image(atlas,art,rank)
    force = _force(atlas,art,vf,version)
    if not (card or name or title or badge or force or navigator or radar is not None):
        return
    if version == 5:
        frame = (5,694,324,156)
        player = _image(324,156)
        title_box = (116,25,201,10)
        name_box = (117,37,200,14) if title else (117,28,200,20)
        picture = (10,25,93,121)
        # moni_usr_game anchors are relative to the frame at (9,8).
        badge_slot, vf_box = (172,129,.45), (119,60,112,46)
    elif version == 6:
        # play_data_small/stagemain_mine: the 212px panel sits 48px below
        # the crew anchor. Keep the ID in the first row unless a title is shown.
        frame = (0,632,336,260)
        player = _image(336,260)
        title_box = (147,141,140,14)
        name_box, picture = (147,164 if title else 140,140,16), (10,112,98,124)
        badge_slot, vf_box = (168,217,.36), (223,194,102,45)
    else:
        # Both nameplate movies use a 300-square card. The title slot
        # is (10,4,280,18), the name slot is (23,24,254,40).
        frame = (9,725,225,225)
        player = _image(300,300)
        title_box = (10,5,280,16)
        name_box = (23,34.5,254,19)
        if radar is not None:
            picture, badge_slot, vf_box = (21,81,86,110),(63,212,.40),(6,229,114,48)
        else:
            picture, badge_slot, vf_box = (20,73,103,133),(235,258,.42),(2,207,166,70)
    with _paint(player) as p:
        if version == 5:
            _place(p,art.get('moni_flame01'),(0,0,324,156))
        elif version == 6:
            if navigator:
                _crew_panel(p,art,navigator)
            _place(p,art.get('stagemain_mine_base'),(0,48,336,212))
        else:
            _place(p,art.get('base_player_info_bg'),(0,0,300,300))
            if radar is not None:
                _draw_radar(p,art,radar)
            elif navigator:
                p.save()
                p.setClipRect(0,65,300,169)
                _place(p,navigator,(83,66,243,168))
                p.restore()
            _place(p,art.get('base_player_info_front'),(0,0,300,300))
        _place(p,card,picture)
        if badge is not None:
            # The 300×170 panel includes transparent margins around the
            # 226×64 plate. Scale the plate about the same anchor.
            x,y,scale = badge_slot
            badge = badge.scaledToWidth(round(226*scale),Qt.TransformationMode.SmoothTransformation)
            p.drawImage(round(x-badge.width()/2),round(y-badge.height()/2),badge)
        _place(p,force,vf_box)
        _draw_title(p,title,title_box,atlas.text_faces)
        faces = atlas.text_faces if version >= 6 else _fonts(atlas.font_dir,('commaexr.ttf',)) + atlas.text_faces
        _text(p,name,name_box,faces,center=version==7,outline=True,
              aspect=1.14 if version==7 else 1.04)
    atlas.add('profile',player,frame)


def build_profile(audio, version, cache, avatar=1, player_id='PLAYER', rank=0, vf=0.0,
                  challenge='none', retry='none', crew=-1, style='enjoy', difficulty=0, values=(), title=-1):
    version, files = _edition(Path(audio),version)
    hud = files.get('game_hud')
    avatars, ranks, icons, art = [], [], {}, {}
    crews, portraits, radar, chart_values = [], {}, None, ()
    words, titles = {}, []
    key = blake2s(str((audio,version,avatar,player_id,rank,vf,challenge,retry,crew,style,difficulty,values,title)).encode('utf8'),
                  digest_size=16).hexdigest()
    path = Path(cache)/('profile-'+key+'.bgra')
    if hud:
        data = hud.parents[2]
        art = _kit(hud.parent,version)
        db = data/'others/akaname_parts.xml'
        words, titles = _titles(db,_time(db))
        if version >= 6:
            folder = data/'graphics/crew_icon'
            portraits,crews = _crews(folder,_time(folder))
        if version >= 7 and style=='gachi':
            chart_values = chart_radar(data,audio,difficulty)
            radar = tuple(float(n) if math.isfinite(float(n)) else 0
                          for n in values) if len(values)==6 else (0,)*6
        icons, avatars = _cards(data,_time(data/'graphics/ap_card'),_time(data/'others/appeal_card.xml'))
        ranks = [dict(id=i,title=f'{i:02}  {name}'.strip()) for i,name in enumerate(_RANKS)
                 if _skill(art,i) is not None]
    avatar, rank = _choose(avatar,avatars), _choose(rank,ranks)
    title = _choose(title,titles)
    # The manual choice also controls the voice on the radar card.
    crew = _choose(crew,crews) if crew != 0 else 0
    portrait = None if radar is not None else portraits.get(crew or (70 if version >= 7 else 14))
    with path.open('wb') as out:
        atlas = _Atlas(out,hud.parent.parent/'font' if hud else Path(cache),version)
        if hud:
            _premium(atlas,art,version,challenge,retry)
            _player(atlas,art,version,icons.get(avatar),str(player_id).strip()[:24],rank,vf,portrait,radar,words.get(title))
    return dict(path=str(path),key=key,version=version,sprites=atlas.sprites,layout=atlas.layout,
                avatars=avatars,ranks=ranks,crews=crews,titles=titles,title_id=title,
                avatar=avatar,rank=rank,crew=crew,chart_radar=chart_values)
