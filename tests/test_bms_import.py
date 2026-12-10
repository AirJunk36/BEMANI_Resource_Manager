"""Verify BMS conversion, custom registration and the read-only game boundary."""
from pathlib import Path
import struct
import tempfile
import unittest
import wave

from iidxviewer import bms, bms_import, musicdb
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
