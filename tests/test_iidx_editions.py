"""IIDX user interface selection must remain local to the selected song."""
import os
from pathlib import Path
import tempfile
import unittest

from iidxviewer.iidx_editions import detect


class EditionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base/'33_Sparkle_Shower/contents/data'
        self.song = self.touch(self.root/'sound/05021.ifs')

    def touch(self, path, contents=b''):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        return path

    def setup_slot(self, slot, edition):
        self.touch(self.root/'graphic'/slot/'gameparts.ifs')
        self.touch(self.root/'graphic'/f'gmframe{edition:02}.ifs')
        self.touch(self.root/'info'/slot/'music_data.bin', b'IIDX'+edition.to_bytes(4,'little'))

    def test_selected_slot_drives_metadata_and_is_scoped_to_the_open_song(self):
        from unittest.mock import patch
        from iidxviewer.chart_preview import iidx_catalog
        from iidxviewer.service import ResourceService
        self.setup_slot('0',34)
        self.setup_slot('1',33)
        record = dict(title='Test',artist='Composer',levels={'DPA':11})
        with patch('iidxviewer.musicdb.entry',return_value=record) as entry:
            info = iidx_catalog(self.song,8)
            entry.assert_called_once_with(self.root/'info/1/music_data.bin',5021,details=True)
        self.assertEqual([t['version'] for t in info['themes']],[33,34])
        self.assertEqual((info['title'],info['artist'],info['difficulty'],info['level']),
                         ('Test','Composer','another',11))
        service = ResourceService(self.base)
        self.addCleanup(service.close)
        packet = dict(method='iidx_skin',audio=str(self.song),slot='0')
        with patch('iidxviewer.iidx_skin.build_skin',return_value={'path':str(self.song)}) as build:
            service.dispatch(packet)
            service.dispatch(packet)
            build.assert_called_once_with(self.root/'graphic/0', self.base,34,self.root/'graphic/gmframe34.ifs',
                                          judge=0,turn=0,lane=0,graph=False)
            service.dispatch(dict(packet,judge=2,turn=3,lane=4,graph=True))
            self.assertEqual(build.call_args.kwargs,dict(judge=2,turn=3,lane=4,graph=True))
            with self.assertRaises(ValueError):
                service.dispatch(dict(packet,slot='../1'))

    def test_header_selects_previous_or_next_even_generation(self):
        self.setup_slot('1',33)
        for edition in (32,34):
            self.setup_slot('0',edition)
            current, other = detect(self.song)
            self.assertEqual((current['slot'],current['version']), ('1',33))
            self.assertEqual((other['slot'],other['version']), ('0',edition))
            self.assertEqual(other['frame'],self.root/'graphic'/f'gmframe{edition}.ifs')
            self.assertIn(str(edition),other['label'])

    def test_unknown_or_inconsistent_catalogue_never_guesses_adjacent_generation(self):
        self.setup_slot('1',33)
        self.setup_slot('0',34)
        for header in (b'', b'IIDX', b'FAKE\x22\0\0\0', b'IIDX\x21\0\0\0'):
            self.touch(self.root/'info/0/music_data.bin',header)
            current, other = detect(self.song)
            self.assertEqual(current['version'],33)
            self.assertEqual(other['version'],0)
            self.assertEqual(other['label'],'IIDX · 0')
            self.assertIsNone(other['frame'])

    def test_mods_share_only_their_own_game_art(self):
        self.setup_slot('1',33)
        song = self.touch(self.root.parent/'data_mods/omnimix/sound/12012/12012.2dx')
        self.assertEqual(detect(song),detect(self.song))
        self.assertFalse(detect(self.base/'31_EPOLIS/data/sound/05021.ifs'))
        self.assertFalse(detect(self.root/'music/1185_i_kuroma/1185_i_kuroma.s3v'))

    @unittest.skipIf(os.name=='nt','symlink support depends on local Windows settings')
    def test_does_not_follow_external_slot_or_frame(self):
        self.setup_slot('1',33)
        external = self.touch(self.base/'32/data/graphic/0/gameparts.ifs')
        (self.root/'graphic/0').symlink_to(external.parent)
        frame = self.root/'graphic/gmframe33.ifs'
        frame.unlink()
        frame.symlink_to(external)
        current, = detect(self.song)
        self.assertEqual(current['version'],33)
        self.assertIsNone(current['frame'])

    def test_legacy_and_single_directory_skins(self):
        for folder, art, suffix in (('16_EMPRESS','graph/sys','/system.idx'),
                                   ('18_Resort_Anthem','graph_data/sys','.bin'),
                                   ('19_Lincle_cn/contents/modules','graphic','.bin'),
                                   ('20_tricoro','graphic','.ifs'),('22_PENDUAL','ifs','.ifs')):
            root = self.base/folder/'data'
            song = self.touch(root/'sd_data/1523/1523.2dx')
            parts = self.touch(root/art/('gameparts'+suffix))
            frame = self.touch(root/art/('gmframe0'+suffix))
            skin, = detect(song)
            self.assertEqual(skin['version'],int(folder[:2]))
            self.assertEqual((skin['gameparts'],skin['frame']),(parts,frame))

    def test_local_dual_catalogues(self):
        root = Path(os.environ.get('IIDX_GAME_ROOT',''))
        tested = 0
        for name in ('26_ROOTAGE', '31_EPOLIS/contents', '33_Sparkle_Shower'):
            data = root/name/'data'
            if not all((data/'info'/str(s)/'music_data.bin').is_file()
                       and (data/'graphic'/str(s)/'gameparts.ifs').is_file() for s in (0,1)):
                continue
            tested += 1
            rows = detect(data/'sound/05021.ifs')
            self.assertEqual(len(rows),2)
            self.assertEqual(rows[0]['version'],int(name[:2]))
            for row in rows:
                self.assertTrue(row['gameparts'].is_file())
                with (data/'info'/row['slot']/'music_data.bin').open('rb') as database:
                    self.assertEqual(database.read(8), b'IIDX'+row['version'].to_bytes(4,'little'))
                if row['frame']:
                    self.assertEqual(row['frame'].name,f"gmframe{row['version']}.ifs")
                self.assertEqual(int(row['slot']),row['version']%2)
                self.assertTrue(row['directory'].is_relative_to(data.resolve()))
        if not tested:
            self.skipTest('No local dual IIDX catalogues')
