from contextlib import closing
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image
from PySide6.QtGui import QFontMetricsF, QGuiApplication, QImage

from iidxviewer.chart_sheet import BAR, HEADER, HEIGHT, PAD, ROW, WIDTH, Measures, Sheet, radar_image
from iidxviewer.chart_preview import vox_timeline
from iidxviewer.sdvx_chart import Chart
from iidxviewer.render import label_font
from iidxviewer.resources import Package
from iidxviewer.sdvx_run import preview_run
from iidxviewer.service import ResourceService
from iidxviewer.song_details import SongDetails
from tests.test_sdvx import VOX
from tests.test_song import chart_file, pcm


class ChartImageTests(unittest.TestCase):
    info = dict(title='Example', artist='Composer', label='SP HYPER', bpm='120')

    @classmethod
    def setUpClass(cls):
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_chart_uses_real_glyphs(self):
        font = label_font()
        font.setPixelSize(24)
        metrics = QFontMetricsF(font)
        self.assertTrue(all(metrics.inFont(c) for c in 'SP 0123456789'))
        self.assertGreater(metrics.horizontalAdvance('W'), metrics.horizontalAdvance('i'))
        sheet = Sheet(self.timing([(0,0,1)]))
        fields = [sheet.render(dict(self.info,title=s)).copy(25,2,320,55)
                  for s in ('X012','X345')]
        self.assertNotEqual(fields[0],fields[1])

    def timing(self, notes, layout='sp', lasers=()):
        return dict(layout=layout, notes=notes, lasers=lasers, tempos=[(0,120)], bars=[])

    def test_mid_bar_tempo_and_meter(self):
        axis = Measures(dict(self.timing([(0,4,0)]),tempos=[(0,120),(1,60)],bars=[0,3,6]))
        self.assertEqual(axis.count,2)
        for t,bar in [(0,0),(1,.5),(2,.75),(3,1),(4.5,1.5),(6,2)]:
            self.assertAlmostEqual(axis.at(t),bar)

    def test_seven_eighths_and_compound_meter_keep_their_written_beat_count(self):
        chart = Chart(VOX.replace('001,01,00 4 4','001,01,00 7 8').replace('002,01,00 3 8','002,01,00 6 8'))
        grid = Measures(vox_timeline(chart,static=True))
        self.assertEqual([grid.beats_in_bar(i) for i in range(4)],[7,6,4,4])
        self.assertAlmostEqual(grid.at(chart.seconds(chart.tick('001,04,00'))),3/7)

    def test_column_boundary_clips_continuous_objects_and_preserves_slams(self):
        sheet = Sheet(self.timing([(7,9,4),(8,8,1)],'sdvx',
                                  [(7,9,0,0,1),(8,8,1,.75,.25)]))
        self.assertEqual(sheet.notes,[[(3.5,4.5,4)],[(-.5,.5,4),(0,0,1)]])
        self.assertEqual(sheet.lasers[1][-1],(0,0,1,.75,.25))
        self.assertEqual(len(sheet.lasers[0]),1)
        self.assertEqual(Sheet(self.timing([(7,8,1)])).count,4)
        self.assertEqual(Sheet(self.timing([(7,8,1),(8,8,1)])).count,5)
        image = sheet.render(self.info)
        # Right laser crosses the middle BT columns on the first row of column 2.
        pixel = image.pixelColor(PAD+326+68+130,HEADER+HEIGHT+22)
        self.assertGreater(pixel.red(),pixel.green())
        self.assertEqual(radar_image([80,100,60,75,137,50]).width(),500)

    def test_dp_scratch_sides_and_reading_direction(self):
        sheet = Sheet(self.timing([(0,0,0),(.5,.5,15),(1,1,8)],'dp'))
        self.assertEqual(sheet.cols,2)
        image = sheet.render(self.info)
        x, y = PAD+68, HEADER+HEIGHT+22
        self.assertEqual(image.pixelColor(x+18,y).name(),'#ff469d')
        self.assertEqual(image.pixelColor(x+480,y-BAR//4).name(),'#ff469d')
        self.assertEqual(image.pixelColor(x+266,y-BAR//2).name(),'#f1f6ff')

    def test_whole_png_has_one_header_and_matches_all_preview_rows(self):
        sheet = Sheet(self.timing([(i*2,i*2,i%8) for i in range(67)]))
        self.assertEqual((sheet.pages,sheet.per_page),(2,64))
        with TemporaryDirectory() as directory:
            target = Path(directory)/'sheet.png'
            sheet.export(self.info,target)
            with Image.open(target) as image:
                image.load()
                self.assertEqual(image.size,(WIDTH,HEADER+5*ROW))
                for page in (0,1):
                    preview = sheet.render(self.info,page)
                    start = HEADER+page*4*ROW
                    region = image.crop((0,start,WIDTH,start+preview.height()-HEADER))
                    self.assertEqual(region.tobytes(),bytes(preview.constBits())[HEADER*preview.bytesPerLine():])
            with self.assertRaises(FileExistsError):
                sheet.export(self.info,target)
            with self.assertRaisesRegex(ValueError,'PNG'):
                sheet.export(self.info,target.with_suffix('.jpg'))
            for page in (-1,2):
                with self.assertRaises(ValueError):
                    sheet.render(self.info,page)


class SongDetailsTests(unittest.TestCase):
    def test_iidx_without_database_or_artwork(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/'22_test'/'01142.2dx'
            path.parent.mkdir()
            path.with_suffix('.1').write_bytes(chart_file([
                (0,4,1,120),(0,12,0,0),(0,0,7,0),(500,0,3,200),
                (600,4,1,240),(1250,1,7,0),(1600,6,0,0)]))
            with closing(SongDetails(Package(path),path,folder)) as card:
                data = card.info()
                self.assertEqual(data['game'],'IIDX')
                self.assertIsNone(data['jacket'])
                self.assertEqual(data['default_chart'],1)
                entry, = data['charts']
                self.assertEqual(entry['bpm'],'120–240')
                self.assertEqual((entry['count'],entry['holds'],entry['scratch'],entry['max_ex']),(4,1,2,8))
                self.assertEqual(entry['per_page'],32)
            path.with_suffix('.1').unlink()
            with closing(SongDetails(Package(path),path,folder)) as card:
                self.assertFalse(card.info()['charts'])
                self.assertTrue(card.info()['warnings'])

    def test_sdvx_service_cache_exports_and_selection(self):
        with TemporaryDirectory() as folder, closing(ResourceService(folder)) as svc:
            directory = Path(folder)
            game = directory/'game'
            game.mkdir()
            audio = game/'sample.wav'
            audio.write_bytes(pcm(200))
            (game/'sample_1n.vox').write_text(VOX)
            (game/'sample_3e.vox').write_text(VOX + """#TRACK3
001,03,00 0 0
#END
#TRACK1
001,01,00 0.1 1 0 0
001,02,00 0.9 0 0 0
001,02,00 0.2 2 0 0
#END
""")
            svc.open(audio)
            svc.protected_roots.add(game)
            info = svc.dispatch(dict(method='song_details'))
            self.assertEqual(info['game'],'SDVX')
            self.assertEqual(info['default_chart'],3)
            novice,exhaust = info['charts']
            self.assertEqual([novice['id'],exhaust['id']],[1,3])
            self.assertEqual((exhaust['count'],exhaust['fx'],exhaust['lasers'],exhaust['holds']),(2,1,1,1))
            self.assertGreater(exhaust['max_ex'],novice['max_ex'])
            chart = svc.dispatch(dict(method='chart_preview',chart=3))
            self.assertEqual(exhaust['chain'],len(chart['chain']))
            query = dict(method='song_sheet',chart=3,page=0)
            file = Path(svc.dispatch(query)['path'])
            self.assertFalse(QImage(str(file)).isNull())
            self.assertEqual(svc.dispatch(query)['path'],str(file))
            with self.assertRaises(ValueError):
                svc.dispatch(dict(query,chart=7))
            with self.assertRaises(ValueError):
                svc.dispatch(dict(query,page=-1))
            export = dict(method='export_song_sheet',chart=3,target=str(directory/'out.png'))
            with self.assertRaisesRegex(ValueError,'游戏目录'):
                svc.dispatch(dict(export,target=str(game/'never.png')))
            svc.dispatch(export)
            with self.assertRaises(FileExistsError):
                svc.dispatch(export)
            svc.open(audio)
            self.assertFalse(file.exists())
            self.assertTrue(Path(export['target']).exists())

    def test_fast_chart_score_matches_the_selected_difficulty(self):
        music = Path(os.environ.get('SDVX_GAME_ROOT',''))/'data/music'
        audio = next(music.glob('2330*/*_laur.s3v'),None)
        if not audio:
            self.skipTest('No KISKIL-LILLA fixture')
        with TemporaryDirectory() as folder, closing(ResourceService(folder)) as svc:
            svc.open(audio)
            data = svc.dispatch(dict(method='song_details'))
            self.assertEqual(data['title'],'KISKIL-LILLA')
            self.assertEqual(data['artist'],'Laur')
            self.assertEqual([c['max_ex'] for c in data['charts']],[3787,5685,8094,11047])
            for entry in data['charts']:
                self.assertEqual(len(entry['radar']),6)
                self.assertTrue(Path(entry['radar_image']).is_file())
                chart = svc.dispatch(dict(method='chart_preview',chart=entry['id']))
                run = preview_run(dict(chart=chart['vox'],mode='spuc'))
                self.assertEqual([row[0] for row in run['frames']],chart['chain'])
                self.assertEqual(run['frames'][-1][2:5],[entry['chain'],10000000,entry['max_ex']])

    def test_iidx_sound_ifs_uses_its_own_version_metadata(self):
        path = Path(os.environ.get('IIDX_GAME_ROOT',''))/'22_PENDUAL/data/sound/05021.ifs'
        if not path.is_file():
            self.skipTest('No PENDUAL fixture')
        with TemporaryDirectory() as folder, closing(ResourceService(folder)) as svc:
            svc.open(path)
            data = svc.dispatch(dict(method='song_details'))
            self.assertEqual((data['title'],data['artist'],data['code']),('V','TAKA','05021'))
            self.assertTrue(Path(data['jacket']).is_file())
            self.assertEqual({c['per_page'] for c in data['charts']},{32,64})
            normal = next(c for c in data['charts'] if c['id']==1)
            self.assertEqual(normal['count'],646)
            self.assertIn('★5',normal['label'])
