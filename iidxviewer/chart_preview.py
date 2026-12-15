"""Compact, seekable chart data in the same seconds as the preview audio.

Notes are [start, end, column], lasers [start, end, side, x0, x1].
The two native views draw only the visible time range from this one response.
"""
import math

from .song import MAX_SECONDS, chart_events, mix_events, source


def column(side, lane):
    # Scratch is on the outside of each deck.
    if side == 0:
        return 0 if lane == 7 else lane + 1
    return 8 + lane


def timeline(layout, notes, bars, tempos, lasers=()):
    if not notes and not lasers:
        raise ValueError("谱面没有可预览的音符")
    if len(notes) + len(lasers) > 200000 or any(
            not 0 <= event[0] <= event[1] <= MAX_SECONDS for track in (notes, lasers) for event in track):
        raise ValueError("谱面时间无效或超过 30 分钟")
    return dict(layout=layout, notes=sorted(notes), lasers=sorted(lasers),
                bars=sorted({t for t in bars if 0 <= t <= MAX_SECONDS}),
                tempos=sorted((t, bpm) for t, bpm in tempos.items() if 0 <= t <= MAX_SECONDS))


def song_timeline(package, original, request):
    from .sdvx import render_input
    from .sdvx_chart import read_chart
    if sdvx := render_input(original, request):
        return vox_timeline(read_chart(sdvx[1]))
    chart = int(request['chart'])
    _, _, data = source(package, original, request.get('bank'), request.get('chart_path'), chart=chart)
    if data is None:
        raise ValueError('缺少配套 .1 谱面')
    return iidx_timeline(data, chart, original)


def iidx_timeline(data, chart, original):
    events, clock = chart_events(data, chart, original)
    notes, bars, tempos = [], [], {}
    double = chart >= 5
    for tick, kind, lane, value in events:
        if kind == 4 and lane and value:
            tempos[max(0, tick) / clock] = value / lane
        elif kind == 12:
            bars.append(tick / clock)
        elif kind in (0, 1) and tick >= 0:
            if 100 <= lane <= 107:
                lane -= 100
            if lane <= 7:
                double |= kind == 1
                notes.append((tick / clock, (tick + value) / clock, column(kind, lane)))
    return timeline('dp' if double else 'sp', notes, bars, tempos)


def bms_timeline(chart):
    notes = [(n.time / 1000, (n.time + n.hold) / 1000, column(n.side, n.lane)) for n in chart.notes]
    tempos = {0: float(chart.initial_bpm)}
    tempos.update((tick / 1000, float(bpm)) for tick, bpm in chart.bpms)
    return timeline('dp' if chart.double else 'sp', notes, (t / 1000 for t in chart.bars), tempos)


def bms_audio(chart, target, cache):
    from .resources import Asset
    indices = {}
    events = [(tick / 1000, indices.setdefault(path, len(indices) + 1)) for tick, path in chart.background]
    events.extend((note.time / 1000, indices.setdefault(note.sample, len(indices) + 1)) for note in chart.notes)
    sounds = [Asset(path.name, '音频', path) for path in indices]
    end = max(chart.end, max(n.time + n.hold for n in chart.notes)) / 1000
    return dict(mix_events(sounds, events, end, 1000, target, cache), kind='audio')


def laser_segments(chart):
    for side, points in enumerate(chart.lasers):
        for a, b in zip(points, points[1:]):
            if a.flag & 2 or (a.tick == b.tick and a.position == b.position):
                continue
            start, end = chart.seconds(a.tick), chart.seconds(b.tick)
            # Instant slams stay horizontal. Subdivide only curved segments.
            if a.ease not in (4, 5) or start == end or a.position == b.position:
                yield start, end, side, a.position, b.position
                continue
            t, x = start, a.position
            for step in range(1, 13):
                angle = step * math.pi / 24
                phase = 1 - math.cos(angle) if a.ease == 4 else math.sin(angle)
                u = start + (end - start) * (step / 12)
                y = a.position + (b.position - a.position) * phase
                yield t, u, side, x, y
                t, x = u, y


def vox_timeline(chart):
    notes, lasers, bars = [], [], []
    try:
        for lane, rows in enumerate(chart.bt_tracks):
            for row in rows:
                point, length, *_ = row.split()
                tick = chart.tick(point)
                notes.append((chart.seconds(tick), chart.seconds(tick + int(length)), lane))
        for lane, track in enumerate(chart.fx_tracks, 4):
            for tick, length, _ in track:
                notes.append((chart.seconds(tick), chart.seconds(tick + length), lane))
        for segment in laser_segments(chart):
            if len(lasers) >= 200000:
                raise ValueError
            lasers.append(segment)
        end = max(chart.end or 0, max((n[1] for n in notes), default=0),
                  max((s[1] for s in lasers), default=0))
        for bar in range(1, 10001):
            start = chart.seconds(chart.tick(f'{bar},1,0'))
            if start > end:
                break
            bars.append(start)
        tempos = {chart.seconds(t): bpm for t, bpm in zip(chart.tempo_ticks, chart.bpms)}
    except (ValueError, OverflowError) as error:
        raise ValueError('VOX 谱面格式无效') from error
    return timeline('sdvx', notes, bars, tempos, lasers)
