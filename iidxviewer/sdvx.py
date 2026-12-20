"""Prepare a SOUND VOLTEX song and mix selected VOX effects into PCM."""
from pathlib import Path
import struct
import tempfile
import wave

import numpy as np

from .resources import audio_assets, unwrap_media
from .sdvx_chart import DIFFICULTIES, read_chart, song_source
from .sdvx_dsp import effect, laser_filter
from .sdvx_run import missed, preview_run
from .song import RATE, decode_sample


def data_directory(path):
    for parent in list(Path(path).parents)[:6]:
        for root in (parent,parent/'data'):
            if (root/'music').is_dir() and (root/'sound').is_dir():
                return root
    return None


def sample_banks(path):
    """FX chips and VOL slams have separate mixer banks, including on older HDDs."""
    root = data_directory(path)
    if not root:
        return None, None
    def find(*names):
        return next((p for name in names if (p := root/'sound'/name).is_file()), None)
    return (find('ver5/general_sampler.s3p', 'sys_sd_shotfx.2dx'),
            find('ver5/virtical_shot.s3p', 'sys_sd_virtical.2dx'))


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


def laser_control(chart, frames, misses=None):
    """Sample the controlling laser at 120 Hz and detect zero-time slams."""
    step = max(1,round(RATE/120))
    extent = (frames+step-1)//step
    value = np.zeros(extent,dtype=np.float32)
    indices = np.full(extent,-1,dtype=np.int16)
    slams = set()
    for lane, points in enumerate(chart.lasers):
        for a,b in zip(points,points[1:]):
            if not a.connects(b):
                continue
            if a.tick == b.tick:
                # Use the same edge as the ribbon, even for a short turn.
                if a.position != b.position and not missed(misses,6+lane,chart.seconds(a.tick)):
                    start = sample_position(chart,a.tick,frames)
                    if start < frames:
                        slams.add((start,lane))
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
            if misses and misses[6+lane]:
                changes = np.searchsorted(misses[6+lane],np.arange(i,j)*step/RATE+1e-7,side="right")
                chosen &= changes%2 == 0
            indices[i:j][chosen] = min(max(a.filter,0),32767)
            value[i:j][chosen] = level[chosen]
    return step, value, indices, slams


def _mix_shots(audio, cache, bank, slam_bank, shots):
    # Slots 0 and 1 are VOL. Keep only unresolved slots for the general
    # sampler so missing or damaged optional samples never double a hit.
    pending = {}
    for start,index in sorted(shots):
        if start < len(audio):
            pending.setdefault(index,[]).append(start)
    applied = 0
    for kind,source in (('vol',slam_bank),('shot',bank)):
        if not source or not pending:
            continue
        slots = [i for i in pending if kind == 'shot' or i < 2]
        if not slots:
            continue
        try:
            data = source.read_bytes()
            tracks = audio_assets(data,source.name)
        except (OSError,ValueError,struct.error):
            continue
        for index in slots:
            if index >= len(tracks):
                continue
            try:
                path, size = decode_sample(tracks[index].read(),cache,f'{kind}-{index}')
            except (ValueError,struct.error):
                continue
            if not size:
                continue
            pcm = np.fromfile(path,dtype='<f4').reshape(-1,2)
            # VOL uses 127/127 before sample trim, including slots 0 and 1
            # when they fall back to the general sampler.
            gain = 1.0 if index < 2 else .7
            if data[:4] == b'S3P0':
                offset, length = struct.unpack_from('<II',data,8+8*index)
                if length >= 24 and data[offset:offset+4] == b'S3V0':
                    db = struct.unpack_from('<h',data,offset+20)[0]/256
                    gain *= 10**(max(-48,min(12,db))/20)
            pcm *= gain
            for start in pending.pop(index):
                stop = min(len(audio),start+len(pcm))
                audio[start:stop] += pcm[:stop-start]
                applied += 1
    return applied, pending


def apply_timeline(chart, audio, cache, bank, misses=None, slam_bank=None):
    size = len(audio)
    if misses and all(edges == [0.] for edges in misses):
        return 0, []
    step, values, filters, slams = laser_control(chart,size,misses)
    # AUTO TAB can be driven by a laser, including between two VOX points.
    # Index just those spans. Unassigned automatic cues stay independent.
    spans = []
    if misses and chart.auto:
        spans = [(a.tick,b.tick,lane) for lane,points in enumerate(chart.lasers,6)
                 for a,b in zip(points,points[1:]) if a.connects(b) and b.tick > a.tick]
    holds, gates, chips = {}, {}, set()
    for lane,track in enumerate(getattr(chart,'fx_tracks',None) or [chart.fx],4):
        for at,length,slot in track:
            if length > 0:
                holds[at,slot] = max(length,holds.get((at,slot),0))
                gates.setdefault((at,slot),set()).add(lane)
            elif 1 <= slot <= 14 and not missed(misses,lane,chart.seconds(at)):
                chips.add((sample_position(chart,at,size),slot+1))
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
        # Keep the DSP phase anchored to the original onset. Restore the
        # untouched signal on missed intervals rather than retriggering.
        dry = mute = None
        if misses:
            lanes = gates[at,slot] if track == 'fx' else {
                lane for left,right,lane in spans if left <= at < right}
            if lanes and all(misses[lane] for lane in lanes):
                # Use intervals, not a search for every PCM sample.
                mute = np.ones(stop-start,dtype=bool)
                for lane in lanes:
                    edges = misses[lane]
                    for left,right in zip([0.,*edges[1::2]],[*edges[::2],stop/RATE]):
                        a,b = max(start,round(left*RATE)),min(stop,round(right*RATE))
                        if a < b:
                            mute[a-start:b-start] = False
                if mute.all():
                    continue
                if mute.any():
                    dry = audio[start:stop].copy()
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
        if dry is not None:
            audio[start:stop][mute] = dry[mute]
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
    mixed, missing = _mix_shots(audio,cache,bank,slam_bank,chips | slams)
    applied += mixed
    warnings = []
    if missing and bank is None:
        warnings.append('未找到 SDVX 游戏音效包，未混入触发音效')
    else:
        skipped.update(missing)
    if skipped:
        warnings.append('部分 SDVX 效果未识别')
    return applied,warnings


def _transition_cue(folder, version, outcome):
    """The symbolic index order changed between the VI and VII sound banks."""
    ready = outcome == 'ready'
    if version >= 6 and (version == 6 or outcome != 'saved'):
        bank = '08_big' if ready else '07_comp'
        prefix = 'se_ver7_' if version >= 7 else 'se_'
        path = folder/f'ver{version}'/(prefix+bank+'.s3p')
        if path.is_file():
            if version >= 7:
                if ready:
                    return path, 'se_08_big01_main_ready', 0
                tag = {'perfect_s':'spuc','perfect':'puc','ultimate':'uc','crash':'crash'}.get(outcome,'comp')
                index = ('spuc','puc','uc','crash','comp').index(tag)
                return path, f'se_07_comp{index+1:03}_{tag}', index
            index = 1 if ready else {'crash':1,'saved':2,'ultimate':3,'perfect':4,'perfect_s':4}.get(outcome,0)
            return path, f'se_{bank}{index+1:03}', index
    # V's stage_ready slot can be silent. The full shutter cue contains
    # the letter impacts and READY release, not just the two-second opening.
    if ready:
        return folder/'sys_sd.2dx','s269_stage_shutter_open_01',112
    index, tag = {'crash':(47,'failed'), 'saved':(50,'saved'),
                  'perfect':(48,'perfect'), 'perfect_s':(48,'perfect'),
                  'ultimate':(49,'fullcombo')}.get(outcome,(46,'clear'))
    return folder/'sys_sd.2dx',f's{index+86}_stage_{tag}',index


# Portrait IDs and voice IDs have separate numbering, including legacy O cards.
_VOICES = {key:voice for voice,keys in {
    1:(2,14,23,27,58,10001,10002,10003,10004,10005,10006,10007,10010,10011,10046),
    2:(26,),3:(3,12,28,10022,10023,10024),4:(1,6,15,16,24,29,45,10012,10013),
    5:(30,10020,10021),6:(17,31),7:(32,),8:(33,),9:(35,10031,10032),
    11:(36,),12:(10,37,10045),13:(11,38,10044),14:(41,),15:(42,),
    16:(5,43,55,10014),17:(9,44,56,10015,10016),18:(46,),
    19:(7,18,47,48,10017,10018,10019),20:(49,),21:(50,),22:(51,),
    23:(53,10043),24:(54,),25:(57,),27:(59,60,61),28:(62,),29:(63,64,65,66),
    30:(67,),31:(68,),32:(70,73),33:(69,72),34:(71,),35:(74,75),36:(76,),
    37:(87,88),38:(89,90,91)
}.items() for key in keys}


def _voices(folder, version, crew, outcome):
    index = {'complete':0,'ultimate':1,'perfect':3,'perfect_s':3,'saved':5,'crash':6}.get(outcome)
    root = folder/'voice'
    if index is None or not root.is_dir() or root.is_symlink():
        return
    default = 32 if version >= 7 else 1
    for voice in dict.fromkeys((_VOICES.get(crew,default),default,1)):
        prefix = f'vo{voice:03}'
        for item in sorted(root.glob(prefix+'_*')):
            if item.is_symlink() or (voice == 35 and not item.name.endswith('after' if crew==75 else 'before')):
                continue
            yield item/(prefix+'_09_comp.s3p'), f'comp{index+1:02}', index


def _cue_entry(bank, label, index):
    if bank.is_symlink() or not bank.is_file():
        return None
    stat = bank.stat()
    if not 8 <= stat.st_size <= 128*1024*1024:
        return None
    symbols = bank.with_suffix('.def')
    if symbols.is_file() and not symbols.is_symlink() and symbols.stat().st_size <= 1024*1024:
        for line in symbols.read_text('ascii',errors='ignore').splitlines():
            fields = line.split()
            if len(fields) >= 3 and fields[:2] == ['#define',label]:
                if fields[2].isdecimal() and len(fields[2]) < 8:
                    index = int(fields[2])
                break
    return bank,index,stat.st_size,stat.st_mtime_ns


def _audible(entries, directory, length):
    import subprocess
    for bank,index,_,_ in entries:
        try:
            tracks = audio_assets(bank.read_bytes(),bank.name)
            if not 0 <= index < len(tracks):
                continue
            # Some banks use the same sample numbers. ffmpeg will refuse to
            # overwrite an existing PCM file when decoding a later voice.
            (directory/f'{index}.f32').unlink(missing_ok=True)
            raw, frames = decode_sample(tracks[index].read(),directory,index)
            size = min(frames,length)
            pcm = np.fromfile(raw,dtype='<f4',count=size*2).reshape(-1,2)
            if size and np.max(np.abs(pcm)) > 1/32767:
                return pcm
        except (ValueError,OSError,struct.error,subprocess.SubprocessError,ImportError):
            continue
    return None


def transition_sound(data, version, outcome, cache, duration, crew=0, *, followup=0, cue_delay=0):
    """Compose an optional system cue and navigator on one sample clock."""
    import hashlib
    folder = Path(data)/'sound'
    if not (0 < duration <= 30 and 0 <= followup <= 30-duration):
        return None
    try:
        cues = []
        for result,start,span in ((outcome,0,duration),('complete',duration,followup)):
            if span<=0:
                continue
            primary = [_transition_cue(folder,version,result)]
            if result=='ready':
                if version>=6:
                    fallback = ('se_08_big02_matching_ready2',3) if version>=7 else ('se_08_big001',0)
                    primary.append((primary[0][0],*fallback))
                primary += [(folder/'sys_sd.2dx','s131_stage_ready',45),(folder/'sys_sd.2dx','s130_stage_shutter_open',44)]
            voices = _voices(folder,version,crew,result)
            for group,is_voice in ((primary,False),(voices,True)):
                entries = []
                for spec in group:
                    try:
                        entry = _cue_entry(*spec)
                    except (OSError, ValueError):
                        continue
                    if entry and entry not in entries:
                        entries.append(entry)
                if entries:
                    offset = cue_delay if start==0 else 0
                    if is_voice:
                        offset += 0.58 if result in ('perfect_s','perfect','ultimate') else 0.32
                    cues.append((entries,round((start+offset)*RATE),round((start+span)*RATE),is_voice))
        if not cues:
            return None
        size = round((duration+followup)*RATE)
        key = hashlib.blake2s(str((size,cues)).encode(),digest_size=12).hexdigest()
        target = Path(cache)/('cue-'+key+'.wav')
        if target.is_file():
            return target
        mixed = np.zeros((size,2),np.float32)
        with tempfile.TemporaryDirectory(prefix='se-',dir=cache) as tmp:
            for entries,begin,end,voice in cues:
                if begin>=end:
                    continue
                pcm = _audible(entries,Path(tmp),end-begin)
                if pcm is None:
                    continue
                # Do not click at the splice from a UC/PUC stinger to COMPLETE.
                fade = min(len(pcm),round(RATE*.06))
                pcm[-fade:] *= np.linspace(1,0,fade,dtype=np.float32)[:,None]
                mixed[begin:begin+len(pcm)] += pcm*(.92 if voice else .72)
            peak = float(np.max(np.abs(mixed)))
            if peak<1/32767 or not np.isfinite(peak):
                return None
            clip = Path(tmp)/'clip.wav'
            with wave.open(str(clip),'wb') as wav:
                wav.setparams((2,2,RATE,0,'NONE','not compressed'))
                wav.writeframes(np.rint(mixed*(32767/max(1,peak))).astype('<i2').tobytes())
            clip.replace(target)
            return target
    except (ValueError,OSError,struct.error,ImportError):
        return None


def decode_music(audio, chart, folder):
    audio = Path(audio)
    data = audio.read_bytes()
    if audio.suffix.lower() != '.2dx':
        decoded, _ = decode_sample(unwrap_media(data),folder,'music')
        return decoded
    # Some earlier banks contain several full-length variants. Prefer the
    # first complete track and leave the effects to the selected VOX chart.
    best, longest, last_error = None,0,None
    for index, track in enumerate(audio_assets(data,audio.name)):
        try:
            decoded, frames = decode_sample(unwrap_media(track.read()),folder,f'music-{index}')
        except ValueError as error:
            last_error = error
            continue
        if frames > longest:
            if best is not None:
                best.unlink()
            best,longest = decoded,frames
        else:
            decoded.unlink()
        if chart.end and longest / RATE >= chart.end - .25:
            break
    if best is None:
        if last_error is not None:
            raise last_error
        raise ValueError('SDVX 主音频为空')
    return best


def render(audio, chart_path, target, cache, fx=True, bank=None, run=None, slam_bank=None):
    chart = read_chart(chart_path)
    with tempfile.TemporaryDirectory(prefix='sdvx-',dir=cache) as directory:
        folder = Path(directory)
        decoded = decode_music(audio,chart,folder)
        pcm = np.fromfile(decoded,dtype='<f4').reshape(-1,2)
        if not len(pcm):
            raise ValueError('SDVX 主音频为空')
        misses = preview_run(dict(run,chart=chart_path))['misses'] if fx and run else None
        applied,warnings = apply_timeline(chart,pcm,folder,bank,misses,slam_bank) if fx else (0,[])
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
