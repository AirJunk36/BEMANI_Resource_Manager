"""Small, local NEMSYS light animations for the two native chart players."""
from contextlib import closing
import math
import re
from xml.etree import ElementTree

from PySide6.QtGui import QImage

from .afp import load_animations
from .render import SceneRenderer
from .sdvx_skin import _light_alpha


_PARTS = ('io_button1','io_button2','io_button3','io_button4',
          'io_long1','io_long2','io_vol_left','io_vol_right')
_STYLES = ('v','i','ii','iii','iv')


def _styles(data):
    """The PNG number is not an indication of the physical button layout."""
    path = data/'others/custom_nemsys.xml'
    try:
        if path.is_symlink() or path.stat().st_size > 4*1024*1024:
            return {}
        raw = path.read_bytes()
        try:
            tree = ElementTree.fromstring(raw.decode('utf-8-sig'))
        except UnicodeDecodeError:
            tree = ElementTree.fromstring(raw.decode('cp932',errors='replace'))
    except (OSError,ValueError,ElementTree.ParseError):
        return {}
    styles = {}
    for row in tree.findall('info'):
        name = row.findtext('texture_name','').strip().removesuffix('.png')
        suffix = row.findtext('io_type_suffix','').strip().lower()
        if suffix in _STYLES and re.fullmatch(r'nemsys_[0-9]+',name):
            styles[name] = suffix
    return styles


def _samples(labels, fps, knob):
    # A BT/FX hit only lasts 8 frames at 120 Hz. Keep its full time
    # resolution and sample the longer pulses and knob rings at 30 Hz.
    spans = (('vol_hit_in',8,30),('vol_loop',6,30),('vol_notice',9,30)) if knob else (
        ('btn_hit',8,120),('btn_push',5,30))
    for name,count,rate in spans:
        start = labels.get(name)
        for i in range(count):
            yield None if start is None else start + int(i*fps/rate)


def _bounds(frames):
    # Every light uses the same 1200 x 600 canvas, centered inside the
    # 1800 x 900 deck. Keep off-canvas extents for the wider knob styles.
    points = []
    for draws in frames:
        for draw in draws:
            a,b,c,d,tx,ty = draw.matrix
            points.extend((a*x+c*y+tx,b*x+d*y+ty) for x,y,*_ in draw.vertices)
    if not points:
        return None
    xs,ys = zip(*points)
    x,y = math.floor(min(xs)),math.floor(min(ys))
    w,h = math.ceil(max(xs))-x,math.ceil(max(ys))-y
    if 0<w<=1200 and 0<h<=600:
        return [x,y,w,h]


def _frames(renderer, clip, labels, knob):
    renderer.scene.playback.driven = True
    for frame in _samples(labels,clip.movie.fps,knob):
        if frame is None or frame>=len(clip.timeline.frames):
            yield []
        else:
            # Vivid Wave includes transparent debugging rectangles.
            yield [d for d in renderer.scene.draws(frame) if d.texture and d.multiply[-1]>0]


def load_deck_effects(package, append):
    """Append deck_STYLE_SLOT_FRAME and return crop boxes and PNG style IDs."""
    styles = _styles(package.path.parent.parent.parent)
    variants = set(styles.values()) | {'v'}
    names = set(_PARTS) | {f'{key}_{s}' for key in _PARTS for s in variants}
    animations,_ = load_animations(package,lambda:False,external={'mode':'off'},only=names)
    movies = {a.name:a for a in animations if a.name in names}
    boxes = {}
    remaining = 20*1024*1024
    blank = QImage(1,1,QImage.Format.Format_ARGB32_Premultiplied)
    blank.fill(0)
    for suffix in _STYLES:
        for slot,key in enumerate(_PARTS):
            # VI/VII: timing labels live in the wrapper, but the actual
            # placements and art belong to the selected suffix's clip.
            wrapper = movies.get(key)
            clip = movies.get(f'{key}_{suffix}') or (wrapper if suffix=='v' else None)
            if not clip or not wrapper:
                continue
            labels = {label:f for f,label in wrapper.timeline.labels}
            with closing(SceneRenderer(package,clip)) as renderer:
                frames = list(_frames(renderer,clip,labels,slot>=6))
                box = _bounds(frames)
                if not box:
                    continue
                prefix = f'deck_{suffix}_{slot}'
                x,y,w,h = box
                renderer.scene.export_rect = (x,x+w,y,y+h)
                # Keep the common deck near half resolution. Extra layouts
                # share the parent skin's limited atlas with notes and HUD.
                scale = .4 if slot>=6 and suffix!='v' else .5
                size = max(1,round(w*scale)),max(1,round(h*scale))
                need = 4*sum(size[0]*size[1] if draws else 1 for draws in frames)
                if need > remaining:
                    continue
                remaining -= need
                boxes[prefix] = box
                for i,draws in enumerate(frames):
                    image = blank
                    if draws:
                        image = renderer.render(0,size,draws=draws)
                        _light_alpha(image)
                    append(f'{prefix}_{i}',image)
    styles = {k:s for k,s in styles.items() if f'deck_{s}_0' in boxes}
    # The original I skin occupies less of its PNG than the two recolors.
    # Values fitted to the button centers: scale about x=675, then shift Y.
    if styles.get('nemsys_0008')=='i':
        boxes['nemsys_0008'] = [.891,60,0,0]
    return boxes,styles
