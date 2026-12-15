"""Build a deterministic preview run once, then seek it by audio time."""
from functools import lru_cache
from pathlib import Path
from random import Random
from xml.etree.ElementTree import ParseError
import math
import re

from .sdvx_chart import read_chart

def chain_events(chart, buttons):
    """Index potential CHAIN increments in chart time, independent of display rate."""
    ticks = []
    def sustained(start, stop, *, laser=False):
        at = start
        while at < stop:
            step = max(1, chart.resolution // (2 if chart.bpm(at) >= 255 else 4))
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
                start = a.tick + max(1, chart.resolution // (2 if chart.bpm(a.tick) >= 255 else 4))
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
    buttons = [(chart.tick(point),int(length),lane) for lane,rows in enumerate(chart.bt_tracks)
               for point,length,*_ in (row.split() for row in rows)]
    buttons.extend((tick,length,lane) for lane,track in enumerate(chart.fx_tracks,4) for tick,length,_ in track)
    return _calibrate(chain_events(chart,buttons),maximum)


WEIGHTS = {'scritical':(1,0,0,0), 'critical':(0,1,0,0), 'near':(0,0,1,0),
           'uc':(56,34,10,0), 'puc':(72,28,0,0), 'spuc':(1,0,0,0),
           'clear':(55,33,10,2), 'crash':(20,15,20,45)}


def simulate(events, mode='critical', weights=None, gauge='effective', ars=False, seed=0):
    if mode == 'custom':
        w = [float(p) for p in (weights or ())]
        if len(w)!=4 or not all(math.isfinite(p) and 0<=p<=100 for p in w) or not sum(w):
            raise ValueError('判定概率无效')
    else:
        w = WEIGHTS[mode]
    rng = Random(seed)
    total = len(events)
    effective = not gauge or gauge == 'effective'
    switched = False
    hp = 0 if effective else 100
    combo = best = points = ex = max_ex = worst = 0
    run = []
    # Limit mistakes in a Clear preview without turning it into an UC.
    misses = set()
    if mode == 'clear' and total >= 6:
        budget = 8 if not effective else 22
        misses = set(rng.sample(range(total), min(budget,max(1,total//60))))
    limit = sum(w)
    top, good, near = w[0], sum(w[:2]), sum(w[:3])
    for i,(time,lane,chip) in enumerate(events):
        draw = rng.random()*limit
        j = 0 if draw < top else 1 if draw < good else 2 if draw < near else 3
        if mode == 'clear':
            j = 3 if i in misses else min(2,j)
        if mode == 'crash' and (i+1 >= total or i >= total*.9):
            j = 3
        # Continuous hold and laser ticks have only two outcomes.
        if not chip and j != 3:
            j = 1
        if j == 3 or chip:
            worst = max(worst,j)
        combo = 0 if j == 3 else combo+1
        best = max(best,combo)
        points += (2,2,1,0)[j]
        ex += (5,2,1,0)[j]
        max_ex += 5 if chip else 2
        if effective:
            hp += (-1.5 if chip else -.5) if j == 3 else (0.5 if j == 2 else 1)*1000/(7*total)
            hp = min(100,max(0,hp))
        elif hp > 0:
            if j == 3:
                hp = max(0,hp-((10 if chip else 3) if gauge=='maxxive' else (6 if chip else 2)))
            else:
                hp = min(100,hp+50/total)
            if not hp and ars and gauge in ('excessive','maxxive'):
                effective = switched = True
        run.append([time,j,combo,points*5000000//total,ex,int(hp+1e-7),int(switched),best,lane])
    passed = hp>=70 if effective else hp>0
    if mode == 'clear' and not passed:
        return simulate(events,'custom',(55,34,11,0),gauge,ars,seed)
    if mode == 'crash' and passed:
        return simulate(events,'custom',(0,0,0,100),gauge,ars,seed)
    result = ('perfect_s','perfect','ultimate','complete')[worst] if passed else 'crash'
    return dict(frames=run, result=result, max_ex=max_ex)


def preview_run(request):
    path = Path(request['chart'])
    if path.suffix.lower() != '.vox':
        raise ValueError('VOX 谱面格式无效')
    st = path.stat()
    beats = _events(path,st.st_size,st.st_mtime_ns,_maximum(path))
    return simulate(beats,request.get('mode','critical'),request.get('weights'),
                    request.get('gauge','effective'),bool(request.get('ars')),int(request.get('seed',0)))
