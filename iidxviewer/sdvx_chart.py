"""Read SOUND VOLTEX VOX chart timings and audio controls.

Format references: silverhawke249/pyKSH-exporter and Rosemoe/sdvx-sfx-renderer.
"""
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass, replace
from functools import lru_cache
import math
from pathlib import Path
import re


DIFFICULTIES = ('NOVICE', 'ADVANCED', 'EXHAUST', 'INFINITE / GRAVITY / HEAVENLY / VIVID', 'MAXIMUM', 'ULTIMATE')
SUFFIX = ('1n', '2a', '3e', '4i', '5m', '6u')
AUDIO_SUFFIX = ('.s3v', '.2dx', '.wav', '.ogg', '.flac', '.mp3', '.m4a', '.wma')


@dataclass(frozen=True)
class SongSource:
    audio: Path
    charts: dict
    default: int


def song_source(path):
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == '.vox':
        match = re.fullmatch(r'(.+)_([1-6][a-z])', path.stem, re.I)
        stem = match[1] if match else path.stem
        selected = int(match[2][0]) if match else 1
        audio = next((path.with_name(stem + ext) for ext in AUDIO_SUFFIX
                      if path.with_name(stem + ext).is_file()), None)
        if audio is None:
            return None
    elif suffix in AUDIO_SUFFIX and not path.stem.casefold().endswith('_pre'):
        if suffix == '.2dx' and path.with_suffix('.1').is_file():
            return None
        stem, audio, selected = path.stem, path, None
    else:
        return None
    charts = {index: chart for index, tag in enumerate(SUFFIX,1)
              if (chart := path.with_name(f'{stem}_{tag}.vox')).is_file()}
    if suffix == '.vox':
        charts[selected] = path
    elif not charts and (chart := path.with_suffix('.vox')).is_file():
        charts[1] = chart
    if not charts:
        return None
    return SongSource(audio, charts, selected or (3 if 3 in charts else next(iter(charts))))


def read_text(path, limit=8 * 1024 * 1024):
    with Path(path).open('rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('VOX 谱面过大')
    try:
        return data.decode('utf-8-sig')
    except UnicodeDecodeError:
        return data.decode('cp932', errors='replace')


def read_chart(path):
    path = Path(path)
    stat = path.stat()
    return cached_chart(path, stat.st_size, stat.st_mtime_ns)


@lru_cache(maxsize=12)
def cached_chart(path, size, stamp):
    try:
        return Chart(read_text(path))
    except (IndexError, OverflowError, ValueError) as error:
        raise ValueError('VOX 谱面格式无效') from error


@dataclass(frozen=True)
class Laser:
    tick: int
    position: float
    flag: int
    filter: int
    ease: int
    roll: int = 0
    roll_length: int = 0
    scale: float = 1.

    def connects(self, following):
        # A new head also breaks the path when the preceding tail flag is absent.
        return not (self.flag & 2 or following.flag & 1)

    @property
    def lane_x(self):
        # Only the displayed ribbon expands. Audio and tilt use position.
        return (self.position-.5)*self.scale+.5 if self.scale != 1 else self.position


class Chart:
    def __init__(self, text):
        sections = defaultdict(list)
        section = ''
        for line in text.splitlines():
            line = line.split('//', 1)[0].strip()
            if line.startswith('#'):
                # A hash before a timestamp disables just that event. Treating
                # it as a header also hides every following controller row.
                if not re.match(r'#\s*\d+,\d+,\d+\b', line):
                    section = line[1:].strip().upper()
            elif line and section and section != 'END':
                sections[section].append(line)
        self.version = int(sections['FORMAT VERSION'][0])
        self.resolution = int(sections['BEAT RESOLUTION'][0]) if sections['BEAT RESOLUTION'] else 48
        if not 1 <= self.resolution <= 19200:
            raise ValueError('VOX 谱面格式无效')
        meter = {1: (4,4)}
        for row in sections['BEAT INFO']:
            point, beats, unit, *_ = row.split()
            measure = int(point.split(',', 1)[0])
            if not 1 <= measure <= 10000 or not 1 <= int(beats) <= 64 or not 1 <= int(unit) <= 64:
                raise ValueError('VOX 谱面格式无效')
            meter[measure] = int(beats), int(unit)
        self.measures = [0]
        self.beat_ticks = []
        for bar in range(1, max(meter)+1):
            if bar in meter:
                count, unit = meter[bar]
            tick = self.resolution * 4 // unit
            self.beat_ticks.append(tick)
            self.measures.append(self.measures[-1] + count * tick)
        bpms = {}
        self.scroll_stops = set()
        self.scroll_options = sections['BPM OPTION']
        controls = sections['SPCONTROLER'] + sections['LOCKED_SPCONTROLER']
        self.scroll_controls = [row for row in controls if 'ManualSpeed' in row]
        # Keep visual controls lazy. Optional camera rows never block audio mixing.
        self.tilt_modes = sections['TILT MODE INFO']
        self.post_effect_rows = sections['POSTEFFECT']
        self.camera_rows = []
        self.effect_rows = []
        for row in controls:
            fields = row.split(None, 2)
            if len(fields) < 2:
                continue
            if fields[1] in ('Realize', 'Tilt', 'CAM_RotX', 'CAM_Radi', 'BIL_RotZ'):
                self.camera_rows.append(row)
            elif fields[1] in ('LaneY', 'HudY', 'BAR', 'BAROFF', 'Morphing2', 'Morphing3', 'SpecialN'):
                self.effect_rows.append(row)
        for row in sections['BPM INFO']:
            point, bpm, *flags = row.split()
            value = float(bpm)
            if not math.isfinite(value) or value < 0 or value > 100000:
                raise ValueError('VOX 谱面格式无效')
            if value > 0:
                tick = self.tick(point)
                bpms[tick] = value
                if flags and flags[0].endswith('-'):
                    self.scroll_stops.add(tick)
                else:
                    self.scroll_stops.discard(tick)
        if not bpms:
            raise ValueError('VOX 谱面格式无效')
        bpms.setdefault(0, bpms[min(bpms)])
        self.tempo_ticks = sorted(bpms)
        self.bpms = [bpms[t] for t in self.tempo_ticks]
        self.elapsed = [0.0]
        for index, (start, stop) in enumerate(zip(self.tempo_ticks,self.tempo_ticks[1:])):
            self.elapsed.append(self.elapsed[-1] + self.duration(stop-start,self.bpms[index]))
        self.fx_tracks = [[self.note(row) for row in sections[track]] for track in ('TRACK2','TRACK7')]
        self.fx = self.fx_tracks[0] + self.fx_tracks[1]
        self.auto = [self.note(row) for row in sections['TRACK AUTO TAB']]
        ranges = self.laser_ranges(controls)
        self.lasers = [self.laser_track(sections[key],ranges) for key in ('TRACK1','TRACK8')]
        # Keep button rows by lane. Audio-only playback never needs to parse them.
        self.bt_tracks = [sections[f'TRACK{i}'] for i in range(3,7)]
        self.bt_count = sum(map(len, self.bt_tracks))
        self.effects = self.table(sections['FXBUTTON EFFECT INFO'])
        self.filters = self.table(sections['TAB EFFECT INFO'])
        self.assignments = self.table(sections['TAB PARAM ASSIGN INFO'])
        self.end = self.seconds(self.tick(sections['END POSITION'][0])) if sections['END POSITION'] else None

    @staticmethod
    def table(rows):
        result = [tuple(float(n) for n in row.split(',') if n.strip()) for row in rows]
        if any(not math.isfinite(n) for row in result for n in row):
            raise ValueError('VOX 谱面格式无效')
        return result

    def tick(self, label):
        measure, beat, tick = map(int,label.split(','))
        if not 1 <= measure <= 10000 or not 1 <= beat <= 64 or not 0 <= tick < self.resolution * 4:
            raise ValueError('VOX 谱面格式无效')
        index = min(measure - 1,len(self.beat_ticks)-1)
        bar = self.measures[index]
        beat_ticks = self.beat_ticks[index]
        if measure - 1 > index:
            bar += (measure - 1 - index) * (self.measures[index+1] - self.measures[index])
        return bar + (beat-1)*beat_ticks + tick

    def duration(self, ticks, bpm):
        return ticks / self.resolution * (60 / bpm)

    def bpm(self, tick):
        return self.bpms[bisect_right(self.tempo_ticks,tick)-1]

    def seconds(self, tick):
        index = bisect_right(self.tempo_ticks,tick)-1
        return self.elapsed[index] + self.duration(tick-self.tempo_ticks[index],self.bpms[index])

    def note(self, row):
        point, length, slot, *_ = row.split()
        length, slot = int(length), int(slot)
        if self.version >= 6:
            if slot in {-1,255}:
                slot = 0
            elif length > 0 and slot == 254:
                slot = 14
        return self.tick(point), length, slot

    def laser_ranges(self, controls):
        # AIRL/R are two selectable scale channels shared by both VOL tracks.
        channels = [{0:1.}, {0:2.}]
        for row in controls:
            if '_ScaX' not in row:
                continue
            fields = row.split()
            if len(fields)<6 or fields[1] not in ('AIRL_ScaX','AIRR_ScaX'):
                continue
            try:
                scale = float(fields[5].removeprefix('f'))
                tick = self.tick(fields[0])
            except (IndexError,ValueError,OverflowError):
                continue
            if 0 < scale <= 8:
                channels[fields[1]=='AIRR_ScaX'][tick] = scale
        return [sorted(channel.items()) for channel in channels]

    def laser_track(self, rows, ranges):
        points = sorted(map(self.laser, rows), key=lambda p:p.tick)
        # TumamiNote chooses the most frequent C6 in the whole chain,
        # including its release. A tie selects the higher channel. Resolve
        # its scale at the head so a later controller cannot bend a hold.
        start = votes = 0
        for i,p in enumerate(points):
            votes += p.scale == 2
            if i+1 < len(points) and p.connects(points[i+1]):
                continue
            count = i+1-start
            channel = ranges[2*votes >= count]
            index = bisect_right(channel, (points[start].tick,math.inf))
            scale = channel[max(0,index-1)][1]
            if votes not in (0,count) or scale != p.scale:
                for j in range(start,i+1):
                    if points[j].scale != scale:
                        points[j] = replace(points[j],scale=scale)
            start, votes = i+1, 0
        return points

    def laser(self, row):
        point, position, flag, rotation, filter_index, *extra = row.split()
        position = float(position) / (1 if self.version >= 12 else 127)
        if not math.isfinite(position):
            raise ValueError('VOX 谱面格式无效')
        # VOX 13 inserted a field before the rotation length (C8 -> C9).
        length_index = 4 if self.version >= 13 else 3
        length = extra[length_index] if length_index < len(extra) else ''
        return Laser(self.tick(point), min(1,max(0,position)), int(flag), int(filter_index),
                     int(extra[1]) if self.version >= 10 and len(extra) > 1 else 0,
                     int(rotation) if rotation in ('1','2','3','4','5','6','7') else 0,
                     int(length) if 0 < len(length) <= 4 and length.isdecimal() else 0,
                     2. if extra and extra[0] == '2' else 1.)
