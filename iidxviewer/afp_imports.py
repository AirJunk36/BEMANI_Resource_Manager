"""Resolve AP2 movie and texture references against the original game version."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import md5
from heapq import heappush, heappop
from itertools import chain
import os
from pathlib import Path, PurePosixPath
import re
from weakref import ref

from ifstools.handlers.node import Node
from kbinxml.bytebuffer import ByteBuffer
from kbinxml.sixbit import pack_sixbit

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


@dataclass(frozen=True)
class ExternalAssets:
    mode: str = "auto"
    paths: tuple = ()

    def info(self):
        return dict(mode=self.mode, paths=[str(path) for path in self.paths])


def label(name):
    name = PurePosixPath(name.replace("\\", "/")).name.casefold()
    path = PurePosixPath(name)
    return path.stem if path.suffix in ARCHIVES | {".afp", ".swf", ".png"} else name


def packed_tag(name):
    data = ByteBuffer()
    pack_sixbit(Node.sanitize_name(name), data)
    return bytes(data.data)


def texture_tags(filename):
    # IFS uses either escaped filenames or MD5(sprite name) for texture entries.
    match = re.fullmatch(r"tex/([a-zA-Z0-9_]{1,80})\.png", filename)
    if not match or match[1].startswith("_canvas_"):
        return ()
    return packed_tag(filename[4:]), packed_tag(md5(match[1].encode()).hexdigest())


def texture_manifest(path):
    """Quick negative check only. Unknown formats and linked IFS use the full reader."""
    try:
        with path.open("rb") as stream:
            header = stream.read(20)
            if len(header) != 20 or header[:4] != b"\x6c\xad\x8f\x89":
                return None
            start = 36 if header[5] & 2 else 20
            length = int.from_bytes(header[16:20], "big") - start
            if not 0 < length <= 256 * 1024:
                return None
            stream.seek(start)
            data = stream.read(length)
            if len(data) == length and data.startswith(b"\xa0\x42") and packed_tag("_super_") not in data:
                return data
    except OSError:
        pass
    return None


def host_import(source, symbol):
    library = label(source)
    return library in {"aeplib", "aplib", "asdlib"} and symbol.casefold() in {
        library, "__packages." + library,
    }


class AfpResolver:
    def __init__(self, package, movies, origin, cancelled, external=None):
        self.primary = ref(package)
        self.origin = Path(origin).resolve()
        self.root = next((parent for parent in self.origin.parents if VERSION.match(parent.name)),
                         next((parent for parent in self.origin.parents if parent.name.casefold() == "data"),
                              self.origin.parent))
        self.cancelled = cancelled
        self.settings = self.selection(external)
        self.local_movies = movies
        self.archives = {}
        self.manifests = {}
        self.movies = {(id(package), "afp/" + movie.name): movie for movie in movies}
        self.linked = set()
        self.prepared = {}
        self.byte_orders = {}
        self.geometry = {}
        self.geometry_bytes = 0
        self.decoder = None
        self.warming = deque()
        self.companions = {}
        self.files = {}
        self.index = None
        self.choices = None

    def selection(self, external=None):
        if isinstance(external, ExternalAssets):
            return external
        external = external or {}
        mode = external.get("mode", "auto")
        if mode not in {"auto", "manual", "off"}:
            raise ValueError("外部素材模式无效")
        if mode != "manual":
            return ExternalAssets(mode)
        paths = tuple(dict.fromkeys(Path(path).resolve() for path in external.get("paths", ())))
        if not paths:
            raise ValueError("请选择外部素材")
        if any(path == self.origin or not path.is_relative_to(self.root) or path.suffix.casefold() not in ARCHIVES
               for path in paths):
            raise ValueError("请选择列表中的外部素材")
        return ExternalAssets(mode, paths)

    def configure(self, settings):
        self.stop_prefetch()
        self.settings = settings
        self.linked.clear()
        self.prepared.clear()
        self.files.clear()
        self.manifests.clear()
        for movie in self.movies.values():
            if movie is not None:
                movie.links.clear()
                movie.warnings.difference_update(tuple(w for w in movie.warnings if w.startswith("缺少外部素材：")))
        for movie in self.local_movies:
            self.link(movie)

    def close(self):
        self.stop_prefetch()
        for archive in self.archives.values():
            if archive is not None:
                archive.close()
        self.archives.clear()
        self.movies.clear()
        self.local_movies.clear()
        self.files.clear()
        self.manifests.clear()
        self.companions.clear()
        self.prepared.clear()
        self.geometry.clear()
        self.byte_orders.clear()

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
        paths = self.settings.paths
        if self.settings.mode == "auto":
            paths = self.archive_paths(package, name, SHARED, scan=True)
        for path in paths:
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

    def companion_paths(self, owner):
        key = id(owner)
        if key not in self.companions:
            stem = (self.origin if owner is self.primary() else owner.path).stem.casefold()
            base, _, suffix = stem.rpartition("_")
            if suffix not in LANGUAGE_SUFFIXES:
                base = stem
            family = tuple(name for name in (base, *(f"{base}_{language}" for language in LANGUAGE_SUFFIXES))
                           if name != stem)
            self.companions[key] = tuple(self.archive_paths(owner, "", (*family, *SHARED)))
        return self.companions[key]

    def search_file(self, owner, filename):
        primary = self.primary()
        if primary is not None and owner is not primary and filename in primary.files:
            return primary, primary.files[filename]
        paths = self.settings.paths
        if self.settings.mode == "auto":
            paths = chain(self.companion_paths(owner), self.archive_paths(owner, label(filename)))
        tags = texture_tags(filename) if self.settings.mode == "auto" else ()
        for path in paths:
            if tags and path not in self.archives:
                if path not in self.manifests and len(self.manifests) < 32:
                    self.manifests[path] = texture_manifest(path)
                manifest = self.manifests.get(path)
                if manifest is not None and not any(tag in manifest for tag in tags):
                    continue
            archive = self.archive(path)
            if archive is not None and filename in archive.files:
                return archive, archive.files[filename]
        return None

    def candidates(self):
        """List only same-version packs that supply a reference in the opened resource."""
        if self.choices is not None:
            return self.choices
        primary = self.primary()
        definitions = {(kind, name) for movie in self.local_movies for kind, name in movie.definitions.values()
                       if kind in {"image", "shape"}}
        filenames = set()
        magic = primary.files.get("magic")
        endian = ">" if magic and magic.read() == b"NGPF" else "<"
        for kind, name in definitions:
            if kind == "image":
                filenames.add("tex/" + name.removesuffix(".png") + ".png")
                continue
            filename = "geo/" + name
            if filename not in primary.files:
                filenames.add(filename)
                continue
            try:
                filenames.update("tex/" + texture.removesuffix(".png") + ".png"
                                 for texture in read_shape(primary.files[filename].read(), endian, names_only=True))
            except (ValueError, OSError):
                continue
        filenames.difference_update(primary.files)
        imports = {(label(source), symbol) for movie in self.local_movies for source, symbol in movie.imports.values()
                   if label(source) and not host_import(source, symbol)}
        imports = sorted((name, symbol) for name, symbol in imports if not self.export(primary, name, symbol))
        paths = dict.fromkeys(self.companion_paths(primary)) if filenames or imports else {}
        for filename in sorted(filenames):
            paths.update(dict.fromkeys(self.archive_paths(primary, label(filename))))
        for name, _ in imports:
            paths.update(dict.fromkeys(self.archive_paths(primary, name, SHARED, scan=True)))
        choices = []
        for path in paths:
            self.check()
            archive = self.archive(path)
            if archive is None:
                continue
            matches = filenames.intersection(archive.files)
            matches.update(f"{name} / {symbol}" for name, symbol in imports if self.export(archive, name, symbol))
            if matches:
                choices.append(dict(path=str(path), relative=path.relative_to(self.root).as_posix(),
                                    matches=sorted(matches)))
        self.choices = choices
        return choices

    def prepare(self, movie):
        """Cache late texture and geometry references before the first frame."""
        if id(movie) in self.prepared:
            return
        references = self.prepared[id(movie)] = {}
        primary = self.primary()
        owner = movie.asset_package(primary)
        for kind, name in movie.definitions.values():
            if kind == "image":
                source, names = owner, (name,)
            elif kind == "shape":
                match = primary.lookup_file("geo/" + name, owner)
                if match is None:
                    continue
                source, asset = match
                try:
                    names = read_shape(*self.shape_data(source, asset), names_only=True)
                except (ValueError, OSError):
                    continue
            else:
                continue
            references[kind, name] = [
                (ref(package), texture.removesuffix(".png")) for texture in names
                if (package := primary.texture_source(texture, source)) is not None]
        for reference, _ in movie.links.values():
            provider = reference()
            if provider is not None:
                self.prepare(provider)

    def shape_data(self, package, asset):
        """Reuse the small GE2D records read while resolving external references."""
        key = id(asset)
        if key in self.geometry:
            return self.geometry[key]
        if id(package) not in self.byte_orders:
            magic = package.files.get("magic")
            self.byte_orders[id(package)] = ">" if magic and magic.read() == b"NGPF" else "<"
        data = asset.read()
        value = data, self.byte_orders[id(package)]
        if self.geometry_bytes + len(data) <= 4 * 1024 * 1024:
            self.geometry_bytes += len(data)
            self.geometry[key] = value
        return value

    def texture_order(self, animation):
        # Place tags are a cheap estimate of first use, including nested clips.
        # No script execution or changes to the live display list.
        pending = [(0, 0, animation.movie, animation.timeline)]
        visited, order = set(), 0
        while pending:
            start, _, movie, timeline = heappop(pending)
            if id(timeline) in visited:
                continue
            visited.add(id(timeline))
            seen = set()
            for tick, (first, count) in enumerate(timeline.frames):
                for code, spec in timeline.tags[first:first + count]:
                    if code != 127 or (character := spec.get('character')) is None or character in seen:
                        continue
                    seen.add(character)
                    resolved = movie.definition(character)
                    if resolved is None:
                        continue
                    provider, (kind, name) = resolved
                    if kind == 'sprite':
                        order += 1
                        heappush(pending, (start + tick, order, provider, name))
                    elif kind in ('shape', 'image'):
                        for package, texture in self.prepared.get(id(provider), {}).get((kind, name), ()):
                            yield start + tick, package, texture

    def prefetch(self, animation, *companions):
        """Share one decode budget across the movie and its companion layers."""
        self.stop_prefetch()
        remaining = 128 * 1024 * 1024
        ordered = (item for anim in (animation,*companions)
                   for item in sorted(self.texture_order(anim), key=lambda item:item[0]))
        for _, reference, name in ordered:
            package = reference()
            if package is None or name in package._image_cache or name in package._pending_textures:
                continue
            asset = package.files.get(f"tex/{name}.png")
            source = asset.source if asset else None
            # Some older ifstools builds do not serialize the archive's seek/read.
            if not hasattr(getattr(source, "ifs_data", None), "_lock") or not hasattr(source, "img_size"):
                continue
            w, h = source.img_size
            size = w * h * 4
            if not 0 < size <= remaining:
                continue
            if self.decoder is None:
                self.decoder = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ifs-texture")
            package._pending_textures[name] = self.decoder.submit(asset.image)
            self.warming.append((reference,name))
            remaining -= size
            if len(self.warming) >= 384:
                break

    def next_texture(self):
        """Take one ready sprite for the next upload, without waiting on I/O."""
        while self.warming:
            reference, name = self.warming[0]
            package = reference()
            job = package._pending_textures.get(name) if package else None
            if job and not job.done():
                return None
            self.warming.popleft()
            if job and not job.cancelled() and job.exception() is None:
                return package, name
            if package:
                package._pending_textures.pop(name, None)
        return None

    def stop_prefetch(self):
        if self.decoder is not None:
            self.decoder.shutdown(wait=True, cancel_futures=True)
            self.decoder = None
        for reference, name in self.warming:
            if package := reference():
                package._pending_textures.pop(name, None)
        self.warming.clear()
