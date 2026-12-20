"""The VOX background post-effect tracks. Time is measured in audio seconds."""
from bisect import bisect_right
from collections import defaultdict
import math


def _duration(chart, tick, raw):
    if raw.endswith('ms'):
        return max(0, float(raw[:-2])) / 1000
    return chart.seconds(tick + max(0, int(raw))) - chart.seconds(tick)


class Glass:
    """Ordered crack sprites and screen captures for the AFP post movie.

    A real capture is not available until the backdrop and Live2D are drawn.
    Keep only the last set of static sprite passes, never the live pixels.
    """
    def __init__(self):
        self.passes = {}
        self.layers = []
        self.facets = []
        self.whole = 0.

    def prepare(self, renderer, frame, size, draws):
        scene = renderer.scene
        root = scene.playback.root if scene.playback else None
        slots = {c.layer_key:c for c in root.children.values()
                 if c.name.endswith('_usr') and c.name.startswith(('bg','ana'))} if root else {}
        self.layers = []
        self.facets = []
        self.whole = 0.
        cache, batch = {}, []

        def flush():
            if not batch:
                return
            key = len(cache)
            state = size, batch[:], scene.masks
            previous = self.passes.get(key)
            image = (previous[1] if previous and previous[0]==state else
                     renderer.render(frame,size,draws=batch))
            cache[key] = state,image
            self.layers.append(image)
            batch.clear()

        for draw in draws:
            # Only the named host slots refer to screen captures. Other dark
            # shapes and alpha-blended shards are part of the artwork.
            child = None if draw.texture else slots.get(draw.layer.rsplit('/',2)[0])
            if child is None:
                batch.append(draw)
                continue
            if child.name == 'bg0_usr':
                self.whole = draw.multiply[3]
            contour = child.spec.get('contour')
            if not contour:
                continue
            if child.name.startswith('bg'):
                self.facets.append((contour, draw.matrix, draw.multiply[3]))
            else:
                flush()
                self.layers.append((child.name=='ana_saigo_usr', contour, draw.matrix, draw.multiply[3]))
        flush()
        self.passes = cache
        return self

    def compose(self, scene, time, strength):
        from PySide6.QtCore import QRectF, Qt
        from PySide6.QtGui import QImage, QPainter, QTransform
        from .scene import contour_path
        output = QImage(scene.size(),QImage.Format.Format_ARGB32_Premultiplied)
        output.fill(Qt.GlobalColor.transparent)
        scale = QTransform.fromScale(scene.width()/1080,scene.height()/1920)
        bounds = output.rect().toRectF()
        # Bullet holes normally sample only the upper part of the scene.
        # Keep whole rows starting at zero so the RNG stream is identical
        # when a hole moves or a second one appears.
        rows = scene.height() if self.whole else 0
        layers = []
        for part in self.layers:
            if not isinstance(part,tuple):
                layers.append(part)
                continue
            clean, contour, transform, opacity = part
            path = (QTransform(*transform)*scale).map(contour_path(contour))
            rect = path.boundingRect().intersected(bounds)
            if rect.isEmpty() or opacity <= 0:
                continue
            if not clean:
                rows = max(rows,math.ceil(rect.bottom()))
            layers.append((clean,path,opacity))
        distorted = _noise(scene,time,strength,rows) if rows else None
        with QPainter(output) as painter:
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            for part in layers:
                if not isinstance(part,tuple):
                    painter.drawImage(0,0,part)
                    continue
                clean, path, opacity = part
                painter.save()
                painter.setOpacity(opacity)
                painter.setClipPath(path)
                # The end capture is behind the highway. A fully transparent
                # stage has faded to black, not back to the unbroken highway.
                painter.fillRect(output.rect(),Qt.GlobalColor.black)
                painter.drawImage(0,0,scene if clean else distorted)
                painter.restore()
        if self.facets or (self.whole and strength):
            # All offset pieces sample one clean, unmodified capture. Taking a
            # new capture per piece would include other cracks and noise.
            source = QImage(scene) if self.facets else None
            with QPainter(scene) as painter:
                if self.whole and strength:
                    painter.setOpacity(self.whole)
                    painter.drawImage(0,0,distorted)
                painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                for contour, transform, opacity in self.facets:
                    painter.setWorldTransform(QTransform(*transform)*scale)
                    painter.setOpacity(opacity)
                    painter.setClipPath(contour_path(contour))
                    painter.drawImage(QRectF(0,0,1080,1920),source)
        return output


def _noise(image, time, strength, rows=None):
    """Sample the same row at a different wrapped X for every pixel."""
    if not strength:
        return image
    import numpy as np
    from PySide6.QtGui import QImage
    w,h = image.width(),image.height() if rows is None else rows
    source = np.frombuffer(image.constBits(),np.uint32).reshape(image.height(),-1)[:h,:w]
    # WholeNoiseStrength is packed into the two low bytes of a noise
    # texture. Each sample chooses its own displacement and direction.
    packed = min(65535,max(0,int(strength)))
    span = round(w*((packed>>8)+(packed & 255)*.01)/255)
    if not span:
        return image
    rng = np.random.default_rng(int(time*60+1e-7))
    shift = rng.integers(0,span+1,(h,w),dtype=np.int16)
    shift = np.where(shift > span//2, -shift, shift)
    shift += np.arange(w, dtype=np.int16)
    shift %= w
    result = QImage(w,h,image.format())
    dest = np.frombuffer(result.bits(), np.uint32).reshape(h,-1)[:,:w]
    dest[:] = source.ravel()[np.arange(h, dtype=np.int32)[:, None]*w + shift]
    return result


def _shift_channels(pixels, spread, dx, dy):
    """Shift equal-displacement column runs together, with clamped edges."""
    import numpy as np
    h,w = pixels.shape[:2]
    pad = abs(dx)+int(spread[-1])
    source = np.pad(pixels,((abs(dy),abs(dy)),(pad,pad),(0,0)),mode='edge')
    source = source[abs(dy)+dy:abs(dy)+dy+h]
    x = pad+dx
    if dx or dy:
        pixels[:] = source[:,x:x+w]
    if not spread[-1]:
        return
    start = 0
    for end in np.append(np.flatnonzero(np.diff(spread))+1,w):
        delta = int(spread[start])
        pixels[:,start:end,0] = source[:,x+start-delta:x+end-delta,0]
        pixels[:,start:end,2] = source[:,x+start+delta:x+end+delta,2]
        start = end
    for channel in (0,2):
        np.minimum(pixels[...,channel],pixels[...,3],out=pixels[...,channel])


class PostEffects:
    _fields = {
        ('CrtMonitorEffect', 'Active'): 'active',
        ('CrtMonitorEffect', 'DarkEdge'): 'edge',
        ('CrtMonitorEffect', 'ScanLineStrength'): 'scan',
        ('ChromaticAbberation', 'Strength'): 'chroma',
        ('SimpleNoise', 'WholeNoiseStrength'): 'noise',
        ('RandomShake', 'none'): 'shake',
    }

    def __init__(self, chart):
        tracks = defaultdict(dict)
        for row in chart.post_effect_rows:
            fields = row.split()
            if len(fields) != 9 or fields[4:6] != ['0', '0']:
                continue
            point, _, length, effect, _, _, parameter, first, last = fields
            if (key := self._fields.get((effect, parameter))) is None:
                continue
            try:
                tick = chart.tick(point)
                start = chart.seconds(tick)
                duration = _duration(chart, tick, length)
                first, last = (float(v.removesuffix('f')) for v in (first, last))
                if all(map(math.isfinite, (start, duration, first, last))):
                    tracks[key][start] = duration, first, last
            except (ValueError, OverflowError):
                continue
        self.tracks = {key: (sorted(track), track) for key, track in tracks.items()}
        if 'noise' in self.tracks:
            # NumPy loads its random module lazily. Pay that cost while
            # opening the stage, never at the first authored fracture.
            import numpy.random
        self._geometry = self._shade = None

    def value(self, key, time):
        if (sequence := self.tracks.get(key)) is None:
            return 0.
        starts, values = sequence
        i = bisect_right(starts, time) - 1
        if i < 0:
            return 0.
        start = starts[i]
        duration, first, last = values[start]
        return first + (last-first)*(time-start)/duration if time < start+duration else last

    def apply(self, image, time, foreground=None):
        crt = self.value('active', time) >= .5
        chroma = min(.08, max(0., self.value('chroma', time)))
        strength = self.value('noise', time)
        shake = min(40., max(0., self.value('shake', time)))
        glass = isinstance(foreground, Glass)
        # A post movie uses SimpleNoise as a capture texture. Only its named
        # slots sample it, even when strength stays high through the ending.
        noise = 0. if glass else min(1., max(0., strength/32768))
        if not (crt or chroma or noise or shake):
            return foreground.compose(image,time,strength) if glass else foreground
        import numpy as np
        w, h = image.width(), image.height()
        if self._geometry is None or self._geometry[0] != (w, h):
            columns = np.arange(w, dtype=np.int16)[None, :]
            rows = np.arange(h, dtype=np.int16)[:, None]
            x = abs((columns+.5)*(2/w)-1)
            y = abs((rows+.5)*(2/h)-1)
            vignette = np.minimum(1, (x**3+y**3)*.65).astype(np.float32)
            self._geometry = (w,h), columns, rows, vignette
        _, columns, rows, vignette = self._geometry
        pixels = np.frombuffer(image.bits(), np.uint8).reshape(h, -1, 4)[:, :w]
        # Draw from the chart clock, including after seek. Sample RGB and alpha
        # together so an optional transparent backdrop stays premultiplied.
        frame = int(time*60+1e-7)
        if shake or noise or chroma:
            q = frame*2.39996323
            amp = shake*w/1080
            dx, dy = round(math.sin(q)*amp), round(math.cos(q*1.73)*amp)
            spread = np.rint((columns-(w-1)/2)*chroma).astype(np.int16)
            if not noise:
                _shift_channels(pixels,spread[0],dx,dy)
            else:
                seed = rows.astype(np.uint32)*1103515245 + (frame*2654435761 & 0xffffffff)
                stripes = (((seed ^ (seed >> 17)) >> 12) & 255).astype(np.int16)-128
                xx = columns + dx + np.rint(stripes*(w*.022*noise/128)).astype(np.int16)
                yy = np.clip(rows+dy,0,h-1)
                # Gather a complete premultiplied pixel at once, then only
                # sample the two shifted channels from the unmodified source.
                offset = yy.astype(np.int32)*w
                source = pixels.reshape(-1,4)
                base = source.view(np.uint32).ravel()[offset + np.clip(xx,0,w-1)]
                if chroma:
                    channels = base.view(np.uint8).reshape(h,w,4)
                    for channel, x in ((0,xx-spread), (2,xx+spread)):
                        sample = source[offset + np.clip(x,0,w-1), channel]
                        np.minimum(sample, channels[...,3], out=channels[...,channel])
                pixels.view(np.uint32)[...,0] = base
        if crt:
            edge = min(1., max(0., self.value('edge', time)))
            scan = min(1., max(0., self.value('scan', time)))
            if edge or scan:
                from PySide6.QtGui import QImage, QPainter
                key = w, h, edge, scan
                if self._shade is None or self._shade[0] != key:
                    shade = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
                    mask = np.frombuffer(shade.bits(), np.uint32).reshape(h,w)
                    gain = (1-vignette*edge)*(1-(rows & 1).astype(np.float32)*(scan*.7))
                    mask[:] = np.rint((1-gain)*255).astype(np.uint32) << 24
                    self._shade = key, shade
                # SourceAtop darkens RGB while preserving the backdrop's alpha.
                with QPainter(image) as painter:
                    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
                    painter.drawImage(0,0,self._shade[1])
        return foreground.compose(image,time,strength) if glass else foreground
