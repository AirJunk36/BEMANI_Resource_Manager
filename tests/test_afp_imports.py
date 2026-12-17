"""Exercise the AP2 import table and rendered ownership across real IFS containers."""
from pathlib import Path
import os
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image
from PySide6.QtGui import QGuiApplication

from iidxviewer.afp import _restore_bsi
from iidxviewer.animation_inspection import describe
from iidxviewer.gpu import GpuDevice, GpuSceneRenderer, GpuUnavailable
from iidxviewer.picking import pick
from iidxviewer.render import SceneRenderer
from iidxviewer.resources import open_package
from iidxviewer.service import ResourceService
from tests.test_replacements import make_ifs


def tag(code, payload):
    return struct.pack("<I", code << 22 | len(payload)) + payload


def placement(character, depth=1):
    return tag(127, struct.pack("<IHHHxx", 2, depth, 0, character))


def timeline(*tags, frames=1, at=0):
    header = struct.pack("<HHIIIII", 0, 0, frames, len(tags), 0, 24, 24 + frames * 4)
    index = [0] * frames
    index[at] = len(tags) << 20
    return header + struct.pack(f"<{frames}I", *index) + b"".join(tags)


def movie(root, strings, export=None, imports=()):
    if export:
        exports = struct.pack("<HH", *export)
    else:
        exports = b""
    groups = b"".join(struct.pack("<HH", source, len(entries)) for source, entries in imports)
    entries = b"".join(struct.pack("<HH", *entry) for _, group in imports for entry in group)
    header = bytearray(56)
    string_table = b""
    for value in strings:
        string_table += value.encode() + b"\0"
        string_table += bytes(-len(string_table) % 4)
    assert len(header) == 56
    struct.pack_into("<I", header, 0, 0xC1D0B2FF)
    struct.pack_into("<hhhhf", header, 16, 0, 16, 0, 16, 60)
    export_at = len(header) + len(root)
    import_at = export_at + len(exports)
    struct.pack_into("<HHIIIII", header, 32, bool(exports), len(imports), len(header),
                     export_at, import_at, import_at + len(groups) + len(entries), len(string_table))
    return header + root + exports + groups + entries + string_table


def pack(path, afp, texture=None, texture_name="tile", *, shape=None):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        (folder / "afp").mkdir()
        (folder / "afp" / path.stem).write_bytes(afp)
        if texture:
            (folder / "tex").mkdir()
            Image.new("RGBA", (16, 16), texture).save(folder / "tex" / f"{texture_name}.png")
        if shape is not None:
            (folder / "geo").mkdir()
            (folder / "geo" / (path.stem + "_shape1")).write_bytes(shape)
        make_ifs(folder, path)


def geometry(flags, coords):
    vertices = struct.pack("<8f", 2, 3, 14, 3, 2, 15, 14, 15)
    u0, v0, u1, v1 = coords
    uvs = struct.pack("<8f", u0, v0, u1, v0, u0, v1, u1, v1)
    header = bytearray(52)
    struct.pack_into("<I", header, 0, 0x47453244)
    struct.pack_into("<5H", header, 20, 4, 4, 0, 1, 1)
    names = len(header) + len(vertices) + len(uvs)
    primitive = names + 4
    indices = primitive + 16
    struct.pack_into("<5I", header, 32, len(header), len(header) + len(vertices), 0, names, primitive)
    return (header + vertices + uvs + struct.pack("<I", indices + 12)
            + struct.pack("<BBBBHH4BI", 4, flags, 0, 0, 6, 0, 255, 255, 255, 255, indices)
            + struct.pack("<6H", 0, 1, 2, 2, 1, 3) + b"label\0")


class ByteOrderTests(unittest.TestCase):
    def test_mixed_unaligned_runs_across_batches(self):
        # Start a 4-byte swap two bytes into a record, skip 256+6, then
        # process 64 8-byte fields and one more short. Ignore trailing data.
        prefix = 16383
        words = [1 << 13]*prefix + [2 << 13, 1 << 7 | 3, 3 << 13 | 63 << 7, 1 << 13, 0, 0xffff]
        script = struct.pack(f'<{len(words)}H',*words)
        source = bytearray(range(256))*132
        expected = source.copy()
        offset = 0
        for count,width in [(prefix,2),(1,4),(262,1),(64,8),(1,2)]:
            for _ in range(count):
                expected[offset:offset+width] = expected[offset:offset+width][::-1]
                offset += width
        _restore_bsi(source,script)
        self.assertEqual(source,expected)

    def test_reject_invalid_type_and_truncated_field(self):
        for word in (4 << 13, 3 << 13 | 1, 1 << 13 | 4 << 7):
            with self.assertRaises(ValueError):
                _restore_bsi(bytearray(8),struct.pack('<H',word))


class ExternalAssetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_shared_sprite_uses_provider_scope_in_preview_export_and_picking(self):
        with tempfile.TemporaryDirectory() as temp:
            project = Path(temp)
            version = project / "26_ROOTAGE" / "data" / "graphic"
            original = version / "0" / "title.ifs"
            provider = version / "1" / "shared.ifs"
            wrong = project / "33_Sparkle_Shower" / "data" / "graphic" / "shared.ifs"
            # ID 1 refers to an imported sprite in title and to a different
            # texture inside shared. The same texture name exists in both.
            child = timeline(placement(1), frames=2)
            sprite = tag(121, struct.pack("<HH", 0, 7) + child)
            image = tag(131, struct.pack("<IHH", 0, 1, 0))
            shared = movie(timeline(image, sprite), ("tile", "effect"), export=(7, 8))
            imports = ((0, ((1, 8),)), (16, ((2, 24),)))
            pack(original, movie(timeline(placement(1)), ("shared", "effect", "aeplib", "aeplib"), imports=imports), "blue")
            pack(provider, shared, "green")
            pack(wrong, shared, "red")
            before = original.read_bytes(), provider.read_bytes(), wrong.read_bytes()

            copy = project / "temporary" / "title.ifs"
            copy.parent.mkdir()
            shutil.copyfile(original, copy)
            package = open_package(copy, origin=original)
            try:
                self.assertEqual(package.source_files, [copy])
                animation = package.animations[0]
                self.assertEqual(animation.length, 2)
                self.assertEqual(animation.movie.warnings, set())
                renderer = SceneRenderer(package, animation)
                self.assertEqual(renderer.render(0).pixelColor(4, 4).getRgb(), (0, 128, 0, 255))
                self.assertEqual(pick(renderer.scene, 0, .25, .25)[0], "root/1:1/1:1")
                row = describe(package, animation, original, None)["layers"][0]
                self.assertEqual((row["kind"], row["children"][0]["source"]), ("sprite", "tex/tile.png"))
                try:
                    device = GpuDevice()
                except GpuUnavailable:
                    device = None
                if device:
                    try:
                        gpu = GpuSceneRenderer(package, animation, device)
                        self.assertEqual(gpu.render(0).pixelColor(4, 4).getRgb(), (0, 128, 0, 255))
                    finally:
                        device.close()
                renderer.close()
            finally:
                package.close()
            self.assertEqual((original.read_bytes(), provider.read_bytes(), wrong.read_bytes()), before)

            provider.unlink()
            package = open_package(original)
            try:
                self.assertEqual(package.animations[0].movie.warnings, {"缺少外部素材：shared / effect"})
                self.assertIsNone(package.animations[0].movie.definition(1))
            finally:
                package.close()

    def test_texture_probe_skips_only_known_misses(self):
        from iidxviewer.afp_imports import texture_manifest, texture_tags
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "33_test" / "data" / "graphic" / "0"
            source = folder / "title.ifs"
            unrelated = folder / "title_j.ifs"
            image = tag(131, struct.pack("<IHH", 0, 1, 0))
            pack(source, movie(timeline(image, placement(1)), ("bg_sky",)))
            pack(unrelated, movie(timeline(), ()), "blue", "sky")
            manifest = texture_manifest(unrelated)
            self.assertTrue(any(tag in manifest for tag in texture_tags("tex/sky.png")))
            self.assertFalse(texture_tags("tex/_canvas_bg.png"))
            self.assertFalse(texture_tags("geo/bg"))
            self.assertFalse(texture_tags("tex/空.png"))
            package = open_package(source)
            try:
                resolver = package.afp_resolver
                with patch.object(resolver, "archive", wraps=resolver.archive) as opened:
                    self.assertIsNone(resolver.find_file(package, "tex/bg_sky.png"))
                    opened.assert_not_called()
                    self.assertIsNotNone(resolver.find_file(package, "tex/sky.png"))
                    opened.assert_called_once_with(unrelated.resolve())
            finally:
                package.close()
            unrelated.write_bytes(unrelated.read_bytes()[:22])
            self.assertIsNone(texture_manifest(unrelated))

    def test_resident_title_background_covers_shared_frame_and_export(self):
        source = Path(os.environ.get("IIDX_GAME_ROOT", "")) / "31_EPOLIS/contents/data/graphic/0/title.ifs"
        if not source.is_file():
            self.skipTest("Local RESIDENT title required")
        with tempfile.TemporaryDirectory() as cache:
            service = ResourceService(cache)
            try:
                service.open(source)
                for renderer in ("cpu", "gpu"):
                    service.render(0, 373, renderer=renderer, resolution="1080p", transport="shared")
                    preview = next(reversed(service.raw_frames.values()))
                    self.assertEqual((preview.width(), preview.height()), (1920, 1080))
                    self.assertTrue(all(preview.pixelColor(x, y).alpha() == 255
                                        for x in (0, 100, 1820, 1919) for y in (0, 50, 1020, 1079)))
                    export = service.render(0, 373, full=True, renderer=renderer)
                    with Image.open(export["path"]) as image:
                        self.assertEqual(image.convert("RGBA").getchannel("A").getextrema(), (255, 255))
            finally:
                service.shutdown()

    def test_missing_texture_uses_same_version_common_package(self):
        with tempfile.TemporaryDirectory() as temp:
            version = Path(temp) / "20_tricoro" / "data" / "graphic"
            source = version / "0" / "title.ifs"
            common = version / "1" / "common.ifs"
            image = tag(131, struct.pack("<IHH", 0, 1, 0))
            pack(source, movie(timeline(image, placement(1)), ("tile",)))
            pack(common, movie(timeline(), ()), "yellow")
            package = open_package(source)
            try:
                renderer = SceneRenderer(package, package.animations[0])
                self.assertEqual(renderer.render(0).pixelColor(4, 4).getRgb(), (255, 255, 0, 255))
                self.assertFalse(renderer.issues)
                self.assertNotIn("tex/tile.png", package.files)
                renderer.close()
            finally:
                package.close()

    def test_late_language_texture_and_absent_texture_are_resolved_before_playback(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "33_Sparkle_Shower" / "data" / "graphic" / "0"
            source = folder / "title.ifs"
            localized = folder / "title_j.ifs"
            image = tag(131, struct.pack("<IHH", 0, 1, 0))
            missing = tag(131, struct.pack("<IHH", 0, 2, 12))
            late = timeline(image, missing, placement(1), placement(2, 2), frames=2, at=1)
            pack(source, movie(late, ("cardless_ic", "absent")))
            pack(localized, movie(timeline(), ()), "orange", "cardless_ic")
            package = open_package(source)
            try:
                resolver = package.afp_resolver
                with patch("iidxviewer.afp_imports.os.walk", side_effect=AssertionError("Version tree scanned")):
                    renderer = SceneRenderer(package, package.animations[0])
                with patch.object(resolver, "search_file", side_effect=AssertionError("Frame searched disk")):
                    self.assertEqual(renderer.render(0).pixelColor(4, 4).alpha(), 0)
                    self.assertEqual(renderer.render(1).pixelColor(4, 4).getRgb(), (255, 165, 0, 255))
                    self.assertIn("缺少纹理：absent", renderer.issues)
                    self.assertNotIn("缺少纹理：cardless_ic", renderer.issues)
                renderer.close()
            finally:
                package.close()

    def test_shared_preview_prefetches_late_sprites_and_releases_jobs_on_switch(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "33_test" / "data" / "graphic" / "0"
            source, localized = folder / "title.ifs", folder / "title_j.ifs"
            image = tag(131, struct.pack("<IHH", 0, 1, 0))
            pack(source, movie(timeline(image, placement(1), frames=2, at=1), ("tile",)))
            files = Path(temp) / "language"
            tex = files / "tex"
            tex.mkdir(parents=True)
            Image.new("RGBA", (16, 16), "orange").save(tex / "tile.png")
            (tex / "texturelist.xml").write_text(
                '<texturelist><texture name="labels" format="argb8888rev">'
                '<size __type="2s32">16 16</size><image name="tile">'
                '<imgrect __type="4s32">0 32 0 32</imgrect></image></texture></texturelist>',
                encoding="utf-8")
            make_ifs(files,localized)
            before = source.read_bytes(), localized.read_bytes()
            service = ResourceService(temp)
            try:
                service.open(source)
                service.render(0,0,transport="shared",renderer="cpu")
                resolver = service.package.afp_resolver
                provider = service.package.texture_source("tile")
                sprite = provider.files["tex/tile.png"]
                if hasattr(sprite.source.ifs_data, "_lock"):
                    future = provider._pending_textures["tile"]
                    self.assertEqual(future.result(timeout=3).getpixel((4,4)), (255,165,0,255))
                    with patch.object(sprite, "image", side_effect=AssertionError("Late sprite was decoded twice")):
                        service.render(0,1,transport="shared",renderer="cpu")
                    self.assertFalse(provider._pending_textures)
                service.external_assets(dict(external_assets=dict(mode="off")), apply=True)
                self.assertIsNone(resolver.decoder)
                self.assertFalse(resolver.warming)
                result = service.render(0,1,transport="shared",renderer="cpu")
                self.assertIn("缺少纹理：tile", result["warnings"])
                service.external_assets(dict(external_assets=dict(mode="auto")), apply=True)
                result = service.render(0,1,transport="shared",renderer="cpu")
                self.assertNotIn("缺少纹理：tile", result["warnings"])
            finally:
                service.close()
            self.assertEqual((source.read_bytes(), localized.read_bytes()), before)

    def test_external_shape_uses_authored_uv_space_and_placement(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            folder = base / "33_Sparkle_Shower" / "data" / "graphic" / "0"
            source = folder / "card.ifs"
            files = base / "language"
            tex = files / "tex"
            tex.mkdir(parents=True)
            sprite = Image.new("RGBA", (16, 16), "green")
            sprite.paste("orange", (2, 2, 8, 14))
            sprite.paste("purple", (8, 2, 14, 14))
            sprite.save(tex / "label.png")
            (tex / "texturelist.xml").write_text(
                '<texturelist><texture name="labels" format="argb8888rev">'
                '<size __type="2s32">64 64</size><image name="label">'
                '<imgrect __type="4s32">48 80 24 56</imgrect>'
                '<uvrect __type="4s32">52 76 28 52</uvrect></image></texture></texturelist>',
                encoding="utf-8")
            folder.mkdir(parents=True)
            make_ifs(files, folder / "card_j.ifs")
            shape = tag(132, struct.pack("<HH", 0, 1))
            afp = movie(timeline(shape, placement(1)), ())
            for flags, coords in [(0x43, (0, 0, 1, 1)), (0x03, (26/64, 14/64, 38/64, 26/64))]:
                with self.subTest(flags=flags):
                    pack(source, afp, shape=geometry(flags, coords))
                    package = open_package(source)
                    renderer = SceneRenderer(package, package.animations[0])
                    try:
                        frame = renderer.render(0)
                        self.assertEqual(frame.pixelColor(3, 4).getRgb(), (255, 165, 0, 255))
                        self.assertEqual(frame.pixelColor(12, 13).getRgb(), (128, 0, 128, 255))
                        self.assertEqual(frame.pixelColor(0, 0).alpha(), 0)
                        self.assertEqual(pick(renderer.scene, 0, .25, .25)[1], [2/16, 3/16, 12/16, 12/16])
                    finally:
                        renderer.close()
                        package.close()

    def test_pick_matching_external_packs_and_disable_without_stale_frames(self):
        with tempfile.TemporaryDirectory() as temp:
            base = Path(temp)
            folder = base / "33_Sparkle_Shower" / "data" / "graphic" / "0"
            original = folder / "title.ifs"
            japanese = folder / "title_j.ifs"
            english = folder / "title_a.ifs"
            unrelated = folder / "common.ifs"
            empty = movie(timeline(), ())
            shape = tag(132, struct.pack("<HH", 0, 1))
            pack(original, movie(timeline(shape, placement(1)), ()),
                 shape=geometry(0x43, (0, 0, 1, 1)))
            pack(japanese, empty, "blue", "label")
            pack(english, empty, "red", "label")
            pack(unrelated, empty, "green", "other")
            wrong_version = base / "26_ROOTAGE" / "data" / "graphic" / "title_j.ifs"
            pack(wrong_version, empty, "pink", "label")
            originals = {path: path.read_bytes() for path in (original, japanese, english, unrelated, wrong_version)}
            directory = base / "cache"
            export_dir = base / "export"
            directory.mkdir(); export_dir.mkdir()
            service = ResourceService(directory)
            worker = ResourceService(export_dir)

            def frame_color(core):
                reply = core.render(0, 0, renderer="cpu")
                with Image.open(reply["path"]) as image:
                    return image.convert("RGBA").getpixel((4, 5))

            def choose(mode, *paths):
                return service.dispatch(dict(method="set_external_assets",
                                             external_assets=dict(mode=mode, paths=[str(p) for p in paths])))

            try:
                info = service.open(original)
                self.assertEqual(info["external_assets"], {"mode": "auto", "paths": []})
                self.assertEqual(frame_color(service), (0, 0, 255, 255))
                catalog = service.dispatch({"method": "external_assets"})
                self.assertEqual([(Path(item["path"]).name, item["matches"]) for item in catalog["candidates"]],
                                 [("title_j.ifs", ["tex/label.png"]), ("title_a.ifs", ["tex/label.png"])])
                with self.assertRaisesRegex(ValueError, "请选择列表中的外部素材"):
                    choose("manual", unrelated)
                with self.assertRaisesRegex(ValueError, "请选择列表中的外部素材"):
                    choose("manual", wrong_version)
                choose("manual", english, japanese)
                self.assertEqual(frame_color(service), (255, 0, 0, 255))
                context = service.dispatch({"method": "export_context", "animation": 0})
                worker.dispatch({"method": "open", **context})
                self.assertEqual(frame_color(worker), (255, 0, 0, 255))
                choose("off")
                self.assertEqual(frame_color(service)[3], 0)
                context = service.dispatch({"method": "export_context", "animation": 0})
                worker.dispatch({"method": "open", **context})
                self.assertEqual(frame_color(worker)[3], 0)
                choose("auto")
                self.assertEqual(frame_color(service), (0, 0, 255, 255))
                self.assertEqual({path: path.read_bytes() for path in originals}, originals)
            finally:
                worker.close()
                service.close()
