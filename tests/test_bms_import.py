"""Verify BMS conversion, custom registration and the read-only game boundary."""
from pathlib import Path
import hashlib
import json
import struct
import tempfile
import unittest
from unittest.mock import patch
import wave

from iidxviewer import bms, bms_import, bms_table, musicdb
from iidxviewer.chart_preview import bms_audio
from iidxviewer.resources import audio_assets, open_package
from iidxviewer.song import chart_events, note_keysound, sound_events


CHART = """#TITLE テスト
#ARTIST BMS QA
#GENRE Original
#BPM 120
#BPM01 180
#STOP01 48
#WAV01 key.wav
#PLAYLEVEL 8
#DIFFICULTY 3
#00011:0100
#00051:00010000
#00102:0.5
#00151:0100
#00108:0100
#00109:0100
#00112:0001
#00101:0100
"""


class BmsImportTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.game = self.root / "game"
        self.output = self.root / "output"
        self.cache = self.root / "cache"
        self.source = self.root / "bms"
        data = self.game / "data"
        self.database = data / "info" / "0" / "music_data.bin"
        self.database.parent.mkdir(parents=True)
        for folder in (data / "sound", self.source, self.output, self.cache):
            folder.mkdir()
        chart = self.source / "chart.bme"
        chart.write_bytes(CHART.encode("cp932"))
        self.chart = chart
        with wave.open(str(self.source / "key.wav"), "wb") as wav:
            wav.setparams((1, 2, 44100, 2205, "NONE", "not compressed"))
            wav.writeframes(struct.pack("<h", 400) * 2205)
        header = struct.pack("<4sIHHI", b"IIDX", 33, 1, 0, 34000)
        index = bytearray(b"\xff" * (34000 * 4))
        struct.pack_into("<I", index, 33000 * 4, 0)
        record = bytearray(2040)
        struct.pack_into("<I", record, 1660, 33000)
        self.original = header + index + record
        self.database.write_bytes(self.original)

    def test_custom_id_and_slot_round_trip_without_writing_game(self):
        second = self.source / "other.bms"
        second.write_text(CHART.replace("#DIFFICULTY 3", "#DIFFICULTY 2"), encoding="utf-8")
        info = bms_import.list_import([self.chart, second], self.database)
        self.assertIn(33000, info["occupied"])
        self.assertEqual({(item["slot"], item["level"]) for item in info["charts"]}, {(0, 8), (1, 8)})
        chart = bms.load(self.chart)
        self.assertEqual([(n.time, n.hold) for n in chart.notes], [(0, 0), (500, 1500), (2667, 0)])
        row = {"path": self.chart, "slot": 2, "level": 11}
        other = {"path": second, "slot": 1, "level": 6}
        report = bms_import.export_pack([row, other], self.database, 91002, self.output, self.cache)
        tree = Path(report["folder"]) / "data_mods" / "omnimix"
        table = tree / "info" / "0" / "music_omni.bin"
        audio = tree / "sound" / "91002" / "91002.2dx"
        chart_path = audio.with_suffix(".1")
        document = musicdb.entry(table, 91002)
        self.assertEqual(document["title"], "テスト")
        self.assertEqual(table.read_bytes()[-2040 + 1007], 11)
        self.assertEqual(table.read_bytes()[-2040 + 1005], 6)
        self.assertEqual(musicdb.entry(table, 33000)["song_id"], 33000)
        self.assertEqual(len(audio_assets(audio.read_bytes(), audio.name)), 1)
        package = open_package(audio)
        try:
            events, clock = chart_events(chart_path.read_bytes(), 2, chart_path)
            self.assertEqual(len(chart_events(chart_path.read_bytes(), 1, chart_path)[0]), len(events))
            self.assertEqual(clock, 1000)
            self.assertEqual([e for e in sound_events(events) if e[1] == 7], [(2000, 7, 1)])
            self.assertEqual(note_keysound(chart_path.read_bytes(), 2, chart_path, 3)["sample"], 1)
        finally:
            package.close()
        self.assertEqual(self.database.read_bytes(), self.original)
        self.assertEqual(list((self.game / "data" / "sound").iterdir()), [])
        with self.assertRaisesRegex(ValueError, "输出文件夹已存在"):
            bms_import.export_pack([row], self.database, 91002, self.output, self.cache)

    def test_existing_song_and_game_output_are_rejected(self):
        row = {"path": self.chart, "slot": 2, "level": 12}
        with self.assertRaisesRegex(ValueError, "歌曲编号已存在"):
            bms_import.export_pack([row], self.database, 33000, self.output, self.cache)
        with self.assertRaisesRegex(ValueError, "请选择游戏目录之外"):
            bms_import.export_pack([row], self.database, 91002, self.game, self.cache)
        self.assertEqual(list(self.output.iterdir()), [])
        self.assertEqual(self.database.read_bytes(), self.original)

    def test_folder_autofill_respects_difficulty_and_play_mode(self):
        generic = CHART.replace("#DIFFICULTY 3\n", "")
        normal = self.source / "SP-Normal.BME"
        normal.write_text(generic.replace("テスト", "テスト [SP NORMAL]"), encoding="utf-8")
        duplicate = self.source / "unused.bml"
        duplicate.write_text(CHART, encoding="utf-8")
        double = self.source / "right-is-empty.bms"
        double.write_text(generic + "#PLAYER 3\n#SUBTITLE DP ANOTHER\n", encoding="utf-8")
        (self.source / "._chart.bme").write_bytes(b"ignored")
        (self.source / "readme.txt").write_text("ignored")

        info = bms_import.list_import([], self.database, folder=self.source)
        self.assertEqual(info["title"], "テスト")
        self.assertEqual({item["file"]: (item["slot"], item["included"]) for item in info["charts"]},
                         {"chart.bme": (0, True), "SP-Normal.BME": (1, True),
                          "right-is-empty.bms": (8, True), "unused.bml": (0, False)})

    def test_folder_skips_broken_siblings_but_never_mixes_songs_or_exports_them(self):
        bad = self.source / "extra.bms"
        bad.write_text("#RANDOM 2\n" + CHART, encoding="utf-8")
        info = bms_import.list_import([], self.database, folder=self.source)
        self.assertEqual([c["file"] for c in info["charts"]], ["chart.bme"])
        self.assertEqual(info["warnings"], ["已跳过谱面 extra.bms：暂不支持带随机分支的 BMS 谱面"])
        with self.assertRaisesRegex(ValueError, "随机分支"):
            bms_import.load_charts([self.chart, bad])
        bad.write_text(CHART.replace("テスト", "other song"), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "同一首歌曲"):
            bms_import.list_import([], self.database, folder=self.source)
        for chart in (bad, self.chart):
            chart.write_text("#TITLE broken\n", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "chart.bme.*没有谱面事件"):
            bms_import.list_import([], self.database, folder=self.source)

    def test_wrapped_pack_with_custom_chart_names_and_object_credits(self):
        outer = self.root / "extracted"
        outer.mkdir()
        (outer / "__MACOSX").mkdir()
        pack = self.source.rename(outer / "Song (ReMix)")
        generic = CHART.replace("テスト", "Song (ReMix)")
        (pack / self.chart.name).write_text(generic + "\n#PLAYER 1\n", encoding="utf-8")
        for i in range(12):
            tag = "[DP quell]" if i == 0 else f"[Afother {i}] [EX HARD]"
            credit = " / obj: someone/reobj: other" if i % 2 else " obj; editor"
            body = generic.replace("Song (ReMix)", "Song (ReMix)" + tag).replace("BMS QA", "BMS QA" + credit)
            (pack / f"{i}.bms").write_text(body + f"\n#PLAYER {3 if not i else 1}\n", encoding="utf-8")
        info = bms_import.list_import([], self.database, folder=outer)
        self.assertEqual((info["title"], info["artist"], info["warnings"]), ("Song (ReMix)", "BMS QA", []))
        self.assertEqual(len(info["charts"]), 13)
        selected = [c for c in info["charts"] if c["included"]]
        self.assertEqual({c["slot"] for c in selected}, {0, 6})
        report = bms_import.export_pack(selected, self.database, 90001, self.output, self.cache)
        self.assertEqual((report["title"], report["artist"]), ("Song (ReMix)", "BMS QA"))
        (outer / "other song").mkdir()
        with self.assertRaisesRegex(ValueError, "文件夹内没有"):
            bms_import.folder_charts(outer)

    def test_custom_title_suffix_needs_matching_song_and_bank(self):
        variant = self.source / "variant.bms"
        source = CHART.replace("テスト", "テスト [Custom]").replace("BMS QA", "BMS QA / obj: editor")
        (self.source / "other.wav").write_bytes((self.source / "key.wav").read_bytes())
        for old, new in [("BMS QA", "Artist B"), ("key.wav", "other.wav"), ("BPM 120", "BPM 121")]:
            with self.subTest(field=old):
                variant.write_text(source.replace(old, new), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "同一首歌曲"):
                    bms_import.list_import([], self.database, folder=self.source)

    def test_undefined_playable_keys_preserve_notes_in_preview_and_export(self):
        self.chart.write_text(CHART + "#00211:ZY01\n#00212:0G00\n", encoding="utf-8")
        chart = bms.load(self.chart)
        self.assertEqual([n.sample is bms.SILENT_KEY for n in chart.notes], [False]*3 + [True, True, False])
        target = self.output / "preview.wav"
        self.assertEqual(bms_audio(chart, target, self.cache)["samples"], 2)
        row = dict(path=self.chart, slot=0, level=8)
        report = bms_import.export_pack([row], self.database, 90002, self.output, self.cache)
        audio = next(Path(report["folder"]).rglob("*.2dx"))
        self.assertEqual(len(audio_assets(audio.read_bytes(), audio.name)), 2)
        path = audio.with_suffix(".1")
        self.assertEqual([note_keysound(path.read_bytes(), 0, path, n)["sample"] for n in (4, 5, 6)], [2, 2, 1])
        self.assertFalse((self.source / bms.SILENT_KEY.name).exists())
        for extra, reason in [("#00201:ZY", "未定义键音"), ("#WAVZY missing.wav\n#00211:ZY", "缺少 BMS 素材")]:
            self.chart.write_text(CHART + extra, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, reason):
                bms.load(self.chart)

    def test_unusual_measure_lengths_and_subdivisions_stay_exact(self):
        self.chart.write_text("#BPM 120\n#WAV01 key.wav\n#00002:0.3\n#00011:0101010101\n"
                              "#00111:01010101010101\n#00103:3C\n", encoding="utf-8")
        chart = bms.load(self.chart)
        self.assertEqual(chart.bars, [0, 600, 4600])
        self.assertEqual([n.time for n in chart.notes], [0, 120, 240, 360, 480] +
                         [600 + round(4000 * i / 7) for i in range(7)])

    def test_output_ids_reserved_and_fullwidth_difficulty_tags(self):
        (self.output / "BMS_99999").mkdir()
        (self.output / "bms_99998").mkdir()
        (self.output / "BMS_99997_backup").mkdir()
        chart = self.source / "second.bms"
        chart.write_text(CHART.replace("#DIFFICULTY 3\n", "").replace("テスト","テスト【ＤＰ ＡＮＯＴＨＥＲ】"),encoding="utf-8")
        info = bms_import.list_import([], self.database, folder=self.source, output=self.output)
        self.assertEqual(info["default_id"],99997)
        self.assertTrue({99999,99998}.issubset(info["occupied"]))
        self.assertEqual([item["slot"] for item in info["charts"]],[0,8])
        self.assertEqual(bms.song_title("Song （ＳＰＮ）"),"Song")
        self.assertEqual(bms.song_title("別の曲【Special Mix】"),"別の曲【Special Mix】")

    def test_audio_fallback_index_is_shared_for_one_import_only(self):
        key = self.source / "key.wav"
        key.rename(self.source / "key.ogg")
        second = self.source / "other.bms"
        second.write_text(CHART, encoding="utf-8")
        with patch.object(bms, "file_index", wraps=bms.file_index) as index:
            songs = bms_import.load_charts([self.chart,second])
            self.assertEqual(index.call_count, 1)
            self.assertEqual(songs[0].notes[0].sample.suffix, ".ogg")
            (self.source / "key.ogg").rename(self.source / "key.flac")
            self.assertEqual(bms.load(self.chart).notes[0].sample.suffix, ".flac")
            self.assertEqual(index.call_count, 2)

    def test_table_matches_file_hash_and_keeps_right_side_as_dp(self):
        double = self.source / "generic.bms"
        double.write_text(CHART.replace("#DIFFICULTY 3\n", "") + "#00221:01\n", encoding="utf-8")
        digest = hashlib.sha256(double.read_bytes()).hexdigest()
        pages = {
            "https://example.com/list/": '\ufeff <meta name="bmstable" content="header.json">',
            "https://example.com/list/header.json": json.dumps({"symbol": "★", "data_url": "../data.json"}),
            "https://example.com/data.json": json.dumps([
                {"sha256": digest, "level": "12", "difficulty": "normal"},
                {"md5": "0" * 32, "title": "テスト", "difficulty": "another"},
            ]),
        }
        with patch.object(bms_table, "download", side_effect=lambda url: (url, pages[url])):
            info = bms_import.list_import([], self.database, folder=self.source, table_url="https://example.com/list/")
        items = {item["file"]: item for item in info["charts"]}
        self.assertEqual(info["table_matches"], 1)
        self.assertEqual((items["generic.bms"]["slot"], items["generic.bms"]["table_level"]), (7, "★12"))
        self.assertEqual((items["chart.bme"]["slot"], items["chart.bme"]["table_level"]), (0, ""))

    def test_default_database_and_other_game_directory_protection(self):
        other = self.root / "other" / "data" / "info" / "0" / self.database.name
        other.parent.mkdir(parents=True)
        other.write_bytes(self.original)
        with patch.object(bms_import, "BUILT_IN_DB", self.database):
            self.assertEqual(bms_import.inspect_target(None).path, self.database.resolve())
            with self.assertRaisesRegex(ValueError, "请选择游戏目录之外"):
                bms_import.export_pack([{"path": self.chart, "slot": 0, "level": 8}], None,
                                       91002, other.parents[3], self.cache)
        self.assertEqual(other.read_bytes(), self.original)
