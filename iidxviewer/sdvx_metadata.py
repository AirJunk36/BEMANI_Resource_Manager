"""SOUND VOLTEX song labels shared by the package title and resource search."""
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from unicodedata import normalize
from xml.etree import ElementTree


# Display names for the paired icon and name resources. The two sets number
# their portraits independently. Unrecognised IDs keep their file number.
_CREW = (
    '', 'Grace V', 'Rasis V', 'Kureha V', 'Reimu V', 'Right V', 'Grace · Yukata',
    'Nia & Noa V', 'Nana V', 'Left V', 'Natsuhi 2', 'Cocona 2', 'Kureha · 666',
    'Konoha V', 'Rasis VI', 'Grace VI', 'Grace · April', 'Tsumabuki VI',
    'Nia & Noa · Summer', 'Kawoashi · Halloween', 'Tanaka Hime', 'Suzuki Hina',
    'Hiyuki · Santa', 'Rasis & Mion · XHRONOXAPSULΞ', 'Grace · MixxioN', 'Ortlinde',
    'Aqua', 'Rasis · Energy', 'Kureha VI', 'Grace · SuddeИDeath', 'Maxima · VM',
    'Tsumabuki', 'Rem', 'Emilia', 'Haruka', 'Kanade', 'Shirakami Fubuki',
    'Natsuhi 3', 'Cocona 3', 'Ortlinde · Akasha 1', 'Ortlinde · Akasha 2',
    'Nekomata Okayu', 'Rasis · Hexathlon', 'Right · Hexathlon', 'Left · Hexathlon',
    'Grace · Mini', 'Tsunomaki Watame', 'Nia & Noa · BPL 1', 'Nia & Noa · BPL 2',
    'Megumin', 'Darkness', 'Houshou Marine', 'Cat', 'Meu', 'Usada Pekora',
    'Right · Mini', 'Left · Mini', 'Kurumi Noah', 'Rasis · Maso',
    'Ichika A', 'Ichika B', 'Ichika C', 'Kaga Sumire', 'Grace · Yumebuki A',
    'Grace · Yumebuki B', 'Grace · Yumebuki C', 'Grace · Yumebuki D',
    'Asumi Sena', 'Rio · GITADORA', 'Grace VII', 'Rasis VII', 'Hatsune Miku',
    'Grace · BPL S5', 'Rasis · BPL S5', 'Konoha · KISKIL-LILLA A', 'Konoha · KISKIL-LILLA B',
    'Shiranui Flare', 'Refrig', 'Kanade', 'Tsubaki', 'Gangara', 'Loire', 'Shion',
    'Harlequin', 'Hiryubi', 'Kisa', 'Noisia', 'Grim Aloe A', 'Grim Aloe B',
    'Pilica · Saihate A', 'Pilica · Saihate B', 'Pilica · Mini',
)
_CREW_O = (
    '', 'Rasis', 'Rasis · Battle', 'Rasis · Shinka', 'Rasis · Yukata', 'Rasis IV',
    'Rasis · Change', 'Rasis · Summer', 'Rasis & Grace', 'Rasis & Grace · KAC',
    'Rasis · Inaba', 'Rasis · Figure', 'Grace', 'Grace · Santa', 'Right', 'Left',
    'Left · Bag', 'Nia & Noa', 'Nia & Noa · Santa', 'Nia & Noa · KAC', 'Maxima',
    'Maxima · Stone', 'Kureha', 'Kureha · Yukata', 'Kureha · Miko', 'Konoha',
    'Konoha · Yukata', 'Hiyuki', 'Hiyuki 37', 'Ortlinde · Yukata', 'Ortlinde · Summer',
    'Kanade', 'Kanade · Halloween', 'Soul', 'Nana', 'Tama', 'Mitsuru', 'Marisa',
    'Reimu', 'Marika', 'Sakiko', 'Ibuki', 'Rin', 'Meu', 'Cocona', 'Natsuhi', 'Rasis · Noize',
)


def crew_title(key):
    other, number = divmod(key, 10000)
    names = _CREW_O if other else _CREW
    tag = f'O {number:04}' if other else f'{number:04}'
    return f'{names[number]}  ·  {tag}' if 0 < number < len(names) else tag


# Catalog labels for installations that ship the name on the item card
# rather than in custom_nemsys.xml. No artwork or player data is bundled.
_DECK_TITLES = (
    "NEMSYS VIVID MODEL TYPE EXCEED",
    "NEMSYS VIVID MODEL TYPE DECAL",
    "NEMSYS VIVID MODEL TYPE GOLD",
    "NEMSYS VIVID MODEL TYPE RIGHT",
    "NEMSYS VIVID MODEL TYPE LEFT",
    "NEMSYS VIVID MODEL TYPE ORIGINAL",
    "NEMSYS VIVID MODEL TYPE LIVE A",
    "NEMSYS VIVID MODEL TYPE LIVE B",
    "NEMSYS BOOTH MODEL",
    "NEMSYS INFINITE MODEL",
    "NEMSYS GRAVITY MODEL",
    "NEMSYS HEAVENLY MODEL",
    "NEMSYS HEAVENLY MODEL TYPE DECAL",
    "NEMSYS HEAVENLY MODEL TYPE HE4VEN～天国へようこそ～",
    "NEMSYS HEAVENLY MODEL TYPE iLLness LiLin",
    "NEMSYS VIVID MODEL TYPE HALLOWEEN",
    "GRAVITY MODEL TYPE GRAVITY WARS 1st season",
    "GRAVITY MODEL TYPE GRAVITY WARS 2nd season",
    "VIVID MODEL TYPE HIYUKI CHAN X'mas",
    "INFINITE MODEL TYPE KONOHA",
    "INFINITE MODEL TYPE KAC 2013 Emperor&Empress",
    "NEMSYS BOOTH MODEL TYPE COOL",
    "NEMSYS BOOTH MODEL TYPE CUTE",
    "NEMSYS INFINITE MODEL TYPE ORIGINAL",
    "NEMSYS GRAVITY MODEL TYPE ORIGINAL",
    "NEMSYS HEAVENLY MODEL TYPE ORIGINAL",
    "NEMSYS「ここなつ（ミライプリズム）」",
    "NEMSYS「ここなつ（制服ver）」",
    "NEMSYS「ここなつ2.0（私服ver）」",
    "NEMSYS「ここなつ2.0（ハルトキドキメランコリック）」",
    "NEMSYS「ここなつ2.0（ホンニネガイヲ）」",
    "NEMSYS VIVID MODEL TYPE ORTLINDE",
    "NEMSYS VIVID MODEL TYPE ENERGY",
    "NEMSYS HEAVENLY MODEL TYPE ボルテ軒",
    "NEMSYS HEAVENLY MODEL TYPE Cafe VOLTE",
    "NEMSYS APINA VRAMeS",
    "NEMSYS GiGO",
    "NEMSYS GAME PANIC",
    "NEMSYS SILK HAT",
    "NEMSYS SUPERNOVA Tohoku",
    "NEMSYS TAITO STATION Tradz",
    "NEMSYS ROUND1",
    "NEMSYS レジャーランド",
    "VIVID MODEL TYPE HARUKA",
    "NEMSYS BEMANI PRO LEAGUE -SEASON2-",
    "NEMSYS BEMANI PRO LEAGUE -SEASON 3-",
    "NEMSYS VIVID MODEL TYPE 博麗霊夢",
    "NEMSYS VIVID MODEL TYPE NABLA",
    "NEMSYS BEMANI PRO LEAGUE -SEASON 5-",
    "NEMSYS VIVID MODEL TYPE TSUMABUKI Bros.",
    "NEMSYS VIVID MODEL TYPE KANADE",
    "NEMSYS VIVID MODEL TYPE TSUBAKI",
    "NEMSYS VIVID MODEL TYPE Ld.GANGARA",
    "NEMSYS VIVID MODEL TYPE LOIRE",
    "NEMSYS VIVID MODEL TYPE Prof.SHION",
    "NEMSYS VIVID MODEL TYPE HAELEQUIN",
    "NEMSYS VIVID MODEL TYPE REN",
    "NEMSYS VIVID MODEL TYPE KISA",
    "NEMSYS VIVID MODEL TYPE NOISY.A",
    "NEMSYS「THE VOLTENIZER 2026」",
)


def deck_title(name):
    if name == 'nemsys_aprilfool':
        return 'NEMSYS · April Fools'
    number = name.removeprefix('nemsys_')
    if number != name and len(number)==4 and number.isdecimal() and int(number)<len(_DECK_TITLES):
        return _DECK_TITLES[int(number)]
    return name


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
