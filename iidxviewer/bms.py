"""Read text BMS charts and encode their timing and keysound events as IIDX .1."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, replace
from fractions import Fraction
from functools import cached_property
from io import BytesIO
from pathlib import Path, PurePosixPath
import re
import struct
from unicodedata import normalize
import wave

from .song import CHART_NAMES, MAX_SECONDS

EXTENSIONS = {".bms", ".bme", ".bml"}
AUDIO_EXTENSIONS = {".wav", ".ogg", ".mp3", ".flac", ".m4a", ".opus"}
LANES = {"1": 0, "2": 1, "3": 2, "4": 3, "5": 4, "6": 7, "8": 5, "9": 6}
SLOTS = ((3, 1, 0, 2, 4), (9, 7, 6, 8, 10))
DIFFICULTIES = dict(beginner=1, normal=2, hyper=3, another=4, insane=5, leggendaria=5)
SHORT_DIFFICULTIES = dict(b=1, n=2, h=3, a=4, i=5, l=5)
CHART_TAG = re.compile(r"(?:[\[(［（【]([^\[\]()［］（）【】]+)[\])］）】]|\s+-\s+([^\[\]()]+))\s*$")
DATA = re.compile(r"^#(\d{3})([0-9A-Z]{2})\s*:\s*(\S+)\s*$", re.I)
HEADER = re.compile(r"^#([0-9A-Z]+)\s+(.+?)\s*$", re.I)
PAIR = re.compile(r"(?:[0-9A-Z]{2})+", re.I)
JUDGE_WINDOWS = (240, 250, 255, 3, 8, 18)
UNITS_PER_BEAT = 48  # Native BMS STOP unit. Keep off-grid positions as exact fractions.


class _SilentKey:
    """An unassigned playable object still occupies a lane, including in .1."""
    name = "silent-key.wav"

    def load(self):
        audio = BytesIO()
        with wave.open(audio, "wb") as wav:
            wav.setparams((1, 2, 44100, 0, "NONE", "not compressed"))
            wav.writeframes(bytes(512))
        return audio.getvalue()


SILENT_KEY = _SilentKey()


@dataclass(frozen=True)
class Note:
    time: int
    side: int
    lane: int
    sample: Path | _SilentKey
    hold: int = 0


@dataclass
class Chart:
    path: Path
    title: str
    artist: str
    genre: str
    subtitle: str
    level: int
    difficulty: int | None
    player: str
    initial_bpm: Fraction
    bpms: list
    bars: list[int]
    notes: list[Note]
    background: list
    end: int
    has_bga: bool
    video: Path | None
    stop_ticks: tuple[int, ...]
    wav_table: frozenset[tuple[str, str]] = frozenset()

    @property
    def stops(self):
        return len(self.stop_ticks)

    @cached_property
    def double(self):
        if self.player == "3" or any(note.side for note in self.notes):
            return True
        if self.player in {"1", "2", "4"}:
            return False
        mode = normalize("NFKC", " ".join((self.path.stem, self.subtitle, chart_tag(self.title))))
        return bool(re.search(r"(?<![a-z0-9])(?:dp[bnhail]?|(?:10|14)\s*k(?:ey)?s?)(?![a-z0-9])", mode, re.I))


def difficulty_id(value):
    value = str(value).strip().casefold()
    if value in {"1", "2", "3", "4", "5"}:
        return int(value)
    return DIFFICULTIES.get(value)


def named_difficulty(value):
    for token in reversed(re.findall(r"[a-z0-9]+", normalize("NFKC", value).casefold())):
        if token in DIFFICULTIES:
            return DIFFICULTIES[token]
        if len(token) == 3 and token[:2] in {"sp", "dp"} and token[-1] in SHORT_DIFFICULTIES:
            return SHORT_DIFFICULTIES[token[-1]]
    return None


def chart_tag(title):
    match = CHART_TAG.search(title)
    return (match[1] or match[2]) if match else ""


def song_title(title):
    title = title.strip()
    if named_difficulty(chart_tag(title)):
        return CHART_TAG.sub("", title).strip() or title
    return title


def contents(path):
    if path.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("BMS 谱面文件过大")
    raw = path.read_bytes()
    for codec in (("utf-16",) if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else ("utf-8-sig", "cp932", "gb18030")):
        try:
            return raw.decode(codec)
        except UnicodeError:
            continue
    raise ValueError("无法识别 BMS 文本编码")


def rational(value, *, limit=65535):
    if len(value) > 48:
        raise ValueError("BMS 数值无效")
    try:
        result = Fraction(value)
    except (ValueError, ZeroDivisionError):
        raise ValueError("BMS 数值无效") from None
    if not 0 < result <= limit:
        raise ValueError("BMS 数值无效")
    return result


def read_lines(path):
    headers, measures, rows = {}, {}, []
    units = 0
    for line in contents(path).splitlines():
        line = line.strip()
        if match := DATA.fullmatch(line):
            measure, channel, value = int(match[1]), match[2].upper(), match[3].upper()
            if channel == "02":
                measures[measure] = rational(value, limit=64) * 4
                continue
            if not PAIR.fullmatch(value):
                raise ValueError(f"BMS 小节 {measure} 的数据无效")
            units += len(value) // 2
            if units > 500000:
                raise ValueError("BMS 谱面事件过多")
            rows.append((measure, channel, value))
        elif match := HEADER.fullmatch(line):
            key = match[1].upper()
            if key in {"RANDOM", "SETRANDOM", "IF", "ELSEIF", "SWITCH", "SETRSWITCH", "CASE"}:
                raise ValueError("暂不支持带随机分支的 BMS 谱面")
            headers[key] = match[2]
    return headers, measures, rows


def file_index(directory):
    names, audio = defaultdict(list), defaultdict(list)
    for path in directory.iterdir():
        names[path.name.casefold()].append(path)
        if path.suffix.casefold() in AUDIO_EXTENSIONS:
            audio[path.stem.casefold()].append(path)
    return names, audio


def referenced_file(folder, filename, *, audio=False, indexes=None):
    parts = PurePosixPath(filename.strip().strip('"').replace("\\", "/"))
    if parts.is_absolute() or ".." in parts.parts or any(":" in p for p in parts.parts):
        raise ValueError(f"BMS 素材路径无效：{filename}")
    path = folder
    for index, part in enumerate(parts.parts):
        exact = path / part
        if not exact.exists():
            try:
                # BMS packs often replace every .wav with .ogg. Scan each
                # directory at most once per import, never across requests.
                if indexes is None:
                    indexes = {}
                if path not in indexes:
                    indexes[path] = file_index(path)
                names, sounds = indexes[path]
                matches = names.get(part.casefold(), ())
                if not matches and audio and index == len(parts.parts) - 1:
                    matches = sounds.get(Path(part).stem.casefold(), ())
            except OSError:
                matches = []
            if len(matches) != 1:
                raise ValueError(f"缺少 BMS 素材：{filename}")
            exact = matches[0]
        path = exact.resolve()
        if not path.is_relative_to(folder):
            raise ValueError(f"BMS 素材路径无效：{filename}")
    if not path.is_file():
        raise ValueError(f"缺少 BMS 素材：{filename}")
    return path


def load(path, *, indexes=None):
    if indexes is None:
        indexes = {}
    path = Path(path).resolve(strict=True)
    if path.suffix.lower() not in EXTENSIONS or not path.is_file():
        raise ValueError("请选择 BMS、BME 或 BML 谱面")
    headers, measures, rows = read_lines(path)
    if not rows:
        raise ValueError("BMS 没有谱面事件")
    if headers.get("LNTYPE", "1") != "1" or headers.get("LNMODE", "1") not in {"0", "1"}:
        raise ValueError("暂不支持此 BMS 长按类型")
    initial_bpm = rational(headers.get("BPM", "130"), limit=32767)
    bars = [0]
    for i in range(max(row[0] for row in rows) + 1):
        length = measures.get(i, 4) * UNITS_PER_BEAT
        bars.append(bars[-1] + (length.numerator if length.denominator == 1 else length))
    points = defaultdict(dict)
    for measure, channel, value in rows:
        if channel not in {"01", "03", "04", "06", "07", "08", "09", "0A"}:
            if channel[0] in "DE" and value.strip("0"):
                raise ValueError("暂不支持带地雷的 BMS 谱面")
            if channel[0] not in "1256":
                continue
            if channel[1] not in LANES:
                if value.strip("0"):
                    raise ValueError(f"不支持 BMS 轨道 {channel}")
                continue
        count = len(value) // 2
        start = bars[measure]
        width = bars[measure+1] - start
        step = width // count if width % count == 0 else Fraction(width, count)
        for pos in range(count):
            item = value[2*pos:2*pos+2]
            if item == "00":
                continue
            beat = start + step * pos
            if channel == "01":
                points[beat].setdefault(channel, []).append(item)
            else:
                points[beat][channel] = item

    files = {}

    def sample(code, *, playable=False):
        if code not in files:
            filename = headers.get("WAV" + code)
            if not filename:
                # Some alternate charts add silent notes (e.g. WAVZY). A
                # declared but missing file, or a missing BGM, is still an error.
                if playable:
                    return SILENT_KEY
                raise ValueError(f"BMS 未定义键音 WAV{code}")
            key = (path.parent, filename)
            if key not in indexes:
                indexes[key] = referenced_file(path.parent, filename, audio=True, indexes=indexes)
            files[code] = indexes[key]
        return files[code]

    hold_start, last_note = {}, {}
    notes, background, bpms, bga = [], [], [], []
    last_beat, elapsed, bpm = 0, 0.0, initial_bpm
    ms_per_unit = Fraction(60000, UNITS_PER_BEAT) / bpm
    bar_times = []
    stop_ticks = []
    bar_points = set(bars)
    for beat in sorted(bar_points.union(points)):
        elapsed += float((beat - last_beat) * ms_per_unit)
        if elapsed > MAX_SECONDS * 1000:
            raise ValueError("BMS 谱面超过 30 分钟")
        tick = round(elapsed)
        if beat in bar_points:
            bar_times.append(tick)
        objects = points.get(beat, {})
        if "08" in objects:
            bpm = rational(headers.get("BPM" + objects["08"], ""), limit=32767)
        elif "03" in objects:
            try:
                bpm = Fraction(int(objects["03"], 16))
            except ValueError:
                raise ValueError("BMS 直接 BPM 无效") from None
        if "08" in objects or "03" in objects:
            ms_per_unit = Fraction(60000, UNITS_PER_BEAT) / bpm
            bpms.append((tick, bpm))
        background.extend((tick, sample(item)) for item in objects.get("01", ()))
        for channel, item in objects.items():
            if channel in {"04", "06", "07", "0A"}:
                bga.append((tick, channel, item))
            if channel[0] not in "1256":
                continue
            side, lane = int(channel[0] in "26"), LANES[channel[1]]
            key = side, lane
            if channel[0] in "56":
                if key in hold_start:
                    idx = hold_start.pop(key)
                    duration = tick - notes[idx].time
                    if not 0 < duration <= 32767:
                        raise ValueError("BMS 长按时长超出 IIDX 格式范围")
                    notes[idx] = replace(notes[idx], hold=duration)
                    continue
                hold_start[key] = len(notes)
            elif item == headers.get("LNOBJ", "").upper():
                idx = last_note.pop(key, None)
                if idx is None or notes[idx].hold or not 0 < tick - notes[idx].time <= 32767:
                    raise ValueError("BMS 长按终点无效")
                notes[idx] = replace(notes[idx], hold=tick - notes[idx].time)
                continue
            else:
                last_note[key] = len(notes)
            notes.append(Note(tick, side, lane, sample(item, playable=True)))
        if "09" in objects:
            length = rational(headers.get("STOP" + objects["09"], ""))
            elapsed += float(length * ms_per_unit)
            if round(elapsed) > tick:
                stop_ticks.append(tick)
                bpms.append((round(elapsed), bpm))
        last_beat = beat
    if hold_start:
        raise ValueError("BMS 长按缺少终点")
    if not notes:
        raise ValueError("BMS 没有可演奏的音符")
    if not files:
        raise ValueError("谱面没有可播放的音频事件")
    notes.sort(key=lambda note: (note.time, note.side, note.lane))
    ends = {}
    for note in notes:
        key = note.side, note.lane
        if note.time <= ends.get(key, -1):
            raise ValueError("BMS 同轨音符重叠")
        ends[key] = note.time + note.hold
    if len(notes) > 32767:
        raise ValueError("BMS 音符数量超出 IIDX 格式范围")
    video = None
    if len(bga) == 1 and bga[0][:2] == (0, "04"):
        value = headers.get("BMP" + bga[0][2], "")
        if Path(value).suffix.lower() in {".mp4", ".m4v", ".wmv", ".avi", ".mov", ".webm", ".mpg", ".mpeg"}:
            try:
                video = referenced_file(path.parent, value, indexes=indexes)
            except ValueError:
                pass
    def integer(key, default):
        try:
            return round(float(headers.get(key, default)))
        except (ValueError, OverflowError):
            return default
    title, subtitle = headers.get("TITLE", path.stem), headers.get("SUBTITLE", "")
    difficulty = (difficulty_id(headers.get("DIFFICULTY")) or named_difficulty(subtitle)
                  or named_difficulty(chart_tag(title)) or named_difficulty(path.stem))
    return Chart(path, title, headers.get("ARTIST", ""), headers.get("GENRE", ""), subtitle,
                 max(1, min(12, integer("PLAYLEVEL", 7))), difficulty, headers.get("PLAYER", ""),
                 initial_bpm, bpms, bar_times, notes, background, round(elapsed), bool(bga), video, tuple(stop_ticks),
                 frozenset((k, v) for k, v in headers.items() if k.startswith("WAV")))


def bpm_fields(bpm):
    for denominator in (1, 10, 100):
        value = round(bpm * denominator)
        if 1 <= value <= 32767 and abs(bpm - Fraction(value, denominator)) <= Fraction(1, 200):
            return denominator, value
    raise ValueError("BMS BPM 超出 IIDX 格式范围")


def chart_blob(chart, sample_ids, durations):
    counts = [sum(note.side == side for note in chart.notes) for side in (0, 1)]
    events = [(0, 16, side, count) for side, count in enumerate(counts)]
    events.append((0, 5, 4, 4))
    events.extend((0, 8, n, value) for n, value in enumerate(JUDGE_WINDOWS))
    tempos = {0: chart.initial_bpm, **dict(chart.bpms)}
    # A .1 chart approximates a BMS stop with one BPM. The preview can freeze exactly.
    tempos.update((tick, Fraction(1)) for tick in chart.stop_ticks)
    events.extend((tick, 4, *bpm_fields(bpm)) for tick, bpm in tempos.items())
    for bar in sorted(set(chart.bars)):
        events.append((bar, 12, 0, 0))
        if chart.double:
            events.append((bar, 12, 1, 0))
    events.extend((tick, 7, 0, sample_ids[path]) for tick, path in chart.background)
    current, preceding = {}, {}
    for note in chart.notes:
        lane = (note.side, note.lane)
        sound = sample_ids[note.sample]
        if current.get(lane) != sound:
            change = (preceding[lane] + note.time + 1) // 2 if lane in preceding else 0
            events.append((change, note.side + 2, note.lane, sound))
            current[lane] = sound
        events.append((note.time, note.side, note.lane, note.hold))
        preceding[lane] = note.time
    end = max(chart.end, max((tick + durations[path] for tick, path in chart.background), default=0),
              max(note.time + max(note.hold, durations[note.sample]) for note in chart.notes)) + 1500
    if end > MAX_SECONDS * 1000:
        raise ValueError("BMS 谱面超过 30 分钟")
    events.append((end, 6, 0, 0))
    if chart.double:
        events.append((end, 6, 1, 0))
    order = {16: 0, 4: 1, 5: 2, 8: 3, 2: 4, 3: 4, 12: 5, 7: 6, 0: 7, 1: 7, 6: 8}
    events.sort(key=lambda e: (e[0], order[e[1]]))
    events.append((0x7fffffff, 0, 0, 0))
    return b"".join(struct.pack("<iBBH", *event) for event in events)


def write_1(slots, sample_ids, durations):
    header, data = bytearray(96), bytearray()
    for slot, chart in slots.items():
        blob = chart_blob(chart, sample_ids, durations)
        struct.pack_into("<II", header, slot * 8, len(header) + len(data), len(blob))
        data.extend(blob)
    return header + data


def slot_name(slot):
    return CHART_NAMES[slot]
