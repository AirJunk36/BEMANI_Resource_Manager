"""Resolve AP2 movie and texture references against the original game version."""
from itertools import chain
import os
from pathlib import Path, PurePosixPath
import re
from weakref import ref

from .afp import load_movie, read_shape
from .resources import Package, load_ifs_files

ARCHIVES = {".ifs", ".bin"}
LANGUAGE_SUFFIXES = ("j", "a", "k", "c", "e")
GRAPHICS = {"graphic", "graphics", "graph", "graph_data"}
SHARED = (
    "common", "common_j", "gameparts", "gameparts_j", "graph", "graph_j",
    "mdata", "dlbg", "sub_common", "sub_premium_area", "sub_premium_area_j", "qp_main2", "led",
)
VERSION = re.compile(r"^(?:\d{1,2}[_ -]|sdvx(?:[_ -]|$))", re.IGNORECASE)


def label(name):
    name = PurePosixPath(name.replace("\\", "/")).name.casefold()
    path = PurePosixPath(name)
    return path.stem if path.suffix in ARCHIVES | {".afp", ".swf", ".png"} else name


def host_import(source, symbol):
    library = label(source)
    return library in {"aeplib", "aplib", "asdlib"} and symbol.casefold() in {
        library, "__packages." + library,
    }


class AfpResolver:
    def __init__(self, package, movies, origin, cancelled):
        self.primary = ref(package)
        self.origin = Path(origin).resolve()
        self.root = next((parent for parent in self.origin.parents if VERSION.match(parent.name)),
                         next((parent for parent in self.origin.parents if parent.name.casefold() == "data"),
                              self.origin.parent))
        self.cancelled = cancelled
        self.archives = {}
        self.movies = {(id(package), "afp/" + movie.name): movie for movie in movies}
        self.linked = set()
        self.prepared = set()
        self.companions = {}
        self.files = {}
        self.index = None

    def close(self):
        for archive in self.archives.values():
            if archive is not None:
                archive.close()
        self.archives.clear()
        self.movies.clear()
        self.files.clear()
        self.companions.clear()

    def check(self):
        if self.cancelled():
            raise InterruptedError()

    def directory(self, package):
        return (self.origin if package is self.primary() else package.path).parent

    def archive_paths(self, package, name, names=(), *, scan=False):
        """Probe system graphics directories, with whole-version lookup for explicit imports."""
        folder = self.directory(package)
        directories = [folder]
        for parent in (folder, *folder.parents):
            if not parent.is_relative_to(self.root):
                break
            if parent.name.casefold() in GRAPHICS:
                directories.extend((parent, parent / "1", parent / "0"))
        names = (name, *names) if name else names
        seen = {self.origin, package.path}
        for stem in dict.fromkeys(names):
            for directory in dict.fromkeys(directories):
                for ext in (".ifs", ".bin") if stem == name else (".ifs",):
                    path = directory / (stem + ext)
                    if path in seen:
                        continue
                    seen.add(path)
                    self.check()
                    if path.is_file() and path.resolve().is_relative_to(self.root):
                        yield path.resolve()
        if self.index is None and not scan:
            return
        if self.index is None:
            index = {}
            for directory, folders, names_on_disk in os.walk(self.root):
                self.check()
                folders[:] = sorted(n for n in folders if not n.startswith(".") and
                                    (Path(directory) / n == folder or not VERSION.match(n)))
                for filename in sorted(names_on_disk):
                    stem, ext = os.path.splitext(filename.casefold())
                    if ext in ARCHIVES:
                        path = Path(directory) / filename
                        if not path.is_symlink():
                            index.setdefault(stem, []).append(path)
            self.index = index
        for stem in dict.fromkeys(names):
            for path in self.index.get(stem, ()):
                if path in seen:
                    continue
                self.check()
                yield path

    def archive(self, path):
        if path not in self.archives:
            package = Package(path)
            try:
                if path.suffix.casefold() == ".bin":
                    with path.open("rb") as reader:
                        if reader.read(4) != b"\x6c\xad\x8f\x89":
                            self.archives[path] = None
                            return None
                load_ifs_files(package, self.cancelled)
            except InterruptedError:
                package.close()
                raise
            except Exception:
                package.close()
                package = None
            self.archives[path] = package
        return self.archives[path]

    def export(self, package, name, symbol):
        exact = []
        other = []
        for filename in package.files:
            if filename.startswith("afp/") and filename.count("/") == 1 and not filename.endswith(".xml"):
                (exact if label(filename) == name else other).append(filename)
        for filenames in (exact, other if label(package.path.name) == name else ()):
            matches = []
            for filename in filenames:
                self.check()
                key = id(package), filename
                if key not in self.movies:
                    try:
                        self.movies[key] = load_movie(package, filename)
                    except Exception:
                        self.movies[key] = None
                movie = self.movies[key]
                if movie:
                    matches.extend((movie, character) for character, exported in movie.exports if exported == symbol)
            if matches:
                return matches[0] if len(matches) == 1 else None
        return None

    def provider(self, package, name, symbol):
        match = self.export(package, name, symbol)
        if match:
            return match
        primary = self.primary()
        if primary is not None and package is not primary:
            match = self.export(primary, name, symbol)
            if match:
                return match
        for path in self.archive_paths(package, name, SHARED, scan=True):
            archive = self.archive(path)
            if archive is not None:
                match = self.export(archive, name, symbol)
                if match:
                    return match
        return None

    def link(self, movie, depth=0):
        if id(movie) in self.linked or depth >= 32:
            return
        self.linked.add(id(movie))
        owner = movie.asset_package(self.primary())
        for character, (source, symbol) in movie.imports.items():
            if host_import(source, symbol):
                continue
            self.check()
            name = label(source)
            match = self.provider(owner, name, symbol) if name else None
            if match:
                provider, exported = match
                movie.links[character] = ref(provider), exported
                self.link(provider, depth + 1)
                if provider.definition(exported):
                    continue
                del movie.links[character]
            movie.warnings.add(f"缺少外部素材：{source} / {symbol}")

    def find_file(self, owner, filename):
        key = id(owner), filename
        if key not in self.files:
            self.files[key] = self.search_file(owner, filename)
        return self.files[key]

    def search_file(self, owner, filename):
        primary = self.primary()
        if primary is not None and owner is not primary and filename in primary.files:
            return primary, primary.files[filename]
        key = id(owner)
        if key not in self.companions:
            stem = (self.origin if owner is primary else owner.path).stem.casefold()
            base, _, suffix = stem.rpartition("_")
            if suffix not in LANGUAGE_SUFFIXES:
                base = stem
            family = tuple(name for name in (base, *(f"{base}_{language}" for language in LANGUAGE_SUFFIXES))
                           if name != stem)
            self.companions[key] = tuple(self.archive_paths(owner, "", (*family, *SHARED)))
        paths = self.archive_paths(owner, label(filename))
        for path in chain(self.companions[key], paths):
            archive = self.archive(path)
            if archive is not None and filename in archive.files:
                return archive, archive.files[filename]
        return None

    def prepare(self, movie):
        """Cache late texture and geometry references before the first frame."""
        if id(movie) in self.prepared:
            return
        self.prepared.add(id(movie))
        primary = self.primary()
        owner = movie.asset_package(primary)
        endians = {}
        for kind, name in movie.definitions.values():
            if kind == "image":
                primary.texture_source(name, owner)
            elif kind == "shape":
                match = primary.lookup_file("geo/" + name, owner)
                if match is None:
                    continue
                source, asset = match
                try:
                    if id(source) not in endians:
                        magic = source.files.get("magic")
                        endians[id(source)] = ">" if magic and magic.read() == b"NGPF" else "<"
                    textures = read_shape(asset.read(), endians[id(source)], names_only=True)
                except (ValueError, OSError):
                    continue
                for texture in textures:
                    primary.texture_source(texture, source)
        for reference, _ in movie.links.values():
            provider = reference()
            if provider is not None:
                self.prepare(provider)
