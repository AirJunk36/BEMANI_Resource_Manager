"""Read-only song cards and measure sheets. No audio decode or stage loading."""
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import struct

from . import musicdb
from .chart_preview import iidx_timeline, vox_timeline
from .chart_sheet import Sheet, bpm_label, radar_image
from .sdvx_chart import read_chart, song_source
from .song import charts, source


def _artwork(path, folder, code):
    from .resources import Package, load_ifs_files
    if not path or not code:
        return None
    for location in ('graphic','ifs','graph'):
        cover = path/location/f'i_{code}.ifs'
        if not cover.is_file() or cover.is_symlink() or cover.stat().st_size>32*1024*1024:
            continue
        try:
            with closing(Package(cover)) as package:
                load_ifs_files(package,lambda:False)
                item = next((a for a in package.assets if a.kind=='图片'
                             and Path(a.name).stem.lower()==cover.stem.lower()),None)
                if item:
                    target = folder/'cover.png'
                    target.write_bytes(item.read())
                    return str(target)
        except (OSError,ValueError,IndexError,KeyError,struct.error):
            continue
    return None


class SongDetails:
    def __init__(self, package, original, cache):
        self.storage = TemporaryDirectory(dir=cache,prefix='sheets-',ignore_cleanup_errors=True)
        self.folder = Path(self.storage.name)
        self.sheets = {}
        self.entries = []
        self.errors = []
        self.original = Path(original)
        sdvx = song_source(self.original)
        self.game = 'SDVX' if sdvx else 'IIDX'
        self.genre = ''
        if sdvx:
            self._sdvx(sdvx)
        else:
            self._iidx(package)
        if self.entries and self.default not in self.sheets:
            self.default = self.entries[0]['id']

    def close(self):
        self.sheets.clear()
        self.storage.cleanup()

    def _add(self, index, label, data, *, jacket=None, radar=(), chain=0, max_ex=0):
        sheet = Sheet(data)
        tempos = sorted({bpm for _,bpm in data['tempos'] if bpm>0})
        bpm = bpm_label(tempos[0]) if tempos else '—'
        if len(tempos)>1:
            bpm += '–'+bpm_label(tempos[-1])
        keys = data['notes']
        holds = sum(end>start for start,end,_ in keys)
        scratch = sum(lane in (0,15) for _,_,lane in keys) if not sheet.sdvx else 0
        note_count = len(keys) if sheet.sdvx else len(keys)+holds
        last = max(n[1] for track in (keys,data['lasers']) for n in track)
        entry = dict(id=index,label=label,bpm=bpm,seconds=last,count=note_count,holds=holds,
                     scratch=scratch,fx=sum(lane>=4 for _,_,lane in keys) if sheet.sdvx else 0,
                     lasers=sum(map(len,data.get('laser_starts',()))),chain=chain,
                     max_ex=max_ex if sheet.sdvx else note_count*2,radar=list(radar),
                     jacket=str(jacket) if jacket else None,bars=sheet.count,pages=sheet.pages,
                     per_page=sheet.per_page)
        if len(radar)==6:
            graph = self.folder/f'radar-{index}.png'
            if radar_image(radar).save(str(graph),'PNG'):
                entry['radar_image'] = str(graph)
        self.entries.append(entry)
        self.sheets[index] = sheet,dict(entry,title=self.title,artist=self.artist)

    def _iidx(self, package):
        labels = musicdb.song_labels(self.original)
        record = musicdb.metadata(self.original) or {}
        self.title = labels['song_title'] or record.get('title') or self.original.stem
        self.artist = labels['song_artist'] or record.get('artist','')
        self.genre = record.get('genre','')
        self.code = record.get('id_text') or musicdb.file_id(self.original) or ''
        self.default = 1
        self.jacket = _artwork(musicdb.data_root(self.original),self.folder,self.code)
        _,_,raw = source(package,self.original)
        if raw is None:
            self.errors.append('缺少配套 .1 谱面')
            return
        order = (3,1,0,2,4,5,9,7,6,8,10,11)
        for row in sorted(charts(raw),key=lambda r:order.index(r['id'])):
            i = row['id']
            level = record.get('levels',{}).get(musicdb.VARIATIONS.get(i))
            label = row['name']+(f'  ★{level}' if level else '')
            try:
                self._add(i,label,iidx_timeline(raw,i,self.original),jacket=self.jacket)
            except (ValueError,OverflowError) as exc:
                self.errors.append(str(exc))

    def _sdvx(self, song):
        from .sdvx_metadata import labels
        from .sdvx_hud import _song
        from .sdvx_profile import chart_radar
        from .sdvx_run import scoring_events
        from .sdvx_skin import _data_root
        info = labels(song.audio,allow_external=True) or {}
        self.title = info.get('song_title') or song.audio.stem
        self.artist = info.get('song_artist','')
        number = song.audio.stem.partition('_')[0]
        self.code = number if number.isdecimal() else ''
        self.default = song.default
        self.jacket = None
        data = _data_root(song.audio) or song.audio.parent.parent.parent
        for i,path in sorted(song.charts.items()):
            try:
                _,jacket,label = _song(song.audio,path,data,tenths=True)
                if jacket and (i==self.default or not self.jacket):
                    self.jacket = str(jacket)
                raw = read_chart(path)
                sheet = vox_timeline(raw,static=True)
                events,_ = scoring_events(path)
                self._add(i,label or path.stem,sheet,jacket=jacket,radar=chart_radar(data,song.audio,i),
                          chain=len(events),max_ex=sum(5 if tap else 2 for _,_,tap in events))
            except (OSError,ValueError,IndexError,OverflowError) as exc:
                self.errors.append(str(exc))

    def info(self):
        return dict(game=self.game,code=self.code,title=self.title,artist=self.artist,genre=self.genre,
                    jacket=self.jacket,charts=self.entries,default_chart=self.default,
                    warnings=list(dict.fromkeys(self.errors)))

    def page(self, chart, page, target=None):
        if chart not in self.sheets:
            raise ValueError('请选择有效谱面')
        sheet,info = self.sheets[chart]
        if target is not None:
            sheet.export(info,target)
            return dict(path=str(target))
        path = self.folder/f'{chart}-{page}.png'
        if not path.exists():
            image = sheet.render(info,page)
            if not image.save(str(path),'PNG'):
                path.unlink(missing_ok=True)
                raise OSError('无法保存谱面图片')
        return dict(path=str(path))
