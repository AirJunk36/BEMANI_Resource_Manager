"""Local, versioned SDVX playfield assets for both native viewers."""
from contextlib import closing
from hashlib import blake2s
from pathlib import Path
import re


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
            choices.append((int(folder.name[3:]), files.copy()))
    return choices[::-1]


def skin_files(audio, version=0):
    editions = _editions(audio)
    return next((files for number, files in editions if number == version), editions[0][1] if editions else {})


def skin_catalog(audio):
    return [dict(id=number, key=skin_key(files), has_controller='game_nemsys' in files,
                 lane_only=not ('game_nemsys' in files or 'game_hud' in files))
            for number, files in _editions(audio)]


def skin_key(files):
    digest = blake2s(digest_size=16)
    for path in files.values():
        stat = path.stat()
        digest.update(f'{path}:{stat.st_mtime_ns}:{stat.st_size}'.encode('utf-8'))
    return digest.hexdigest() if files else ''


def _controller(package):
    from .afp import load_animations
    from .render import SceneRenderer
    animations, _ = load_animations(package, lambda: False, external={'mode': 'off'}, only={'io'})
    deck = next((a for a in animations if a.name == 'io'), None)
    if not deck:
        return None, None, None
    marks = {label: frame for frame, label in deck.timeline.labels}
    with closing(SceneRenderer(package, deck)) as renderer:
        frame = marks.get('io_loop', 0)
        # 'io' uses an 1800-wide overscan canvas with a 1080-wide viewport.
        # The judgement frame and its multiply mask straddle the lane.
        draws = list(renderer.scene.draws(frame))
        masks = [d for d in draws if d.texture == 'hantei_mask' and d.blend == 3]
        rails = [d for d in draws if (d.texture or '').startswith('hantei_') and d.texture != 'hantei_mask']
        parts = [d for d in draws if not (d.texture or '').startswith('hantei_')]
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
            plate = plate.copy(0, 252, 1800, 648)
        return plate, line, shade


def _project_lane(image):
    # One perspective-correct, antialiased texture. The native players crop its
    # upper end as the camera moves, avoiding per-row seams and resampling.
    from PySide6.QtGui import QImage, QPainter, QTransform
    w, h = image.width(), image.height()
    result = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
    result.fill(0)
    painter = QPainter(result)
    try:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setTransform(QTransform(.1, 0, 0, -.45*w/h, .1, -.9/h, .45*w, 0, 1))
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


def _vivid_effects(package, append, *, buttons):
    # V uses composite AFP movies. Its CRITICAL movie is the highest
    # judgment available, and its cursor uses the two original colors.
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
                kind = 'spin' if loop else 'slam'
                if loop:
                    renderer.scene.export_rect = (0,450,-8,397)
                for i in range(min(32 if loop else 30, clip.length)):
                    append(f'{kind}_{side}_{i}',renderer.render(i,(144,130 if loop else 105)))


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


def _judgements(package, append):
    # The AFP repeats and holds different sprites for each outcome. Store
    # its frame order, including those repeats, rather than assuming 1:1.
    from .afp import load_animations
    from .render import SceneRenderer, qimage
    from PySide6.QtCore import Qt
    clips, _ = load_animations(package, lambda: False, external={'mode':'off'}, only={'ef_btn_all'})
    clip = next((a for a in clips if a.name == 'ef_btn_all'), None)
    if not clip:
        return
    def light(key, texture):
        source = package.texture(texture)
        if source is not None:
            image = qimage(source)
            append(key, image.scaledToWidth(max(1,image.width()//2),Qt.TransformationMode.SmoothTransformation))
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
                    if draw.texture and draw.texture.startswith(('ef_error', 'ef_near_', 'ef_critical_')):
                        light(f'hit_{name}_{i}',draw.texture)
                        break
    for i in range(30):
        if i < 20:
            for side,letter in enumerate('lr'):
                light(f'slam_{side}_{i}',f'ef_vol_corner_{letter}_{i:02}')
        for color,letter in enumerate('brgy'):
            light(f'spin_{color}_{i}',f'ef_cursor_{letter}_{i:02}')


def _corners(image, name, append):
    """Fold a single width profile around each right angle to avoid seams."""
    import numpy as np
    from PySide6.QtGui import QImage
    src = image.convertToFormat(QImage.Format.Format_RGBA8888)
    row = np.frombuffer(src.constBits(), np.uint8).reshape(src.height(),-1,4)[src.height()//2]
    y = (np.arange(30)[:,None]+.5)/30
    for n in range(23):
        length = n/4
        width = round(30*(1+length))
        x = (np.arange(width)+.5)*(1+length)/width
        # A pair of 45 degree mitres. The bottom edge samples the source
        # lane's width, the top edge the destination's, even for short slams.
        u = np.minimum(x,np.maximum(x-length,y))
        pixels = row[(u*len(row)).astype(int)]
        corner = QImage(pixels.data,width,30,4*width,QImage.Format.Format_RGBA8888)
        append(f'{name}_R_{n}',corner)
        append(f'{name}_L_{n}',corner.mirrored(True,False))


def _bright_laser(image):
    """Bake the light pass for held lasers once, shared by both renderers."""
    import numpy as np
    from PySide6.QtGui import QImage
    result = image.convertToFormat(QImage.Format.Format_RGBA8888)
    pixels = np.frombuffer(result.bits(), dtype=np.uint8).reshape(-1,4)
    rgb = pixels[:, :3].astype(np.float32)
    # Preserve the darker core of the authored on-state and its bright rim.
    pixels[:, :3] = np.minimum(255, rgb*.78 + 86 + rgb.max(axis=1,keepdims=True)*.48)
    return result


def _light_alpha(image):
    """Remove opaque black mattes from additive lights, keeping premultiplied RGB."""
    import numpy as np
    pixels = np.frombuffer(image.bits(), dtype=np.uint8).reshape(-1, 4)
    np.maximum(pixels[:, 0], pixels[:, 1], out=pixels[:, 3])
    np.maximum(pixels[:, 2], pixels[:, 3], out=pixels[:, 3])


def read_skin(audio, cache, version=0, atlases=None):
    """Place only the sprites needed by the native preview in the worker cache."""
    from PySide6.QtGui import QImage
    from .render import qimage
    from .resources import Package, load_ifs_files

    files = skin_files(audio, version)
    key = skin_key(files)
    target = Path(cache) / ('skin-' + key + '.bgra')
    if atlases is not None and key in atlases and target.exists():
        atlases.move_to_end(key)
        return atlases[key]
    sprites, warnings, notices = {}, [], []
    wanted = {
        'lane_00': ('lane',),
        'game_lane': ('line_01_shou',),
        'game_notes': ('notes_BT_chip', 'notes_BT_onFX', 'notes_FX_chip', 'notes_BT_long_st', 'notes_FX_long_st',
                       'notes_BT_long_lp', 'notes_FX_long_lp', 'notes_BT_long_onlp', 'notes_FX_long_onlp',
                       *(f'notes_AD_{i:02}_{k}' for i in range(4) for k in ('h_lp','h_on','w_lp','w_on','stL','stR'))),
        'game_hud': ('gamehud_top', 'gamehud_top_logo', 'hud_info_base', 'hud_time_bar'),
        'game_nemsys': ('hantei_line01', 'io_eff_wa_l_10', 'io_eff_wa_R_10'),
        'game_effect': ('ef_cursor_sb', 'ef_cursor_sr', 'ef_cursor_sg', 'ef_cursor_sy'),
    }
    aliases = {
        # ver05's bare top_frame belongs to IV. Its real panel is an AFP
        # movie (top_frame_single) loaded with the track HUD.
        'game_air': {f'notes_AD_{i:02}_h_lp': 'track_'+color
                     for i, color in enumerate(('blue', 'red', 'green', 'y'))},
    }
    if 'game_notes' not in files:
        aliases['game_lane'] = {'notes_BT_chip': 'test_notes', 'notes_FX_chip': 'long_short',
                                'notes_BT_long_lp': 'short_long_n', 'notes_FX_long_lp': 'long_n_00',
                                'notes_BT_long_onlp': 'short_long_n2', 'notes_FX_long_onlp': 'long_n_00_2'}
    deck_boxes, deck_styles = {}, {}
    repeated = {}
    with target.open('wb') as out:
        def append(name, image):
            if image is None or image.isNull():
                return
            if name == 'lane':
                image = _project_lane(image)
            elif name.startswith('notes_') and name.endswith(('_long_lp','_long_onlp','_h_lp','_h_on')):
                # All vertical ribbons share the same vanishing point. Put
                # the perspective in a reusable texture once for native CG.
                from PySide6.QtCore import Qt
                source = image.scaled(192,896,Qt.AspectRatioMode.IgnoreAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation)
                append('band_'+name,
                       _project_lane(source))
            image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            size = image.sizeInBytes()
            if size > 16*1024*1024 or out.tell()+size > 80*1024*1024:
                return
            if name.startswith(('ef_cursor_s', 'io_eff_wa_', 'hit_', 'slam_', 'spin_')):
                _light_alpha(image)
            if name.startswith(('hit_', 'spin_', 'slam_', 'deck_')):
                digest = (image.width(),image.height(),blake2s(image.constBits(),digest_size=12).digest())
                if digest in repeated:
                    sprites[name] = sprites[repeated[digest]]
                    return
                repeated[digest] = name
            sprites[name] = [out.tell(), image.width(), image.height()]
            out.write(image.constBits())

        for name, path in files.items():
            try:
                with closing(Package(path)) as package:
                    load_ifs_files(package, lambda: False)
                    textures = {item: item for item in wanted.get(name, ())}
                    textures.update(aliases.get(name, {}))
                    for sprite, source in textures.items():
                        texture = package.texture(source)
                        if texture is not None:
                            image = qimage(texture)
                            if sprite.endswith(('_h_on','_w_on')):
                                image = _bright_laser(image)
                            append(sprite, image)
                            if sprite.endswith(('_h_lp','_h_on')) and name == 'game_notes':
                                _corners(image, sprite.replace('_h_', '_join_'), append)
                            if sprite.endswith(('_h_lp','_h_on')) and sprite.startswith(('notes_AD_02','notes_AD_03')):
                                from PySide6.QtGui import QTransform
                                append(sprite.replace('_h_', '_w_'), image.transformed(QTransform().rotate(90)))
                    if name == 'game_nemsys':
                        controller, line, shade = _controller(package)
                        append('controller', controller)
                        append('judgement', line)
                        append('lane_mask', shade)
                        from .sdvx_deck import load_deck_effects
                        deck_boxes, deck_styles = load_deck_effects(package, append)
                    if name == 'game_effect_geo':
                        _vivid_effects(package, append, buttons=True)
                    elif name == 'game_effect' and path.stem == 'game_effect_ver05':
                        _vivid_effects(package, append, buttons=False)
                    elif name == 'game_effect':
                        _cursors(package, append)
                        _judgements(package, append)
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
                 deck_boxes=deck_boxes, deck_styles=deck_styles)
    if atlases is not None and not warnings:
        atlases[key] = reply
        while len(atlases) > 4:
            old = atlases.popitem(last=False)[1]
            try:
                Path(old['path']).unlink(missing_ok=True)
            except OSError:
                pass  # The worker removes its whole scratch directory at exit.
    return reply
