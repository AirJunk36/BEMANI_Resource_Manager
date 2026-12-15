"""SOUND VOLTEX song labels shared by the package title and resource search."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from unicodedata import normalize
from xml.etree import ElementTree


@dataclass(frozen=True)
class Song:
    title: str
    artist: str
    slug: str
    search: str
    background: str = ''

    @property
    def labels(self):
        return dict(song_title=self.title,song_artist=self.artist)


@lru_cache(maxsize=8)
def read_database(path, size, stamp):
    raw = path.read_bytes()
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('cp932',errors='replace')
    entries = {}
    for item in ElementTree.fromstring(text).findall('music'):
        ident = item.get('id','')
        if not ident.isdecimal():
            continue
        fields = [item.findtext(f'info/{key}','').strip() for key in
                  ('title_name','artist_name','ascii','title_yomigana','artist_yomigana')]
        terms = dict.fromkeys(term for value in fields if value
                              for term in (value,normalize('NFKC',value)))
        background = item.findtext('info/bg_name') or item.findtext('info/bg_no', '')
        entries[int(ident)] = Song(*fields[:3], ' '.join(terms), background.strip())
    return entries


def match(stem, databases):
    number, _, slug = stem.casefold().partition('_')
    if len(number) not in (4,5,6) or not number.isascii() or not number.isdecimal():
        return None
    first = None
    for database in databases:
        if song := database.get(int(number)):
            first = first or song
            alias = song.slug.casefold()
            if alias and (slug == alias or slug.startswith(alias + '_')):
                return song
    return first


class Catalog:
    """Locate a song once per asset directory without opening its media."""
    def __init__(self):
        self.directories = {}
        self.roots = {}

    def databases(self, root):
        if root not in self.roots:
            paths = [root/'others'/name for name in ('music_db.merged.xml','music_db.xml')]
            if root.parent.name.casefold() == 'data_mods':
                paths.append(root.parent.parent/'data/others/music_db.xml')
            tables = []
            for path in paths:
                try:
                    stat = path.stat()
                    tables.append(read_database(path,stat.st_size,stat.st_mtime_ns))
                except (OSError, ElementTree.ParseError, ValueError):
                    continue
            self.roots[root] = tables
        return self.roots[root]

    def song(self, path):
        directory = path.parent
        if directory not in self.directories:
            music = next((parent for parent in path.parents if parent.name.casefold() == 'music'),None)
            song, flat = None,[]
            if music is not None and (tables := self.databases(music.parent)):
                parts = directory.relative_to(music).parts
                if parts:
                    song = match(parts[0],tables)
                else:
                    flat = tables
            self.directories[directory] = song,flat
        song, flat = self.directories[directory]
        return song or match(path.stem,flat)


def labels(path, allow_external=False):
    catalog = Catalog()
    song = catalog.song(Path(path))
    if song is None and allow_external:
        for parent in list(Path(path).parents)[:5]:
            song = match(Path(path).stem,catalog.databases(parent))
            if song is not None:
                break
    return song.labels if song else None
