"""End-to-end chart export with synthetic pixels, cues and audio."""
from pathlib import Path
import mmap
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import wave

import imageio_ffmpeg
from PySide6.QtGui import QImage

from iidxviewer.service import ResourceService


class _Cue:
    def __init__(self, audio, version, result=None, *, size):
        self.size = size
        self.duration = self.picture_seconds = .1
        self.color = 0xff00ff00 if result else 0xffff0000
        self.audio = audio

    def render(self, at):
        if at > .001:
            return None
        image = QImage(*self.size,QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(self.color)
        return image

    def sound(self, cache, crew):
        return self.audio

    def close(self):
        pass


class ChartMovieTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.song = self.folder/'song.wav'
        self.target = self.folder/'preview.mp4'
        with wave.open(str(self.song),'wb') as file:
            file.setparams((1,2,48000,0,'NONE',''))
            file.writeframes(b'\x00\x18\x00\x18\x00\xe8\x00\xe8'*4800)
        self.backend = ResourceService(self.folder)
        self.addCleanup(self.backend.close)
        self.backend.package = unittest.mock.Mock()
        self.backend.prepare_song = lambda _: {'path':str(self.song)}
        self.request = dict(method='chart_movie_open',target=str(self.target),fps=60,size=480,rate=2)

    def send(self, action, token, **options):
        return self.backend.dispatch(dict(method='chart_movie_'+action,token=token,**options))

    def movie(self, colors=None):
        info = self.backend.dispatch(self.request)
        token = info['token']
        times = []
        if self.request.get('stage'):
            for clip in (self.backend.chart_movie.intro,self.backend.chart_movie.outro):
                self.assertEqual(clip.size,(info['width'],info['height']))
        self.scene_times = []
        with open(info['path'],'r+b') as handle, mmap.mmap(handle.fileno(),0) as shared:
            size = info['width']*info['height']
            self.assertEqual(len(shared),size*8)
            frame = info
            for i in range(info['frames']):
                self.assertEqual(frame['index'],i)
                times.append((frame['time'],frame['lead']))
                self.scene_times.append(frame['scene_time'])
                start = (i%2)*size*4
                pixel = colors[i] if colors else b'\xff\x00\x00\xff'
                shared[start:start+size*4] = pixel*size
                frame = info['next'] if not i else self.send('frame',token,index=i-1)
            self.send('frame',token,index=i)
        self.assertFalse(self.target.exists())
        result = self.send('finish',token)
        self.assertFalse(Path(info['path']).exists())
        self.assertEqual(result['frames'],len(times))
        return times

    def decode(self,*args):
        return subprocess.check_output([imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-i',str(self.target),
                                        *args,'pipe:1'])

    def test_rate_audio_and_first_last_frames(self):
        with patch('iidxviewer.sdvx_hud.TransitionSequence',_Cue):
            self.request.update(stage=dict(audio=str(self.song),version=7,ready=True,result='perfect'),
                                play_end=.3)
            times = self.movie()
        self.assertEqual(len(times),21)
        self.assertEqual(times[0],(0,.1))
        self.assertEqual(times[6],(0,0))
        self.assertAlmostEqual(times[15][0],.3)
        self.assertEqual(times[-1],(.4,0))
        self.assertAlmostEqual(self.scene_times[-1],(20/60-.1)*2)
        self.assertGreater(self.scene_times[-1],times[-1][0])
        pixels = self.decode('-vf','scale=1:1','-pix_fmt','rgb24','-f','rawvideo')
        self.assertEqual(len(pixels),len(times)*3)
        for index,channel in [(0,0),(5,0),(6,2),(14,2),(15,1),(20,1)]:
            self.assertGreater(pixels[index*3+channel],210)
        samples = self.decode('-ar','48000','-ac','1','-f','s16le')
        self.assertAlmostEqual(len(samples)/96000,.35,delta=.022)
        self.assertTrue(any(samples[:3000]) and any(samples[-4000:]))

    def test_adjacent_frames_in_flight_keep_their_order(self):
        for count in (1,2,7,10):
            with self.subTest(count=count):
                self.target = self.folder/f'{count}.mp4'
                self.request.update(target=str(self.target))
                with wave.open(str(self.song),'wb') as file:
                    file.setparams((1,2,48000,0,'NONE',''))
                    file.writeframes(b'\0\0'*(1600*count))
                colors = [bytes((n,n,n,255)) for n in range(20,20+20*count,20)]
                self.assertEqual(len(self.movie(colors)),count)
                pixels = self.decode('-vf','crop=2:2:120:120','-pix_fmt','rgb24','-f','rawvideo')
                self.assertEqual(len(pixels),count*12)
                # Color-range tags differ across hardware and software encoders.
                self.assertLess(pixels[0],40)
                for previous,current in zip(pixels[::12],pixels[12::12]):
                    self.assertGreater(current,previous+10)

    def test_order_cancellation_and_output_protection(self):
        self.backend.protected_roots.add(self.folder/'game')
        with self.assertRaisesRegex(ValueError,'游戏目录'):
            self.backend.dispatch(dict(self.request,target=str(self.folder/'game'/'x.mp4')))
        result = self.backend.dispatch(self.request)
        with self.assertRaises(ValueError):
            self.send('frame','stale',index=0)
        with self.assertRaises(ValueError):
            self.send('frame',result['token'],index=2)
        with self.assertRaises(ValueError):
            self.send('finish',result['token'])
        self.assertFalse(self.target.exists())
        self.assertFalse(Path(result['path']).exists())
        result = self.backend.dispatch(self.request)
        self.send('cancel',result['token'])
        self.assertFalse(Path(result['path']).exists())
        self.target.write_bytes(b'existing file')
        with self.assertRaises(FileExistsError):
            self.backend.dispatch(self.request)
        self.assertEqual(self.target.read_bytes(),b'existing file')

    def test_iidx_combines_selected_image_with_chart(self):
        image = QImage(40,48,QImage.Format.Format_RGB32)
        image.fill(0xff00ff00)
        path = self.folder/'layer.png'
        self.assertTrue(image.save(str(path)))
        self.request.update(options=dict(layer_path=str(path)),fps=120)
        with patch.object(self.backend,'song_timing',return_value=((),())):
            times = self.movie()
        self.assertEqual(len(times),24)
        for x,channel in ((212,1),(640,2)):
            pixels = self.decode('-vf',f'crop=16:16:{x}:222,scale=1:1','-pix_fmt','rgb24','-f','rawvideo')
            self.assertGreater(pixels[channel],210)
