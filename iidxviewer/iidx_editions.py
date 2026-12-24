"""Select local IIDX play screens without consulting neighbouring games."""
from pathlib import Path
import re

from .musicdb import data_root


_TITLES = {
    12: 'HAPPY SKY', 13: 'DistorteD', 14: 'GOLD', 15: 'DJ TROOPERS',
    16: 'EMPRESS', 17: 'SIRIUS', 18: 'Resort Anthem', 19: 'Lincle',
    20: 'tricoro', 21: 'SPADA', 22: 'PENDUAL', 23: 'copula', 24: 'SINOBUZ',
    25: 'CANNON BALLERS', 26: 'Rootage', 27: 'HEROIC VERSE', 28: 'BISTROVER',
    29: 'CastHour', 30: 'RESIDENT', 31: 'EPOLIS', 32: 'Pinky Crush', 33: 'Sparkle Shower',
}


def _owner(root):
    # The directory containing the game, not the song's debut version.
    folder = root.parent
    while folder.name.lower() in ('contents', 'modules'):
        folder = folder.parent
    match = re.match(r'^(?:(?:beatmania[ _-]*)?iidx[ _-]*)?(\d{2})(?!\d)', folder.name, re.I)
    if match:
        return int(match[1])
    title = re.sub('[^a-z0-9]', '', folder.name.lower())
    return next((v for v,s in _TITLES.items() if title == s.lower().replace(' ','')), 0)


def _file(path):
    return path if not path.is_symlink() and path.is_file() else None


def _catalog(root, slot):
    info = root/'info'
    if info.is_symlink() or (info/slot).is_symlink():
        return 0
    path = _file(info/slot/'music_data.bin')
    if path:
        try:
            with path.open('rb') as f:
                head = f.read(8)
        except OSError:
            return 0
        if len(head) == 8 and head[:4] == b'IIDX':
            version = int.from_bytes(head[4:], 'little')
            if 20 <= version < 80 and (not slot or version % 2 == int(slot)):
                return version
    return 0


def _legacy(directory, name):
    folder = directory/name
    if not folder.is_symlink():
        return _file(folder/'system.idx')
    return None


def _row(slot, version, directory, gameparts, frame):
    title = _TITLES.get(version)
    label = f'IIDX {version}' if version else f'IIDX · {slot}'
    if title:
        label += ' · ' + title
    return dict(slot=slot, version=version, label=label, directory=directory,
                gameparts=gameparts, frame=frame)


def detect(audio: Path):
    """Return the default first. A slot number alone never identifies a release."""
    try:
        root = data_root(audio)
        if not root:
            return []
        rel = Path(audio).resolve().relative_to(root)
    except (OSError, RuntimeError, ValueError):
        return []
    if not rel.parts or rel.parts[0].lower() not in ('sound', 'sd_data', 'sound_data', 'audio'):
        return []
    # Omnimix and similar overlays may not contain their own system art.
    if root.parent.name.lower() == 'data_mods':
        root = root.parent.parent/'data'
        if root.is_symlink():
            return []
    owner = _owner(root)
    for name in ('graphic','ifs'):
        art = root/name
        if art.is_symlink() or not art.is_dir():
            continue
        rows = []
        for slot in ('0','1'):
            folder = art/slot
            if folder.is_symlink() or not (parts := _file(folder/'gameparts.ifs')):
                continue
            # In particular, a 33 installation may have either 32 or 34 in 0.
            version = _catalog(root,slot)
            if not version and owner >= 25 and owner % 2 == int(slot):
                version = owner
            frame = _file(art/f'gmframe{version:02}.ifs') if version else None
            rows.append(_row(slot,version,folder,parts,frame))
        if rows:
            return sorted(rows,key=lambda row:(bool(owner) and row['version']==owner,
                                               row['version']),reverse=True)
        if parts := _file(art/'gameparts.ifs'):
            version = _catalog(root,'') or owner
            return [_row(name,version,art,parts,_file(art/'gmframe0.ifs'))]
    for name in ('graphic','graph_data','graph'):
        folder = root/name
        if folder.is_symlink():
            continue
        if name != 'graphic':
            folder /= 'sys'
        if folder.is_symlink():
            continue
        if parts := _file(folder/'gameparts.bin'):
            return [_row(folder.name,owner,folder,parts,_file(folder/'gmframe0.bin'))]
        if parts := _legacy(folder,'gameparts'):
            return [_row(folder.name,owner,folder,parts,_legacy(folder,'gmframe0'))]
    return []
