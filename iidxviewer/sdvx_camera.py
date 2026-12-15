"""Seekable VOX lane camera. Rows are seconds, clockwise degrees, far/near ratio and scale.

Mode and controller semantics follow the public camera notes at
https://github.com/whiteou7/vox2ksh/blob/a412d089c4842b01ae12ceacf419f4756467b8b8/specs/camera.md
The field of view is tuned for a resizable desktop preview.
"""
from bisect import bisect_right
from collections import defaultdict
import math


class _Curve:
    """Non-overlapping linear intervals. A newer interval always takes precedence."""

    def __init__(self, rows):
        self.rows = rows
        self.starts = [row[0] for row in rows]

    def at(self, time, default=0.0, *, hold=False):
        i = bisect_right(self.starts, time) - 1
        if i < 0:
            return default
        a, b, x, y = self.rows[i]
        if time >= b:
            return y if hold else default
        return x + (y-x) * ((time-a) / (b-a))


def _controls(chart):
    modes, graphs = [], defaultdict(list)
    for row in chart.tilt_modes:
        try:
            point, mode, *_ = row.split()
            if mode in ('0', '1', '2'):
                modes.append((chart.seconds(chart.tick(point)), int(mode)))
        except (ValueError, OverflowError):
            continue
    rows = []
    for row in chart.camera_rows:
        try:
            point, name, kind, duration, first, last, *tail = row.split()
            tick = chart.tick(point)
            a, b = chart.seconds(tick), chart.seconds(tick + max(0, int(duration)))
            x, y = (float(s.removeprefix('d')) for s in (first, last))
            if not all(map(math.isfinite, (a, b, x, y))) or max(abs(x), abs(y)) > 36000:
                continue
            cue = int(float(tail[0])) if name == 'Tilt' and tail else 1
            rows.append((a, b, name, kind, x, y, cue))
        except (ValueError, OverflowError):
            continue
    pending = None
    for a, b, name, kind, x, y, cue in sorted(rows, key=lambda row: row[0]):
        graph = graphs[name]
        if name == 'Tilt':
            x = x if abs(x) > .01 else 0.
            y = y if abs(y) > .01 else 0.
            if pending and cue in (0, 3):
                start, value = pending
                graph.append((start, a, value, x))
            pending = (a, x) if cue in (0, 2) else None
            if pending:
                continue
        elif name == 'BIL_RotZ' and kind != '2':
            x = graph[-1][3] if graph else 0.
        graph.append((a, b, x, y))
    return sorted(modes, key=lambda item: item[0]), graphs


def _follow(current, target, step):
    if target > current + step:
        return current + step
    if target < current - step:
        return current - step
    return target


def _roll(modes, manual, left, right, end):
    # Integrate on media time, never on display frames. Jumps and slow playback
    # therefore recover exactly the same pose as continuous playback.
    hz = 240
    epsilon = 1/127
    mode = direction = index = 0
    returning = False
    smoothed = angle = 0.
    for frame in range(math.ceil(end * hz) + 1):
        t = frame / hz
        while index < len(modes) and modes[index][0] <= t:
            previous, mode = mode, modes[index][1]
            direction = 0
            returning = mode == 0 and (previous != 0 or returning)
            index += 1
        cue = manual.at(t, None)
        if cue is None:
            target = left.at(t) + right.at(t, 1.) - 1.
        else:
            target = -cue * (1. if mode or returning else 2.375)
        easing = abs(target) < epsilon
        rate = .9375 if easing else 3.75
        smoothed = _follow(smoothed, target, rate * (2 if cue is not None else 1) / hz)
        if easing and abs(smoothed) < epsilon:
            smoothed = 0.
        degrees = 10 * smoothed
        if mode == 2:
            if direction == 0 and abs(degrees) > epsilon:
                direction = 1 if degrees > 0 else -1
            goal = degrees * 2.375
            if (goal-angle)*direction > 0:
                angle = _follow(angle, goal, 90/hz)
        elif mode == 1 or returning:
            angle = _follow(angle, degrees * (2.375 if mode else 1), 90/hz)
            if returning and abs(angle-degrees) < epsilon:
                returning = False
        else:
            angle = degrees
        yield t, angle


def camera_path(chart, lasers, end):
    modes, graphs = _controls(chart)
    if not lasers and not any(graphs.values()):
        return []
    left, right = (_Curve([(a, b, x, y) for a, b, lane, x, y in lasers if lane == side and b > a])
                   for side in range(2))
    manual, spin, top, bottom = (_Curve(graphs[key]) for key in ('Tilt', 'BIL_RotZ', 'CAM_RotX', 'CAM_Radi'))
    # Keep only slope changes. This makes ordinary sustained turns cost two
    # anchors even though the motion model runs faster than either display.
    points = []
    prior = slope = None
    for t, angle in _roll(modes, manual, left, right, end):
        if spin.rows:
            angle += spin.at(t, hold=True)
        far = max(.20, min(.56, .32 + .12*top.at(t, hold=True))) if top.rows else .32
        scale = max(.68, min(1.12, 1 - .15*bottom.at(t, hold=True))) if bottom.rows else 1.
        if prior is not None:
            delta = (angle-prior[1], far-prior[2], scale-prior[3])
            if slope is not None and (abs(delta[0]-slope[0]) > 1e-7 or
                                      abs(delta[1]-slope[1]) > 1e-8 or abs(delta[2]-slope[2]) > 1e-8):
                points.append(prior)
            slope = delta
        else:
            points.append((t, angle, far, scale))
        prior = (t, angle, far, scale)
    if prior and prior[0] > points[-1][0]:
        points.append(prior)
    return [tuple(round(x, 6) for x in point) for point in points]


def visual_controls(chart, bars, limit):
    """Compile one difficulty's visual tracks independently from audio and camera motion.

    Interpolate positions and lane split. Colors and bar switches are discrete.
    Keep external presentation cues by name, without depending on an installed skin.
    """
    graphs = defaultdict(list)
    colors = defaultdict(dict)
    manual_bars, bar_modes, cues = [], [], []
    times = {0.}
    for row in chart.effect_rows:
        try:
            point, name, _, duration, *args = row.split()
            tick = chart.tick(point)
            t = chart.seconds(tick)
            if not 0 <= t <= limit:
                continue
            if name == 'BAR':
                manual_bars.append(t)
            elif name == 'BAROFF':
                if args and args[0] in ('ON', 'OFF'):
                    bar_modes.append((t, args[0] == 'ON'))
            elif name == 'SpecialN':
                if len(args) < 2:
                    continue
                event, value = args[:2]
                if event in ('LANECOL', 'LANECLEARCOL'):
                    argb = int(value.removeprefix('x'), 16)
                    if 0 <= argb <= 0xffffffff:
                        times.add(t)
                        colors[t][event] = argb
                elif event in ('EXBG', 'EXBGTEX', 'EXMC_LABEL', 'LIVE2D', 'FRAME', 'SIDEBG'):
                    cues.append((t, event, value[:96]))
            elif len(args) >= 2:
                end = chart.seconds(tick + max(0, int(duration)))
                if not t <= end <= limit:
                    continue
                x, y = float(args[0]), float(args[1])
                if not math.isfinite(x) or not math.isfinite(y):
                    continue
                if name in ('Morphing2', 'Morphing3'):
                    name = 'split'
                    x, y = max(0, min(1, x))*.25, max(0, min(1, y))*.25
                else:
                    unit = 1024 if name == 'LaneY' else 800
                    x, y = max(-1, min(1, x/unit)), max(-1, min(1, y/unit))
                graphs[name].append((t, end, x, y))
                times.update((t, end))
        except (ValueError, OverflowError):
            continue

    result = {}
    if cues:
        result['cues'] = [dict(time=t, name=name, value=v) for t, name, v in sorted(cues, key=lambda row: row[0])]
    if manual_bars or bar_modes:
        bar_modes.sort(key=lambda row: row[0])
        anchors = [t for t, _ in bar_modes]
        hidden = [False] + [mode for _, mode in bar_modes]
        visible = (t for t in bars if not hidden[bisect_right(anchors, t)])
        result['effect_bars'] = sorted(set(visible).union(manual_bars))
    if colors or graphs:
        tracks = [_Curve(sorted(graphs[k], key=lambda row: row[0])) for k in ('LaneY', 'HudY', 'split')]
        # Preserve jumps across gaps without interpolating back to the previous cue.
        for track in tracks:
            for start, _, value, _ in track.rows:
                before = max(0, start-.000001)
                if abs(track.at(before, hold=True)-value) > .0001:
                    times.add(before)
        state = dict(LANECOL=0xffffffff, LANECLEARCOL=0)
        effects = []
        for t in sorted(times):
            state.update(colors.get(t, {}))
            lane, hud, split = (track.at(t, hold=True) for track in tracks)
            effects.append((t, lane, hud, split, state['LANECOL'], state['LANECLEARCOL']))
        result['visuals'] = effects
    return result
