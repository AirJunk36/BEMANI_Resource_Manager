"""Read IIDX's score board and provide native coordinates in a 1920×1080 stage."""
from io import BytesIO

from PIL import Image, ImageDraw, ImageFont

from .sdvx_hud import _image, _movies, _positions, _texture, _paint, qimage


# These are local reference values. The player supplies their EX scores.
REFERENCES = ('rival_average', 'alave', 'loave', 'danav', 'ghost')


def append_graph_labels(atlas, package):
    # Prefer the base archive. Localized packs only fill missing entries.
    for key, source in (('you', 'nowsc'), ('mybest', 'bstsc'),
                        *((ref, 'rival_ave' if ref == 'rival_average' else ref) for ref in REFERENCES)):
        name = 'graph_text_' + key
        if name not in atlas.sprites:
            atlas.add(name, _texture(package, 'gr_p_' + source))
    for key in ('pacemaker', 'jiko', *REFERENCES):
        name = 'graph_heading_' + key
        if name in atlas.sprites:
            continue
        title = _texture(package, 'gr_gt_' + key)
        if title is None:
            continue
        # Preserve the left bearing and native width when changing targets.
        image = _image(170, 28)
        with _paint(image) as painter:
            painter.drawImage(0, 0, title)
        atlas.add(name, image)


def _graph_font(atlas, path, hd):
    """Read only this installation's font. Both hosts use the same glyph metrics."""
    try:
        if path.stat().st_size > 24*1024*1024:
            return
        font = ImageFont.truetype(BytesIO(path.read_bytes()), 24 if hd else 22, index=2 if hd else 0)
    except (OSError, ValueError):
        return
    height = 28 if hd else 20
    _, top, _, bottom = font.getbbox('LVDJ 0123456789')
    baseline = (height-bottom-top)//2

    def label(value, stroke=1):
        w = round(font.getlength(value)) if hd else 12*len(value)
        img = Image.new('RGBA', (max(w, 1), height))
        draw = ImageDraw.Draw(img)
        draw.text((0, baseline), value, fill='white', font=font, stroke_width=stroke, stroke_fill='black')
        return qimage(img)

    for c in 'LVDJABCDE 0123456789+.%':
        atlas.add(f'graph_char_{ord(c)}', label(c))
    if not hd:
        for i, title in enumerate(('MYBEST:', 'TARGET:'), 1):
            atlas.add(f'graph_caption_{i}', label(title))
        for name, sign in (('plus','+'),('minus','-')):
            for c in '0123456789'+sign:
                atlas.add(f'graph_{name}_{c}', label(c))


def append_graph(atlas, package, version=0):
    panel = _texture(package, 'gr_score_graph_panel')
    if panel is None:
        return
    movies = _movies(package, {'graph_1p', 'graph_2p'})
    fields, _ = _positions(package, movies.get('graph_1p'))
    width, height = panel.width(), panel.height()
    hd = height == 1080
    ox, oy, _, _ = fields.get('gr_score_graph_panel', (1920-width, 0, width, height))
    bars = [_texture(package, 'gr_sco_gauge_'+str(i)) for i in range(3)]
    # Before the HD revision the gauge has a fixed height. Newer builds
    # measure between two named rules, separately for the mirrored panel.
    y, h = (179, 688) if hd else (94, 448)
    if hd and 'gr_line_max' in fields and 'gr_line_under' in fields:
        top = fields['gr_line_max']
        y = top[1]+top[3]-oy
        h = fields['gr_line_under'][1]-oy-y
    pacing = fields.get('gr_gt_pacemaker')
    tag_x, tag_y, tag_w, tag_h = fields.get('gr_score_tag_0', (ox+5, oy+660, 135, 31))
    # The AFP lists the last of seven slots. The second target moves to
    # the third row in the HD panel, leaving space for the live differences.
    tag_x, tag_y = tag_x-ox, tag_y-oy-3*tag_h
    tags = [(tag_x, tag_y), (tag_x+tag_w+(5 if hd else 0), tag_y),
            (tag_x, tag_y+tag_h*(2 if hd else 1))]
    with _paint(panel) as painter:
        for index, name in enumerate(('max','aaa','aa','a')):
            line = _texture(package, 'gr_line_'+name)
            if line is not None:
                painter.drawImage(round((width-line.width())/2), round(y+h*index/9-line.height()), line)
        edge = _texture(package, 'gr_line_under')
        if edge is not None:
            painter.drawImage(round((width-edge.width())/2), round(y+h), edge)
        for i, (x, top) in enumerate(tags[:2]):
            if (tag := _texture(package, f'gr_score_tag_{i}')) is not None:
                painter.drawImage(round(x), round(top), tag)
    atlas.add('graph_panel', panel)
    for index, bar in enumerate(bars):
        atlas.add(f'graph_{index}', bar)
    append_graph_labels(atlas, package)
    atlas.add('graph_tag', _texture(package, 'gr_score_tag_2'))
    atlas.add('graph_tag_ghost', _texture(package, 'gr_score_tag_4'))
    if hd:
        atlas.add('graph_caption_1', _texture(package, 'tx_mybest'))
        atlas.add('graph_caption_2', _texture(package, 'tx_target'))
    for n in range(10):
        atlas.add(f'graph_digit_{n}', _texture(package, f'gr_sco_{n:02}'))
        if hd:
            atlas.add(f'graph_plus_{n}', _texture(package, f'gr_sabun_{n:02}'))
            atlas.add(f'graph_minus_{n}', _texture(package, f'gr_sabun_{n:02}m'))
    if hd:
        atlas.add('graph_plus_+', _texture(package, 'gr_sabun_plus'))
        atlas.add('graph_minus_-', _texture(package, 'gr_sabun_minus_m'))

    for side in ('1p','2p','dp'):
        movie = atlas.layout.get('movie_'+side)
        if not movie:
            continue
        dp = side == 'dp'
        if dp:
            pw = min(392., width*1080/height)
            px = 1920-pw
        else:
            anim = movies.get('graph_'+side)
            scale = 1920/anim.movie.rect[1] if anim and anim.movie.rect[1] else 1080/height
            pos = fields if side == '1p' else _positions(package,anim)[0]
            px,_,pw,_ = pos.get('gr_score_graph_panel',
                                (1920/scale-width if side == '1p' else 0,0,width,height))
            px,pw = px*scale,pw*scale

        def put(name, x, top, w, size):
            atlas.layout[f'graph{name}_{side}'] = [px+x*pw/width,top*1080/height,w*pw/width,size*1080/height]

        put('', 0, 0, width, height)
        put('_plot', 2, y, width-4, h)
        if pacing:
            put('_heading', pacing[0]-ox, pacing[1]-oy, 170, 28)
        put('_tag', *tags[2], tag_w, tag_h)
        sx, sy, sw, sh = fields.get('gr_sco_00', (ox+183, oy+28, 23, 22))
        pitch = 40 if hd else 22
        start = sx-ox-(3*pitch if hd else 0)-(pitch-sw)/2
        put('_score', start, sy-oy, 4*pitch, sh)
        put('_pace', start, (pacing[1]-oy+(-2 if hd else 3)) if pacing else 57, 4*pitch, sh)
        reverse = side == '2p' and version != 20 and 'graph_2p' in movies
        for i, (x, top) in enumerate(tags):
            if hd:
                bx, by = (303-111*i if reverse else 79+111*i), y+(0 if reverse else 2)
            else:
                bx, by = 54+74*(2-i if reverse else i), y
            bar = bars[i]
            put(f'_bar_{i}', bx, by, bar.width() if bar else (90 if hd else 66), h+(2 if hd and reverse else 0))
            if i == 2:
                # Only the target is a caption on top of an empty tag.
                put('_label_2', x+(20 if hd else 4), top+(6 if hd else 4),
                    160 if hd else 127, 28 if hd else 23)
            else:
                put(f'_label_{i}', x, top, tag_w, tag_h)
            if hd and i:
                row = 845-22*(i-1)
                put(f'_caption_{i}', 150, row, 116, 20)
                put(f'_delta_{i}', 260, row, 120, 20)
            elif not hd and i:
                row = 538-20*i
                put(f'_caption_{i}', 112, row, 84, 20)
                put(f'_delta_{i}', 196, row, 60, 20)
                put('_fixed', 0, 0, 1, 1)
