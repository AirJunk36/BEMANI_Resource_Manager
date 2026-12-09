"""Prepare a SOUND VOLTEX song and mix selected VOX effects into PCM."""
from functools import lru_cache
from pathlib import Path
import struct
import tempfile
import wave
from xml.etree import ElementTree

import numpy as np

from .resources import audio_assets, unwrap_media
from .sdvx_chart import DIFFICULTIES, read_chart, song_source
from .sdvx_dsp import effect, laser_filter
from .song import RATE, decode_sample


def data_directory(path):
    for parent in list(Path(path).parents)[:6]:
        for root in (parent,parent/'data'):
            if (root/'music').is_dir() and (root/'sound').is_dir():
                return root
    return None


def sample_bank(path):
    root = data_directory(path)
    if root:
        return next((p for name in ('ver5/general_sampler.s3p','sys_sd_shotfx.2dx')
                     if (p := root/'sound'/name).is_file()), None)
    return None


@lru_cache(maxsize=6)
def music_db(path, size, stamp):
    content = path.read_bytes()
    try:
        text = content.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = content.decode('cp932',errors='replace')
    return {entry.get('id'): (entry.findtext('info/title_name',''), entry.findtext('info/artist_name',''))
            for entry in ElementTree.fromstring(text).findall('music')}


def labels(source):
    ident = source.audio.stem.partition('_')[0]
    if ident.isdecimal():
        for root in list(source.audio.parents)[:5]:
            for name in ('music_db.merged.xml','music_db.xml'):
                path = root/'others'/name
                try:
                    stat = path.stat()
                    match = music_db(path,stat.st_size,stat.st_mtime_ns).get(str(int(ident)))
                    if match is not None:
                        return dict(song_title=match[0],song_artist=match[1])
                except (OSError, ElementTree.ParseError, ValueError):
                    pass
    return dict(song_title='',song_artist='')


def song_info(source, external=None):
    charts = {source.default:Path(external)} if external else source.charts
    return dict(banks=[dict(id='sdvx',name=source.audio.name)], bank='sdvx',
                charts=[dict(id=i,name=DIFFICULTIES[i-1]) for i in sorted(charts)],
                needs_chart=False, sdvx=True, default_chart=source.default)


def render_input(original, request):
    source = song_source(original)
    if source is None:
        return None
    if external := request.get('chart_path'):
        chart = Path(external)
        if chart.suffix.lower() != '.vox':
            raise ValueError('请选择 VOX 谱面')
    else:
        chart = source.charts.get(int(request.get('chart',source.default)))
        if chart is None:
            raise ValueError('请选择有效谱面')
    return source, chart


def sample_position(chart, ticks, frames):
    return min(frames,max(0,round(chart.seconds(ticks)*RATE)))


def laser_control(chart, frames):
    """Sample the controlling laser at 120 Hz and detect zero-time slams."""
    step = max(1,round(RATE/120))
    extent = (frames+step-1)//step
    value = np.zeros(extent,dtype=np.float32)
    indices = np.full(extent,-1,dtype=np.int16)
    slams = set()
    for lane, points in enumerate(chart.lasers):
        for a,b in zip(points,points[1:]):
            if a.tick == b.tick:
                if abs(a.position-b.position) >= .04:
                    slams.add((sample_position(chart,a.tick,frames),lane))
                continue
            if a.flag & 2:
                continue
            start = sample_position(chart,a.tick,frames)
            stop = sample_position(chart,b.tick,frames)
            i,j = (start+step-1)//step, (stop+step-1)//step
            if i == j:
                continue
            phase = (np.arange(i,j)*step-start)/(stop-start)
            if a.ease == 4: phase = 1-np.cos(phase*np.pi/2)
            elif a.ease == 5: phase = np.sin(phase*np.pi/2)
            level = a.position+(b.position-a.position)*phase
            if lane: level = 1-level
            chosen = (indices[i:j] < 0) | (level >= value[i:j])
            indices[i:j][chosen] = min(max(a.filter,0),32767)
            value[i:j][chosen] = level[chosen]
    return step, value, indices, slams


def apply_timeline(chart, audio, cache, bank):
    size = len(audio)
    step, values, filters, slams = laser_control(chart,size)
    holds = {}
    for at,length,slot in chart.fx:
        if length > 0:
            holds[at,slot] = max(length,holds.get((at,slot),0))
    ticks = sorted({at for at,_ in holds})
    following = dict(zip(ticks,ticks[1:]))
    operations = {(at,min(at+length,following.get(at,at+length)),slot,'fx')
                  for (at,slot),length in holds.items() if slot >= 2}
    operations.update((at,at+length,slot,'auto') for at,length,slot in chart.auto if length>0 and slot>=2)
    original = audio.copy() if any(row and row[0]==14 for row in chart.effects) else None
    applied, skipped = 0, set()
    for at,until,slot,track in sorted(operations):
        start, stop = (sample_position(chart,t,size) for t in (at,until))
        if start >= stop:
            continue
        table_index = (slot-2)*2
        if table_index >= len(chart.effects):
            skipped.add(slot)
            continue
        rows = chart.effects[table_index:table_index+2]
        for offset,row in enumerate(rows):
            if not row or not row[0]:
                continue
            if not 1 <= row[0] <= 14 or row[0] != int(row[0]):
                skipped.add(slot)
                continue
            assignment_index = table_index+offset
            if track == 'auto' and assignment_index < len(chart.assignments):
                assignment = chart.assignments[assignment_index]
                if len(assignment) >= 4:
                    param = int(assignment[1])+1
                    if 1 <= param < len(row) and assignment[2] != assignment[3]:
                        a,b = start//step, (stop+step-1)//step
                        curve = values[a:b][filters[a:b] == 6]
                        if curve.size:
                            value = assignment[2] + (assignment[3]-assignment[2])*float(curve.mean())
                            row = row[:param]+(value,)+row[param+1:]
            effect(audio,original,start,stop,row,chart.bpm(at))
            applied += 1
    starts = np.flatnonzero(np.r_[True,filters[1:]!=filters[:-1],True])
    for lo,hi in zip(starts,starts[1:]):
        index = int(filters[lo])
        if index in {-1,6}:
            continue
        if index > len(chart.filters):
            skipped.add(index)
            continue
        start, stop = lo*step, min(hi*step,size)
        curve = np.interp(np.arange(start,stop),np.arange(lo,hi)*step,values[lo:hi])
        definition = chart.filters[index-1] if 0 < index <= len(chart.filters) else None
        laser_filter(audio[start:stop],curve,definition)
        applied += 1
    chips = {(sample_position(chart,t,size),slot+1) for t,length,slot in chart.fx
             if length == 0 and 1 <= slot <= 14}
    shots = chips | slams
    if shots and bank is not None:
        data = bank.read_bytes()
        tracks = audio_assets(data,bank.name)
        for index in sorted({i for _,i in shots}):
            if index >= len(tracks):
                skipped.add(index)
                continue
            path, _ = decode_sample(tracks[index].read(),cache,f'shot-{index}')
            pcm = np.fromfile(path,dtype='<f4').reshape(-1,2)
            gain = .7
            if data[:4] == b'S3P0':
                offset, length = struct.unpack_from('<II',data,8+8*index)
                if length >= 24 and data[offset:offset+4] == b'S3V0':
                    db = struct.unpack_from('<h',data,offset+20)[0]/256
                    gain *= 10**(max(-48,min(12,db))/20)
            for start,_ in sorted(event for event in shots if event[1] == index):
                stop = min(size,start+len(pcm))
                audio[start:stop] += pcm[:stop-start] * gain
                applied += 1
    warnings = []
    if shots and bank is None:
        warnings.append('未找到 SDVX 游戏音效包，未混入触发音效')
    if skipped:
        warnings.append('部分 SDVX 效果未识别')
    return applied,warnings


def render(audio, chart_path, target, cache, fx=True, bank=None):
    chart = read_chart(chart_path)
    with tempfile.TemporaryDirectory(prefix='sdvx-',dir=cache) as directory:
        folder = Path(directory)
        decoded, _ = decode_sample(unwrap_media(Path(audio).read_bytes()),folder,'music')
        pcm = np.fromfile(decoded,dtype='<f4').reshape(-1,2)
        if not len(pcm):
            raise ValueError('SDVX 主音频为空')
        applied,warnings = apply_timeline(chart,pcm,folder,bank) if fx else (0,[])
        block = RATE*4
        peak = max(1,max(float(np.max(np.abs(pcm[i:i+block]))) for i in range(0,len(pcm),block)))
        with Path(target).open('xb') as stream:
            try:
                with wave.open(stream,'wb') as wav:
                    wav.setparams((2,2,RATE,0,'NONE','not compressed'))
                    for start in range(0,len(pcm),block):
                        samples = pcm[start:start+block]*(32767/peak)
                        wav.writeframesraw(np.rint(samples).astype('<i2').tobytes())
            except BaseException:
                stream.close()
                Path(target).unlink(missing_ok=True)
                raise
    return dict(path=str(target),seconds=len(pcm)/RATE,sdvx=True,effects=applied,warnings=warnings)
