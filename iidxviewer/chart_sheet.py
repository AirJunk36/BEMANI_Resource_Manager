"""Static, bottom-up chart sheets. All times are from the playable timeline."""
from bisect import bisect_right
import math
from pathlib import Path
import struct
import zlib

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetricsF, QGuiApplication, QImage, QPainter, QPen, QPolygonF

from .render import label_font


WIDTH, HEADER, PAD = 1344, 100, 20
BAR, GROUP, ROWS = 218, 4, 4
HEIGHT = BAR*GROUP
ROW = HEIGHT + 66
BG, FOREGROUND, MUTED = '#10141e', '#f1f6ff', '#a6b4c9'
ICE, PINK, AMBER = '#52d6ff', '#ff469d', '#ffad43'


def _text(p, content, x, y, width, size, color=FOREGROUND, *, center=False, bold=False):
    if not content or not isinstance(QGuiApplication.instance(),QGuiApplication):
        return
    font = label_font()
    font.setPixelSize(size)
    font.setBold(bold)
    p.setFont(font)
    p.setPen(QColor(color))
    metrics = QFontMetricsF(font)
    text = metrics.elidedText(str(content),Qt.TextElideMode.ElideRight,width)
    if center:
        x += (width-metrics.horizontalAdvance(text))/2
    p.drawText(QPointF(x,y+(metrics.ascent()-metrics.descent())/2),text)


def _line(p, x, y, x1, y1, color, weight=1):
    p.setPen(QPen(QColor(color),weight,Qt.PenStyle.SolidLine,Qt.PenCapStyle.FlatCap))
    p.drawLine(QPointF(x,y), QPointF(x1,y1))


def _fill(p, x, y, width, height, color):
    p.fillRect(QRectF(x,y,width,height),QColor(color))


def bpm_label(value):
    return f'{value:.2f}'.rstrip('0').rstrip('.')


def radar_image(values):
    image = QImage(500,344,QImage.Format.Format_RGB888)
    image.fill(QColor(BG))
    with QPainter(image) as p:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        def point(i,r):
            return QPointF(250+r*math.sin(math.pi*i/3),172-r*math.cos(math.pi*i/3))
        for r in (26,52,78,104):
            p.setPen(QPen(QColor('#42516b'),1.5))
            p.drawPolygon(QPolygonF([point(i,r) for i in range(6)]))
        for i,name in enumerate(('NOTES','PEAK','TSUMAMI','TRICKY','HAND TRIP','ONE HAND')):
            p.drawLine(point(i,0),point(i,104))
            c = point(i,137 if i%3==0 else 165)
            _text(p,name,c.x()-68,c.y()-12,136,15,MUTED,center=True)
            _text(p,str(values[i]),c.x()-68,c.y()+10,136,20,FOREGROUND,center=True,bold=True)
            p.setPen(QPen(QColor('#42516b'),1.5))
        p.setBrush(QColor(45,184,255,74))
        p.setPen(QPen(QColor(ICE),2.5))
        scale = 104/max(200,max(values))
        p.drawPolygon(QPolygonF([point(i,scale*max(0,v)) for i,v in enumerate(values)]))
    return image


class Measures:
    """Convert seconds to musical position, including BPM changes inside a bar."""
    def __init__(self, data):
        tempos = [(t,b) for t,b in data['tempos'] if math.isfinite(b) and b>0]
        self.tempos = tempos or [(0,120)]
        if self.tempos[0][0]>0:
            self.tempos.insert(0,(0,self.tempos[0][1]))
        self.meter = data.get('meter',())
        self.times = [t for t,_ in self.tempos]
        self.beats = [0.]
        for (a,bpm),(b,_) in zip(self.tempos,self.tempos[1:]):
            self.beats.append(self.beats[-1]+(b-a)*bpm/60)
        end = max(n[1] for events in (data['notes'],data['lasers']) for n in events)
        bars = [0.]
        for time in data['bars']:
            if time > bars[-1]+.001:
                bars.append(time)
        self.edges = [self.beat(t) for t in bars]
        # An IIDX .1 may omit the trailing boundary or the bar track entirely.
        last = self.beat(end)
        interval = self.edges[-1]-self.edges[-2] if len(self.edges)>1 else 4
        if not .125 <= interval <= 64:
            interval = 4
        if len(self.edges)>10001 or last > self.edges[-1]+10000*interval:
            raise ValueError('谱面时间无效或超过 30 分钟')
        # A released hold ending exactly at the boundary does not introduce
        # an empty column. A new chip or slam on it does.
        onset = max(n[0] for events in (data['notes'],data['lasers']) for n in events)
        while self.edges[-1] < last-1e-7 or self.edges[-1] <= self.beat(onset)+1e-7:
            self.edges.append(self.edges[-1]+interval)
        self.count = len(self.edges)-1

    def beats_in_bar(self, index):
        if self.meter:
            return max(1,min(64,self.meter[min(index,len(self.meter)-1)]))
        length = self.edges[index+1]-self.edges[index]
        # Allow for rounding to IIDX frames or milliseconds at a bar line.
        return max(1,min(64,round(length) if abs(length-round(length))<.05 else round(length*2)))

    def beat(self, t):
        i = max(0,bisect_right(self.times,t)-1)
        return self.beats[i]+(t-self.times[i])*self.tempos[i][1]/60

    def at(self, t):
        beat = self.beat(t)
        i = min(self.count-1,max(0,bisect_right(self.edges,beat)-1))
        return i+(beat-self.edges[i])/max(1e-9,self.edges[i+1]-self.edges[i])


class Sheet:
    def __init__(self, data):
        self.double = data['layout']=='dp'
        self.sdvx = data['layout']=='sdvx'
        # Keep wide VOLs visible in the printable chart as well. Only
        # reserve gutters on charts whose actual endpoints leave the lane.
        extent = max((max(-x,x-1) for row in data['lasers'] for x in row[3:5]),default=0)
        self.gutter = math.ceil(216*max(0,extent)) if self.sdvx else 0
        self.cols = 2 if self.double else max(1,(WIDTH-2*PAD)//(326+2*self.gutter))
        self.measures = Measures(data)
        self.count = self.measures.count
        self.rows = math.ceil(self.count/(GROUP*self.cols))
        self.per_page = self.cols*GROUP*ROWS
        self.pages = math.ceil(self.rows/ROWS)
        self.notes = self._group(data['notes'])
        self.lasers = self._group(data['lasers'])
        self.markers = [(self.measures.at(t),b) for t,b in self.measures.tempos]

    def _group(self, events):
        # Clip continuous objects at column boundaries. An instant on a
        # boundary belongs to the new column, never the preceding one.
        result = [[] for _ in range(math.ceil(self.count/GROUP))]
        pieces = 0
        for start, stop, *args in events:
            a,b = self.measures.at(start),self.measures.at(stop)
            first = int(a//GROUP)
            last = max(first,math.ceil(b/GROUP)-1)
            pieces += last-first+1
            if pieces > 500000:
                raise ValueError('谱面时间无效或超过 30 分钟')
            for col in range(first,min(last+1,len(result))):
                result[col].append((a-col*GROUP,b-col*GROUP,*args))
        return result

    def _header(self, p, info, row, rows):
        first = row*self.cols*GROUP+1
        last = min((row+rows)*self.cols*GROUP,self.count)
        _fill(p,0,0,WIDTH,HEADER,'#171e2c')
        _fill(p,0,0,6,HEADER,PINK if self.sdvx else ICE)
        _text(p,info['title'],30,34,865,30,bold=True)
        _text(p,info['artist'],31,72,860,19,MUTED)
        _text(p,info['label'],910,33,420,23,ICE,center=True,bold=True)
        _text(p,f"{info['bpm']} BPM    /    {first:03} – {last:03}",910,72,420,17,MUTED,center=True)

    def _column(self, p, index, height):
        # One deck spans 8 IIDX keys including the wider scratch. Both decks
        # in DP share the measure scale. The SDVX side strips are laser rails.
        if self.sdvx:
            widths,labels = [24]+[48]*4+[24],['L','A','B','C','D','R']
        else:
            widths,labels = [44]+[28]*7,['S',*'1234567']
            if self.double:
                widths += [28]*7+[44]
                labels += [*'1234567','S']
        x = 0
        xs = []
        for lane,(w,s) in enumerate(zip(widths,labels)):
            if self.double and lane==8:
                x += 14
            xs.append(x)
            base = ('#172431' if lane==0 else '#311a2b' if lane==5 else '#1e2638' if lane%2 else '#182031') if self.sdvx else (
                '#351c2a' if s=='S' else '#0b1020' if int(s)%2==0 else '#202839')
            _fill(p,x,-height,w,height,base)
            _line(p,x,0,x,-height,'#40506b')
            color = (ICE if lane==0 else PINK if lane==5 else MUTED) if self.sdvx else (PINK if s=='S' else MUTED)
            _text(p,s,x,17,w,14,color,center=True,bold=True)
            x += w
        _line(p,x,0,x,-height,'#40506b')
        for i in range(height//BAR):
            number = index*GROUP+i
            y = -i*BAR
            beats = self.measures.beats_in_bar(number)
            for j in range(1,beats*2):
                beat_y = y-BAR*j/(beats*2)
                _line(p,0,beat_y,x,beat_y,'#364156' if j%2==0 else '#282f42')
            _text(p,f'{number+1:03}',-64-self.gutter,y-13,57,16,FOREGROUND,center=True,bold=True)
            _line(p,-6,y,x,y,'#8190a5',1.6)
        _line(p,0,-height,x,-height,'#8190a5',1.5)
        top = -height
        begin = bisect_right(self.markers,(index*GROUP,))
        end = bisect_right(self.markers,(index*GROUP+height/BAR,))
        for beat,bpm in reversed(self.markers[begin:end]):
            pos = beat-index*GROUP
            if 0<=pos<height/BAR:
                y = -pos*BAR
                if pos%1 > .025:
                    _line(p,0,y,x,y,'#715c38')
                y = min(y-4,top+height-32) if top==-height else y-4
                if y >= top+8:
                    _text(p,bpm_label(bpm),-65-self.gutter,y,58,13,AMBER,center=True)
                    top = y+9
        p.save()
        p.setClipRect(QRectF(-3-self.gutter,-height-5,x+6+2*self.gutter,height+10))
        notes = self.notes[index]
        if self.sdvx:
            # Layer BT above FX even if one started in an earlier measure.
            notes = sorted(notes,key=lambda n:(n[2]<4,n[0]==n[1]))
        for a,b,lane in notes:
            fx = self.sdvx and lane>=4
            col = (1+2*(lane-4) if fx else lane+1) if self.sdvx else lane
            w = widths[col]*(2 if fx else 1)
            left = xs[col]
            color = (AMBER if fx else FOREGROUND) if self.sdvx else (
                PINK if lane in (0,15) else ICE if int(labels[col])%2==0 else FOREGROUND)
            y = -a*BAR
            if b>a:
                inset = 3 if fx else 6
                _fill(p,left+inset,-b*BAR,w-2*inset,(b-a)*BAR,'#944b11' if fx else '#45759b' if self.sdvx else '#554677')
                _line(p,left+inset,y,left+inset,-b*BAR,color,1.7)
                _line(p,left+w-inset,y,left+w-inset,-b*BAR,color,1.7)
                _fill(p,left+inset,-b*BAR-2,w-2*inset,5,color)
            _fill(p,left,y-5,w,10,'#070c15')
            _fill(p,left+1,y-3.5,w-2,7,color)
        if self.sdvx:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            for a,b,side,start,end in self.lasers[index]:
                color = PINK if side else ICE
                u,v = 12+216*start,12+216*end
                lo,hi = -a*BAR,-b*BAR
                halo = QColor(color)
                halo.setAlpha(112)
                for tone,weight in [(halo,20),(color,5)]:
                    p.setPen(QPen(QColor(tone),weight,Qt.PenStyle.SolidLine,Qt.PenCapStyle.RoundCap))
                    p.drawLine(QPointF(u,lo),QPointF(v,hi))
                if a==b and u!=v:
                    tip = math.copysign(min(11,abs(v-u)*.6),v-u)
                    p.setBrush(QColor(FOREGROUND))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawPolygon(QPolygonF([QPointF(v,hi),QPointF(v-tip,hi-7),QPointF(v-tip,hi+7)]))
        p.restore()

    def _row(self, p, row):
        step = (WIDTH-PAD*2)/self.cols
        for column in range(self.cols):
            index = self.cols*row+column
            remaining = self.count-index*GROUP
            if remaining<=0:
                break
            p.save()
            p.translate(PAD+column*step+68+self.gutter,HEIGHT+22)
            self._column(p,index,BAR*min(GROUP,remaining))
            p.restore()

    def render(self, info, page=0):
        if not 0 <= page < self.pages:
            raise ValueError('请选择有效谱面')
        offset = page*ROWS
        rows = min(ROWS,self.rows-offset)
        image = QImage(WIDTH,HEADER+rows*ROW,QImage.Format.Format_RGB888)
        image.fill(QColor(BG))
        with QPainter(image) as painter:
            self._header(painter,info,offset,rows)
            painter.translate(0,HEADER)
            for n in range(offset,offset+rows):
                self._row(painter,n)
                painter.translate(0,ROW)
        return image

    def export(self, info, target):
        """Stream one continuous PNG, keeping only a single row in memory."""
        target = Path(target)
        if target.suffix.lower() != '.png':
            raise ValueError('谱面图片请保存为 PNG')
        with target.open('xb') as output:
            def chunk(tag, payload):
                data = tag+payload
                output.write(struct.pack('>I',len(payload))+data+struct.pack('>I',zlib.crc32(data)))
            try:
                output.write(b'\x89PNG\r\n\x1a\n')
                chunk(b'IHDR',struct.pack('>IIBBBBB',WIDTH,HEADER+self.rows*ROW,8,2,0,0,0))
                encoder = zlib.compressobj(4)
                for row in range(-1,self.rows):
                    image = QImage(WIDTH,HEADER if row<0 else ROW,QImage.Format.Format_RGB888)
                    image.fill(QColor(BG))
                    with QPainter(image) as p:
                        if row<0:
                            self._header(p,info,0,self.rows)
                        else:
                            self._row(p,row)
                    raw = image.constBits()
                    block = b''.join(b'\0'+raw[i:i+WIDTH*3] for i in range(0,len(raw),image.bytesPerLine()))
                    packed = encoder.compress(block)
                    if packed:
                        chunk(b'IDAT',packed)
                chunk(b'IDAT',encoder.flush())
                chunk(b'IEND',b'')
            except BaseException:
                output.close()
                target.unlink(missing_ok=True)
                raise
