"""Convert BMS charts into Omnimix output using a read-only base table.

IIDX layouts were cross-checked against BMS2IIDX and local IIDX 33/34 data.
"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
import re
import shutil
import struct
import tempfile

from . import bms, musicdb
from .replacement_media import MediaConverter

DATABASES = {"music_data.bin", "music_omni.bin"}
VERSIONS = {32, 33, 34}
AUDIO_RATE = 44100
DIFFICULTY_OFFSET = {3: 0, 1: 1, 0: 2, 2: 3, 4: 4, 9: 5, 7: 6, 6: 7, 8: 8, 10: 9}
BUILT_IN_DB = Path(__file__).resolve().parent.parent / "bms-reference/data/info/0/music_data.bin"


@dataclass(frozen=True)
class Target:
    path: Path
    root: Path
    install: Path
    raw: bytes
    rows: bytes
    version: int
    indices: int
    start: int
    stride: int


def inspect_target(path):
    if not path:
        if not BUILT_IN_DB.is_file():
            raise ValueError("内置曲库不可用，请选择参考曲库")
        path = BUILT_IN_DB
    path = Path(path).resolve()
    info = path.parent.parent if path.parent.name in {"0", "1"} else path.parent
    root = info.parent
    is_game = root.name.casefold() == "data"
    is_overlay = root.parent.name.casefold() == "data_mods" and path.name.casefold() == "music_omni.bin"
    if path.name.casefold() not in DATABASES or info.name.casefold() != "info" or not (is_game or is_overlay):
        raise ValueError("请选择游戏或 Omnimix 目录内的曲库文件")
    if not path.is_file() or path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("目标曲库文件无效")
    raw = path.read_bytes()
    data = raw if raw.startswith(b"IIDX") else musicdb.xor_header(raw)
    rows, version, indices, start, stride = musicdb.database_layout(data)
    if version not in VERSIONS or stride != 2040:
        raise ValueError("BMS 导入目前支持 IIDX 32 至 34 代曲库")
    install = root.parent if is_game else root.parent.parent
    return Target(path, root, install, raw, rows, version, indices, start, stride)


def existing_ids(target):
    return {struct.unpack_from("<I", target.rows, at + musicdb.id_offset(target.stride, target.version))[0]
            for at in range(target.start, len(target.rows), target.stride)}


def installation_roots(target):
    yield from dict.fromkeys((target.root, target.install / "data", target.install / "data_mods" / "omnimix"))


def occupied_ids(target):
    occupied = existing_ids(target)
    for root in installation_roots(target):
        for folder in (root / "info", root / "info" / "0", root / "info" / "1"):
            for name in DATABASES:
                candidate = folder / name
                if candidate != target.path and candidate.is_file():
                    try:
                        occupied.update(existing_ids(inspect_target(candidate)))
                    except ValueError:
                        pass
        for name in ("sound", "graphic", "movie"):
            directory = root / name
            if directory.is_dir():
                for entry in directory.iterdir():
                    match = re.fullmatch(r"(\d{5})(?:_pre)?(?:\.[^.]+)?", entry.name, re.I)
                    if match:
                        occupied.add(int(match[1]))
    return occupied


def song_exists(target, mid):
    stem = f"{mid:05d}"
    return any(path.exists() or path.is_symlink() for root in installation_roots(target)
               for directory in ("sound", "movie", "graphic")
               for path in (root / directory / stem, *(root / directory).glob(stem + ".*")))


def folder_charts(folder):
    # Some extractors add a wrapper directory. Never combine sibling song packs.
    directory = Path(folder)
    for depth in range(2):
        try:
            entries = [p for p in directory.iterdir() if not p.name.startswith(".")
                       and p.name != "__MACOSX" and not p.is_symlink()]
            files = [p for p in entries if p.suffix.casefold() in bms.EXTENSIONS and p.is_file()]
            if files:
                return sorted(files, key=lambda path: (path.name.casefold(), path.name))
            if depth:
                break
            children = [p for p in entries if p.is_dir()]
            if len(children) != 1:
                break
            directory = children[0]
        except OSError:
            break
    raise ValueError("文件夹内没有 BMS、BME 或 BML 谱面")


def chart_choices(charts, ratings):
    choices = []
    for double, slots in enumerate(bms.SLOTS):
        identified, unknown = [], []
        for chart in charts:
            if chart.double != double:
                continue
            rating = ratings.get(chart.path)
            difficulty = (rating.difficulty if rating else None) or chart.difficulty
            (identified if difficulty else unknown).append((chart, rating, difficulty))
        used = set()

        def add(chart, rating, slot, included):
            choices.append(dict(path=str(chart.path), file=chart.path.name, notes=len(chart.notes), slot=slot,
                                level=chart.level, included=included, table_level=rating.label if rating else "",
                                slots=[dict(id=i, name=bms.slot_name(i)) for i in slots]))

        for chart, rating, difficulty in identified:
            slot = slots[difficulty - 1]
            add(chart, rating, slot, slot not in used)
            used.add(slot)

        # Reserve explicitly named slots first, then order the remaining charts by rating and level.
        preference = (2, 1, 3, 0, 4) if len(unknown) == 1 else (1, 2, 3, 0, 4) if len(unknown) < 4 else range(5)
        free = iter(sorted([i for i in preference if slots[i] not in used][:len(unknown)]))
        unknown.sort(key=lambda item: (item[1].order if item[1] and item[1].order is not None else item[0].level,
                                       item[0].level, len(item[0].notes), item[0].path.name.casefold()))
        for chart, rating, _ in unknown:
            index = next(free, None)
            add(chart, rating, slots[2 if index is None else index], index is not None)
    order = {slot: index for index, slot in enumerate(bms.SLOTS[0] + bms.SLOTS[1])}
    return sorted(choices, key=lambda item: (order[item["slot"]], not item["included"], item["file"].casefold()))


def list_import(charts, database, *, folder=None, table_url=None, output=None):
    target = inspect_target(database)
    warnings = []
    parsed, metadata = _load_song(folder_charts(folder) if folder else charts, for_export=False,
                                  warnings=warnings if folder else None)
    matched = {}
    if table_url:
        from .bms_table import ratings
        matched = ratings(table_url, [chart.path for chart in parsed])
    occupied = occupied_ids(target)
    if output and Path(output).is_dir():
        for entry in Path(output).iterdir():
            if match := re.fullmatch(r"BMS_(\d{5})", entry.name, re.I):
                occupied.add(int(match[1]))
    default_id = next((mid for mid in range(99999, 0, -1)
                       if mid not in occupied and not song_exists(target, mid)), None)
    return dict(version=target.version, default_id=default_id, occupied=sorted(occupied),
                title=metadata.title, artist=metadata.artist, warnings=warnings,
                table_matches=len(matched) if table_url else None, charts=chart_choices(parsed, matched))


def _metadata(charts):
    """Keep alternate chart credits out of the song title and artist."""
    first = charts[0]
    artists = [re.split(r"(?:\s*[/／]\s*|\s+)(?:re)?obj\s*[:;：；]", c.artist, maxsplit=1, flags=re.I)[0].strip()
               or c.artist.strip() for c in charts]
    if len({a.casefold() for a in artists}) > 1:
        raise ValueError("请选择同一首歌曲的 BMS 谱面")
    names = [bms.song_title(c.title) for c in charts]
    if len({n.casefold() for n in names}) > 1:
        # Custom titles such as "[DP quell]" and "[Afother] [EX HARD]"
        # are only comparable within a single pack sharing the same sound bank.
        if not first.wav_table or any(c.path.parent != first.path.parent or c.wav_table != first.wav_table
                                      or c.initial_bpm != first.initial_bpm for c in charts[1:]):
            raise ValueError("请选择同一首歌曲的 BMS 谱面")
        names = [re.sub(r"(?:\s*[\[［][^\[\]［］]+[\]］])+$", "", n).strip() or n for n in names]
        if len({n.casefold() for n in names}) > 1:
            raise ValueError("请选择同一首歌曲的 BMS 谱面")
    return replace(first, title=names[0], artist=artists[0])


def _load_song(charts, *, for_export=True, warnings=None):
    paths = list(dict.fromkeys(Path(path).resolve() for path in charts))
    if not paths or (for_export and len(paths) > 10):
        raise ValueError("请选择同一首歌曲的一至十张 BMS 谱面")
    parsed, indexes = [], {}
    for path in paths:
        try:
            parsed.append(bms.load(path, indexes=indexes))
        except (OSError, ValueError) as exc:
            if for_export or warnings is None:
                raise
            reason = str(exc) if isinstance(exc, ValueError) else "无法读取谱面文件"
            warnings.append(f"已跳过谱面 {path.name}：{reason}")
    if not parsed:
        raise ValueError(warnings[0])
    return parsed, _metadata(parsed)


def load_charts(charts, *, for_export=True, warnings=None):
    return _load_song(charts, for_export=for_export, warnings=warnings)[0]


def write_text(record, offset, width, value, encoding):
    step = 2 if encoding == "utf-16le" else 1
    end = 0
    for char in value.split("\0", 1)[0]:
        encoded = char.encode(encoding, "replace")
        if end + len(encoded) > width - step:
            break
        record[offset + end:offset + end + len(encoded)] = encoded
        end += len(encoded)


def new_database(target, mid, slots, levels, metadata):
    data = bytearray(target.rows)
    count = struct.unpack_from("<H", data, 8)[0]
    if count == 65535 or not 1 <= mid <= 99999 or mid in existing_ids(target):
        raise ValueError("歌曲编号不可用")
    if mid >= target.indices:
        size = (mid // 1000 + 1) * 1000
        data[target.start:target.start] = b"\xff" * ((size - target.indices) * 4)
        struct.pack_into("<I", data, 12, size)
    record = bytearray(target.stride)
    write_text(record, 0, 256, metadata.title, "utf-16le")
    write_text(record, 256, 64, metadata.title, "cp932")
    write_text(record, 320, 128, metadata.genre, "utf-16le")
    write_text(record, 448, 256, metadata.artist, "utf-16le")
    write_text(record, 704, 256, metadata.subtitle, "utf-16le")
    if metadata.subtitle:
        struct.pack_into("<I", record, 980, 2)
    font = 0 if (metadata.title + metadata.subtitle).isascii() else 2
    struct.pack_into("<IH", record, 984, font, target.version)
    struct.pack_into("<H", record, 1000, 1)  # Split difficulty selection.
    for slot in slots:
        record[1004 + DIFFICULTY_OFFSET[slot]] = levels[slot]
    at = musicdb.id_offset(target.stride, target.version)
    struct.pack_into("<II", record, at, mid, 100)
    record[at+8:at+18] = b"0000000000"
    write_text(record, at + 20, 32, f"{mid:05d}", "ascii")
    struct.pack_into("<H", data, 8, count + 1)
    struct.pack_into("<I", data, 16 + mid * 4, count)
    data.extend(record)
    checked = musicdb.table_entry(str(target.path), mid, *musicdb.database_layout(data))
    if checked is None:
        raise ValueError("BMS 曲库条目校验失败")
    return bytes(data) if target.raw.startswith(b"IIDX") else musicdb.xor_header(data)


def encode_key(converter, index, path):
    if path is bms.SILENT_KEY:
        path = converter.folder / bms.SILENT_KEY.name
        path.write_bytes(bms.SILENT_KEY.load())
    output = converter.folder / f"key-{index:05d}.wav"
    converter.run(["-v", "error", "-i", str(path), "-map", "0:a:0", "-vn", "-sn", "-dn", "-threads", "1",
                   "-ar", str(AUDIO_RATE), "-ac", "2", "-c:a", "adpcm_ms", "-block_size", "256", "-n", str(output)])
    raw = output.read_bytes()
    if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
        raise ValueError("BMS 键音编码校验失败")
    chunks, pos = {}, 12
    while pos + 8 <= len(raw):
        tag, size = struct.unpack_from("<4sI", raw, pos)
        end = pos + 8 + size + (size & 1)
        if end > len(raw):
            raise ValueError("BMS 键音编码校验失败")
        if tag in (b"fmt ", b"fact", b"data"):
            chunks[tag] = raw[pos:end]
        pos = end
    if any(key not in chunks or len(chunks[key]) <= 8 for key in (b"fmt ", b"fact", b"data")):
        raise ValueError("BMS 键音编码校验失败")
    samples = struct.unpack_from("<I", chunks[b"fact"], 8)[0]
    normalized = b"WAVE" + chunks[b"fmt "] + chunks[b"fact"] + chunks[b"data"]
    output.write_bytes(b"RIFF" + struct.pack("<I", len(normalized)) + normalized)
    return output, round(samples * 1000 / AUDIO_RATE)


def write_2dx(output, entries, mid):
    count = len(entries)
    header = bytearray(0x48 + count * 4)
    header[:5] = f"{mid:05d}".encode("ascii")
    struct.pack_into("<II", header, 0x10, len(header), count)
    cursor = len(header)
    sizes = [path.stat().st_size for path in entries]
    for i, size in enumerate(sizes):
        if cursor + 24 + size > 0xffffffff:
            raise ValueError("BMS 音频包超出 2DX 格式范围")
        struct.pack_into("<I", header, 0x48 + i*4, cursor)
        cursor += 24 + size
    with output.open("xb") as bank:
        bank.write(header)
        for path, size in zip(entries, sizes):
            bank.write(struct.pack("<4sIIHHHHI", b"2DX9", 24, size, 0x3231, 0xffff, 64, 1, 0))
            with path.open("rb") as sound:
                shutil.copyfileobj(sound, bank, 1024 * 1024)


def export_pack(rows, database, song_id, output, cache, *, include_bga=True):
    target = inspect_target(database)
    if not 1 <= song_id <= 99999 or song_id in occupied_ids(target) or song_exists(target, song_id):
        raise ValueError("歌曲编号已存在或超出 1–99999")
    parsed, metadata = _load_song(item["path"] for item in rows)
    by_path = {chart.path: chart for chart in parsed}
    slots, levels = {}, {}
    for item in rows:
        chart = by_path[Path(item["path"]).resolve()]
        slot, level = int(item["slot"]), int(item["level"])
        if slot not in bms.SLOTS[chart.double] or slot in slots or not 1 <= level <= 12:
            raise ValueError("难度槽重复、游玩模式不匹配或等级不在 1–12")
        slots[slot], levels[slot] = chart, level
    folder = Path(output).resolve()
    inside_game = any((parent / "data" / "info" / branch / "music_data.bin").is_file()
                      for parent in (folder, *folder.parents) for branch in ("0", "1", "."))
    if not folder.is_dir() or folder.is_relative_to(target.install) or inside_game:
        raise ValueError("请选择游戏目录之外的输出文件夹")
    stem = f"{song_id:05d}"
    destination = folder / ("BMS_" + stem)
    if destination.exists() or destination.is_symlink():
        raise ValueError("输出文件夹已存在，请选择不同的歌曲编号或输出目录")
    warnings = []
    if any(chart.stops for chart in parsed):
        warnings.append("BMS 停顿以低 BPM 近似，保留音符时间")
    with tempfile.TemporaryDirectory(prefix="bms-", dir=cache) as temporary:
        work = Path(temporary)
        converter = MediaConverter(work)
        staged = work / "data_mods" / "omnimix"
        sound = staged / "sound" / stem
        sound.mkdir(parents=True)
        # Preserve distinct sample paths and share the bank across every difficulty.
        inputs = list(dict.fromkeys(path for chart in parsed
                                   for path in [*(note.sample for note in chart.notes), *(p for _, p in chart.background)]))
        if len(inputs) > 32767:
            raise ValueError("BMS 键音数量超出 2DX 格式范围")
        indices = {path: i for i, path in enumerate(inputs, 1)}
        with ThreadPoolExecutor(max_workers=min(4, len(inputs))) as executor:
            jobs = [executor.submit(encode_key, converter, i, path) for path, i in indices.items()]
            converted = [job.result() for job in jobs]
        bank = sound / f"{stem}.2dx"
        write_2dx(bank, [file for file, _ in converted], song_id)
        chart = sound / f"{stem}.1"
        chart.write_bytes(bms.write_1(slots, indices, dict(zip(inputs, (n for _, n in converted)))))
        branch = target.path.parent.name if target.path.parent.name in {"0", "1"} else "0"
        table = staged / "info" / branch / "music_omni.bin"
        table.parent.mkdir(parents=True)
        table.write_bytes(new_database(target, song_id, slots, levels, metadata))
        videos = {chart.video for chart in parsed if chart.has_bga}
        if include_bga and len(videos) == 1 and None not in videos:
            movie = staged / "movie" / f"{stem}.mp4"
            movie.parent.mkdir()
            converter.run(["-v", "error", "-i", str(videos.pop()), "-map", "0:v:0", "-an", "-sn", "-dn",
                           "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                           "-movflags", "+faststart", "-n", str(movie)])
        elif videos:
            warnings.append("本次未导出 BGA，谱面和键音已保留")
        if target.path.read_bytes() != target.raw:
            raise ValueError("目标曲库已更新，请重新准备 BMS 导入")
        relative = sorted(file.relative_to(work) for file in staged.rglob("*") if file.is_file())
        with tempfile.TemporaryDirectory(prefix=".bms-export-", dir=folder) as publish:
            ready = Path(publish) / "data_mods"
            shutil.copytree(work / "data_mods", ready)
            try:
                destination.mkdir()
            except FileExistsError:
                raise ValueError("输出文件夹已存在，请选择不同的歌曲编号或输出目录") from None
            try:
                ready.rename(destination / "data_mods")
            except BaseException:
                destination.rmdir()
                raise
    return dict(title=metadata.title, artist=metadata.artist, song_id=song_id, folder=str(destination),
                files=[str(destination / path) for path in relative], warnings=warnings)
