"""Compact, seekable chart data in the same seconds as the preview audio.

Notes are [start, end, column], lasers [start, end, side, x0, x1].
The two native views draw only the visible time range from this one response.
"""
from bisect import bisect_right
import math
from pathlib import Path
import struct

from .song import MAX_SECONDS, chart_events, mix_events, source


def column(side, lane):
    # Scratch is on the outside of each deck.
    if side == 0:
        return 0 if lane == 7 else lane + 1
    return 8 + lane


# IIDX normal HI-SPEED 1..20, before applying lane cover.
NORMAL_GREEN = [1200, 1000, 800, 700, 650, 600, 550, 500, 480, 460,
                440, 420, 400, 380, 360, 340, 320, 300, 280, 260]


def scroll_clock(tempos, end, sdvx=False, stops=(), *, manual=None, constant=False, representative=0):
    """Integrate visual beats once, independently of the media/notes clock.

    Anchor fields: seconds, accumulated scroll, audio BPM, scroll units/second.
    A zero slope freezes the highway, including any holds crossing the stop.
    """
    points = {t: bpm for t, bpm in tempos if math.isfinite(bpm) and bpm > 0}
    first = next(iter(points.values()), 120)
    points.setdefault(0, first)
    speeds = manual or {}
    stops = set(stops)
    durations = {}
    changes = []
    current, factor, frozen = first, 1, False
    previous = 0
    for t in sorted(points.keys() | stops | speeds.keys()):
        if previous < end:
            durations[current] = durations.get(current, 0) + min(t, end) - previous
        if t in points or t in stops:
            current = points.get(t, current)
            frozen = t in stops
        factor = speeds.get(t, factor)
        changes.append((t, current, 0 if frozen else factor))
        previous = t
    durations[current] = durations.get(current, 0) + max(0, end - previous)
    # EXCEED GEAR normally uses the longest BPM. Charts can override it.
    reference = (representative or max(durations, key=durations.get)) if sdvx else first
    clock = []
    beat = previous = slope = 0
    for t, bpm, factor in changes:
        beat += (t - previous) * slope
        slope = (reference if constant else bpm) * factor / 60
        clock.append((t, beat, bpm, slope))
        previous = t
    return dict(clock=clock, reference=reference, normal=NORMAL_GREEN)


def timeline(layout, notes, bars, tempos, lasers=(), *, end=0, **scroll):
    if not notes and not lasers:
        raise ValueError("谱面没有可预览的音符")
    if len(notes) + len(lasers) > 200000 or any(
            not 0 <= event[0] <= event[1] <= MAX_SECONDS for track in (notes, lasers) for event in track):
        raise ValueError("谱面时间无效或超过 30 分钟")
    tempos = sorted((t, bpm) for t, bpm in tempos.items() if 0 <= t <= MAX_SECONDS)
    end = max(end, max(event[1] for track in (notes, lasers) for event in track))
    return dict(layout=layout, notes=sorted(notes), lasers=sorted(lasers),
                bars=sorted({t for t in bars if 0 <= t <= MAX_SECONDS}), tempos=tempos,
                **scroll_clock(tempos, end, layout == 'sdvx', **scroll))


def song_timeline(package, original, request):
    from .sdvx import render_input
    from .sdvx_chart import read_chart
    if sdvx := render_input(original, request):
        from .sdvx_stage import stage_catalog
        data = vox_timeline(read_chart(sdvx[1]), path=sdvx[1])
        data['vox'] = str(sdvx[1].resolve())
        stage = stage_catalog(sdvx[0].audio, sdvx[1])
        if stage:
            data['stage'] = stage
        return data
    chart = int(request['chart'])
    _, _, data = source(package, original, request.get('bank'), request.get('chart_path'), chart=chart)
    if data is None:
        raise ValueError('缺少配套 .1 谱面')
    result = iidx_timeline(data, chart, original)
    if catalog := iidx_catalog(original, chart):
        result['iidx'] = catalog
    return result


def iidx_catalog(original, chart):
    from . import musicdb
    from .iidx_editions import detect
    from .iidx_skin import choices, _source

    audio = Path(original)
    editions = detect(audio)
    if not editions:
        return None
    preferred = editions[0]
    root = musicdb.data_root(audio)
    slot = preferred['slot']
    folder = root/'info'/slot if slot in ('0', '1') else root/'info'
    mid = musicdb.song_id(audio)
    record = {}
    if mid is not None:
        for path in (folder/'music_omni.bin', folder/'music_data.bin', folder/'eout.bin'):
            try:
                if path.is_file() and (item := musicdb.entry(path, mid, details=True)):
                    record = item
                    break
            except (OSError, ValueError, struct.error):
                continue
    names = {'N':'normal', 'H':'hyper', 'A':'another', 'L':'leggendaria', 'B':'beginner'}
    key = musicdb.VARIATIONS.get(chart, 'SPN')
    return dict(audio=str(audio.resolve()), title=record.get('title') or audio.stem,
                artist=record.get('artist') or '', chart=chart, level=record.get('levels', {}).get(key, 0),
                difficulty=names[key[-1]], **choices(preferred['directory']),
                themes=[dict(slot=e['slot'],version=e['version'],label=e['label'],
                             graph=_source(e['directory'], 'graph') is not None) for e in editions])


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
    stops = {tick / 1000 for tick in chart.stop_ticks}
    return timeline('dp' if chart.double else 'sp', notes, (t / 1000 for t in chart.bars), tempos, stops=stops)


def bms_audio(chart, target, cache):
    from .resources import Asset
    indices = {}
    events = [(tick / 1000, indices.setdefault(path, len(indices) + 1)) for tick, path in chart.background]
    events.extend((note.time / 1000, indices.setdefault(note.sample, len(indices) + 1)) for note in chart.notes)
    sounds = [Asset(path.name, '音频', path) for path in indices]
    end = max(chart.end, max(n.time + n.hold for n in chart.notes)) / 1000
    return dict(mix_events(sounds, events, end, 1000, target, cache), kind='audio')


def laser_segments(chart, speeds=(), *, normalized=False):
    # A laser is linear in chart ticks, not seconds. Split at every change
    # of audio or scroll speed so the projected beam and hit cursor agree.
    changes = sorted({chart.seconds(t) for t in chart.tempo_ticks} | set(speeds))
    for side, points in enumerate(chart.lasers):
        for a, b in zip(points, points[1:]):
            if not a.connects(b):
                continue
            start, end = chart.seconds(a.tick), chart.seconds(b.tick)
            x0, x1 = (a.position, b.position) if normalized else (a.lane_x, b.lane_x)
            if a.tick == b.tick:
                if x0 != x1:
                    yield start, end, side, x0, x1
                continue
            span = b.tick - a.tick
            cut = [] if x0 == x1 else changes[bisect_right(changes, start):bisect_right(changes, end)]
            samples = {t: (t - chart.elapsed[i]) * chart.bpms[i] * chart.resolution / 60
                          + chart.tempo_ticks[i] for t in cut
                          if t < end for i in (bisect_right(chart.elapsed, t) - 1,)}
            if a.ease in (4, 5) and x0 != x1:
                for step in range(1, 12):
                    tick = a.tick + span * (step / 12)
                    samples[chart.seconds(tick)] = tick
            t, x = start, x0
            for u, tick in sorted(samples.items()):
                if u <= t or u >= end:
                    continue
                phase = (tick - a.tick) / span
                if a.ease == 4:
                    phase = 1 - math.cos(phase * math.pi / 2)
                elif a.ease == 5:
                    phase = math.sin(phase * math.pi / 2)
                y = x0 + (x1 - x0) * phase
                yield t, u, side, x, y
                t, x = u, y
            yield t, end, side, x, x1


def vox_scroll(chart):
    options = dict(row.split()[:2] for row in chart.scroll_options if len(row.split()) >= 2)
    representative = float(options.get('RepresentativeBpm', 0))
    if not 0 <= representative <= 100000:
        raise ValueError
    manual = {}
    for row in chart.scroll_controls:
        point, name, _, _, raw, *_ = row.split()
        if name != 'ManualSpeed':
            continue
        factor = float(raw.removeprefix('f'))
        if not 0 <= factor <= 100000:
            raise ValueError
        time = chart.seconds(chart.tick(point))
        if 0 <= time <= MAX_SECONDS:
            manual[time] = factor
    return dict(manual=manual, representative=representative, constant=options.get('ConstantScroll') == '1',
                stops={chart.seconds(t) for t in chart.scroll_stops if chart.seconds(t) <= MAX_SECONDS})


def vox_timeline(chart, *, static=False, path=None):
    from .sdvx_run import chart_buttons, chain_events, scoring_events
    lasers, bars = [], []
    try:
        buttons = chart_buttons(chart)
        notes = [(chart.seconds(tick), chart.seconds(tick + length), lane)
                 for tick, length, lane in buttons]
        scroll = vox_scroll(chart)
        changes = scroll['manual'].keys() | scroll['stops']
        for segment in laser_segments(chart, changes):
            if len(lasers) >= 200000:
                raise ValueError
            lasers.append(segment)
        # A trailing empty measure or the audio fade is not a playable event.
        play_end = max(max((n[1] for n in notes), default=0), max((s[1] for s in lasers), default=0))
        end = max(chart.end or 0, play_end)
        for bar in range(1, 10001):
            start = chart.seconds(chart.tick(f'{bar},1,0'))
            if start > end:
                break
            bars.append(start)
        tempos = {chart.seconds(t): bpm for t, bpm in zip(chart.tempo_ticks, chart.bpms)}
    except (ValueError, OverflowError) as error:
        raise ValueError('VOX 谱面格式无效') from error
    from .sdvx_camera import camera_path, spin_events, visual_controls
    result = timeline('sdvx', notes, bars, tempos, lasers, end=end, **scroll)
    # Only the first point of a laser chain has bit 0 set. Slams, easing
    # subdivisions and straight-to-curve joints must not retrigger the HUD.
    result['laser_starts'] = [
        sorted({chart.seconds(a.tick) for a, b in zip(points, points[1:])
                if a.flag & 1 and a.connects(b) and (b.tick != a.tick or b.position != a.position)})
        for points in chart.lasers]
    result['laser_ends'] = [
        [[chart.seconds(p.tick),p.lane_x] for p in points if p.flag & 2]
        for points in chart.lasers]
    if static:
        # Preserve the written beat grid (e.g. seven eighths is not four beats).
        result['meter'] = [(end-start)//max(1,unit)
                           for start,end,unit in zip(chart.measures,chart.measures[1:],chart.beat_ticks)]
        return result
    # Keep the three-column note format shared with the sheet renderer.
    # FX chips with a sample use a separate plate in the newer note sets.
    result['fx_sounds'] = [[chart.seconds(t) for t, length, slot in track if not length and slot > 0]
                           for track in chart.fx_tracks]
    # The READY overlay has its own clock. Extend the first written meter
    # backwards to the downbeat without creating notes, measures or score ticks.
    # A tempo change inside measure one must not shorten the count-in.
    period = chart.duration(chart.measures[1],chart.bpms[0])
    if 0.02 <= period <= 30:
        result['lead_bars'] = [-i*period for i in range(int(30/period),0,-1)]
    # Keep scrolling during the result, without changing the number of
    # written measures, the chart sheet or the scoring window. Use the
    # next written barline as the anchor, even with a final BPM change.
    # The camera shares the barline post-roll. A written pan can still be
    # active after END POSITION, especially during a fast export.
    tail_seconds = 60
    if start > end:
        measure = chart.measures[-1]-chart.measures[-2]
        interval = chart.duration(measure,chart.bpms[-1])
        if .02 <= interval <= 30:
            result['tail_bars'] = [start+i*interval for i in range(1+int(tail_seconds/interval))]
    events = scoring_events(path)[0] if path else chain_events(chart, buttons)
    result['chain'] = [event[0] for event in events]
    result['play_end'] = max(play_end, result['chain'][-1] if result['chain'] else 0)
    if turns := spin_events(chart):
        result['spins'] = turns
    # Auto tilt follows knob travel, not the expanded ribbon coordinates.
    controls = lasers
    if any(p.scale != 1 for track in chart.lasers for p in track):
        controls = list(laser_segments(chart, changes, normalized=True))
    result['camera'] = camera_path(chart, controls, min(MAX_SECONDS, end + tail_seconds))
    result.update(visual_controls(chart, result['bars'], MAX_SECONDS, result['play_end']))
    return result
