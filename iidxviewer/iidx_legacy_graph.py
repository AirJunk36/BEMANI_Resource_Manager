"""Read the original 640 × 480 score panels from local IDX and BIN packs."""
from PySide6.QtGui import QColor, QLinearGradient

from .sdvx_hud import _image, _paint, qimage


# On the final frame of 1P_NPANEL, 2P_NPANEL and DP_NPANE the panel origin
# is fixed. The DP plate gains eight pixels on the right in later releases.
# Coordinates below are in the source's non-square pixel grid.
_PANELS = {
    '1p': (400, 73, 154),
    '2p': (0, 13, 154),
    'dp': (497, 5, 125),
}


def _palette(texture):
    # The package contains coloured leader lines, not pre-filled bars. Their
    # horizontal end caps carry the fully saturated blue, green and red.
    colors = []
    for key, fallback in (('lao', '#58deff'), ('lgree', '#a2ff74'), ('laka', '#ff4848')):
        line = texture('sp_' + key)
        if line is None or line.height() < 2:
            colors.append(QColor(fallback))
        else:
            color = line.pixelColor(0, line.height()-2)
            colors.append(color if color.alpha() and color.saturation() else QColor(fallback))
    return colors


def _bar(color):
    stripe = _image(32, 250)
    gradient = QLinearGradient(0, 0, 32, 0)
    gradient.setColorAt(0, color.darker(155))
    gradient.setColorAt(.12, color.lighter(120))
    gradient.setColorAt(.26, color)
    gradient.setColorAt(.92, color.darker(120))
    gradient.setColorAt(1, color.darker(165))
    with _paint(stripe) as painter:
        painter.fillRect(stripe.rect(), gradient)
    return stripe


def _digits(atlas, colors):
    # No counter glyphs are duplicated in graph. They live in gameparts.
    for n in range(10):
        sprite = atlas.sprites.get(f'score_{n}')
        if sprite is not None:
            for kind in ('digit', 'plus', 'minus'):
                atlas.sprites[f'graph_{kind}_{n}'] = sprite
    for kind, symbol, color in (('plus', '+', colors[1]), ('minus', '-', colors[2])):
        sign = _image(16, 16)
        with _paint(sign) as painter:
            painter.fillRect(2, 7, 12, 2, color)
            if symbol == '+':
                painter.fillRect(7, 2, 2, 12, color)
        atlas.add(f'graph_{kind}_{symbol}', sign)


def _panel(atlas, texture, colors, side):
    panel = texture(side + '_npane')
    if panel is None:
        return
    dp = side == 'dp'
    ox, plot_x, plot_w = _PANELS[side]

    def put(name, x, y, w, h):
        atlas.layout[f'graph{name}_{side}'] = [(ox+x)*3, y*2.25, w*3, h*2.25]

    put('', 0, 0, panel.width(), panel.height())
    # SCORE DATA, YOU and both horizontal rules are part of the plate.
    put('_plot', plot_x, 83, plot_w, 250)
    put('_score', {'1p': 132, '2p': 72, 'dp': 40}[side], 54, 66, 22)
    if not dp:
        # The SP plate is transparent over the movie until the bottom flare.
        # Keep the 4:3 movie above that flare and below both lines of the title.
        atlas.layout['movie_' + side] = [528, 99, 864, 648]

    prefix = 'dp' if dp else 'sp'
    first, rest = texture(prefix + '_scw1'), texture(prefix + '_scw2')
    x = plot_x + 2
    width = plot_w - 4
    # The MAX label takes up the inner end of the top line. Keep all three
    # bars clear of it even at the maximum EX score.
    start = plot_x + (1 if side == '2p' else 34)
    step = (plot_w - 35)/3
    with _paint(panel) as painter:
        for i, color in enumerate(colors):
            pos = 2-i if side == '2p' else i
            put(f'_bar_{i}', start + pos*step + 2, 83, step - 4, 250)
            # Unlike the modern panel these are rows, each with a score box.
            y = (335, 371, 392)[i]
            box = rest if i else first
            if box is not None:
                painter.drawImage(x, y, box.scaled(width, 21 if i else 36))
            row = y if i else y+15
            painter.fillRect(x+3, row+4, 2, 13, color)
            put(f'_label_{i}', x+6, row+3, 29 if dp else 39, 15)
            put(f'_value_{i}', x+(36 if dp else 49), row+4, 37 if dp else 44, 13)
            if i:
                put(f'_delta_{i}', x+(76 if dp else 96), row+4, width-(79 if dp else 99), 13)
    atlas.add('graph_panel_' + side, panel)


def append_legacy_graph(atlas, package, version):
    """Append available local score panels, preserving the source transparency."""
    def texture(name):
        item = package.texture(name.upper() if package.path.suffix.lower() == '.idx' else name)
        return qimage(item) if item is not None else None

    colors = _palette(texture)
    for side in _PANELS:
        if 'movie_' + side in atlas.layout:
            _panel(atlas, texture, colors, side)
    if 'graph_panel_1p' in atlas.sprites:
        atlas.sprites['graph_panel'] = atlas.sprites['graph_panel_1p']
    if not any('graph_panel_' + side in atlas.sprites for side in _PANELS):
        return
    for index, color in enumerate(colors):
        atlas.add(f'graph_{index}', _bar(color))
    _digits(atlas, colors)
