"""Local, versioned SDVX playfield assets for both native viewers."""
from contextlib import closing
from hashlib import blake2s
from pathlib import Path
import re
import sys


def _data_root(audio):
    music = next((p for p in audio.parents if p.name.casefold() == 'music'), None)
    if not music:
        return None
    data = music.parent
    if data.parent.name.casefold() == 'data_mods' and not (data/'graphics').is_dir():
        data = data.parent.parent/'data'
    if (data/'graphics').is_dir():
        return data


_ARCHIVES = {
    'game_notes': ('game_notes',),
    'game_lane': ('game_lane', 'game_lane_'),
    'game_air': ('game_air',),
    'game_nemsys': ('game_nemsys', 'game_nemsys01'),
    'game_hud': ('game_hud',),
    'game_nemsys_top': ('game_nemsys_top',),
    'lane_00': ('lane_00',),
    'game_effect': ('game_effect', 'game_effect_ver05'),
    'game_effect_geo': ('game_effect_geo_ver05',),
    'game_effect_hg': ('game_effect_hg',),
}


def _editions(audio):
    """Newer releases ship only changed archives. Inherit in one direction."""
    root = _data_root(Path(audio))
    if not root:
        return []
    graphics = root / 'graphics'
    versions = sorted((v for v in graphics.glob('ver*') if re.fullmatch(r'ver\d{2}', v.name)
                       and v.is_dir() and not v.is_symlink()), key=lambda p: p.name)
    files, choices = {}, []
    for folder in versions:
        updated = set()
        for key, names in _ARCHIVES.items():
            for name in names:
                path = folder / (name + '.ifs')
                if path.is_file() and not path.is_symlink():
                    updated.add(key)
                    files[key] = path
                    break
        if 'game_effect' in updated and 'game_effect_geo' not in updated:
            files.pop('game_effect_geo', None)
        if 'game_notes' in files:
            files.pop('game_air', None)
        if 'game_hud' in updated and 'game_nemsys_top' not in updated:
            files.pop('game_nemsys_top', None)
        if updated.intersection({'game_hud', 'game_nemsys', 'game_nemsys_top', 'game_lane', 'game_notes', 'lane_00'}):
            version = int(folder.name[3:])
            current = files.copy()
            if version == 4 and 'game_hud' not in current:
                # The later multipurpose monitor archive retains IV's original
                # top_frame and monitor digits. Bind only those to this edition.
                monitor = graphics/'ver05/game_nemsys_top.ifs'
                if monitor.is_file() and not monitor.is_symlink() and not monitor.parent.is_symlink():
                    current['heavenly_monitor'] = monitor
            choices.append((version, current))
    return choices[::-1]


def skin_files(audio, version=0):
    editions = _editions(audio)
    return next((files for number, files in editions if number == version), editions[0][1] if editions else {})


def _turn_files(files):
    return {k:v for k,v in files.items() if k=='game_effect_hg'}


def skin_catalog(audio):
    return [dict(id=number, key=skin_key(files), turn_key=skin_key(_turn_files(files)),
                 has_controller='game_nemsys' in files,
                 lane_only=not {'game_nemsys','game_hud','heavenly_monitor'}.intersection(files))
            for number, files in _editions(audio)]


def skin_key(files):
    digest = blake2s(digest_size=16)
    for path in files.values():
        stat = path.stat()
        digest.update(f'{path}:{stat.st_mtime_ns}:{stat.st_size}'.encode('utf-8'))
    return digest.hexdigest() if files else ''


def _controller(package, layout):
    from .afp import load_animations
    from .render import SceneRenderer
    animations, _ = load_animations(package, lambda: False, external={'mode': 'off'}, only={'io','hantei_line'})
    deck = next((a for a in animations if a.name == 'io'), None)
    if not deck:
        return None, None, None
    marks = {label: frame for frame, label in deck.timeline.labels}
    with closing(SceneRenderer(package, deck)) as renderer:
        frame = marks.get('io_loop', 0)
        # 'io' uses an 1800-wide overscan canvas with a 1080-wide viewport.
        # The judgement frame and its multiply mask straddle the lane.
        draws = list(renderer.scene.draws(frame))
        if not any((d.texture or '').startswith('hantei_') for d in draws):
            # V places the rail in a sibling movie whose centre is two
            # pixels above the controller's local origin.
            from dataclasses import replace
            sibling = next((a for a in animations if a.name=='hantei_line'),None)
            if sibling:
                with closing(SceneRenderer(package,sibling)) as rail:
                    for d in rail.scene.draws(0):
                        if (d.texture or '').startswith('hantei_') or d.texture=='eff_vol_r':
                            draws.append(replace(d,matrix=(*d.matrix[:5],d.matrix[5]+2)))
        masks = [d for d in draws if d.texture == 'hantei_mask' and d.blend == 3]
        rails = [d for d in draws if (d.texture or '').startswith('hantei_') and d.texture != 'hantei_mask']
        sockets = [d for d in draws if d.texture == 'eff_vol_r' and d.vertices]
        parts = [d for d in draws if not (d.texture or '').startswith('hantei_')
                 and d.texture not in ('eff_vol_r','eff_n')]
        from .sdvx_hud import _bounds, _paint, _place, _texture
        mount = next((d for d in parts if (d.texture or '').startswith('io_main_')),None)
        if mount and mount.vertices:
            x,y,w,h = _bounds(mount)
            if w>0 and h>0:
                layout['mount'] = [x-900,y-271,w,h]
        plate = renderer.render(frame, draws=parts)
        line = shade = None
        if (plate.width(), plate.height()) == (1800, 900):
            if masks:
                # Isolate the lit pixels in the original movie coordinate space.
                # Multiplying onto the transparent atlas here would bake a grey
                # rectangle into the deck instead of shading the moving field.
                import numpy as np
                mask = renderer.render(frame, draws=masks)
                alpha = np.frombuffer(mask.constBits(), dtype=np.uint8).reshape(900, 1800, 4)[271:, :, 3]
                rows = np.flatnonzero(alpha.any(axis=1))
                if rows.size:
                    shade = mask.copy(0, 271, 1800, int(rows[-1]) + 1)
            if rails:
                line = renderer.render(frame, draws=rails).copy(140, 175, 1520, 192)
                if len(sockets)==2:
                    # The two contact lights belong in front of the sockets,
                    # not behind the opaque body of the judgement rail.
                    from PySide6.QtGui import QPainter
                    points = sorted(x+w/2 for x,_,w,_ in map(_bounds,sockets))
                    layout['contacts'] = [points[0]-900, points[1]-900]
                    glow = _texture(package,'eff_vol_r')
                    core = _texture(package,'hantei_line02')
                    with _paint(line) as painter:
                        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
                        for side,cx in enumerate(points):
                            x = cx-140
                            _place(painter,core,(x-18*side,89,19,14))
                            _place(painter,glow,(x-27,69,54,54))
                            _place(painter,glow,(x-13,83,26,26))
            plate = plate.copy(0, 252, 1800, 648)
        return plate, line, shade


def _slam_effects(package, append, layout):
    """Composite the cabinet's fan, particles and moving bars once, off the UI thread."""
    from contextlib import ExitStack
    from functools import lru_cache
    from PySide6.QtGui import QPainter
    from .render import SceneRenderer
    from .sdvx_hud import _bounds, _image, _movies, _paint, _place, _texture

    colors = ('blue','red','green','yell')
    layers = ('efhg_curve_', 'efhg_dust_', 'ef_line_hg_')
    movies = _movies(package,{layer+color for color in colors for layer in layers})
    # Register a leftward turn on the 1080-wide rail. The 1800×650 fan
    # converges at (120,530). Its origin travels from socket to socket.
    fps, ticks = 120, 80
    layout['turn'] = [1080,504,420,fps,ticks]
    for tone,color in enumerate(colors):
        if layers[0]+color not in movies:
            continue
        with ExitStack() as stack:
            @lru_cache(maxsize=32)
            def texture(name):
                return _texture(package,name)

            scenes = []
            for i,layer in enumerate(layers):
                movie = movies.get(layer+color)
                if movie is not None:
                    renderer = stack.enter_context(closing(SceneRenderer(package,movie)))
                    renderer.scene.playback.driven = True
                    scenes.append((i,movie,renderer.scene))
            for t in range(ticks):
                # The small, dim particles persist after the bright fan ends.
                # Use a smaller buffer for the trail to keep the sheet bounded.
                width = 480 if t < 20 else 288
                image = _image(width,round(width*504/1080))
                with _paint(image) as painter:
                    painter.scale(width/1080,image.height()/504)
                    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
                    for i,movie,scene in scenes:
                        frame = int(t*movie.movie.fps/fps)
                        if frame >= movie.length:
                            continue
                        if i == 0:
                            p = min(1,t/max(1,(movie.length-1)*fps/movie.movie.fps*.73))
                            scale,x,y = .77,1028-978*p-.77*120,420-.77*530
                        elif i == 1:
                            scale,x,y = .86,-90,-80
                        else:
                            scale,x,y = .43,482,-160
                        for d in scene.draws(frame):
                            if not d.texture or not d.vertices or d.multiply[3]<=0:
                                continue
                            left,top,w,h = _bounds(d)
                            painter.setOpacity(d.multiply[3])
                            _place(painter,texture(d.texture),(x+left*scale,y+top*scale,w*scale,h*scale))
                append(f'turn_{tone}_{t}',image)
            texture.cache_clear()


def _sweep(package, append):
    """Bake a small trailing light from the two judgement rail emitters."""
    from PySide6.QtGui import QPainter, QColor, QLinearGradient
    from .sdvx_hud import _image, _paint, _place, _texture
    glow = _texture(package,'eff_vol_r')
    beam = _texture(package,'eff_n')
    if glow is None:
        return
    light = _image(320,100)
    with _paint(light) as p:
        _place(p,beam,(0,43,270,14))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Plus)
        _place(p,glow,(14,31,278,38))
        _place(p,glow,(220,0,100,100))
        _place(p,glow,(200,27,119,46))
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        fade = QLinearGradient(0,0,270,0)
        fade.setColorAt(0,QColor(0,0,0,0))
        fade.setColorAt(1,QColor(0,0,0,255))
        p.fillRect(light.rect(),fade)
    append('sweep_right',light)
    append('sweep_left',light.mirrored(True,False))


def _project_lane(image, *, origin=.5):
    # One perspective-correct, antialiased texture. The native players crop its
    # upper end as the camera moves, avoiding per-row seams and resampling.
    from PySide6.QtGui import QImage, QPainter, QTransform
    w, h = image.width(), image.height()
    result = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    result.fill(0)
    painter = QPainter(result)
    try:
        painter.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        # Leave room above the visible horizon, even when the lane extends
        # behind the controller. Both native projections crop the same 95%.
        shift = .95*w*origin
        painter.setTransform(QTransform(.05, 0, 0, -shift/h, .05, -.95/h, shift, 0, 1))
        painter.drawImage(0, 0, image)
    finally:
        painter.end()
    return result


def _monitor(package, animations):
    from .render import SceneRenderer
    top = next((a for a in animations if a.name == 'top_frame'), None)
    if not top:
        return None
    frame = next((i for i, label in top.timeline.labels if label == 'monitor_loop'), 0)
    with closing(SceneRenderer(package, top)) as renderer:
        image = renderer.render(frame)
        return image.copy(0, 0, image.width(), min(306, image.height()))


def _air_notices(package, append):
    """IV ships the eight L/R warning plates separately in game_air."""
    from .sdvx_hud import _image, _paint, _place, _texture
    result = []
    for side, hand in enumerate('lr'):
        key = f'notice_{side}_air'
        for digit, color in enumerate(('blue','red','gre','y')):
            plate = _texture(package, f'track_yokoku_{color}_{hand}')
            if plate is None:
                continue
            image = _image(128,160)
            with _paint(image) as painter:
                _place(painter,plate,(24,3,80,154))
            append(key if digit==side else f'{key}_{digit}',image)
        result.append(dict(side=side,fps=60,loop=0,out=35,frames=[key]*41))
    return result


def _notices(package, animations, append):
    """Read the in / loop / out labels. Audio-time trigger policy lives in the viewer."""
    from .render import SceneRenderer
    result = []
    for side, name in enumerate(('vol_left_notice', 'vol_right_notice')):
        clip = next((a for a in animations if a.name == name), None)
        if not clip or not (0 < clip.length <= 180 and 1 <= clip.movie.fps <= 240):
            continue
        marks = {label.rsplit('_', 1)[-1]: f for f, label in clip.timeline.labels}
        start = marks.get('loop', 0)
        end = marks.get('out', clip.length)
        if not 0 <= start < end <= clip.length:
            continue
        with closing(SceneRenderer(package, clip)) as renderer:
            # Cache only the small animated area next to the highway, not
            # a full 1080x1920 image for every frame of both notifications.
            left = side*824
            renderer.scene.export_rect = (left, left+256, 1064, 1384)
            names = []
            unique = {}
            for i in range(clip.length):
                image = renderer.render(i, (128, 160))
                digest = blake2s(image.constBits(), digest_size=12).digest()
                if digest not in unique:
                    unique[digest] = f'notice_{side}_{i}'
                    append(unique[digest], image)
                names.append(unique[digest])
            result.append(dict(side=side, fps=clip.movie.fps, loop=start, out=end, frames=names))
    return result


def _vivid_effects(package, append, layout, *, buttons):
    # V uses composite AFP movies. Its CRITICAL movie is the highest
    # judgment available. Keep both sources for the recolourable cursor.
    from .afp import load_animations
    from .render import SceneRenderer
    names = {'x_near', 'x_critical', 'x_damage'} if buttons else {
        'vol_cursor_l','vol_cursor_r','l_vol_corner','r_vol_corner','l_vol_loop','r_vol_loop'}
    clips, _ = load_animations(package, lambda: False, external={'mode':'off'}, only=names)
    for clip in clips:
        if clip.name not in names:
            continue
        with closing(SceneRenderer(package, clip)) as renderer:
            renderer.scene.playback.driven = True
            if buttons:
                mode = "error" if clip.name == "x_damage" else clip.name[2:]
                renderer.scene.export_rect = (148,572,-12,412)
                for i in range(min(clip.length,56 if mode in ('near','error') else 37)):
                    frame = renderer.render(i,(184,184))
                    append(f'hit_{mode}_{i}',frame)
                    if mode == 'critical':
                        append(f'hit_scritical_{i}',frame)
            elif clip.name.startswith('vol_cursor_'):
                side = int(clip.name.endswith('_r'))
                renderer.scene.export_rect = (0,120,-31,99)
                append(f'cursor_{side}', renderer.render(0))
            else:
                side = int(clip.name[0]=='r')
                loop = clip.name.endswith('_loop')
                if loop:
                    # The glow moves for 288 source ticks, including particles
                    # above the rail. Sample the full V loop at cabinet rate.
                    renderer.scene.export_rect = (73,377,-64,476)
                    stride = max(1,round(clip.movie.fps/60))
                    frames = range(0,min(288,clip.length),stride)
                    layout[f'spin_{side}'] = [304,540,119,clip.movie.fps/stride,len(frames)]
                    for i,t in enumerate(frames):
                        append(f'spin_{side}_{i}',renderer.render(t,(108,192)))
                else:
                    for i in range(min(30,clip.length)):
                        append(f'slam_{side}_{i}',renderer.render(i,(144,105)))


def _cursors(package, append):
    from dataclasses import replace
    from .afp import load_animations
    from .render import SceneRenderer
    animations, _ = load_animations(package, lambda: False, external={'mode': 'off'},
                                    only={'vol_cursor_wlx_360'})
    cursor = next((a for a in animations if a.name == 'vol_cursor_wlx_360'), None)
    if not cursor:
        return
    with closing(SceneRenderer(package, cursor)) as renderer:
        renderer.scene.export_rect = (960, 1080, 0, 130)
        draws = list(renderer.scene.draws(0))
        for i, color in enumerate(('blue', 'red', 'green', 'yellow')):
            tinted = [replace(d, texture='cursor_color_'+color)
                      if d.texture == 'cursor_color_blue' else d for d in draws]
            append(f'cursor_{i}', renderer.render(0, draws=tinted))


def _judgements(package, append, layout):
    """Read timing, registration and opacity from the resident effects movies."""
    from .render import SceneRenderer, qimage
    from .sdvx_hud import _bounds, _movies
    from PySide6.QtCore import Qt
    clips = _movies(package, {'ef_btn_all', 'ef_cursor_blue', 'ef_vo_corner_l_r', 'ef_vol_out_l'})
    smooth = Qt.TransformationMode.SmoothTransformation

    def light(key, texture, width):
        source = package.texture(texture)
        if source is not None:
            append(key, qimage(source).scaledToWidth(width,smooth))

    clip = clips.get('ef_btn_all')
    if clip:
        marks = {label: index for index,label in clip.timeline.labels}
        with closing(SceneRenderer(package,clip)) as renderer:
            renderer.scene.playback.driven = True
            for name, limit in [('error',56), ('near',56), ('critical',37), ('scritical',37)]:
                first = marks.get('btn_'+name)
                if first is None:
                    continue
                for i in range(limit):
                    frame = first + int(i*clip.movie.fps/120)
                    if frame >= clip.length:
                        break
                    for draw in renderer.scene.draws(frame):
                        if not draw.texture or not draw.texture.startswith(('ef_error', 'ef_near_', 'ef_critical_')):
                            continue
                        x,y,w,h = _bounds(draw)
                        key = f'hit_{name}_{i}'
                        source = package.texture(draw.texture)
                        if source is None or w <= 0 or h <= 0:
                            break
                        image = qimage(source)
                        # The lettering sits above the burst on one sprite.
                        # Only the lettering moves between judgment positions.
                        cut = min(h, 68 if name == 'scritical' else 53)
                        split = round(image.height()*cut/h)
                        label = image.copy(0,0,image.width(),split)
                        append('word_'+key,label.scaledToWidth(min(216,image.width()),smooth))
                        # The AP2 bounds include transparent padding and the
                        # expanding glow. Keep both halves on the same scale.
                        layout['word_'+key] = [x-360,y-200,w,cut,draw.multiply[3]]
                        if split < image.height():
                            burst = image.copy(0,split,image.width(),image.height()-split)
                            append(key,burst.scaledToWidth(168,smooth))
                            layout[key] = [x-360,y-200+cut,w,h-cut,draw.multiply[3]]
                        break
            if 'btn_loop' in marks:
                for i in range(30):
                    for draw in renderer.scene.draws(marks['btn_loop']+i):
                        if (draw.texture or '').startswith('ef_long_'):
                            x,y,w,h = _bounds(draw)
                            key = f'hold_{i}'
                            light(key,draw.texture,128)
                            layout[key] = [x-360,y-200,w,h,draw.multiply[3]]
                            break

    # The cursor host scales each child by 0.7 about (300,425).
    cursor = clips.get('ef_cursor_blue')
    if cursor:
        with closing(SceneRenderer(package,cursor)) as renderer:
            renderer.scene.playback.driven = True
            for i in range(min(120,cursor.length)):
                rays = []
                for d in renderer.scene.draws(i):
                    if d.texture == 'ef_cursor_sb':
                        x,y,w,h = _bounds(d)
                        rays.extend([round((y-425)*.7,3),round(w*.7,3),round(h*.7,3),d.multiply[3]])
                if len(rays) == 8:
                    layout[f'rays_{i}'] = rays
    for i in range(30):
        for color,letter in enumerate('brgy'):
            light(f'spin_{color}_{i}',f'ef_cursor_{letter}_{i:02}',88)
    for kind, movie, prefix, count, width in (
            ('slam','ef_vo_corner_l_r','ef_vol_corner_',20,206),
            ('release','ef_vol_out_l','ef_vol_out_',50,132)):
        clip = clips.get(movie)
        if not clip:
            continue
        with closing(SceneRenderer(package,clip)) as renderer:
            renderer.scene.playback.driven = True
            for i in range(min(count,clip.length)):
                draw = next((d for d in renderer.scene.draws(i) if (d.texture or '').startswith(prefix)),None)
                if not draw:
                    continue
                x,y,w,h = _bounds(draw)
                for side,letter in enumerate('lr'):
                    key = f'{kind}_{side}_{i}'
                    light(key,draw.texture.replace(prefix+'l_',prefix+letter+'_'),width)
                    layout[key] = [x-250,y-200,w,h,draw.multiply[3]]


def _strip(image, end=.6):
    """Crop along the direction of travel, preserving the entire cross-section."""
    w,h = image.width(),image.height()
    vertical = w >= h
    length = h if vertical else w
    first = round(length*.4)
    size = max(1,round(length*end)-first)
    return image.copy(0,first,w,size) if vertical else image.copy(first,0,size,h)


def _laser_profile(image):
    """Apply the same light transfer to the idle, contact and miss atlases."""
    import numpy as np
    from PySide6.QtGui import QImage
    # The regular material tints green by 0.95, independently of opacity.
    # The 2/3 display gain is measured on dark lanes in the reference frames.
    # Apply it once before interpolation and additive composition, preserving
    # atlas alpha and the relative brightness of the two held phases.
    pixels = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    rgb = np.frombuffer(pixels.bits(),np.uint8).reshape(-1,4)[:,:3]
    rgb[:] = (rgb.astype(np.uint16)*np.array((20,19,20),dtype=np.uint16)+15)//30
    return pixels


def _corners(image, name, append):
    """Fold a single width profile around each right angle to avoid seams."""
    import numpy as np
    from PySide6.QtGui import QImage
    src = image.convertToFormat(QImage.Format.Format_RGBA8888)
    row = np.frombuffer(src.constBits(), np.uint8).reshape(src.height(),-1,4)[src.height()//2]
    # Missed turns have no thin illuminated outline. The reduced tile
    # keeps all three states inside the fixed native texture budget.
    height = 20 if name.endswith('_miss') else 30
    y = (np.arange(height)[:,None]+.5)/height
    for n in range(23):
        length = n/4
        width = round(height*(1+length))
        x = (np.arange(width)+.5)*(1+length)/width
        # A pair of 45 degree mitres. The bottom edge samples the source
        # lane's width, the top edge the destination's, even for short slams.
        u = np.minimum(x,np.maximum(x-length,y))
        pixels = row[(u*len(row)).astype(int)]
        corner = QImage(pixels.data,width,height,4*width,QImage.Format.Format_RGBA8888)
        append(f'{name}_R_{n}',corner)
        append(f'{name}_L_{n}',corner.mirrored(True,False))


def _light_alpha(image):
    """Remove opaque black mattes from additive lights, keeping premultiplied RGB."""
    import numpy as np
    pixels = np.frombuffer(image.bits(), dtype=np.uint8).reshape(-1, 4)
    np.maximum(pixels[:, 0], pixels[:, 1], out=pixels[:, 3])
    np.maximum(pixels[:, 2], pixels[:, 3], out=pixels[:, 3])


def read_skin(audio, cache, version=0, atlases=None, *, turns=False):
    """Place only the sprites needed by the native preview in the worker cache."""
    from PySide6.QtGui import QImage
    from .render import qimage
    from .resources import Package, load_ifs_files

    files = skin_files(audio, version)
    if turns:
        files = _turn_files(files)
    key = skin_key(files)
    target = Path(cache) / ('skin-' + key + '.bgra')
    if atlases is not None and key in atlases and target.exists():
        atlases.move_to_end(key)
        return atlases[key]
    sprites, warnings, notices = {}, [], []
    wanted = {
        'lane_00': ('lane',),
        'game_lane': ('line_01_shou',),
        'heavenly_monitor': ('hantei_line01',),
        'game_notes': ('notes_BT_chip', 'notes_BT_onFX', 'notes_FX_chip', 'notes_BT_long_st', 'notes_FX_long_st',
                       'notes_FX_long_end', 'notes_BT_long_offlp', 'notes_FX_long_offlp',
                       'notes_BT_long_lp', 'notes_FX_long_lp', 'notes_BT_long_onlp', 'notes_FX_long_onlp',
                       *(f'notes_AD_{i:02}_{k}' for i in range(4) for k in ('h_lp','h_on','w_lp','w_on','stL','stR'))),
        'game_hud': ('gamehud_top', 'gamehud_top_logo', 'hud_info_base', 'hud_time_bar'),
        'game_nemsys': ('hantei_line01', 'io_eff_wa_l_10', 'io_eff_wa_R_10'),
        'game_effect': ('ef_cursor_sb', 'ef_cursor_sr', 'ef_cursor_sg', 'ef_cursor_sy'),
    }
    aliases = {
        'game_notes': {f'notes_AD_{i:02}_h_miss':f'notes_AD_{i:02}_h_off' for i in range(4)},
        'game_air': {f'notes_AD_{i:02}_{key}': f'track_{color}{tail}'
                     for i, color in enumerate(('blue', 'red', 'green', 'y'))
                     for key,tail in (('h_lp',''), ('h_on','_ok'), ('w_lp','_2'), ('w_on','_2_ok'),
                                      ('h_miss','_miss'), ('w_miss','_2_miss'))},
    }
    if 'game_notes' not in files:
        aliases['game_lane'] = {'notes_BT_chip': 'test_notes', 'notes_FX_chip': 'long_short',
                                'notes_BT_onFX': 'test_notes', 'notes_BT_long_st': 'short_long',
                                'notes_FX_long_st': 'long_n_00_1_st', 'notes_FX_long_end': 'long_n_00_1_end',
                                'notes_BT_long_offlp': 'short_long_n3', 'notes_FX_long_offlp': 'long_n_00_1',
                                'notes_BT_long_lp': 'short_long_n', 'notes_FX_long_lp': 'long_n_00',
                                'notes_BT_long_onlp': 'short_long_n2', 'notes_FX_long_onlp': 'long_n_00_2'}
    deck_boxes, deck_styles, layout = {}, {}, {}
    repeated = {}
    with target.open('wb') as out:
        def append(name, image):
            if image is None or image.isNull():
                return
            if name == 'lane':
                image = _project_lane(image)
            elif (sys.platform != 'win32' and name.startswith('notes_') and
                  name.endswith(('_long_lp','_long_onlp','_long_offlp','_h_lp','_h_on','_h_miss'))):
                # All vertical ribbons share the same vanishing point. Put
                # the perspective in a reusable texture once for native CG.
                from PySide6.QtCore import Qt
                # The two 270-unit FX fills sit in 272-unit lanes. Project
                # from the shared inner edge to avoid resampling two opposing
                # shears into a dotted seam down the middle of the playfield.
                fx = name.startswith('notes_FX_long_') and image.width()==270
                source = image.scaled(270 if fx else 160,768,Qt.AspectRatioMode.IgnoreAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation)
                if fx:
                    source = source.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
                    append('edge_'+name,_project_lane(source.copy(-1,0,272,768),origin=0))
                else:
                    append('band_'+name,_project_lane(source))
            if name.startswith('ef_cursor_s') and image.width() > 320:
                from PySide6.QtCore import Qt
                image = image.scaledToWidth(320,Qt.TransformationMode.SmoothTransformation)
            image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            size = image.sizeInBytes()
            if size > 16*1024*1024 or out.tell()+size > 80*1024*1024:
                return
            if name.startswith(('ef_cursor_s', 'io_eff_wa_', 'sweep_', 'turn_', 'hit_', 'word_', 'hold_', 'slam_', 'spin_', 'release_')):
                _light_alpha(image)
            if name.startswith(('hit_', 'word_', 'hold_', 'spin_', 'slam_', 'release_', 'deck_', 'turn_')):
                digest = (image.width(),image.height(),blake2s(image.constBits(),digest_size=12).digest())
                if digest in repeated:
                    sprites[name] = sprites[repeated[digest]]
                    return
                repeated[digest] = name
            sprites[name] = [out.tell(), image.width(), image.height()]
            out.write(image.constBits())

        for name, path in files.items():
            if name == 'game_effect_hg' and not turns:
                continue
            try:
                with closing(Package(path)) as package:
                    load_ifs_files(package, lambda: False)
                    if turns:
                        _slam_effects(package,append,layout)
                        continue
                    textures = {item: item for item in wanted.get(name, ())}
                    textures.update(aliases.get(name, {}))
                    for sprite, source in textures.items():
                        texture = package.texture(source)
                        if texture is not None:
                            image = qimage(texture)
                            # atlas regions contain a one-pixel duplicate border.
                            # It must not widen a BT cap or appear between adjacent FX holds.
                            if sprite.startswith('notes_') or sprite == 'lane':
                                image = image.copy(1,1,image.width()-2,image.height()-2)
                            if name == 'game_notes':
                                if sprite == 'notes_BT_onFX' and image.width()==136:
                                    # This sprite already contains wider transparent margins.
                                    # Leave the orange border, but keep an adjacent BT readable.
                                    image = image.copy(8,0,120,image.height())
                                elif sprite.startswith('notes_AD_') and sprite.endswith(('_lp','_on','_miss')):
                                    image = _strip(image)
                                elif sprite.startswith('notes_AD_') and sprite.endswith(('_stL','_stR')):
                                    # The marker starts at V=0.1 in bottom-origin UVs. Keep the leading stripe.
                                    inset = round(image.height() * .1)
                                    image = image.copy(0,0,image.width(),image.height()-inset)
                                elif '_long_' in sprite and sprite.endswith('lp'):
                                    image = _strip(image,.8)
                            beam = sprite.startswith('notes_AD_') and sprite.endswith(('_h_lp','_h_on','_h_miss'))
                            if beam or sprite.endswith(('_w_lp','_w_on')):
                                image = _laser_profile(image)
                            append(sprite, image)
                            if beam:
                                _corners(image, sprite.replace('_h_', '_join_'), append)
                            if name == 'game_notes' and sprite.endswith(('_h_lp','_h_on')) and sprite.startswith(('notes_AD_02','notes_AD_03')):
                                from PySide6.QtGui import QTransform
                                append(sprite.replace('_h_', '_w_'), image.transformed(QTransform().rotate(90)))
                    if name == 'game_air':
                        notices = _air_notices(package, append)
                    if name == 'heavenly_monitor':
                        _sweep(package,append)
                        layout.setdefault('contacts',[-490,488])
                    if name == 'game_nemsys':
                        controller, line, shade = _controller(package, layout)
                        append('controller', controller)
                        append('judgement', line)
                        _sweep(package,append)
                        append('lane_mask', shade)
                        from .sdvx_deck import load_deck_effects
                        deck_boxes, deck_styles = load_deck_effects(package, append)
                    if name == 'game_effect_geo':
                        _vivid_effects(package, append, layout, buttons=True)
                    elif name == 'game_effect' and path.stem == 'game_effect_ver05':
                        _vivid_effects(package, append, layout, buttons=False)
                    elif name == 'game_effect':
                        _cursors(package, append)
                        _judgements(package, append, layout)
                    if name == 'game_hud':
                        from .afp import load_animations
                        clips = {'vol_left_notice', 'vol_right_notice'}
                        if 'gamehud_top' not in sprites and 'game_nemsys_top' not in files:
                            clips.add('top_frame')
                        animations, _ = load_animations(package, lambda: False, external={'mode': 'off'},
                                                       only=clips)
                        if 'top_frame' in clips:
                            append('gamehud_top', _monitor(package, animations))
                        notices = _notices(package, animations, append)
            except Exception as error:
                warnings.append(f'{path.name} · {error}')
    reply = dict(key=key, path=str(target), sprites=sprites, warnings=warnings, notices=notices,
                 deck_boxes=deck_boxes, deck_styles=deck_styles, layout=layout)
    if atlases is not None and not warnings:
        atlases[key] = reply
        while len(atlases) > 5:
            old = atlases.popitem(last=False)[1]
            try:
                Path(old['path']).unlink(missing_ok=True)
            except OSError:
                pass  # The worker removes its whole scratch directory at exit.
    return reply
