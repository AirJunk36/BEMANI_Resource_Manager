"""Read selected SDVX screen parts and the pre-song animation from local archives.

Positions in the public layout use the 1080 × 1920 playfield. Atlas memory is
premultiplied BGRA and only lives in the preview worker's private directory.
"""
from contextlib import closing, contextmanager
from dataclasses import dataclass
from functools import lru_cache
from hashlib import blake2s
from pathlib import Path
import math
import mmap
import re
import struct
from xml.etree import ElementTree

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (QColor, QFontDatabase, QFontMetricsF, QGuiApplication, QImage,
                           QImageReader, QPainter, QPainterPath, QPen, QTransform)

from .afp import AP2, load_animations, restore
from .render import SceneRenderer, label_font, qimage
from .resources import Package, load_ifs_files
from .sdvx_metadata import Catalog
from .sdvx_skin import _editions


def _edition(audio, version):
    editions = _editions(audio)
    return next(((n, f) for n, f in editions if n == version), editions[0] if editions else (0, {}))


def _stamp(path):
    stat = path.stat()
    return path, stat.st_size, stat.st_mtime_ns


def _archive(folder, name):
    path = folder / (name + '.ifs')
    if not path.is_symlink() and path.is_file():
        return path


@contextmanager
def _open(path):
    with closing(Package(path)) as package:
        load_ifs_files(package, lambda: False)
        yield package


def _movies(package, names):
    animations, _ = load_animations(package, lambda: False, external={'mode': 'off'}, only=names)
    return {a.name: a for a in animations if a.name in names}


def _texture(package, name):
    if package is None:
        return None
    item = package.texture(name)
    if item is None:
        return None
    # SDVX IFS regions include a one-pixel copy of the edges for filtering.
    image = qimage(item)
    if min(image.width(), image.height()) <= 2:
        return image
    return image.copy(1, 1, image.width()-2, image.height()-2)


def _image(width, height):
    result = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    result.fill(Qt.GlobalColor.transparent)
    return result


@contextmanager
def _paint(image):
    with QPainter(image) as painter:
        painter.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform |
                               QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        yield painter


def _place(painter, image, frame):
    if image is not None:
        painter.drawImage(QRectF(*frame), image)


@lru_cache(maxsize=32)
def _families(path, size, stamp):
    if size > 24 * 1024 * 1024:
        return ()
    return QFontDatabase.applicationFontFamilies(QFontDatabase.addApplicationFont(str(path)))


def _fonts(folder, names, *, face=0):
    if not isinstance(QGuiApplication.instance(), QGuiApplication):
        return []
    return [families[face] for name in names if (p := folder / name).is_file() and not p.is_symlink()
            and len(families := _families(*_stamp(p))) > face]


def _text(painter, content, rect, faces, *, center=False, outline=False, aspect=1.0, em=0):
    if not content or not isinstance(QGuiApplication.instance(), QGuiApplication):
        return
    x, y, width, height = rect
    font = label_font(faces or ())
    font.setPixelSize(64)
    path = QPainterPath()
    path.addText(0, 0, font, content[:240])
    box = path.boundingRect()
    if box.isEmpty():
        return
    # Preserve text height when a title slightly exceeds its field.
    # Keep one common cap height for narrow and wide numeric glyphs.
    sx, sy = width / box.width(), height / box.height()
    if len(content)==1 and content.isdecimal():
        reference = QPainterPath()
        reference.addText(0,0,font,'0')
        ref = reference.boundingRect()
        if not ref.isEmpty():
            sx = min(sx,width/ref.width())
            sy = min(sy,height/ref.height())
    else:
        if em:
            sy = min(sy,em/font.pixelSize())
        sy = min(sy,sx/0.76)
        sx = min(sx,sy*aspect)
    painter.save()
    painter.translate(x + (width-box.width()*sx)/2 if center else x, y + (height-box.height()*sy)/2)
    painter.scale(sx, sy)
    painter.translate(-box.left(), -box.top())
    if outline:
        painter.strokePath(path, QPen(QColor(0, 0, 0, 190), 2/sy, Qt.PenStyle.SolidLine,
                                      Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    painter.fillPath(path, Qt.GlobalColor.white)
    painter.restore()


_LEVELS = ('novice', 'advanced', 'exhaust', 'infinite', 'maximum', 'ultimate')
_LABELS = ('NOV', 'ADV', 'EXH', 'INF', 'MXM', 'ULT')


@lru_cache(maxsize=96)
def _song_data(path, size, stamp, ident, tenths=False, *, scores=False, radar=0):
    """Read the matching song only, even in a new preview worker."""
    if not 0 < size <= 128 * 1024 * 1024:
        return None
    with path.open('rb') as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as raw:
        offset = raw.find(f'<music id="{ident}"'.encode())
        if offset < 0:
            found = re.search(rb'<music\b[^>]*\bid\s*=\s*["\']0*' + str(ident).encode() + rb'["\']', raw)
            if not found:
                return None
            offset = found.start()
        end = raw.find(b'</music>', offset, offset + 512*1024)
        if end < 0:
            return None
        entry = raw[offset:end + 8]
        legacy = re.search(rb'(shift[-_]?jis|cp932|sjis)', raw[:100], re.I)
    node = ElementTree.fromstring(entry.decode('cp932' if legacy else 'utf-8', errors='replace'))
    if 1 <= radar <= len(_LEVELS):
        axes = node.find('difficulty/'+_LEVELS[radar-1]+'/radar')
        if axes is None:
            return ()
        return tuple(int(axes.findtext(axis,'0') or 0) for axis in
                     ('notes','peak','tsumami','tricky','hand-trip','one-hand'))
    if scores:
        return [int(node.findtext('difficulty/'+key+'/max_exscore', '0') or '0') for key in _LEVELS]
    title = ' / '.join(v for key in ('title_name', 'artist_name')
                       if (v := node.findtext('info/' + key, '').strip()))
    labels = list(_LABELS)
    version = node.findtext('info/inf_ver', '').strip()
    labels[3] = {'3':'GRV', '4':'HVN', '5':'VVD', '6':'XCD', '7':'NBL'}.get(version, 'INF')
    numbers = [node.findtext('difficulty/'+key+'/difnum', '').strip() for key in _LEVELS]
    values = [int(v) if v.isdecimal() and len(v) <= 3 else 0 for v in numbers]
    divisor = 10 if max(values) > 20 else 1
    for i, value in enumerate(values):
        if value:
            labels[i] += f'  {value // divisor:02}'
            if tenths and divisor == 10 and value >= 170:
                labels[i] += f'.{value % 10}'
    return title, labels


def _song(audio, chart, data, *, tenths=False):
    match = re.search(r'_([1-6])[a-z]$', chart.stem, re.I)
    ident = audio.stem.partition('_')[0]
    if not match or not ident.isdecimal():
        found = Catalog().song(audio)
        title = ' / '.join(v for v in (found.title, found.artist) if v) if found else audio.stem
        return title, None, ''
    index = int(match[1])
    title, label = '', _LABELS[index-1]
    local = next((p.parent for p in audio.parents if p.name.casefold() == 'music'), data)
    for root in dict.fromkeys((local, data)):
        for name in ('music_db.merged.xml', 'music_db.xml'):
            db = root/'others'/name
            if db.is_symlink() or not db.is_file():
                continue
            try:
                song = _song_data(*_stamp(db), int(ident), tenths)
            except (OSError, ValueError, ElementTree.ParseError):
                continue
            if song:
                title = title or song[0]
                label = song[1][index-1]
                if title and ' ' in label:
                    break
        else:
            continue
        break
    title = title or audio.stem

    for i in dict.fromkeys((index, 1)):
        for suffix in ('_b','','_s'):
            path = audio.parent / f'jk_{ident}_{i}{suffix}.png'
            if path.is_file() and not path.is_symlink():
                return title, path, label
    return title, None, label


def _jacket(path):
    if path is not None:
        reader = QImageReader(str(path))
        size = reader.size()
        if 0 < size.width() <= 4096 and 0 < size.height() <= 4096:
            if max(size.width(), size.height()) > 260:
                reader.setScaledSize(size.scaled(260, 260, Qt.AspectRatioMode.KeepAspectRatio))
            image = reader.read()
            if not image.isNull():
                return image


def _bounds(draw):
    a, b, c, d, e, f = draw.matrix
    points = [(a*x+c*y+e, b*x+d*y+f) for x, y, *_ in draw.vertices]
    xs, ys = zip(*points)
    return tuple(round(v, 2) for v in (min(xs), min(ys), max(xs)-min(xs), max(ys)-min(ys)))


def _positions(package, anim, frame=0):
    if not anim or not anim.timeline.frames:
        return {}, []
    with closing(SceneRenderer(package, anim)) as renderer:
        renderer.scene.playback.driven = True
        shapes, placeholders = {}, []
        for draw in renderer.scene.draws(min(frame, len(anim.timeline.frames)-1)):
            if not draw.vertices or draw.multiply[-1] <= 0:
                continue
            if draw.texture:
                shapes[draw.texture] = _bounds(draw)
            else:
                placeholders.append(_bounds(draw))
        return shapes, placeholders


def _monitor(package, anim, height):
    if anim:
        frame = next((n for n, label in anim.timeline.labels if label == 'monitor_loop'), 0)
        with closing(SceneRenderer(package, anim)) as renderer:
            renderer.scene.export_rect = (0, 1080, 0, height)
            renderer.scene.playback.driven = True
            # Empty game-controlled slots in the AFP are colored debug quads.
            draws = [d for d in renderer.scene.draws(frame) if d.texture]
            return renderer.render(frame, draws=draws)


class _Atlas:
    def __init__(self, output, font_dir, edition=0):
        self.output = output
        self.font_dir = font_dir
        self.sprites, self.layout, self.feedback_masks = {}, {}, {}
        # Use the installed display face for Latin titles and the bundled
        # Japanese families for missing glyphs, before system fallbacks.
        self.edition = edition
        if edition >= 6:
            self.text_faces = _fonts(font_dir, ('0001','DF-HeiSeiMaruGothic-W4.ttc','WKMRGOTH.TTF','0000','0003'))
            self.number_faces = _fonts(font_dir, ('0001','0005'))
            # HUD face 12 is the proportional member of the local TTC.
            # Qt may expose a localized family name instead of the English one.
            self.song_faces = _fonts(font_dir, ('DF-HeiSeiMaruGothic-W4.ttc',), face=1) + self.text_faces
        else:
            self.text_faces = _fonts(font_dir, ('0001','0000','0003','WKMRGOTH.TTF'))
            self.number_faces = _fonts(font_dir, ('0005','0001','commaexr.ttf'))

    def add(self, name, image, frame=None):
        if image is None or image.isNull():
            return
        image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        offset = self.output.tell()
        if offset + image.sizeInBytes() > 48*1024*1024 or max(image.width(), image.height()) > 4096:
            return
        self.sprites[name] = [offset, image.width(), image.height()]
        if frame is not None:
            self.layout[name] = list(frame)
        self.output.write(image.constBits())

    def _gauge_digits(self):
        # The percentage field uses face 11 (Continuum Medium), 27/22 px
        # with an 80% vertical scale. Keep one baseline, including the dot.
        if not isinstance(QGuiApplication.instance(), QGuiApplication):
            return
        font = label_font(self.number_faces)
        scale = 4
        font.setPixelSize(27*scale)
        metrics = QFontMetricsF(font)
        advance = metrics.horizontalAdvance('0')
        point = metrics.horizontalAdvance('.') / advance
        small = 22/27
        self.layout['gauge_cells'] = [1., point, small]
        reference = QPainterPath()
        reference.addText(0, 0, font, '0')
        cap = reference.boundingRect().height()*.8
        border = 2*scale
        height = math.ceil(cap+2*border)
        for prefix, chars, size, ink in (
            ('gauge_num_', '0123456789.', 1., QColor('white')),
            ('gauge_frac_', '0123456789', small, QColor('#d5d5d5')),
        ):
            for char in chars:
                width = math.ceil(advance*(point if char=='.' else size))
                path = QPainterPath()
                path.addText(0, 0, font, char)
                image = _image(width, height)
                with _paint(image) as painter:
                    painter.translate(width/2, cap+border)
                    painter.scale(size, .8*size)
                    painter.translate(-path.boundingRect().center().x(), 0)
                    painter.strokePath(path, QPen(QColor('#535353'), 2*border/size, Qt.PenStyle.SolidLine,
                                                  Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
                    painter.fillPath(path, ink)
                self.add(prefix+('dot' if char=='.' else char), image)

    def digits(self):
        self.feedback()
        if self.edition >= 6 and 'gauge_number' in self.layout:
            self._gauge_digits()
        for digit in '0123456789.':
            symbol = _image(24 if digit=='.' else 48, 72)
            with _paint(symbol) as painter:
                if digit=='.':
                    painter.fillRect(6, 48 if self.edition>=7 else 51, 12, 12, Qt.GlobalColor.white)
                else:
                    box = (4,13,40,46) if self.edition>=7 else (3,7,42,58) if self.edition==6 else (2,9,44,54)
                    _text(painter,digit,box,self.number_faces,center=True)
            key = 'speed_'+('dot' if digit=='.' else digit)
            if key in self.sprites:
                if self.edition < 6:
                    self.add('gauge_num_'+digit,symbol)
            else:
                self.add(key,symbol)

    def _level(self, hud, level, edition):
        name, _, value = level.partition(' ')
        value = value.strip()
        if edition == 5:
            key = {'NOV':'01bs', 'ADV':'02ad', 'EXH':'03ex', 'INF':'04inf',
                   'GRV':'05grv', 'HVN':'06hvn', 'MXM':'07maxi', 'VVD':'08vivid'}.get(name)
            plate = _texture(hud,'lv_'+key) if key else None
            if plate is not None:
                with _paint(plate) as painter:
                    for i,digit in enumerate(value[:2]):
                        _place(painter,_texture(hud,'h_hi_bpm_0'+digit),(86.35+19*i,8.9,16.8,19.2))
                return plate
        else:
            path = _archive(hud.path.parent,'psd_level')
            if path:
                with _open(path) as levels:
                    plate = _texture(levels,'level_small_'+name.lower())
                    if plate is not None:
                        # level_small has a separate numeric field. Its
                        # coordinates differ by edition, even for MXM.
                        movie = _movies(levels,{'level_small'}).get('level_small')
                        _,fields = _positions(levels,movie)
                        rect = fields[0] if fields else ((99,13,60,24) if edition==7 else (72,5,24,14))
                        x,y,w,h = rect
                        # The AFP field includes the font's ascent/descent
                        # space, while _text fits the visible ink.
                        inset = 5 if edition==7 else 0
                        with _paint(plate) as painter:
                            _text(painter,value,(x,y+inset,w,h-2*inset),self.number_faces,center=True,aspect=1.17)
                        return plate
        # A newer chart may request a category absent from an older skin.
        w,h = {5:(136,38),6:(106,24),7:(200,50)}[edition]
        plate = _image(w,h)
        with _paint(plate) as painter:
            if edition==7:
                _place(painter,_texture(hud,'level_yoko'),(0,0,w,h))
            else:
                painter.fillRect(plate.rect(),QColor(24,26,30,210))
            _text(painter,level,(w*.1,h*.2,w*.8,h*.6),self.number_faces,center=True)
        return plate

    def chain(self, hud, digits, anim):
        art, fields = _positions(hud, anim)
        if 'font_chain' in art or _texture(hud,'font_chain') is not None:
            self.add('chain', _texture(hud,'font_chain'), art.get('font_chain', (490,1080,100,20)))
            x,y,w,h = next((v for v in fields if 100 < v[2] < 350), (432,1110,216,60))
            self.layout['count'] = [x+w/2,y,w/4,h]
            for i in range(10):
                self.add(f'digit_{i}', _texture(digits, f'num_chain_a_{i}'))
                self.add(f'alt_{i}', _texture(digits, f'num_chain_b_{i}'))
                self.add(f'score_{i}', _texture(digits, f'num_score_{i}'))
                self.add(f'score_small_{i}', _texture(digits, f'num_score_small_{i}'))
                self.add(f'ex_small_{i}', _texture(digits, f'num_exscore_{i}'))
                self.add(f'ex_main_{i}', _texture(digits, f'num_mmscore_{i}'))
                self.add(f'delta_{i}', _texture(digits, f'num_score_small_{i}'))
            minus = _texture(digits,'num_score_minus')
            if minus is not None:
                glyph = _image(24,22)
                with _paint(glyph) as p:
                    _place(p,minus,(4,5,16,12))
                self.add('delta_-',glyph)
            for key in ('early','late'):
                prompt = _image(100,40)
                with _paint(prompt) as painter:
                    for name in ('font_'+key,'font_'+key+'_font'):
                        _place(painter,_texture(hud,name),(0,0,100,40))
                self.feedback_masks[key] = _texture(hud,'font_'+key)
                self.add(key,prompt,art.get('font_'+key,art.get('font_early',(489,1036,100,40))))
        else:
            self.add('chain',_texture(hud,'chain_02'),art.get('chain_02',(492,1075,94,18)))
            self.layout['count'] = [540,1110,62,60]
            for i in range(10):
                self.add(f'digit_{i}',_texture(hud,f'combo_num{i}'))
            for name, tex in [('early','hud_1early'),('late','hud_1rate')]:
                self.feedback_masks[name] = _texture(hud,tex)
                self.add(name,self.feedback_masks[name],art.get(tex,(482,1040,123,21)))

    def timing_animation(self, package, movies):
        # Read the two additive passes of push_early / push_late once. Reuse
        # the tinted label masks at playback instead of caching bitmap frames.
        for key in ('early','late'):
            anim = movies.get('push_'+key)
            if not anim or not 1 <= anim.movie.fps <= 240:
                continue
            count = len(anim.timeline.frames)
            if not 0 < count <= anim.movie.fps*3:
                continue
            curve = [anim.movie.fps]
            with closing(SceneRenderer(package,anim)) as renderer:
                renderer.scene.playback.driven = True
                for frame in range(count):
                    draws = [d for d in renderer.scene.draws(frame) if d.texture and d.vertices]
                    solid = draws[0].multiply[3] if draws else 0
                    glow, scale = 0, 1
                    if len(draws) > 1:
                        glow = draws[1].multiply[3]
                        scale = _bounds(draws[1])[2]/max(1,_bounds(draws[0])[2])
                    curve.extend((round(min(1,max(0,solid)),4),round(min(1,max(0,glow)),4),
                                  round(min(3,max(0,scale)),4)))
            self.layout[key+'_pulse'] = curve

    def feedback(self):
        # Bake small reusable glyphs once. These overlays do not allocate
        # fonts, open an archive or rasterize a new text label per tap.
        def colored(mask, color):
            copy = mask.copy()
            with _paint(copy) as p:
                p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
                p.fillRect(copy.rect(),color)
            return copy
        # GameJudgeComboView anchors these cues independently of CHAIN.
        # Word sprites are centered at x=540 (solo) and x=450 (paired);
        # numeric glyphs are right-aligned at x=540 and x=630 respectively.
        labels = ('early','late')
        sizes = {label:self.layout.setdefault(label,[490,1030,100,40])[2:] for label in labels}
        # Keep both cues on the same line and leave room for their brightest
        # frame above the CHAIN caption, including at fractional output sizes.
        half = max(h * max((1., *self.layout.get(label+'_pulse',())[3::3])) / 2
                   for label, (_,h) in sizes.items())
        line = min(1050,self.layout.get('chain',(490,1080,100,20))[1]-8-half)
        self.layout['timing_ms'] = [540-86,line-12,86,24]
        self.layout['timing_ms_pair'] = [630-86,line-12,86,24]
        for label, (w,h) in sizes.items():
            self.layout[label] = [540-w/2,line-h/2,w,h]
            self.layout[label+'_pair'] = [450-w/2,line-h/2,w,h]
        for name in ('bpm','lane'):
            if name in self.layout:
                x,y,w,h = self.layout[name]
                self.layout['next_'+name] = [x+w+14,y,108,h]
        for key,color in (('red',QColor(255,91,134)),('blue',QColor(63,210,255))):
            for label in ('early','late'):
                mask = self.feedback_masks.get(label)
                if mask is None:
                    mask = _image(200,80)
                    with _paint(mask) as p:
                        _text(p,label.upper(),(6,20,188,40),self.text_faces,center=True,aspect=1.4)
                self.add(label+'_'+key,colored(mask,color))
            for c in '0123456789.+-ms':
                mask = _image(48,72)
                with _paint(mask) as p:
                    if c=='.':
                        p.fillRect(16,48,16,12,Qt.GlobalColor.white)
                    else:
                        box = (4,32,40,8) if c=='-' else (5,17,38,38) if c=='+' else (
                              (3,24,42,34) if c in 'ms' else (3,10,42,48))
                        _text(p,c,box,self.number_faces,center=True)
                self.add(f'cue_{key}_{c}',colored(mask,color))

    def _rank_lamps(self, gauge, bounds):
        movie = _movies(gauge,{'gauge_exboss_stagemain'}).get('gauge_exboss_stagemain')
        lamp = _texture(gauge,'lamp_gauge_exbossrank')
        if not movie or lamp is None:
            return
        with closing(SceneRenderer(gauge,movie)) as renderer:
            renderer.scene.playback.driven = True
            draws = list(renderer.scene.draws(min(500,movie.length-1)))
        base = next((_bounds(d) for d in draws if d.texture in
                     ('gauge_game_exboss','gauge_exboss_naka') and d.vertices),None)
        lamps = sorted((_bounds(d) for d in draws if d.texture=='lamp_gauge_exbossrank'
                        and d.vertices),key=lambda r:-r[1])
        if base and len(lamps)==5:
            for i,(a,b,w,h) in enumerate(lamps,1):
                self.add(f'rank_{i}',lamp,(bounds[0]+a-base[0],bounds[1]+b-base[1],w,h))

    def gauges(self, hud, gauge, main):
        # The HUD supplies the vertical labels. The separate stagemain clip
        # supplies the bar, frame, and a percent bubble travelling 500 pixels.
        movie = _movies(gauge, {'gauge_effective_stagemain'}).get('gauge_effective_stagemain')
        art, fields = _positions(gauge, movie, 500)
        modern = 'gauge_waku' in art
        if not modern and 'gauge_game_effective' not in art:
            return
        label = main.get('gauge_effective', (956,589,28,508) if modern else (912,690,70,450))
        left, top, w, h = art['gauge_waku' if modern else 'gauge_game_effective']
        x = label[0] - w if modern else label[0] + 9
        y = label[1] if modern else label[1] - 97
        ox, oy = x - left, y - top
        bounds = (x,y,w,h)
        back = _image(round(1080-x),540)
        with _paint(back) as painter:
            if modern:
                bx,by,bw,bh = main.get('gauge_bg', (956,580,124,344))
                _place(painter,_texture(hud,'gauge_bg'),(bx-x,by-y+10,bw,bh))
                _place(painter,_texture(gauge,'gauge_ultra_ars_nakakuro'),(0,10,w,h))
            else:
                painter.fillRect(QRectF(0,10,w,h),Qt.GlobalColor.black)
        self.add('gauge_back',back,(x,y-10,back.width(),540))
        self.layout['gauge_travel'] = [0,0,0,500 if modern else 499]
        if 'par_base' in art and 'txt_percent_s' in art and fields:
            px,py,pw,ph = art['par_base']
            tx,ty,tw,th = art['txt_percent_s']
            tag = _image(round(pw),round(ph))
            with _paint(tag) as painter:
                _place(painter,_texture(gauge,'par_base'),(0,0,pw,ph))
                _place(painter,_texture(gauge,'txt_percent_s'),(tx-px,ty-py,tw,th))
            self.add('gauge_tag',tag,(ox+px,oy+py,pw,ph))
            nx,ny,nw,nh = fields[-1]
            self.layout['gauge_number'] = [ox+nx,oy+ny,nw,nh]
        for name, tex, fill in (
            ('effective','effective','effective'), ('excessive','excessive','excessive'),
            ('maxxive','ultra','ultra'), ('permissive','permissiv','permissive'),
            ('hexative','hexativrate','hexative'), ('divine','god','god'),
            ('variative','exboss','exboss'),
        ):
            color = ('gauge_'+('ultra_ars' if tex=='ultra' else tex)+'_naka'
                     if modern else 'gauge_game_'+fill)
            bar = _texture(gauge,color)
            if bar is None:
                continue
            divided = name in ('effective','excessive')
            line = ('gauge_waku' if divided else 'gauge_waku2') if modern else (
                'gauge_game_frame_excessive' if divided else 'gauge_game_frame_hexative')
            for suffix in ('','_ars') if name in ('excessive','maxxive') else ('',):
                text = _texture(hud,'gauge_'+tex+suffix)
                if text is None:
                    continue
                lx, ly = min(label[0],x), min(label[1],y)
                plate = _image(round(label[0]+label[2]-lx),round(label[1]+label[3]-ly))
                with _paint(plate) as painter:
                    _place(painter,text,(label[0]-lx,label[1]-ly,*label[2:]))
                    if not modern:
                        # The 6th edition uses an opaque metal backing.
                        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
                        painter.fillRect(QRectF(x-lx,y-ly,w,h),Qt.GlobalColor.transparent)
                        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
                    # Only EFFECTIVE mirrors the 6th edition's divider to 70%.
                    if not modern and name == 'effective':
                        painter.translate(0,h)
                        painter.scale(1,-1)
                    _place(painter,_texture(gauge,line),(x-lx,y-ly,w,h))
                self.add('gauge_'+name+suffix,plate,(lx,ly,plate.width(),plate.height()))
            self.add('gauge_fill_'+name,bar,bounds)
            if name == 'variative':
                self._rank_lamps(gauge,bounds)
            if name == 'effective':
                self.add('gauge_fill_clear',_texture(gauge,color+'_clear'),bounds)
            if modern and name == 'excessive':
                self.add('gauge_fill_excessive_ars',_texture(gauge,'gauge_excessive_ars_naka'),bounds)

    def vivid_gauges(self, hud):
        # Vivid Wave packs label and backing into a single opaque image.
        x, y = 912, 569
        back = _image(42,500)
        back.fill(QColor(0,13,22))
        self.add('gauge_back',back,(x+13,y+20,42,500))
        self.add('gauge_tag',_texture(hud,'gauge_poji'),(x-64,y+5,78,35))
        self.layout['gauge_number'] = [x-59,y+13,39,17]
        self.layout['gauge_travel'] = [0,0,0,496]
        for name, frame, fill in (
            ('effective','ef_base','ef_60'), ('excessive','ex_base','exce'),
            ('permissive','skill_base','skill_01'), ('blastive','bl_base','blast_01'),
            ('hexative','hexa_base','hexa'),
        ):
            label = _texture(hud,'gauge_'+frame)
            bar = _texture(hud,'gauge_'+fill)
            if label is None or bar is None:
                continue
            if name == 'effective':
                mask = _texture(hud,'gauge_ef_70') or bar
                self.add('gauge_fill_clear',mask,(x+13,y+23,40,496))
                bx, by = 13, 23
            else:
                mask = bar
                bx, by = (0,0)
            with _paint(label) as painter:
                painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut)
                painter.drawImage(bx,by,mask)
            self.add('gauge_'+name,label,(x,y,label.width(),label.height()))
            if name != 'effective':
                bar = bar.copy(0,23,bar.width(),496)
                by = 23
            self.add('gauge_fill_'+name,bar,(x+bx,y+by,bar.width(),bar.height()))

    def scores(self, hud, movies, main, modern):
        # The game draws the main numeric run separately. The AFP provides
        # exact sockets for the smaller MAXIMUM CHAIN and EX values.
        fallback = (691.5,358) if modern else (639,344)
        x,y = main.get('hud_score_base',fallback)[:2]
        offsets, _ = _positions(hud,movies.get('hud_score'))
        x -= offsets.get('hud_score_base',(1.5 if modern else 0,))[0]
        for name, texture in (('score','hud_score_base'), ('score_ex','hud_score_ex_base'),
                              ('score_only_ex','hud_score_ex_base_bpl')):
            art = _texture(hud,texture)
            if art is not None:
                dx = offsets.get(texture,(0,))[0]
                self.add(name,art,(x+dx,y,art.width(),art.height()))
        self.layout['score_number'] = ([x+29,y+29,344,48] if modern else [x+48,y+48,376,54])
        max_shapes, fields = _positions(hud,movies.get('hud_score_max'))
        meter = max_shapes.get('waku_maxminus_hud')
        if meter and len(fields)>=2:
            a,b,w,h = meter
            panel = _texture(hud,'waku_maxminus_hud')
            self.add('max_panel',panel,(x+a,y+b,w,h))
            left,top,dw,dh = min(fields,key=lambda r:r[1])
            self.layout['max_delta'] = [x+left,y+top,dw,dh]
            # The combined score board has no room inside its EX slot.
            # Attach its deficit below MAXIMUM CHAIN without hiding a digit.
            dx,dy = (x+389 if modern else x+450)-w*.8, y+(140 if modern else 162)
            self.add('max_both',panel,(dx,dy,w*.8,h*.8))
            self.layout['both_delta'] = [dx+(left-a)*.8,dy+(top-b)*.8,dw*.8,dh*.8]
            self.layout['ex_number'] = [x+a-5*(46 if modern else 50)-10,y+b-2,5*(46 if modern else 50),50]
        _, fields = _positions(hud,movies.get('hud_score_ex'))
        if len(fields) < 2:
            fields = ((236,89,90,20),(108,112,90,20)) if modern else ((291,110,70,22),(100,134,70,22))
        for name, (left,top,w,h) in zip(('score_extra','score_chain'),sorted(fields,key=lambda t:t[1])):
            self.layout[name] = [x+left,y+top,w,h]

    def vivid_scores(self, hud, movie):
        # Vivid Wave's first and last four places use different glyphs.
        # Its score header has no EX variant, so reuse its own label strip.
        art, _ = _positions(hud,movie,327)
        base = _texture(hud,'hud_r_base')
        if base is None:
            return
        rect = art.get('hud_r_base',(677.25,359,378,206))
        x,y = rect[:2]
        for key in ('score','score_ex','score_only_ex'):
            panel = base.copy()
            with _paint(panel) as painter:
                painter.translate(-x,-y)
                def draw(name):
                    if name in art:
                        _place(painter, _texture(hud,name), art[name])
                draw('hud_r_maxc_i_eab')
                if key == 'score_only_ex':
                    _text(painter,'EX SCORE',(x+23,y+31,170,30),self.number_faces,outline=True)
                else:
                    draw('hud_r_score_i_eab')
                if key == 'score_ex':
                    painter.fillRect(QRectF(x+182,y+30,174,32),QColor(39,12,30))
                    _text(painter,'EX',(x+190,y+36,38,20),self.number_faces)
                else:
                    draw('hud_r_smark_i_eab')
                    for n in range(1 if key=='score' else 4,7):
                        draw('hud_r_score01_i_eab' if n==1 else f'hud_r_score0{n}')
            self.add(key,panel,rect)
        self.layout.update(score_number=[x+4,y+71,368,57], score_head=[x+4,y+71,196,57],
                           score_tail=[x+202,y+83,170,45], score_chain=[x+20,y+154,107,30],
                           score_extra=[x+237,y+33,106,26])
        for i in range(10):
            self.add(f'score_{i}',_texture(hud,f'score_b{i:02}'))
            self.add(f'score_tail_{i}',_texture(hud,f'score_s{i:02}'))
            self.add(f'score_small_{i}',_texture(hud,f'h_hi_bpm_{i:02}'))

    def speed(self, hud, anim, frame):
        image = _texture(hud,'hud_speed_base')
        if image is None:
            return
        _, fields = _positions(hud, anim)
        x, y = frame[:2]
        self.add('speed', image, (x,y,image.width(),image.height()))
        if len(fields) >= 2:
            for name, (left,top,w,h) in zip(('bpm','lane'),sorted(fields,key=lambda item:item[1])):
                # Right-align before the bevel at the end of each window.
                self.layout[name]=[x+left-(11 if self.edition>=7 else 13),y+top,w,h]

    def _track_text(self, painter, title, box, modern, fps):
        """Rasterize once at native spacing. Only overlong lines travel."""
        if not title or not isinstance(QGuiApplication.instance(), QGuiApplication):
            return
        x,y,width,height = box
        em = 16 if modern else 18
        font = label_font(self.song_faces)
        font.setPixelSize(64)
        path = QPainterPath()
        path.addText(0,0,font,title[:240])
        natural = math.ceil(path.boundingRect().width()*em/64) + 4
        if natural <= width:
            _text(painter,title,(x,y,width,height),self.song_faces,outline=modern,em=em)
            return
        w = min(4096,natural)
        h = math.ceil(height)
        scroll = _image(w,h)
        with _paint(scroll) as ink:
            _text(ink,title,(2,1,w-4,h-2),self.song_faces,outline=modern,em=em)
        self.add('song_text',scroll,(x,y,w,h))
        self.layout['song_window'] = [x,y,width,h]
        # Advance, idle time and repeat gap on the HUD animation clock.
        fps = fps if 0 < fps <= 240 else 120
        self.layout['song_scroll'] = [1.5*fps,180/fps,120]

    def current(self, hud, movies, title, jacket, level, track, gauge_path):
        modern = 'tex/hudtime_bar.png' in hud.files
        main, _ = _positions(hud, movies.get('hud_main'), 315)
        self.scores(hud,movies,main,modern)
        track_clip = movies.get('hud_track_base')
        shapes, fields = _positions(hud, track_clip, 500)
        fps = track_clip.movie.fps if track_clip else 120
        if modern:
            base = _image(1080,320)
            with _paint(base) as painter:
                _place(painter,_texture(hud,'gamehud_top'),(0,0,1080,320))
                _place(painter,_texture(hud,'gamehud_top_logo'),(0,13,1080,200))
            self.add('base',base,(0,0,1080,320))
            title_rect = shapes.get('gamehud_gauge',(140,254,800,40))
            x,y,w,h = title_rect
            plate = _image(round(w),round(h))
            with _paint(plate) as painter:
                # The progress slot and the song text field share one origin
                # in hud_track_base. Keep the TRACK glyph at its own anchor.
                painter.translate(-x,-y)
                _place(painter,_texture(hud,'gamehud_gauge'),title_rect)
                label = f'hud_track_{track:02}'
                anchor = shapes.get(label,shapes.get('hud_track_06',(225,272.4,160,11.2)))
                _place(painter,_texture(hud,label),anchor)
                tx,ty,tw,th = next((f for f in fields if 300 < f[2] < 600), (382,262,450,30))
                left = max(tx,anchor[0]+anchor[2]+8)
                self._track_text(painter,title,(left,ty,tx+tw-left,th),True,fps)
            self.add('title',plate,title_rect)
            cover = _image(200,180)
            with _paint(cover) as painter:
                _place(painter,self._level(hud,level,7),(0,130,200,50))
                _place(painter,jacket or _texture(hud,'ingamel_dmjk'),(35.24,1.24,129.52,129.52))
            self.add('jacket',cover,(13,255,200,180))
            bar = _texture(hud,'hudtime_bar')
            point = _texture(hud,'hudtime_point')
            slot = next((f for f in fields if f[2] > 600),(210,262,660,30))
            bed = _image(660,30)
            bed.fill(QColor(0,0,0,153))
            self.add('bed',bed,slot)
            self.add('progress',bar,slot)
            self.add('point',point,(slot[0]-10,slot[1],20,30))
        else:
            self.add('base',_monitor(hud,movies.get('top_frame'),306),(0,0,1080,306))
            # Resolve the clip's translation after its entrance completes.
            x,y,w,h = shapes.get('hud_info_base',(70,30,1000,60))
            socket = next((f for f in fields if f[2]>600),(226,70,636,14))
            y0 = main.get('hud_info_base',(70,248))[1]-y
            slot = (socket[0],socket[1]+y0,socket[2],socket[3])
            bed = _image(1080,175)
            surround = _texture(hud,'hud_jct_base')
            with _paint(bed) as painter:
                if surround is not None:
                    painter.drawImage(QRectF(144,2,763,170),surround,QRectF(137,0,763,170))
                painter.fillRect(QRectF(*socket),QColor(9,9,9))
            self.add('bed',bed,(0,y0,1080,175))
            self.add('progress',_texture(hud,'hud_time_bar'),(slot[0],slot[1]+2,slot[2],8))
            self.add('point',_texture(hud,'ramp_dacircle'),(slot[0]-15,slot[1],30,14))
            plate = _image(1080,94)
            with _paint(plate) as painter:
                _place(painter,_texture(hud,'hud_info_base'),(x,y,w,h))
                _place(painter,_texture(hud,f'hud_track_{track:02}'),shapes.get('hud_track_01',(149,21,188,26)))
                tx,ty,tw,th = next((f for f in fields if 400 < f[2] < 600),(392,42,570,22))
                painter.save()
                painter.translate(0,-y0)
                self._track_text(painter,title,(tx+4,ty+y0,tw-4,th),False,fps)
                painter.restore()
            self.add('title',plate,(0,y0,1080,94))
            cover = _image(137,170)
            with _paint(cover) as painter:
                if surround is not None:
                    painter.drawImage(QRectF(0,0,137,170),surround,QRectF(0,0,137,170))
                _place(painter,jacket,(23,20,110,110))
                _place(painter,self._level(hud,level,6),(29,134,106,24))
            self.add('jacket',cover,(7,y0+2,137,170))
        self.speed(hud,movies.get('hud_speed'),main.get('hud_speed_base',(0,396 if modern else 403)))
        if gauge_path:
            with _open(gauge_path) as gauge:
                self.gauges(hud, gauge, main)

    def heavenly(self, monitor, title, jacket, level, track):
        """IV assets retained in the shared monitor, plus live readouts.

        A partial installation may ship IV's frame and digits without the
        single-player HUD movie. Never use V's pink panel in that case.
        """
        frame = _texture(monitor, 'top_frame')
        if frame is None or (frame.width(),frame.height()) != (1080,336):
            return
        self.add('base',frame,(0,0,1080,336))

        def strip(w,h):
            image = _image(w,h)
            with _paint(image) as painter:
                painter.fillRect(0,0,w,h,QColor(3,13,19,205))
                painter.fillRect(0,0,w,2,QColor(202,240,249,232))
                painter.fillRect(0,h-2,w,2,QColor(60,190,215,214))
            return image

        # Keep text independent of the animated progress fill.
        label = _image(846,34)
        with _paint(label) as painter:
            _text(painter,('INFINITY TRACK' if track == 6 else f'TRACK {track}')+'    '+title,
                  (10,7,826,20),self.text_faces,center=True,outline=True)
        self.add('bed',strip(850,46),(115,332,850,46))
        self.add('title',label,(117,332,846,34))
        bar = _image(830,6)
        bar.fill(QColor(90,226,255))
        self.add('progress',bar,(125,366,830,6))
        cover = strip(148,184)
        with _paint(cover) as painter:
            _place(painter,jacket,(5,5,138,138))
            _text(painter,level,(6,152,136,22),self.text_faces,center=True)
        self.add('jacket',cover,(20,387,148,184))
        speed = strip(204,83)
        with _paint(speed) as painter:
            _text(painter,'BPM',(12,11,70,19),self.text_faces)
            _text(painter,'HI-SPEED',(12,50,94,19),self.text_faces)
        self.add('speed',speed,(20,580,204,83))
        self.layout.update(bpm=[138,586,76,29],lane=[132,625,82,29])

        for board in ('score_ex','score_only_ex'):
            panel = strip(338,142)
            with _paint(panel) as painter:
                _text(painter,'EX SCORE' if board=='score_only_ex' else 'SCORE',
                      (15,12,121,19),self.text_faces)
                if board=='score_ex':
                    _text(painter,'EX',(179,12,36,19),self.text_faces)
                _text(painter,'MAXIMUM CHAIN',(15,107,179,18),self.text_faces)
            self.add(board,panel,(722,391,338,142))
        self.layout.update(score_number=[734,433,312,45],score_extra=[943,399,98,26],
                           score_chain=[942,490,96,30],count=[540,1101,56,55])
        for digit in range(10):
            main = _texture(monitor,f'score_mb{digit:02}')
            small = _texture(monitor,f'score_m{digit:02}')
            self.add(f'score_{digit}',main)
            self.add(f'score_small_{digit}',small)
            self.add(f'digit_{digit}',main)
        combo = _image(120,24)
        with _paint(combo) as painter:
            _text(painter,'CHAIN',(2,2,116,20),self.text_faces,center=True)
        self.add('chain',combo,(480,1074,120,24))
        self.layout.update(gauge_number=[873,565,56,21],gauge_travel=[0,0,0,490])
        self.add('gauge_back',strip(39,494),(938,574,39,494))
        self.add('gauge_tag',strip(70,31),(866,560,70,31))
        for mode,label,color in (('effective','EFFECTIVE RATE','#1fbedc'),
                                 ('excessive','EXCESSIVE RATE','#ff5755'),
                                 ('permissive','PERMISSIVE RATE','#f6c369'),
                                 ('blastive','BLASTIVE RATE','#cb83ef'),
                                 ('clear','','#ef4294')):
            fill = _image(35,490)
            fill.fill(QColor(color))
            self.add('gauge_fill_'+mode,fill,(940,576,35,490))
            if label:
                tag = strip(244,27)
                with _paint(tag) as painter:
                    _text(painter,label,(4,6,236,15),self.text_faces,center=True)
                self.add('gauge_'+mode,tag.transformed(QTransform().rotate(90)),(979,573,27,244))

    def vivid(self, hud, monitor, title, jacket, level, track):
        self.vivid_gauges(hud)
        # ver05 still contains a texture called top_frame from the 4th edition.
        # The single-player AFP owns the pink board and the moving equalizer.
        if monitor is not None:
            clip = _movies(monitor,{'top_frame_single'}).get('top_frame_single')
            self.add('base',_monitor(monitor,clip,401),(0,0,1080,401))
        panel = _texture(hud,'hud_l_base')
        if panel is None:
            return
        title_card = panel.copy(141,0,237,118)
        with _paint(title_card) as painter:
            _place(painter,_texture(hud,'hud_left_track_i_eab'),(0,40,160,36))
            _place(painter,_texture(hud,f'hud_left_track{track:02}'),(164,29,56,54))
        self.add('bed',title_card,(171,359,237,118))
        label = _image(640,22)
        with _paint(label) as painter:
            _text(painter,title,(1,1,638,20),self.text_faces,center=True,outline=True)
        self.add('title',label,(221,220,640,22))
        self.add('progress',_texture(hud,'hud_left01_bar'),(176,450,218,10))
        speed = panel.copy(141,118,237,88)
        with _paint(speed) as painter:
            _place(painter,_texture(hud,'hud_left_bpm_i_eab'),(72,7.3,61.2,23.4))
            _place(painter,_texture(hud,'hud_line_hispe_i_eab'),(7,47.3,126,23.4))
            for y in (11.2,50.4):
                _place(painter,_texture(hud,'hud_hart_i_eab'),(139.6,y,12.8,17.6))
        self.add('speed',speed,(171,477,237,88))
        self.layout.update(bpm=[330,486,68,24],lane=[318,526,80,24])
        for i in range(10):
            self.add(f'speed_{i}', _texture(hud,f'h_hi_bpm_{i:02}'))
        cover = panel.copy(0,0,141,206)
        with _paint(cover) as painter:
            _place(painter,self._level(hud,level,5),(2,150.5,136,38))
            _place(painter,jacket or _texture(hud,'hud_jac'),(16,37,108,108))
        self.add('jacket',cover,(30,359,141,206))


_ENDINGS = ('complete', 'crash', 'saved', 'ultimate', 'perfect', 'perfect_s', 'finish')


@dataclass(frozen=True)
class _ClipTiming:
    start: int
    end: int
    fps: float
    cut: int = 0
    skip: int = 0
    scroll: float = 0
    cue_delay: float = 0

    @property
    def picture_seconds(self):
        return (self.end-self.start-self.skip)/self.fps

    @property
    def duration(self):
        return self.picture_seconds+self.scroll

    def frame(self, seconds):
        frame = self.start + int(min(self.end-self.start, max(0,seconds)*self.fps))
        if frame >= self.cut:
            frame += self.skip
        return min(self.end-1,frame)


def _ready_timing(start, end, fps, labels):
    # A solo preview has no matchmaking wait. VI resumes at the matching
    # exit, VII plays main_ready over the background exit instead. Both
    # reveal the scrolling chart two seconds before music time zero.
    cut = labels.get('matching_in',0)
    modern = 'start' in labels
    resume = labels.get('bg_out' if modern else 'matching_out',0)
    if start < cut < resume < end:
        delay = 0 if modern else (cut-start)/fps
        return _ClipTiming(start,end,fps,cut,resume-cut,2,delay)
    return _ClipTiming(start,end,fps,scroll=2)


def _clip_timing(package, name):
    """Only read the AFP label table. Decode geometry when the cue is played."""
    script = package.files.get('afp/bsi/'+name)
    ap = AP2(restore(package.files['afp/'+name].read(), script.read() if script else b''), name)
    r = ap.r
    fps = r.values('i',24)[0]/1024 if r.u32(12)&2 else r.values('f',24)[0]
    base = r.u32(36)
    _, num, count, _, off = r.values('HHIII',base)
    if not 1 <= fps <= 240 or num > 2048:
        raise ValueError('请选择有效谱面')
    labels = {}
    for i in range(num):
        n, label = r.values('HH',base + off + 4*i)
        labels[ap.string(label)] = n
    if name in ('ready','x_game_start'):
        # The 7th edition appends a separate movie after the exit fade.
        start, end = labels.get('game_start',0), labels['game_start_end']+1
        next_clip = labels.get('start', count)
        if name == 'ready' and end < next_clip <= count:
            end = min(next_clip, end + round(1.1*fps))
    else:
        # Include one complete pass of the hold loop. No results screen.
        start = labels.get('in', 0)
        end = count
    if not 0 <= start < end <= count or (end-start)/fps > 30:
        raise ValueError('请选择有效谱面')
    if name in ('ready','x_game_start'):
        return _ready_timing(start,end,fps,labels)
    return _ClipTiming(start,end,fps)


@lru_cache(maxsize=12)
def _timings(path, size, stamp):
    # Avoid opening the IFS reader on a truncated archive header.
    if size < 20:
        return {}
    times = {}
    with _open(path) as package:
        names = {'ready':('ready',),'matching':('x_game_start',)}.get(path.stem,_ENDINGS)
        for name in names:
            if 'afp/'+name in package.files:
                try:
                    times['ready' if name=='x_game_start' else name] = _clip_timing(package, name)
                except (OSError, KeyError, ValueError, struct.error):
                    continue
    return times


def _clips(files, archive):
    hud = files.get('game_hud')
    path = _archive(hud.parent,archive) if hud else None
    if hud and not path and archive=='ready' and hud.parent.name=='ver05':
        path = _archive(hud.parent,'matching')
    if path:
        try:
            return path, _timings(*_stamp(path))
        except (OSError, KeyError, ValueError, struct.error):
            pass
    return None, {}


def _durations(files, archive):
    _, timings = _clips(files, archive)
    return {name:t.duration for name,t in timings.items()}


def build_hud(audio, chart, version, cache, track=0):
    audio, chart = Path(audio), Path(chart)
    version, files = _edition(audio,version)
    hud_path = files.get('game_hud')
    top_path = files.get('game_nemsys_top')
    source = hud_path or files.get('heavenly_monitor')
    seconds = _durations(files, 'ready').get('ready', 0.)
    endings = _durations(files, 'hantei')
    track = track if 1 <= track <= 5 else 6
    key = blake2s(str((audio, chart, version, track, _stamp(source) if source else None)).encode('utf8'),
                  digest_size=16).hexdigest()
    path = Path(cache)/('hud-'+key+'.bgra')
    reply = dict(key=key,path=str(path),version=version,ready_seconds=seconds,
                 end_seconds=endings.get('complete', endings.get('finish', 0.)), end_durations=endings,
                 sprites={},layout={},notices=[],warnings=[])
    with path.open('wb') as out:
        if not source:
            return reply
        data = source.parents[2]
        title, jacket, level = _song(audio, chart, data, tenths=version>=7)
        atlas = _Atlas(out,data/'graphics/font',version)
        reply.update(sprites=atlas.sprites,layout=atlas.layout)
        if not hud_path:
            with _open(source) as monitor:
                atlas.heavenly(monitor,title,_jacket(jacket),level,track)
            if atlas.sprites:
                atlas.digits()
            return reply
        with _open(hud_path) as hud:
            requested = {'push_early','push_late','chain','hud_speed','hud_track_base','hud_main','hud_score','hud_score_ex','hud_score_max','hud'}
            if version == 6:
                requested.add('top_frame')
            movies = _movies(hud,requested)
            atlas.timing_animation(hud,movies)
            if 'hud_track_base' in movies:
                atlas.current(hud,movies,title,_jacket(jacket),level,track,_archive(hud_path.parent,'gauge'))
            elif top_path:
                atlas.vivid_scores(hud,movies.get('hud'))
                with _open(top_path) as monitor:
                    atlas.vivid(hud,monitor,title,_jacket(jacket),level,track)
            digits = _archive(hud_path.parent,'psd_num')
            if digits:
                with _open(digits) as numbers:
                    atlas.chain(hud,numbers,movies.get('chain'))
            else:
                atlas.chain(hud,None,movies.get('chain'))
        atlas.digits()
    return reply


class _Transition:
    def __init__(self, audio, version, archive, choices):
        self.version, files = _edition(Path(audio),version)
        path, timings = _clips(files,archive)
        name = next((key for key in choices if key in timings), None)
        if not path or not name:
            raise ValueError('未找到配套素材')
        self.timing = timings[name]
        self.fps = self.timing.fps
        self.outcome = name
        self.data = path.parents[2]
        self.standby = None
        if path.stem=='matching':
            name = 'x_game_start'
        self.package = Package(path)
        self.renderer = self.gpu = None
        self.previous = None
        try:
            load_ifs_files(self.package,lambda:False)
            self.clip = _movies(self.package,{name}).get(name)
            if self.clip is None:
                raise ValueError('未找到背景动画')
            if name=='ready':
                labels = {name:i for i,name in self.clip.timeline.labels}
                # The matching slot is normally filled by the game. Keep the
                # authored READY reveal and use its resident standby lettering.
                self.standby = _texture(self.package,'f_n_standby' if self.version>=7 else 'f_standby')
                self.entry = labels.get('moni_in',0)
                self.exit = labels.get('bg_out',self.entry)
            try:
                from .gpu import GpuDevice, GpuSceneRenderer
                self.gpu = GpuDevice()
                self.renderer = GpuSceneRenderer(self.package,self.clip,self.gpu)
            except (ImportError, RuntimeError, OSError):
                self.renderer = SceneRenderer(self.package,self.clip)
            self.renderer.scene.playback.driven = True
        except Exception:
            self.close()
            raise

    def render(self, seconds, size=(432,768)):
        if not math.isfinite(seconds):
            return None
        frame = self.timing.frame(seconds)
        if self.previous == (frame,size):
            return None
        try:
            image = self.renderer.render(frame,size)
        except RuntimeError:
            if self.gpu is None:
                raise
            self.renderer.close()
            self.gpu.close()
            self.gpu = None
            self.renderer = SceneRenderer(self.package,self.clip)
            self.renderer.scene.playback.driven = True
            image = self.renderer.render(frame,size)
        if self.standby is not None and self.entry < frame < self.exit:
            t = min(1,(frame-self.entry)/(.22*self.fps),(self.exit-frame)/(.2*self.fps))
            opacity = t*t*(3-2*t)
            w,h = self.standby.width(),self.standby.height()
            cy = 637 if self.version>=7 else 796
            with _paint(image) as painter:
                painter.scale(image.width()/1080,image.height()/1920)
                painter.setOpacity(opacity)
                _place(painter,self.standby,((1080-w)/2,cy-h/2,w,h))
        self.previous = (frame,size)
        return image

    def sound(self,cache):
        from .sdvx import transition_sound
        return transition_sound(self.data,self.version,self.outcome,cache,self.timing.duration,
                                cue_delay=self.timing.cue_delay)

    def close(self):
        for item in (self.renderer,self.gpu,self.package):
            if item:
                item.close()
        self.renderer = self.gpu = self.package = self.clip = self.previous = None


class Ready(_Transition):
    """Pre-roll. Keep the chart moving through the uncovered count-in."""
    def __init__(self, audio, version=0):
        super().__init__(audio, version, 'ready', ('ready',))


class Ending(_Transition):
    """Read only the requested judgement animation from the local hantei archive."""
    def __init__(self, audio, version=0, result='complete'):
        fallback = {'perfect_s': ('perfect','complete'), 'perfect': ('complete',),
                    'ultimate': ('complete',), 'saved': ('crash',)}
        options = (result, *fallback.get(result, ()), 'finish')
        super().__init__(audio, version, 'hantei', options)


class TransitionSequence:
    """An award is followed by TRACK COMPLETE, all on one audio timeline."""
    def __init__(self, audio, version, result=None, *, size=(432,768)):
        self.size = size
        self.first = Ending(audio,version,result) if result is not None else Ready(audio,version)
        self.followup = None
        self.first_frame = self.sound_path = self.sound_key = None
        if self.first.outcome in ('perfect_s','perfect','ultimate'):
            try:
                self.followup = Ending(audio,version,'complete')
            except (ValueError,OSError,RuntimeError,struct.error):
                pass
        tail = self.followup
        # Keep a short, uncovered beat between the award and TRACK COMPLETE.
        # Use the same offset for picture, system cue and navigator.
        # Regular results leave the playfield uncovered after the last
        # note. This wait is separate from the much shorter award gap.
        self.delay = .75 if result in ('complete','crash') else 0.
        self.award_end = self.delay + self.first.timing.duration
        self.split = self.award_end + (1/3 if tail else 0)
        self.in_gap = False
        self.duration = self.split + (tail.timing.duration if tail else 0)
        self.picture_seconds = self.duration - self.first.timing.scroll
        self.fps = max(self.first.fps,tail.fps) if tail else self.first.fps

    def sound(self, cache, crew):
        from .sdvx import transition_sound
        if self.sound_key != (cache,crew):
            clip = self.first
            self.sound_path = transition_sound(clip.data,clip.version,clip.outcome,cache,
                                               self.split,crew,followup=self.duration-self.split,
                                               cue_delay=self.delay+clip.timing.cue_delay)
            self.sound_key = cache,crew
        return self.sound_path

    def prepare(self, cache, crew):
        if self.first_frame is None:
            self.first_frame = self.first.render(0,self.size)
            if self.followup:
                self.followup.render(0,self.size)
                self.followup.previous = None
        return self.sound(cache,crew)

    def render(self, seconds):
        if seconds < self.delay or self.award_end <= seconds < self.split:
            # Time zero must always produce a frame. The native players
            # receive audio and clip metadata with that frame on every replay.
            if self.in_gap and seconds > 0:
                return None
            self.in_gap = True
            self.first.previous = None
            if self.followup:
                self.followup.previous = None
            return _image(*self.size)
        self.in_gap = False
        if seconds == self.delay:
            self.first.previous = None
            if self.followup:
                self.followup.previous = None
            if self.first_frame is not None:
                return self.first_frame
        if self.followup and seconds >= self.split:
            return self.followup.render(seconds-self.split,self.size)
        return self.first.render(seconds-self.delay,self.size)

    def close(self):
        self.first.close()
        if self.followup:
            self.followup.close()
        self.first_frame = None
