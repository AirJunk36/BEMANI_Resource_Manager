"""Frame-stepped chart movie export. Native drawing overlaps scene rendering and encoding."""
from contextlib import ExitStack
from pathlib import Path
import math
import mmap
import secrets
import subprocess
import tempfile
import wave

import imageio_ffmpeg

from .media_export import FLAGS, codec, publish


def _movie_rect(value, width, height):
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        return None
    if not all(isinstance(v, (int,float)) and 0 <= v <= 1920 for v in value):
        return None
    x,y,w,h = value
    if w < 1 or h < 1 or x+w > 1920 or y+h > 1080:
        return None
    return (round(x*width/1920), round(y*height/1080),
            max(1,round(w*width/1920)), max(1,round(h*height/1080)))


def _movie_rects(value, width, height):
    single = _movie_rect(value, width, height)
    if single:
        return [single]
    if not isinstance(value, (list, tuple)) or not 1 <= len(value) <= 4:
        return []
    rects = [_movie_rect(r, width, height) for r in value]
    return rects if all(rects) else []


def _audio_mix(tracks, length):
    """Inputs start at 1 (input 0 is raw video). Cues stay at their original speed."""
    inputs, graph, outputs = [], [], []
    for path, offset, rate, seconds in tracks:
        if not path:
            continue
        number = len(outputs)+1
        inputs.extend(['-i',str(path)])
        tempo = '' if rate == 1 else f'atempo={rate},'
        graph.append(f'[{number}:a]aresample=48000,{tempo}atrim=duration={seconds},'
                     f'asetpts=PTS-STARTPTS,adelay={round(offset*48000)}S:all=1[a{number}]')
        outputs.append(f'[a{number}]')
    samples = round(length*48000)
    graph.append(''.join(outputs)+f'amix=inputs={len(outputs)}:normalize=0,'
                 f'apad=whole_len={samples},atrim=end_sample={samples},asetpts=N/SR/TB[audio]')
    return [*inputs,'-filter_complex',';'.join(graph),'-map','0:v','-map','[audio]']


class ChartMovie:
    """Two alternating BGRA buffers, acknowledged in frame order. Never derive time from wall-clock speed."""
    def __init__(self):
        self.resources = ExitStack()
        self.token = secrets.token_hex(12)
        self.index = 0
        self.encoder = self.stage = self.visual = self.background = None
        self.intro = self.outro = self.overlay = self.last_clip = None

    def open(self, service, request):
        from .exporting import check_destination
        self.target = service.destination(request['target'])
        if self.target.suffix.lower() != '.mp4':
            raise ValueError('请选择 MP4 文件')
        self.fps, self.rate = int(request.get('fps',60)), float(request.get('rate',1))
        short = int(request.get('size',720))
        if short not in (480,720,1080) or self.fps not in (60,120) or self.rate not in (.5,.75,1,1.25,2):
            raise ValueError('请选择有效的预览分辨率')
        folder = Path(self.resources.enter_context(tempfile.TemporaryDirectory(prefix='chart-',dir=service.cache)))
        self.file = folder/'chart.bgra'
        self.output = folder/'chart.mp4'
        if request.get('bms_source'):
            from .bms import load
            from .chart_preview import bms_audio
            source = Path(request['bms_source']).resolve()
            check_destination(self.target,source.parent)
            song = folder/'song.wav'
            bms_audio(load(source), song, folder)
        else:
            if not service.package:
                raise ValueError('请先打开资源文件')
            song = Path(service.prepare_song(request)['path'])
        with wave.open(str(song),'rb') as audio:
            self.duration = audio.getnframes()/audio.getframerate()
        if not 0 < self.duration <= 7200:
            raise ValueError('预览未生成')

        stage = request.get('stage')
        options = dict(request.get('options') or {})
        wide = 854 if short == 480 else short*16//9
        self.size = (short,wide) if stage else (wide,short)
        width, height = self.size
        self.chart_width = width
        self.gauge = request.get('gauge')
        sounds = []
        if stage:
            from .sdvx_hud import TransitionSequence
            from .sdvx_stage import Stage
            version = int(stage['version'])
            if stage.get('background') or stage.get('model'):
                self.stage = Stage(dict(stage,width=width),movie=True)
                self.resources.callback(self.stage.close)
                self.stage.actor_scale = max(.7,min(1.4,float(stage.get('actor_scale',1))))
                self.stage.actor_offset = max(-.3,min(.3,float(stage.get('actor_offset',0))))
            if stage.get('ready'):
                self.intro = TransitionSequence(Path(stage['audio']),version,size=self.size)
                self.resources.callback(self.intro.close)
            if stage.get('result'):
                self.outro = TransitionSequence(Path(stage['audio']),version,stage['result'],size=self.size)
                self.resources.callback(self.outro.close)
        elif options.get('bga_path') or options.get('layer_path'):
            from .song_preview import SongPreview
            notes, measures = service.song_timing(request,options)
            self.visual = SongPreview(folder,options,notes,measures)
            self.resources.callback(self.visual.close)
            self.movie_rects = _movie_rects(request.get('iidx_video'),width,height)
            if not self.movie_rects:
                self.chart_width = width//2
            self.duration = max(self.duration,self.visual.outcome_end)

        self.lead = self.intro.duration if self.intro else 0.
        last = float(request.get('play_end') or 0)
        self.award = self.lead + (last if 0 < last < self.duration else self.duration)/self.rate
        length = self.lead+self.duration/self.rate
        if self.outro:
            length = max(length,self.award+self.outro.duration)
        self.count = math.ceil(length*self.fps-1e-7)
        sounds.append((song,self.lead,self.rate,self.duration/self.rate))
        if self.intro:
            sounds.append((self.intro.sound(folder,0),0,1,self.lead))
        if self.outro:
            sounds.append((self.outro.sound(folder,int(stage.get('crew',0))),self.award,1,self.outro.duration))
        handle = self.resources.enter_context(self.file.open('w+b'))
        # The native renderer draws n+1 while the core reads n and prepares
        # the background for n+2. Release both views before closing the map.
        stride = self.chart_width*height*4
        handle.truncate(2*stride)
        shared = self.resources.enter_context(mmap.mmap(handle.fileno(),0))
        self.slots = [self.resources.enter_context(memoryview(shared)[i*stride:(i+1)*stride])
                      for i in range(2)]
        self.errors = self.resources.enter_context(tempfile.TemporaryFile())
        self.encoder = subprocess.Popen([
            imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-nostdin','-loglevel','error',
            '-f','rawvideo','-pix_fmt','bgra','-s',f'{width}x{height}','-framerate',str(self.fps),'-i','pipe:0',
            *_audio_mix(sounds,self.count/self.fps),*codec(self.size,self.fps),
            '-pix_fmt','yuv420p','-c:a','aac','-b:a','256k','-movflags','+faststart',str(self.output)
        ],stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=self.errors,creationflags=FLAGS)
        first = self.packet(service,0)
        return dict(token=self.token,path=str(self.file),width=self.chart_width,height=height,
                    frames=self.count,duration=self.duration,next=self.packet(service,1),**first)

    def packet(self, service, index):
        from .frames import SharedFrames
        if index >= self.count:
            return dict(index=self.count)
        t = index/self.fps
        elapsed = max(0,t-self.lead)*self.rate
        seconds = min(self.duration,elapsed)
        # The waveform ends before some awards. Keep the field and the
        # character moving on the same song clock as in the live preview.
        scene = elapsed if self.outro else seconds
        result = dict(index=index,time=seconds,scene_time=scene,lead=max(0,self.lead-t))
        if self.stage:
            image = self.stage.render(scene)
            if image is not None:
                if service.shared is None:
                    service.shared = SharedFrames(service.cache,paired=True)
                result['background'] = service.shared.write(image,self.stage.foreground)
        return result

    def _cue(self):
        t = self.index/self.fps
        clip, at = (self.intro,t) if t < self.lead else (self.outro,t-self.award)
        if clip is None or not 0 <= at < clip.picture_seconds:
            self.overlay = self.last_clip = None
            return None
        image = clip.render(at)
        if self.last_clip != clip or image is not None:
            self.overlay, self.last_clip = image,clip
        return self.overlay

    def _compose(self, pixels):
        from PySide6.QtCore import QRect, Qt
        from PySide6.QtGui import QImage, QPainter
        cue = self._cue()
        if cue is None and not self.visual:
            return None
        width, height = self.size
        chart = QImage(pixels,self.chart_width,height,self.chart_width*4,QImage.Format.Format_ARGB32_Premultiplied)
        if self.visual:
            seconds = min(self.duration,self.index/self.fps*self.rate)
            image = self.visual.render(seconds,live_gauge=self.gauge)
            if image is not None:
                self.background = image
            frame = QImage(width,height,chart.format())
            frame.fill(Qt.GlobalColor.black)
        else:
            frame = chart
        painter = QPainter(frame)
        try:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            if self.visual:
                panel = width-self.chart_width
                painter.drawImage(panel,0,chart)
                if self.background is not None:
                    for x,y,w,h in self.movie_rects or [(0,0,panel,height)]:
                        crop = len(self.movie_rects) > 1 and h > w
                        mode = (Qt.AspectRatioMode.KeepAspectRatioByExpanding if crop
                                else Qt.AspectRatioMode.KeepAspectRatio)
                        size = self.background.size().scaled(w,h,mode)
                        box = QRect(x+(w-size.width())//2,y+(h-size.height())//2,size.width(),size.height())
                        if crop:
                            painter.setClipRect(QRect(x,y,w,h))
                        painter.drawImage(box,self.background)
                        if crop:
                            painter.setClipping(False)
            if cue is not None:
                painter.drawImage(frame.rect(),cue)
        finally:
            painter.end()
        return frame

    def accept(self, service, index):
        if index != self.index or index >= self.count:
            raise ValueError('预览帧顺序错误')
        pixels = self.slots[index % 2]
        frame = self._compose(pixels)
        try:
            self.encoder.stdin.write(frame.constBits() if frame is not None else pixels)
        except OSError as exc:
            raise self.failure() from exc
        self.index += 1
        return self.packet(service,index+2)

    def failure(self):
        self.errors.seek(0)
        return RuntimeError(self.errors.read(1400).decode('utf-8','replace').strip() or '导出未完成')

    def finish(self):
        if self.index != self.count:
            raise ValueError('预览帧顺序错误')
        self.encoder.stdin.close()
        if self.encoder.wait(timeout=120) != 0:
            raise self.failure()
        publish(self.output,self.target)
        return dict(path=str(self.target),frames=self.count,seconds=self.count/self.fps)

    def close(self):
        if self.encoder is not None:
            if self.encoder.poll() is None:
                self.encoder.kill()
                self.encoder.wait()
            try:
                self.encoder.stdin.close()
            except OSError:
                pass
            self.encoder = None
        self.resources.close()
