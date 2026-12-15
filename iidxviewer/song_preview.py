"""Draw only the frame requested by the native audio player's clock."""
from contextlib import ExitStack
from functools import lru_cache
from pathlib import Path
import math
import subprocess
import tempfile

import imageio_ffmpeg
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QPainter

from .media_export import FLAGS, layer_renderer, video_metadata, video_source
from .resources import Asset, IMAGE_EXT, VIDEO_EXT
from .song_layers import GameLayerRenderer


def fit(size, box):
    width, height = size
    scale = min(box[0] / width, box[1] / height)
    return max(1, round(width * scale)), max(1, round(height * scale))


@lru_cache(maxsize=1)
def _key_tables():
    import numpy as np
    # Above this distance FFmpeg's black:0.08:0.02 key is fully opaque.
    limit = math.ceil(255 * math.sqrt(3) * .10)
    square = np.minimum(np.arange(256, dtype=np.uint16), limit) ** 2
    distance = np.sqrt(np.arange(3 * limit ** 2 + 1) / (3 * 255 ** 2))
    # FFmpeg stores similarity and blend as single precision values.
    mask = np.clip((distance - np.float32(.08)) / np.float32(.02), 0, 1)
    return square, (255 * mask).astype(np.uint16)


def black_key(image):
    """Keep source alpha and color, applying only the black-key opacity mask."""
    import numpy as np
    square, opacity = _key_tables()
    out = image.convertToFormat(QImage.Format.Format_RGBA8888)
    pixels = np.frombuffer(out.bits(), np.uint8).reshape(-1, 4)
    distance = square[pixels[:, 0]] + square[pixels[:, 1]] + square[pixels[:, 2]]
    pixels[:, 3] = (pixels[:, 3] * opacity[distance]) // 255
    return out


class VideoFrames:
    """One bounded pipe, restarted only for discontinuous playback."""

    def __init__(self, path, box, loop, hold=False):
        self.path = str(path)
        stat = Path(path).stat()
        meta = video_metadata(self.path, stat.st_size, stat.st_mtime_ns)
        width, height = meta['size']
        self.source_size = width, height
        self.size = fit(self.source_size, (min(width, box[0]), min(height, box[1])))
        self.fps = min(60, meta['fps'] or 30)
        self.duration = meta['duration']
        self.loop = loop
        self.hold = hold
        self.process = None
        self.frame = -1
        self.at = None
        self.pixels = None
        self.eof = False

    def close(self):
        if self.process is not None:
            self.process.kill()
            self.process.stdout.close()
            self.process.wait()
            self.process = None

    def image(self, seconds, seek=False):
        if seconds < 0:
            return None
        if self.loop and self.duration > 0:
            seconds %= self.duration
        if self.duration > 0 and seconds >= self.duration:
            if not self.hold:
                return None
            seconds = max(0, self.duration - 1 / self.fps)
        at = int(seconds * self.fps + 1e-7)
        width, height = self.size
        if at != self.at:
            previous = self.at
            self.at = at
            catch_up = 3 if seek else max(6, round(self.fps / 2))
            if previous is None or at < previous or at - self.frame > catch_up:
                self.close()
                self.process = subprocess.Popen(
                    [imageio_ffmpeg.get_ffmpeg_exe(), '-nostdin', '-v', 'error',
                     '-ss', str(at / self.fps), '-threads', '2', '-i', self.path,
                     '-map', '0:v:0', '-an', '-filter_threads', '1',
                     '-vf', f'fps={self.fps},scale={width}:{height}',
                     '-threads', '1', '-pix_fmt', 'bgra', '-f', 'rawvideo', '-'],
                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=FLAGS)
                self.frame = at - 1
                self.pixels = None
                self.eof = False
            while not self.eof and self.frame < at:
                pixels = self.process.stdout.read(width * height * 4)
                if len(pixels) != width * height * 4:
                    self.close()
                    self.eof = True
                    if self.pixels is None:
                        raise ValueError('无法读取视频预览帧')
                else:
                    self.frame += 1
                    self.pixels = pixels
        if self.pixels is None or self.eof and not self.hold:
            return None
        return QImage(self.pixels, width, height, width * 4, QImage.Format.Format_ARGB32)


class SongPreview:
    def __init__(self, cache, options, notes, measures):
        self.resources = ExitStack()
        self.bga = self.layer = self.drawing = self.still = None
        self.layer_frame = None
        self.layer_key = None
        self.last_key = None
        self.bga_offset = float(options.get('bga_offset', 0))
        self.layer_offset = float(options.get('layer_offset', 0))
        self.chart_end = options.get('_chart_end')
        self.layer_loop = bool(options.get('layer_loop', False))
        self.black_key = bool(options.get('layer_black_key'))
        self.keyed_frame = self.keyed_at = None
        self.outcome_end = 0
        if not all(math.isfinite(x) and abs(x) <= 1800 for x in (self.bga_offset, self.layer_offset)):
            raise ValueError('偏移时间无效')
        box = (1280, 720)
        try:
            if path := options.get('bga_path'):
                folder = self.resources.enter_context(tempfile.TemporaryDirectory(prefix='preview-bga-', dir=cache))
                movie = self.resources.enter_context(video_source(Asset(Path(path).name, '视频', Path(path)), folder))
                self.bga = self.video(movie, box, bool(options.get('bga_loop', True)), hold=True)
            if path := options.get('layer_path'):
                self.open_layer(Path(path), box, options, notes, measures)
            if self.drawing:
                rect = getattr(self.drawing, 'rect', self.drawing.animation.movie.rect)
                natural = max(1, round(rect[1] - rect[0])), max(1, round(rect[3] - rect[2]))
                self.render_size = fit(natural, (min(box[0], natural[0]), min(box[1], natural[1])))
                self.outcome_end = getattr(self.drawing, 'outcome_end', 0) + self.layer_offset
                if self.bga:
                    box = fit(self.bga.source_size, (min(box[0], max(self.render_size[0], self.bga.size[0])),
                                                     min(box[1], max(self.render_size[1], self.bga.size[1]))))
                else:
                    box = self.render_size
            elif not (self.still or self.layer) and self.bga:
                box = self.bga.size
            self.size = box
        except BaseException:
            self.close()
            raise

    @property
    def poor_duration(self):
        return getattr(self.drawing, 'poor_duration', 0)

    def video(self, path, box, loop, hold=False):
        video = VideoFrames(path, box, loop, hold)
        self.resources.callback(video.close)
        return video

    def open_layer(self, path, box, options, notes, measures):
        index = int(options.get('layer_animation', -1))
        if path.suffix.lower() in IMAGE_EXT:
            self.still = QImage(str(path))
            if self.still.isNull():
                raise ValueError('无法读取图片')
            return
        if path.suffix.lower() not in VIDEO_EXT:
            drawing = self.resources.enter_context(layer_renderer(
                path, index, options.get('renderer', 'gpu'), notes, measures,
                options.get('layer_state', 'clear'), options.get('layer_gauge', 100),
                self.chart_end, self.layer_loop))
            if not isinstance(drawing, Path):
                self.drawing = drawing
                return
            path = drawing
        self.layer = self.video(path, box, self.layer_loop or index == -2)

    def close(self):
        self.resources.close()

    def layer_image(self, seconds, poor_seconds=None, live_gauge=None, seek=False):
        playing_poor = poor_seconds is not None and 0 <= poor_seconds < self.poor_duration
        if seconds < 0 and not playing_poor:
            return None, None
        if self.drawing:
            drawing = self.drawing
            clip = drawing.animation
            index = max(0, int(seconds * clip.movie.fps + 1e-7))
            if index >= clip.length and not playing_poor:
                if not self.layer_loop or self.chart_end is not None:
                    return None, None
                index %= clip.length
            extra = {}
            if isinstance(drawing, GameLayerRenderer):
                drawing.live_gauge = live_gauge
                extra['poor_seconds'] = poor_seconds
            key = 0 if getattr(drawing, 'static', False) else drawing.frame_key(index, **extra) if hasattr(drawing, 'frame_key') else index
            if self.layer_frame is None or key != self.layer_key:
                self.layer_frame = drawing.render(index, self.render_size, **extra)
                self.layer_key = key
            return key, self.layer_frame
        if self.chart_end is not None and seconds >= self.chart_end:
            return None, None
        if self.layer:
            image = self.layer.image(seconds, seek)
            return self.layer.frame if image is not None else None, image
        return (0, self.still) if self.still is not None else (None, None)

    def render(self, seconds, poor_seconds=None, live_gauge=None, seek=False):
        if not math.isfinite(seconds):
            return None
        bg = self.bga.image(seconds - self.bga_offset, seek) if self.bga else None
        layer_key, fg = self.layer_image(seconds - self.layer_offset, poor_seconds, live_gauge, seek)
        key = self.bga.frame if bg is not None else None, fg is not None, layer_key
        if key == self.last_key and not seek:
            return None
        if self.black_key and fg is not None:
            if self.keyed_frame is None or layer_key != self.keyed_at:
                self.keyed_frame = black_key(fg)
                self.keyed_at = layer_key
            fg = self.keyed_frame
        self.last_key = key
        width, height = self.size
        image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(0xff000000)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        try:
            for frame, stretch in ((bg, False), (fg, self.drawing is not None)):
                if frame is None:
                    continue
                w, h = self.size if stretch else fit((frame.width(), frame.height()), self.size)
                painter.drawImage(QRect((width - w) // 2, (height - h) // 2, w, h), frame)
        finally:
            painter.end()
        return image
