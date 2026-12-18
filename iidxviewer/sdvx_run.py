"""Build a deterministic preview run once, then seek it by audio time."""
from bisect import bisect_left, bisect_right
from functools import lru_cache
from pathlib import Path
from random import Random
from xml.etree.ElementTree import ParseError
import math
import re

from .sdvx_chart import read_chart

def chart_buttons(chart):
    buttons = [(chart.tick(point),int(length),lane) for lane,rows in enumerate(chart.bt_tracks)
               for point,length,*_ in (row.split() for row in rows)]
    buttons.extend((tick,length,lane) for lane,track in enumerate(chart.fx_tracks,4) for tick,length,_ in track)
    return buttons


def chain_events(chart, buttons, *, subdivision=None):
    """Index potential CHAIN increments in chart time, independent of display rate."""
    ticks = []
    def interval(at):
        division = subdivision or (2 if chart.bpm(at) >= 255 else 4)
        return max(1, chart.resolution // division)

    def sustained(start, stop, *, laser=False):
        at = start
        while at < stop:
            step = interval(at)
            if len(ticks) >= 200000:
                raise ValueError('VOX 谱面格式无效')
            if laser or at > start:
                ticks.append((at, lane, False))
            at += step
        if not laser and at - step <= start:
            ticks.append((start, lane, False))

    for tick, length, lane in buttons:
        if length:
            sustained(tick, tick+length)
        else:
            ticks.append((tick, lane, True))
    for lane, points in enumerate(chart.lasers,6):
        start = None
        for a, b in zip(points, points[1:]):
            if a.flag & 2:
                start = None
                continue
            if start is None or a.flag & 1:
                start = a.tick
            if a.tick == b.tick and a.position != b.position:
                sustained(start, a.tick, laser=True)
                ticks.append((a.tick,lane,False))
                start = a.tick + interval(a.tick)
            if b.flag & 2:
                sustained(start, b.tick, laser=True)
                start = None
    return [(chart.seconds(tick), lane, chip) for tick,lane,chip in sorted(ticks)]


def _maximum(path):
    from .sdvx_hud import _song_data, _stamp
    from .sdvx_skin import _data_root
    match = re.fullmatch(r'(\d+)_.*_([1-6])[a-z]', path.stem, re.I)
    if not match:
        return 0
    roots = [p.parent for p in path.parents if p.name.casefold() == 'music']
    for root in dict.fromkeys([*roots, _data_root(path)]):
        if not root:
            continue
        for file in ('music_db.merged.xml', 'music_db.xml'):
            db = root/'others'/file
            if db.is_symlink() or not db.is_file():
                continue
            try:
                scores = _song_data(*_stamp(db),int(match[1]),scores=True)
                if scores and (score := scores[int(match[2])-1]) > 0:
                    return score
            except (OSError,ValueError,ParseError):
                continue
    return 0


def _calibrate(events, maximum):
    """Keep exact chip times. Align continuous tick density to the chart's EX budget."""
    taps = [e for e in events if e[2]]
    holds = [e for e in events if not e[2]]
    count, remainder = divmod(maximum - len(taps)*5, 2)
    if remainder or not holds or count == len(holds) or not len(holds)*.5 <= count <= len(holds)*1.5:
        return events
    # Do not invent taps or stretch the song clock on mismatched/custom charts.
    return sorted(taps + [holds[min(len(holds)-1, int((i+.5)*len(holds)/count))] for i in range(count)])


@lru_cache(maxsize=8)
def _events(path, size, stamp, maximum):
    chart = read_chart(path)
    buttons = chart_buttons(chart)
    # A long button's first scoring tick may follow the physical onset.
    # Backfill just that interval so the key light and the FX bus agree.
    holds = [(lane,chart.seconds(tick),chart.seconds(tick+length))
             for tick,length,lane in buttons if length]
    beats = chain_events(chart, buttons)
    # Some charts use a different scoring subdivision. Slow charts can
    # retain 8 or 16 ticks per beat. Require corroboration by the local EX
    # maximum before changing the grid, and never retime chips or the audio.
    if maximum and (max(chart.bpms) >= 255 or min(chart.bpms) < 100):
        chips = sum(e[2] for e in beats)
        count, remainder = divmod(maximum - 5*chips, 2)
        if not remainder and count > (len(beats)-chips)*1.25:
            for division in (4,8,16):
                if division == 4 and max(chart.bpms) < 255:
                    continue
                if division > 4 and min(chart.bpms) >= 100:
                    break
                dense = chain_events(chart, buttons, subdivision=division)
                if abs(len(dense)-chips-count) < count*.20:
                    beats = dense
                    break
    slams = frozenset((chart.seconds(a.tick),lane) for lane,points in enumerate(chart.lasers,6)
                      for a,b in zip(points,points[1:])
                      if a.tick==b.tick and a.position!=b.position and not a.flag & 2)
    return _calibrate(beats,maximum),holds,slams


def _scoring_data(path):
    path = Path(path)
    stat = path.stat()
    return _events(path,stat.st_size,stat.st_mtime_ns,_maximum(path))


def scoring_events(path):
    beats,holds,_ = _scoring_data(path)
    return beats,holds


WEIGHTS = {'scritical':(1,0,0,0), 'critical':(0,1,0,0), 'near':(0,0,1,0),
           'uc':(56,34,10,0), 'puc':(72,28,0,0), 'spuc':(1,0,0,0),
           'clear':(55,33,10,2), 'crash':(20,15,20,45)}
ARS_GAUGES = frozenset(('excessive','maxxive'))


def _gauge_step(rate, hp, grade, chip, heavy, unit, variation=None):
    """Apply the preview's per-judgement gauge delta for one rate."""
    if rate == 'effective':
        step = (-2 if heavy else -.5) if grade == 3 else unit*(70 if grade == 2 else 210)
        return min(100,max(0,hp+step))
    if variation:
        critical, near_cost, error, sustained = variation
        if grade == 3:
            hp -= error if heavy else sustained
        elif chip and grade == 2 and near_cost:
            hp -= near_cost
        elif chip and grade == 1 and critical:
            hp -= critical
        elif not critical:  # I–IV recover. V cannot recover, even on S-CRITICAL.
            hp += 50*unit
        return max(0,min(100,hp))
    if grade == 3:
        damage = {'maxxive':20,'permissive':3.4}.get(rate,9)
        if hp < 30 and rate != 'maxxive':
            damage *= .5
        hp = max(0,hp-damage*(1 if heavy else .25))
    elif rate == 'maxxive' and grade == 2:
        hp = max(.01,hp-4)
    elif rate != 'maxxive' or not chip or grade == 0:
        hp = min(100,hp+50*unit/(3 if grade == 2 else 1))
    return hp


# VARIANT GATE. Chip CRITICAL / NEAR / ERROR (including slams) / hold error.
# Fractional damage is applied before truncating the HUD, e.g. 9.5 / 4.
_VARIATIVE = ((0,0,2.5,.625), (0,0,6,1.5), (0,0,9.5,2.375),
              (0,3,15,3.75), (1,7,10,5))


def _timing(rng, grade, seconds, previous):
    """Signed tenths of a millisecond for a simulated button press.

    Sample inside the judgment bands, keeping a margin at their boundaries.
    Feedback never changes the score RNG or the audio clock. A missed tap
    has no measured press, and continuous ticks have no independent offset.
    """
    if grade not in (1,2):
        return 0
    lo, hi = (210,408) if grade == 1 else (420,800)
    magnitude = round(rng.triangular(lo, hi, lo))
    if rng.getrandbits(1) and seconds - magnitude/10000 > max(0,previous):
        return -magnitude
    return magnitude


def simulate(events, mode='critical', weights=None, gauge='effective', ars=False, seed=0, *, slams=()):
    if mode == 'custom':
        w = [float(p) for p in (weights or ())]
        if len(w)!=4 or not all(math.isfinite(p) and 0<=p<=100 for p in w) or not sum(w):
            raise ValueError('判定概率无效')
    else:
        w = WEIGHTS[mode]
    rng = Random(seed)
    offsets = Random(int(seed) ^ 0x53445658)
    presses = {}
    timing = []
    rate, _, rank = gauge.partition('_')
    # ARS exists only for EXCESSIVE and MAXXIVE. Ignore stale ARS values for
    # other gauges so they retain their normal failure behavior.
    ars = bool(ars and rate in ARS_GAUGES)
    variation = _VARIATIVE[int(rank or '1')-1] if rate == 'variative' and rank in ('','1','2','3','4','5') else None
    total = len(events)
    effective = not gauge or gauge == 'effective'
    active_rate = 'effective' if effective else gauge
    # Frame[6] records the ARS stage: 0=selected gauge, 1=EXCESSIVE for
    # MAXXIVE, and 2=EFFECTIVE after MAXXIVE; EXCESSIVE uses stage 1 for EFFECTIVE.
    switched = 0
    hp = 0 if effective else 100
    effective_hp = 0
    excessive_hp = 100
    # Slams count as one continuous EX tick, but carry a chip's gauge weight.
    weight = total + 3*sum(chip or (time,lane) in slams for time,lane,chip in events)
    combo = best = points = ex = max_ex = worst = 0
    run = []
    # Limit mistakes in a Clear preview without turning it into an UC.
    misses = set()
    limited = {}
    if mode == 'clear' and total:
        loss = variation or ((0,4,20,5) if gauge=='maxxive' else (0,0,9,2.25))
        budget = 22 if effective else min(8,int(40/loss[2]))
        misses = set(rng.sample(range(total), min(budget,max(1,total//60))))
        if loss[1]:
            # IV, V and MAXXIVE can fail even with very few errors. Reserve
            # a small random set of expensive grades across the entire song.
            chips = [i for i,e in enumerate(events) if e[2] and i not in misses]
            rng.shuffle(chips)
            n = min(len(chips)//10,int(24/loss[1]))
            limited.update(dict.fromkeys(chips[:n],2))
            if loss[0]:
                limited.update(dict.fromkeys(chips[n:n+min(len(chips)//3,int(24/loss[0]))],1))
    limit = sum(w)
    top, good, near = w[0], sum(w[:2]), sum(w[:3])
    for i,(time,lane,chip) in enumerate(events):
        draw = rng.random()*limit
        j = 0 if draw < top else 1 if draw < good else 2 if draw < near else 3
        if mode == 'clear':
            free = 0 if loss[0] else 1 if loss[1] else 2
            j = 3 if i in misses else limited.get(i,min(free,j))
        if mode == 'crash' and (i+1 >= total or i >= total*.9):
            j = 3
        # Continuous hold and laser ticks have only two outcomes.
        if not chip and j != 3:
            j = 1
        if chip:
            delta = _timing(offsets,j,time,presses.get(lane,-1))
            if j != 3:
                presses[lane] = time+delta/10000
            # A chord gets one prompt, independent of later hold/laser ticks.
            if not timing or timing[-1][0] != time:
                timing.append([time,j,delta])
            elif delta and (not timing[-1][2] or abs(delta)>abs(timing[-1][2])):
                timing[-1] = [time,j,delta]
        if j == 3 or chip:
            worst = max(worst,j)
        combo = 0 if j == 3 else combo+1
        best = max(best,combo)
        points += (2,2,1,0)[j]
        ex += (5,4,2,0)[j] if chip else (0 if j==3 else 2)
        max_ex += 5 if chip else 2
        heavy = chip or (time,lane) in slams
        unit = (4 if heavy else 1)/weight
        if ars:
            effective_hp = _gauge_step('effective',effective_hp,j,chip,heavy,unit)
            if gauge == 'maxxive' and excessive_hp > 0:
                excessive_hp = _gauge_step('excessive',excessive_hp,j,chip,heavy,unit)
            if active_rate == 'effective':
                hp = effective_hp
            elif active_rate == 'excessive' and gauge == 'maxxive':
                hp = excessive_hp
            elif hp > 0:
                hp = _gauge_step(active_rate,hp,j,chip,heavy,unit)
            if hp <= 0 and active_rate == 'maxxive':
                active_rate = 'excessive'
                switched = 1
                hp = excessive_hp
            if hp <= 0 and active_rate == 'excessive':
                active_rate = 'effective'
                switched = 2 if gauge == 'maxxive' else 1
                hp = effective_hp
            effective = active_rate == 'effective'
        elif effective:
            hp = _gauge_step('effective',hp,j,chip,heavy,unit)
        elif hp > 0:
            hp = _gauge_step(gauge,hp,j,chip,heavy,unit,variation)
        # Keep fractional life for the native fill animation. HUD digits are
        # formatted independently as whole percentages.
        run.append([time,j,combo,points*5000000//total,ex,float(hp),switched,best,lane,max_ex-ex,int(worst==3)])
    passed = hp>=70 if effective else hp>0
    if mode == 'clear' and not passed:
        return simulate(events,'custom',(55,34,11,0),gauge,ars,seed,slams=slams)
    if mode == 'crash' and passed:
        return simulate(events,'custom',(0,0,0,100),gauge,ars,seed,slams=slams)
    result = ('perfect_s','perfect','ultimate','complete')[worst] if passed else 'crash'
    return dict(frames=run, timing=timing, result=result, max_ex=max_ex)


def miss_edges(frames, holds=()):
    """Alternating miss/recovery times in seconds, indexed by BT, FX and VOL."""
    edges = [[] for _ in range(8)]
    if not frames or not any(f[1] == 3 for f in frames):
        return edges
    if all(f[1] == 3 for f in frames):
        return [[0.] for _ in edges]
    lanes = [dict() for _ in edges]
    for frame in frames:
        lanes[frame[8]][frame[0]] = frame[1] == 3
    times = [list(lane) for lane in lanes]
    for lane, start, stop in holds:
        sequence = times[lane]
        i = bisect_left(sequence,start)
        if i < len(sequence) and sequence[i] < stop:
            lanes[lane][start] = lanes[lane][sequence[i]]
    for changes, stream in zip(edges,lanes):
        for at in sorted(stream):
            if stream[at] != (len(changes) & 1):
                changes.append(at)
    return edges


def missed(edges,lane,time):
    return bool(edges and bisect_right(edges[lane],time+1e-7) & 1)


def preview_run(request):
    path = Path(request['chart'])
    if path.suffix.lower() != '.vox':
        raise ValueError('VOX 谱面格式无效')
    beats,holds,slams = _scoring_data(path)
    gauge = request.get('gauge') or 'effective'
    result = simulate(beats,request.get('mode','critical'),request.get('weights'),
                      gauge,bool(request.get('ars')),int(request.get('seed',0)),slams=slams)
    result['misses'] = miss_edges(result['frames'],holds)
    return result
