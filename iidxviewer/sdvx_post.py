"""The VOX background post-effect tracks. Time is measured in audio seconds."""
from bisect import bisect_right
from collections import defaultdict
import math


def _duration(chart, tick, raw):
    if raw.endswith('ms'):
        return max(0, float(raw[:-2])) / 1000
    return chart.seconds(tick + max(0, int(raw))) - chart.seconds(tick)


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
        self._geometry = None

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

    def apply(self, image, time):
        crt = self.value('active', time) >= .5
        chroma = min(.08, max(0., self.value('chroma', time)))
        noise = min(1., max(0., self.value('noise', time)/32768))
        shake = min(40., max(0., self.value('shake', time)))
        if not (crt or chroma or noise or shake):
            return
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
            seed = (rows.astype(np.uint32)*1103515245 + (frame*2654435761 & 0xffffffff))
            stripes = (((seed ^ (seed >> 17)) >> 12) & 255).astype(np.int16)-128
            jitter = np.rint(stripes*(w*.022*noise/128)).astype(np.int16)
            xx = columns+dx+jitter
            yy = np.clip(rows+dy,0,h-1)
            source = pixels.copy()
            base = source[yy,np.clip(xx,0,w-1)]
            if chroma:
                spread = np.rint((columns-(w-1)/2)*chroma).astype(np.int16)
                blue = source[yy,np.clip(xx-spread,0,w-1),0]
                red = source[yy,np.clip(xx+spread,0,w-1),2]
                base[..., 0] = np.minimum(blue,base[...,3])
                base[..., 2] = np.minimum(red,base[...,3])
            pixels[...] = base
        if crt:
            edge = min(1., max(0., self.value('edge', time)))
            scan = min(1., max(0., self.value('scan', time)))
            gain = (1-vignette*edge)*(1-scan*.7*(rows & 1))
            gain = np.rint(gain*256).astype(np.uint16)
            pixels[..., :3] = (pixels[..., :3]*gain[...,None] >> 8).astype(np.uint8)
