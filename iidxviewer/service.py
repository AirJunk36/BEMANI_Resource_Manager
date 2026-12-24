"""Platform-neutral resource operations; all game access is read-only."""
from collections import OrderedDict
from io import BytesIO
from pathlib import Path
import shutil
import gc
import subprocess
import sys

from PIL import Image

from .exporting import check_destination, export_animation, original_audio, safe_name, write_new, native_animation, crop_frame
from .render import SceneRenderer
from .resources import audio_assets, media_suffix, open_package, scan, unwrap_media
from .editing import Editor, expand_tracks
from .frames import SharedFrames
from .engines import detect
from .native_memory import native_scope


class ResourceService:
    def __init__(self, cache):
        self.cache = Path(cache)
        self.package = None
        self.root = None
        self.protected_roots = set()
        self.renderers = {}
        self.frames = OrderedDict()
        self.serial = 0
        self.package_id = 0
        self.editor = Editor(self.cache)
        self.original_path = None
        self.selected_asset = None
        self.edit_notice = ""
        self.gpu = None
        self.gpu_attempted = False
        self.gpu_error = ""
        self.shared = None
        self.raw_frames = OrderedDict()
        self.engine = None
        self.inspection_dll = None
        self.inspection_dll_error = None
        self.layer_controls = {}
        self.previews = OrderedDict()
        self.pending_delete = set()
        self.song_previews = OrderedDict()
        self.song_details = None
        self.skin_atlases = OrderedDict()
        self.iidx_atlases = OrderedDict()
        self.hud_atlases = OrderedDict()
        self.profile_atlases = OrderedDict()
        self.ready = self.ready_key = None
        self.song_visual = None
        self.chart_movie = None

    def clear_song_previews(self):
        if self.song_details is not None:
            self.song_details.close()
            self.song_details = None
        for reply in self.song_previews.values():
            self.pending_delete.add(Path(reply['path']))
        self.song_previews.clear()
        self.prune_previews()

    def prepare_song(self, request):
        from .song import export_song
        from . import preview_cache
        from .sdvx import render_input, render, sample_banks
        context = request.get('context_path') or self.original_path
        sdvx = render_input(context, request)
        chart_path = request.get('chart_path')
        stamp = Path(chart_path).stat().st_mtime_ns if chart_path else None
        if sdvx:
            shared = self.song_cache_key(request,'audio')
            key = ('sdvx',self.package_id,shared)
        else:
            shared = None
            key = ('audio',self.package_id,request.get('bank'),int(request['chart']),chart_path,stamp)
        if key not in self.song_previews:
            target = self.file('.wav')
            shared = shared or self.song_cache_key(request,'audio')
            reply=preview_cache.get(shared,target)
            if reply is None:
                if sdvx:
                    source, chart = sdvx
                    audio = self.editor.path(source.audio) if Path(context) != source.audio else self.package.path
                    fx = request.get('sdvx_fx',True)
                    bank, slams = sample_banks(source.audio) if fx else (None,None)
                    reply = render(audio,chart,target,self.cache,fx,bank,request.get('sdvx_run'),slam_bank=slams)
                else:
                    reply = export_song(self.package,context,target,self.cache,request.get('bank'),int(request['chart']),chart_path)
                preview_cache.put(shared,reply)
            reply.update(kind='audio')
            self.song_previews[key] = reply
        self.song_previews.move_to_end(key)
        while len(self.song_previews) > 3:
            _, old = self.song_previews.popitem(last=False)
            self.pending_delete.add(Path(old['path']))
        self.prune_previews()
        return self.song_previews[key]

    def prepare_song_movie(self, request):
        import json
        from .media_export import song_movie
        from . import preview_cache
        audio = self.prepare_song(request)
        options = dict(request.get('options',{}))
        stamps = [(name,Path(options[name]).stat().st_mtime_ns) for name in ['bga_path','layer_path'] if options.get(name)]
        key = ('video',audio['path'],json.dumps(options,sort_keys=True),tuple(stamps))
        if key not in self.song_previews:
            notes, measures = self.song_timing(request, options)
            target=self.file('.mp4');shared=self.song_cache_key(request,'video',options,stamps)
            reply=preview_cache.get(shared,target)
            if reply is None:
                reply = song_movie(audio['path'],target,self.cache,options,notes,measures)
                preview_cache.put(shared,reply)
            reply.update(kind='video')
            self.song_previews[key] = reply
        self.song_previews.move_to_end(key)
        while len(self.song_previews) > 3:
            _, old = self.song_previews.popitem(last=False)
            self.pending_delete.add(Path(old['path']))
        self.prune_previews()
        return dict(self.song_previews[key], audio_path=audio["path"])

    def song_timing(self, request, options):
        if options.get('layer_path'):
            from .song import source, judgement_timing
            from .sdvx_chart import song_source
            context = request.get('context_path') or self.original_path
            if song_source(context) is not None:
                return (), ()
            chart = int(request['chart'])
            _, _, data = source(self.package, context, request.get('bank'), request.get('chart_path'), chart=chart)
            if data is not None:
                notes, measures, end = judgement_timing(data, chart, context)
                options['_chart_end'] = end
                return notes, measures
        return (), ()

    def close_song_visual(self):
        if self.song_visual is not None:
            visual, self.song_visual = self.song_visual, None
            visual.close()

    def open_song_visual(self, request):
        self.close_song_visual()
        options = dict(request.get('options', {}))
        if not (options.get('bga_path') or options.get('layer_path')):
            return {}
        from .song_preview import SongPreview
        notes, measures = self.song_timing(request, options)
        self.song_visual = SongPreview(self.cache, options, notes, measures)
        return dict(outcome_end=self.song_visual.outcome_end, poor_duration=self.song_visual.poor_duration)

    def song_visual_frame(self, request):
        gauge = request.get('gauge')
        if gauge is not None:
            gauge = float(gauge)
            if not 0 <= gauge <= 100:
                raise ValueError('血量范围为 0–100')
        poor = request.get('poor_seconds')
        image = self.song_visual.render(float(request['seconds']), None if poor is None else float(poor),
                                        gauge, bool(request.get('seek'))) if self.song_visual else None
        if image is None:
            return {'kind': 'unchanged'}
        if self.shared is None:
            self.shared = SharedFrames(self.cache)
        return self.shared.write(image, getattr(self.song_visual, 'foreground', None))

    def song_keysound(self, request):
        from .song import keysounds, note_keysound, source
        context = request.get('context_path') or self.original_path
        chart = int(request['chart'])
        _, bank, data = source(self.package, context, request.get('bank'), request.get('chart_path'), chart=chart)
        if data is None:
            raise ValueError('缺少配套 .1 谱面')
        result = note_keysound(data, chart, context, int(request['note']))
        sounds = keysounds(self.package, bank)
        sample = result['sample']
        if sample > len(sounds):
            raise ValueError(f'音频包缺少第 {sample} 个键音，请选择配套音频包')
        asset = sounds[sample-1]
        if 'path' in bank:
            path = Path(bank['path'])
            preview = self.preview_asset(('keysound', path, path.stat().st_mtime_ns, sample), asset)
        else:
            index = next(i for i, track in enumerate(self.package.assets) if track is asset)
            preview = self.asset(index)
        return dict(preview, **result, name=asset.name)

    def song_cache_key(self,request,kind,options=None,stamps=()):
        import hashlib
        from .song import source
        from .preview_cache import key
        from .sdvx import render_input, sample_banks
        context=request.get('context_path') or self.original_path
        files=[self.package.path,*self.package.source_files]
        files.extend(options[name] for name in ['bga_path','layer_path'] if options and options.get(name))
        if sdvx := render_input(context,request):
            game, chart = sdvx
            fx = request.get('sdvx_fx',True)
            files.extend([chart,self.editor.path(game.audio)])
            if fx:
                files.extend(bank for bank in sample_banks(game.audio) if bank is not None)
            return key(kind,files,['sdvx-judged',str(context),fx,request.get('sdvx_run') if fx else None,options,stamps])
        chart = int(request['chart'])
        _, chosen, data = source(self.package, context, request.get('bank'), request.get('chart_path'), chart=chart)
        if 'path' in chosen:
            files.append(chosen['path'])
        return key(kind,files,[str(context),chosen['id'],chart,hashlib.sha256(data or b'').hexdigest(),options,stamps])

    def clear_renderers(self, *, keep_frames=False):
        if self.package and self.package.afp_resolver:
            self.package.afp_resolver.stop_prefetch()
        for renderer in self.renderers.values():
            renderer.close()
        self.renderers.clear()
        if not keep_frames:
            self.raw_frames.clear()

    def _remember_frame(self, key, image):
        # Animation frames and stills share one bounded decoded cache.
        self.raw_frames[key] = image
        total = sum(frame.sizeInBytes() for frame in self.raw_frames.values())
        while len(self.raw_frames) > 24 or total > 64*1024*1024:
            total -= self.raw_frames.popitem(last=False)[1].sizeInBytes()

    def prune_previews(self, all=False):
        while self.previews and (all or len(self.previews) > 8 or
                                 sum(item.get('bytes', 0) for item in self.previews.values()) > 64*1024*1024):
            _, reply = self.previews.popitem(last=False)
            path = Path(reply['path'])
            if path.parent == self.cache and path.name.startswith('asset_'):
                self.pending_delete.add(path)
        for path in list(self.pending_delete):
            try:
                path.unlink(missing_ok=True); self.pending_delete.remove(path)
            except OSError:
                pass  # A native player may still be closing its previous file.

    def close_chart_movie(self):
        if self.chart_movie is not None:
            movie, self.chart_movie = self.chart_movie, None
            movie.close()

    def chart_movie_request(self, request):
        from .chart_movie import ChartMovie
        method = request['method']
        if method == 'chart_movie_open':
            if self.chart_movie:
                raise ValueError('正在导出 MP4…')
            self.chart_movie = ChartMovie()
            try:
                return self.chart_movie.open(self, request)
            except Exception:
                self.close_chart_movie()
                raise
        if not self.chart_movie or request.get('token') != self.chart_movie.token:
            raise ValueError('预览未生成')
        if method == 'chart_movie_frame':
            return self.chart_movie.accept(self, int(request['index']))
        try:
            if method == 'chart_movie_finish':
                return self.chart_movie.finish()
            return {}
        finally:
            self.close_chart_movie()

    def close_package(self):
        self.close_chart_movie()
        self.close_song_visual()
        if self.package:
            self.package.close()
            self.package = None

    def close(self):
        self.clear_song_previews()
        self.clear_renderers()
        self.layer_controls.clear()
        self.prune_previews(all=True)
        self.close_package()
        if self.ready is not None:
            self.ready.close()
            self.ready = self.ready_key = None
        self.raw_frames.clear()
        if self.gpu:
            self.gpu.close(); self.gpu = None
        if self.shared:
            self.shared.close(); self.shared = None

    shutdown = close

    def new_renderer(self, animation, renderer="gpu"):
        drawing = self._new_renderer(animation, renderer)
        index = next(i for i, a in enumerate(self.package.animations) if a is animation)
        drawing.scene.controls = self.controls(index)
        return drawing

    def controls(self, index):
        from .layers import LayerControls
        if not 0 <= index < len(self.package.animations):
            raise ValueError('请选择动画')
        if index not in self.layer_controls:
            for old in list(self.layer_controls):
                if len(self.layer_controls) < 8:
                    break
                if not self.layer_controls[old].hidden:
                    del self.layer_controls[old]
            if self.package.format=='live2d':
                from .live2d import LiveLayers
                self.layer_controls[index]=LiveLayers(self.package,self.package.animations[index])
            else:self.layer_controls[index] = LayerControls(self.package, self.package.animations[index])
        return self.layer_controls[index]

    def animation_layers(self, index, frame=0):
        control = self.controls(index)
        drawing = next((d for (i, _), d in self.renderers.items() if i == index), None)
        if drawing is None:
            self.clear_renderers()
            drawing = self.renderers[index, 'cpu'] = self.new_renderer(self.package.animations[index], 'cpu')
        frame = max(0, min(frame, drawing.animation.length - 1))
        control.discover(drawing.scene, frame)
        return dict(control.info(), package_id=self.package_id)

    def pick_layer(self, request):
        from .picking import pick
        if request.get('package_id', self.package_id) != self.package_id:
            raise ValueError('素材已切换，请重试')
        index, mode = int(request['animation']), request.get('renderer', 'gpu')
        if mode not in {'cpu','gpu'}:
            raise ValueError('请选择 CPU 或 GPU 渲染')
        control = self.controls(index)
        key = index, mode
        if key not in self.renderers:
            self.clear_renderers()
            self.renderers[key] = self.new_renderer(self.package.animations[index], mode)
        drawing = self.renderers[key]
        frame = max(0, min(int(request.get('frame', 0)), drawing.animation.length-1))
        selected, bounds = pick(drawing.scene, frame, float(request['u']), float(request['v']))
        control.discover(drawing.scene, frame)
        while selected and selected not in control.rows:
            selected = selected.rpartition('/')[0]
        return dict(control.info(), package_id=self.package_id, selected=selected, bounds=bounds if selected else None)

    def _new_renderer(self, animation, renderer="gpu"):
        scene = None
        if self.package.format == 'live2d':
            from .live2d import LiveScene
            scene = LiveScene(self.package, animation)
        if renderer == 'gpu' and not self.gpu_attempted:
            self.gpu_attempted = True
            try:
                from .gpu import GpuDevice
                self.gpu = GpuDevice()
            except Exception as error:
                self.gpu_error = str(error)
                print("GPU unavailable: " + self.gpu_error, file=sys.stderr)
        if renderer == 'gpu' and self.gpu:
            from .gpu import GpuSceneRenderer
            return GpuSceneRenderer(self.package, animation, self.gpu, scene)
        return SceneRenderer(self.package, animation, scene)

    def file(self, suffix):
        self.serial += 1
        return self.cache / f"asset_{self.serial}{suffix}"

    def animation_info(self, i, a):
        from .afp_hosts import canvas
        rect = canvas(self.package,a)
        return {"id": i, "name": a.name, "name_label": getattr(a, "name_label", ""), "length": a.length, "fps": a.movie.fps, "width": rect[1] - rect[0], "height": rect[3] - rect[2], "warnings": sorted(a.movie.warnings)}

    def asset_info(self, i, a):
        return {"id": i, "name": a.name, "kind": a.kind, "size": a.size or len(a.payload or b""), "details": a.details,
                "replaceable": a.edit_target is not None}

    @property
    def change_count(self):
        session = self.editor.session(self.original_path)
        if self.package.format=='live2d':return len(self.package.archive.history)
        return len(session.steps) if session else 0

    def info(self):
        p = self.package;changes=self.change_count
        from .sdvx_chart import song_source
        sdvx = song_source(self.original_path or p.path)
        song_preview = sdvx is not None
        if not sdvx and p.format not in {'live2d','vox'}:
            from .song import source, charts
            try:
                _,_,data = source(p,self.original_path or p.path)
                from .musicdb import song_id
                song_preview = bool(charts(data)) if data is not None else song_id(self.original_path or p.path) is not None and not p.path.stem.lower().endswith('_pre')
            except (ValueError,OSError,KeyError):
                pass
        from .sdvx_metadata import labels
        title = labels(sdvx.audio if sdvx else self.original_path or p.path, allow_external=bool(sdvx))
        if title is None:
            from .musicdb import song_labels
            title = song_labels(self.original_path or p.path)
        return {**title,"path": str(self.original_path or p.path), "assets": [self.asset_info(i, a) for i, a in enumerate(p.assets)], "animations": [self.animation_info(i, a) for i, a in enumerate(p.animations)], "warnings": p.warnings,
                "modified": changes > 0, "change_count": changes, "can_undo": changes > 0,
                "selected_asset": self.selected_asset, "edit_notice": self.edit_notice, "engine": self.engine,"format":p.format,"song_preview":song_preview,
                "sdvx_song":bool(sdvx),
                "external_assets":p.afp_resolver.settings.info() if p.afp_resolver else None}

    def open(self, path, *, origin=None, external=None):
        path = Path(path).resolve()
        package = open_package(self.editor.path(path), origin=origin or path, external=external)
        if not path.is_relative_to(self.cache.resolve()):
            self.protected_roots.add(path.parent)
        self.engine = detect(path, package.format)
        if package.format=='live2d':self.engine=dict(family='Live2D',library=None)
        self.original_path = path
        self.selected_asset = None
        self.edit_notice = ""
        self.accept_package(package)
        return self.info()

    def accept_package(self, package):
        collect_archive = bool(self.package and (self.package.animations or len(self.package.assets) >= 64))
        self.clear_song_previews()
        self.close_package()
        self.package = package
        self.package_id += 1
        self.inspection_dll = None
        self.inspection_dll_error = None
        self.prune_previews(all=True)
        self.layer_controls.clear()
        self.clear_animation_previews()
        # Collect cycles from a large archive immediately, but don't walk the
        # entire Python heap on every click through a folder of simple files.
        if collect_archive or self.package_id % 16 == 0:
            gc.collect()

    def clear_animation_previews(self):
        self.clear_renderers()
        if self.gpu:
            self.gpu.reset_textures()
        for old, _ in self.frames.values():
            try:
                old.unlink(missing_ok=True)
            except OSError:
                pass
        self.frames.clear()

    def external_assets(self, request, *, apply=False):
        resolver = self.package.afp_resolver
        if resolver is None:
            raise ValueError("此素材包不支持外部素材")
        if not apply:
            return dict(candidates=resolver.candidates(), **resolver.settings.info())
        settings = resolver.selection(request.get("external_assets"))
        if settings.mode == "manual":
            offered = {item["path"] for item in resolver.candidates()}
            if any(str(path) not in offered or not path.is_file() for path in settings.paths):
                raise ValueError("请选择列表中的外部素材")
        if settings != resolver.settings:
            self.clear_animation_previews()
            resolver.configure(settings)
            self.package_id += 1
            for animation in self.package.animations:
                animation.__dict__.pop("length", None)
            hidden = {index: control.hidden for index, control in self.layer_controls.items() if control.hidden}
            self.layer_controls.clear()
            for index, layers in hidden.items():
                self.controls(index).hidden.update(layers)
        return dict(external_assets=resolver.settings.info(),
                    animations=[self.animation_info(i, animation) for i, animation in enumerate(self.package.animations)])

    def replace(self, request):
        scope = request.get("scope", "asset")
        if scope not in {"asset", "file"}:
            raise ValueError("替换范围无效")
        asset = None
        if scope == "asset":
            index = int(request["asset"])
            if not 0 <= index < len(self.package.assets):
                raise ValueError("请选择可替换的素材")
            asset = self.package.assets[index]
        candidate, selected, messages = self.editor.replace(self.original_path, self.package, asset, request["source"], scope == "file")
        self.accept_package(candidate)
        self.selected_asset = selected
        self.edit_notice = "\n".join(["已替换", *messages])
        return self.info()

    def render(self, index, frame, full=False, transport="png", resolution=None, renderer="gpu"):
        if renderer not in {"cpu", "gpu"}:
            raise ValueError("请选择 CPU 或 GPU 渲染")
        presets = {480: (640, 480), 720: (1280, 720), 1080: (1920, 1080),
                   "480p": (640, 480), "720p": (1280, 720), "1080p": (1920, 1080),
                   "720p-portrait": (720, 1280), "1080p-portrait": (1080, 1920)}
        if resolution is not None and resolution not in presets:
            raise ValueError("请选择有效的预览分辨率")
        renderer_key = index, renderer
        if renderer_key not in self.renderers:
            # Bound renderer caches when switching between hundreds of animations.
            self.clear_renderers(keep_frames=True)
            self.renderers[renderer_key] = self.new_renderer(self.package.animations[index], renderer)
        drawing = self.renderers[renderer_key]
        frame = max(0, min(frame, drawing.animation.length - 1))
        key = self.package_id, index, frame, full, resolution, renderer, self.controls(index).revision
        rect = getattr(drawing,'rect',drawing.animation.movie.rect)
        w, h = max(1, rect[1]-rect[0]), max(1, rect[3]-rect[2])
        bounds = presets.get(resolution)
        scale = min(1, bounds[0]/w, bounds[1]/h) if bounds else min(1, 1200/max(w,h))
        size = None if full else (max(1, round(w*scale)), max(1, round(h*scale)))
        hardware = hasattr(drawing, "device")
        renderer_info = self.gpu.info if hardware else {"hardware": False, "api": "CPU", "reason": self.gpu_error if renderer == "gpu" else ""}
        if transport == "shared" and not full:
            if key in self.raw_frames:
                self.raw_frames.move_to_end(key)
                image = self.raw_frames[key]
            else:
                image = drawing.render(frame, size)
                if hardware and self.gpu.readback_failed:
                    # Let a later seek retry the GPU for this frame.
                    renderer_info = {"hardware": False, "api": "CPU", "reason": "GPU 帧回读不完整"}
                else:
                    self._remember_frame(key, image)
            if self.shared is None:
                self.shared = SharedFrames(self.cache)
            reply = self.shared.write(image)
            resolver = self.package.afp_resolver
            if resolver and drawing.animation.length > 1:
                if not getattr(drawing, "prefetched", False):
                    resolver.prefetch(drawing.animation)
                    drawing.prefetched = True
                elif renderer_info["hardware"]:
                    self.gpu.stage_texture(resolver)
            reply.update(frame=frame, warnings=sorted(drawing.issues)+self.package.warnings, renderer=renderer_info)
            return reply
        if key in self.frames:
            self.frames.move_to_end(key)
            path, renderer_info = self.frames[key]
        else:
            im = drawing.render(frame, size)
            if hardware and self.gpu.readback_failed:
                renderer_info = {"hardware": False, "api": "CPU", "reason": "GPU 帧回读不完整"}
            path = self.file(".png")
            if not im.save(str(path), "PNG"):
                raise ValueError("无法保存临时预览")
            self.frames[key] = path, renderer_info
            while len(self.frames) > 180:
                _, (old, _) = self.frames.popitem(last=False)
                old.unlink(missing_ok=True)
        return {"kind": "image", "path": str(path), "frame": frame, "warnings": sorted(drawing.issues) + self.package.warnings, "renderer": renderer_info}

    def asset(self, index, transport=None):
        asset = self.package.assets[index]
        if transport != 'shared' or asset.kind not in {'图片', '图集'}:
            return self.preview_asset(index, asset)
        from .render import qimage
        from PySide6.QtGui import QImage
        key = ('image', self.package_id, index)
        if key in self.previews:
            self.previews.move_to_end(key)
            return self.previews[key]
        if key in self.raw_frames:
            self.raw_frames.move_to_end(key)
            image = self.raw_frames[key]
        else:
            source = asset.image()
            w, h = source.size
            if max(w, h) > 8192 or w*h > 4096**2:
                path = self.file('.png')
                source.save(path, compress_level=1)
                reply = dict(kind='image', path=str(path), width=w, height=h, warnings=[])
                self.previews[key] = reply
                self.prune_previews()
                return reply
            image = qimage(source).convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
            if w*h > SharedFrames.MAX_PIXELS:
                # Keep the animation ring small. Oversized stills get a private,
                # read-only native mapping and retain their original dimensions.
                path = self.file('.bgra')
                path.write_bytes(image.constBits())
                reply = dict(kind='raw', path=str(path), width=w, height=h, offset=0,
                             stride=w*4, bytes=w*h*4, pixel_format='BGRA8_PREMULTIPLIED', warnings=[])
                self.previews[key] = reply
                self.prune_previews()
                return reply
            self._remember_frame(key, image)
        if self.shared is None:
            self.shared = SharedFrames(self.cache)
        return self.shared.write(image)

    def preview_asset(self, key, asset):
        if key in self.previews:
            self.previews.move_to_end(key)
            return self.previews[key]
        reply = self._asset(asset)
        if reply.get('kind') in {'image', 'audio', 'video'} and 'path' in reply:
            self.previews[key] = reply
            self.prune_previews()
        return reply

    def _asset(self, asset):
        if isinstance(asset.source, Path) and asset.source.suffix.lower() in {'.mp4', '.wav', '.mp3', '.m4a'} and asset.kind in {'音频', '视频'}:
            return dict(kind='video' if asset.kind == '视频' else 'audio', path=str(asset.source), warnings=[])
        if asset.kind == "文件" and isinstance(asset.source, Path) and not asset.name.lower().endswith(".ifs"):
            if asset.source.suffix.lower() == '.vox':
                from .sdvx_chart import read_text
                return dict(kind='text',text=read_text(asset.source),warnings=self.package.warnings)
            text_file = asset.name.lower().endswith((".xml", ".txt", ".json"))
            with asset.source.open("rb") as source:
                head = source.read(150000 if text_file else 2048)
            text = head.decode("utf8", "replace") if text_file else head.hex(" ")
            return {"kind": "text", "text": text, "warnings": self.package.warnings}
        if asset.kind in {"图片", "图集"}:
            path = self.file(".png")
            image = asset.image()
            image.save(path)
            return {"kind": "image", "path": str(path), "width": image.width, "height": image.height, "warnings": []}
        data = asset.read() if asset.kind!='音频包' else None
        if asset.kind in {"音频", "视频"}:
            blob = unwrap_media(data)
            # ASF Video Media GUID; S3V can contain audio or video.
            video = asset.kind == "视频" or b"\xc0\xef\x19\xbc\x4d\x5b\xcf\x11\xa8\xfd\x00\x80\x5f\x5c\x44\x2b" in blob[:65536]
            suffix = media_suffix(blob, Path(asset.name).suffix)
            source = self.file(suffix)
            source.write_bytes(blob)
            if video and suffix == ".mp4":
                output = source
            else:
                output = self.file(".mp4" if video else ".wav")
                import imageio_ffmpeg
                executable = shutil.which("ffmpeg") or imageio_ffmpeg.get_ffmpeg_exe()
                argv = [executable, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(source)]
                argv += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart"] if video else ["-vn", "-c:a", "pcm_s16le"]
                try:
                    result = subprocess.run(argv + [str(output)], capture_output=True, timeout=300, creationflags=subprocess.CREATE_NO_WINDOW if __import__("os").name == "nt" else 0)
                except BaseException:
                    output.unlink(missing_ok=True)
                    raise
                finally:
                    source.unlink(missing_ok=True)
                if result.returncode:
                    output.unlink(missing_ok=True)
                    raise ValueError("媒体转换失败：" + result.stderr.decode("utf8", "replace")[-1500:])
            return {"kind": "video" if video else "audio", "path": str(output), "warnings": []}
        if asset.kind == "音频包":
            tracks = expand_tracks(self.package, asset)
            indexes={id(a):i for i,a in enumerate(self.package.assets)}
            return {"kind": "tracks", "assets": [self.asset_info(indexes[id(a)],a) for a in tracks]}
        if asset.name.lower().endswith(".ifs"):
            path = self.file(".ifs")
            path.write_bytes(data)
            return {"kind": "package", "package": self.open(path)}
        text = data[:150000].decode("utf8", "replace") if asset.name.endswith((".xml", ".txt", ".json")) else data[:2048].hex(" ")
        return {"kind": "text", "text": text, "warnings": self.package.warnings}

    def destination(self, value):
        for root in self.protected_roots:
            check_destination(value, root)
        return check_destination(value, self.root)

    def inspect_animation(self, index, probe=True):
        if not 0 <= index < len(self.package.animations):
            raise ValueError('请选择动画')
        if probe and self.inspection_dll is None:
            self.inspection_dll_error = None
            library = (self.engine or {}).get('library')
            try:
                if not library:
                    raise ValueError('未找到可用的 AFP 运行库')
                from .dll_inspection import inspect_package
                self.inspection_dll = inspect_package(self.package, library['path'])
            except Exception as error:
                self.inspection_dll_error = str(error)
        from .animation_inspection import describe, text_report
        report = describe(self.package, self.package.animations[index], self.original_path,
                          self.engine, self.inspection_dll, self.inspection_dll_error)
        return dict(kind='inspection', text=text_report(report), report=report)

    @native_scope()
    def dispatch(self, request):
        method = request.get("method")
        if method in ('chart_movie_open','chart_movie_frame','chart_movie_finish','chart_movie_cancel'):
            return self.chart_movie_request(request)
        if method == "iidx_skin":
            from .iidx_editions import detect
            from .iidx_skin import build_skin, _sources
            rows = detect(Path(request['audio']))
            slot = request.get('slot')
            theme = next((row for row in rows if not slot or row['slot'] == slot), None)
            if theme is None:
                raise ValueError('未找到配套素材')
            settings = {name:int(request.get(name,0)) for name in ('judge','turn','lane')}
            settings['graph'] = request.get('graph') is True
            folder, version, frame = theme['directory'], theme['version'], theme['frame']
            files = _sources(folder,version,frame,**settings)
            key = folder, version, tuple(settings.values()), tuple((p,p.stat().st_mtime_ns) for p in files.values())
            cache = self.iidx_atlases
            if key not in cache or not Path(cache[key]['path']).is_file():
                result = build_skin(folder,self.cache,version,frame,**settings)
                if not result:
                    raise ValueError('未找到配套素材')
                cache[key] = result
                if len(cache) > 3:
                    old = cache.popitem(last=False)[1]
                    if not any(row['path']==old['path'] for row in cache.values()):
                        try:
                            Path(old['path']).unlink(missing_ok=True)
                        except OSError:
                            pass
            cache.move_to_end(key)
            return cache[key]
        if method == "sdvx_skin":
            from .sdvx_skin import read_skin
            return read_skin(request["audio"], self.cache, request.get("version", 0), self.skin_atlases,
                             turns=request.get('turns') is True)
        if method == "sdvx_profile":
            from .sdvx_profile import build_profile
            args = (int(request.get("avatar",1)),str(request.get("player_id","PLAYER"))[:24],
                    int(request.get("rank",0)),float(request.get("vf",0.0)),
                    str(request.get("challenge","none")),request.get("retry","none"),
                    int(request.get("crew",-1)),str(request.get("style","enjoy")),int(request.get("difficulty",0)),
                    tuple(float(n) for n in (request.get("radar") or [])[:6]),int(request.get("title_id",-1)))
            audio, version = Path(request["audio"]), int(request.get("version",0))
            key = (audio, version, *args)
            if key not in self.profile_atlases or -2 in (args[0],args[2],args[6],args[10]):
                self.profile_atlases[key] = build_profile(audio,version,self.cache,*args)
            self.profile_atlases.move_to_end(key)
            while len(self.profile_atlases) > 4:
                old = self.profile_atlases.popitem(last=False)[1]
                if not any(entry["path"]==old["path"] for entry in self.profile_atlases.values()):
                    try:
                        Path(old["path"]).unlink(missing_ok=True)
                    except OSError:
                        pass
            return self.profile_atlases[key]
        if method == "sdvx_run":
            from .sdvx_run import preview_run
            return preview_run(request)
        if method == "sdvx_hud":
            from .sdvx_hud import build_hud
            audio, chart = Path(request['audio']), Path(request['chart'])
            version, track = int(request.get('version', 0)), int(request.get('track', 0))
            key = (audio, chart, version, track, chart.stat().st_mtime_ns)
            if key not in self.hud_atlases:
                reply = build_hud(audio, chart, version, self.cache, track)
                self.hud_atlases[key] = reply
                while len(self.hud_atlases) > 6:
                    old = self.hud_atlases.popitem(last=False)[1]
                    if not any(entry['path']==old['path'] for entry in self.hud_atlases.values()):
                        try:
                            Path(old['path']).unlink(missing_ok=True)
                        except OSError:
                            pass
            self.hud_atlases.move_to_end(key)
            return self.hud_atlases[key]
        if method in ("sdvx_ready_frame", "sdvx_end_frame"):
            from .sdvx_hud import TransitionSequence
            key = (Path(request['audio']), int(request.get('version', 0)))
            ending = method == "sdvx_end_frame"
            if ending:
                key += (request.get('result', 'complete'),)
            if self.ready is None or self.ready_key != key:
                if self.ready is not None:
                    self.ready.close()
                    self.ready = None
                self.ready = TransitionSequence(*key)
                self.ready_key = key
            crew = int(request.get('crew',0)) if ending else 0
            if request.get('prepare'):
                sound = self.ready.prepare(self.cache,crew)
                if 'seconds' not in request:
                    return {'kind':'prepared', 'audio_path':str(sound) if sound else None}
            seconds = float(request['seconds'])
            image = self.ready.render(seconds)
            if image is None:
                return {'kind':'unchanged'}
            if self.shared is None:
                self.shared = SharedFrames(self.cache)
            reply = self.shared.write(image)
            if seconds == 0:
                reply.update(clip_seconds=self.ready.duration,clip_fps=self.ready.fps,
                             clip_visual=self.ready.picture_seconds)
                sound = self.ready.sound(self.cache,crew)
                if sound:
                    reply['audio_path'] = str(sound)
            return reply
        if method == "sdvx_stage_open":
            from .sdvx_stage import Stage
            self.close_song_visual()
            self.song_visual = Stage(request)
            return self.song_visual.info()
        if method == "sdvx_stage_frame":
            from .sdvx_stage import Stage
            if not isinstance(self.song_visual, Stage):
                return {"kind": "unchanged"}
            if "visuals" in request:
                self.song_visual.visuals = bool(request["visuals"])
            if "actor_scale" in request:
                self.song_visual.actor_scale = max(.7, min(1.4, float(request["actor_scale"])))
            if "actor_offset" in request:
                self.song_visual.actor_offset = max(-.2,min(.2,float(request["actor_offset"])))
            return self.song_visual_frame(request)
        if method == "scan":
            self.root = Path(request["root"]).resolve()
            self.protected_roots.add(self.root)
            entries = scan(self.root)
            from .musicdb import annotate
            return {"root": str(self.root), "files": [{"path": str(e.path), "relative": e.relative, "name": e.path.name, "version": e.version, "kind": e.kind, "size": e.size, "song_title": title} for e,title in annotate(entries)]}
        if method == "open":
            self.protected_roots.update(Path(p).resolve() for p in request.get('protected_roots',[]))
            return self.open(request["path"], origin=request.get("context_path"), external=request.get("external_assets"))
        if method == "probe_engine":
            return detect(request["path"])
        if method == "bms_import_info":
            from .bms_import import list_import
            return list_import(request.get("charts", []), request.get("database"), folder=request.get("folder"),
                               table_url=request.get("table_url"), output=request.get("output"))
        if method in {"bms_chart_preview", "prepare_bms_preview"}:
            from .bms import load
            from .chart_preview import bms_timeline, bms_audio
            chart = load(Path(request["path"]))
            if method == "bms_chart_preview":
                return bms_timeline(chart)
            return bms_audio(chart, self.file(".wav"), self.cache)
        if method == "bms_export":
            from .bms_import import export_pack
            return export_pack(request["charts"], request.get("database"), int(request["song_id"]),
                               request["output"], self.cache, include_bga=request.get("include_bga", True))
        if not self.package:
            raise ValueError("请先打开资源文件")
        if method=='info':return self.info()
        if method in {"external_assets", "set_external_assets"}:
            return self.external_assets(request, apply=method == "set_external_assets")
        if method in {'live2d_info','live2d_details','live2d_edit','live2d_save'}:
            if self.package.format!='live2d':raise ValueError('请选择 Live2D 模型')
            doc=self.package.archive
            if method=='live2d_info':return doc.info()
            if method=='live2d_save':return doc.save(self.destination(request['target']))
            if method=='live2d_details':
                section=request['section'];index=int(request.get('index',0));form=int(request.get('form',0))
                if section=='json':return dict(text=__import__('json').dumps(doc.json_files[request['document']],ensure_ascii=False,indent=2))
                row=doc.moc.record('meshes' if section=='uvs' else section,index)
                owner=row.copy()
                if section=='deformers':
                    section='warp' if row['type']==0 else 'rotation';index=row['specific'];row=doc.moc.record(section,index)
                result=dict(section=section,index=index,record=row,owner=owner,form_count=row.get('count',1))
                result['keys']=doc.moc.form_keys(row,form)
                if section in {'meshes','warp','uvs'}:
                    points,_=doc.moc.points(section,index,form);result['points']=points.tolist()
                    if section in {'meshes','uvs'}:result['triangles']=doc.moc.triangles(index).tolist()
                    if section!='uvs':
                        group='mesh_forms' if section=='meshes' else 'warp_forms'
                        result.update(form_section=group,form_index=row['begin']+form,form_record=doc.moc.record(group,row['begin']+form))
                elif section=='rotation':result['record']=doc.moc.record('rotation_forms',row['begin']+form);result['section']='rotation_forms';result['index']=row['begin']+form
                return result
            doc.edit(request)
            for control in self.layer_controls.values():control.revision+=1
            if request.get('operation') in {'texture','undo','redo'}:
                self.clear_renderers();self.package._image_cache.clear();self.package._image_bytes=0
                if self.gpu:self.gpu.reset_textures()
                for i,path in enumerate(doc.textures):
                    name=path.relative_to(doc.root).as_posix()
                    asset=next((a for a in self.package.assets if a.name==name),None)
                    if asset:asset.source=doc.texture_overrides.get(i,path);asset.size=asset.source.stat().st_size
            self.raw_frames.clear()
            if request.get('operation') in {'json','undo','redo'}:
                import math
                for animation in self.package.animations:
                    if animation.group:
                        entry=doc.refs['Motions'][animation.group][animation.motion]
                        animation.length=max(1,math.ceil(float(doc.json_files[entry['File']]['Meta']['Duration'])*60))
            return doc.info()
        if method == "render":
            return self.render(int(request["animation"]), int(request.get("frame", 0)), transport=request.get("transport", "png"),
                               resolution=request.get("resolution"), renderer=request.get("renderer", "gpu"))
        if method == 'animation_layers':
            return self.animation_layers(int(request['animation']), int(request.get('frame', 0)))
        if method == 'pick_layer':
            return self.pick_layer(request)
        if method == 'set_layer_visible':
            if request.get('package_id', self.package_id) != self.package_id:
                raise ValueError('素材已切换，请刷新列表')
            control = self.controls(int(request['animation']))
            if not isinstance(request.get('visible'), bool):
                raise ValueError('请选择显示状态')
            control.set_visible(str(request['layer']), request['visible'])
            return dict(control.info(), package_id=self.package_id)
        if method == "asset":
            return self.asset(int(request["asset"]), request.get("transport"))
        if method == 'inspect_animation':
            return self.inspect_animation(int(request['animation']), bool(request.get('probe_dll', True)))
        if method in ('song_details','song_sheet','export_song_sheet'):
            from .song_details import SongDetails
            if self.song_details is None:
                self.song_details = SongDetails(self.package,self.original_path,self.cache)
            if method == 'song_details':
                return self.song_details.info()
            target = self.destination(request['target']) if method=='export_song_sheet' else None
            return self.song_details.page(int(request['chart']),int(request.get('page',0)),target)
        if method == 'song_info':
            from .sdvx import song_info as sdvx_song_info
            from .sdvx_chart import song_source
            context = request.get('context_path') or self.original_path
            if sdvx := song_source(context):
                return sdvx_song_info(sdvx,request.get('chart_path'))
            from .song import song_info
            return song_info(self.package, context, request.get('bank'), request.get('chart_path'))
        if method == 'song_visuals':
            from .sdvx_chart import song_source
            context = request.get('context_path') or self.original_path
            if sdvx := song_source(context):
                from .sdvx_metadata import labels
                labels = labels(sdvx.audio,allow_external=True) or {}
                return dict(title=labels.get('song_title') or sdvx.audio.stem,bga_offset=0,layer_animation='')
            from .musicdb import visual_info
            return visual_info(context)
        if method == 'related_songs':
            from .musicdb import related_songs
            items = related_songs(request.get('context_path') or self.original_path)
            for item in items: item['working_path'] = str(self.editor.path(Path(item['path'])))
            return dict(songs=items)
        if method == 'layer_info':
            from .media_export import layer_info
            return layer_info(request['path'],request.get('preferred',''))
        if method == 'export_context':
            source=self.package.path;pose=None
            if self.package.format=='live2d':
                doc=self.package.archive
                target=self.cache/f'live2d-export-{self.package_id}-{doc.revision}'
                if not target.exists():doc.save(target)
                source=target/doc.path.name
                pose=[dict(index=i,value=doc.values[name]) for i,name in enumerate(doc.parameter_ids) if name in doc.values]
            return dict(path=str(source),context_path=str(self.original_path),live2d_pose=pose,modified=self.change_count>0,
                        protected_roots=[str(p) for p in self.protected_roots],
                        external_assets=self.package.afp_resolver.settings.info() if self.package.afp_resolver else None,
                        hidden_layers=sorted(self.controls(int(request['animation'])).hidden) if 'animation' in request else [])
        if method == 'audio_export_info':
            name, _ = original_audio(self.package.assets[int(request['asset'])], probe=True,replaced=self.change_count>0)
            return dict(name=name)
        if method == 'prepare_song':
            return self.prepare_song(request)
        if method == 'open_song_visual':
            return self.open_song_visual(request)
        if method == 'song_visual_frame':
            return self.song_visual_frame(request)
        if method == 'song_keysound':
            return self.song_keysound(request)
        if method == 'chart_preview':
            from .chart_preview import song_timeline
            return song_timeline(self.package, request.get('context_path') or self.original_path, request)
        if method == 'prepare_song_movie':
            return self.prepare_song_movie(request)
        if method == 'export_song':
            target = self.destination(request['target'])
            from .media_export import publish
            prepared = self.prepare_song(request)
            publish(prepared['path'],target)
            return dict(prepared,path=str(target))
        if method in {'export_song_movie','export_song_gif'}:
            target = self.destination(request['target'])
            from .media_export import publish, gif_from_video
            prepared = self.prepare_song_movie(request)
            if method=='export_song_gif':
                gif_from_video(prepared['path'],target,self.cache,request.get('options',{}).get('resolution','720p'))
            else:publish(prepared['path'],target)
            return dict(prepared,path=str(target))
        if method == "replace":
            return self.replace(request)
        if method == "undo_replace":
            resolver = self.package.afp_resolver
            candidate, selected = self.editor.undo(self.original_path, external=resolver.settings if resolver else None)
            self.accept_package(candidate)
            self.selected_asset = selected
            self.edit_notice = "已撤销替换"
            return self.info()
        if method == "save_replacement":
            target = self.destination(request["target"])
            return self.editor.save(self.original_path, self.package, target)
        if method == "export":
            target = self.destination(request["target"])
            kind = request["kind"]
            if kind == "asset":
                write_new(target, self.package.assets[int(request["asset"])].read())
            elif kind == "audio_original":
                _, data = original_audio(self.package.assets[int(request["asset"])])
                write_new(target, data)
            elif kind in {'mp4','gif'}:
                from .media_export import animation_mp4, video_mp4, animation_gif, video_gif
                if 'animation' in request:
                    index = int(request['animation'])
                    if request.get('hidden_layers'):
                        control = self.controls(index); control.load()
                        control.hidden.update(k for k in request['hidden_layers'] if k in control.rows)
                    drawing = self.new_renderer(self.package.animations[index],request.get('renderer','gpu'))
                    try:
                        with native_animation(drawing):
                            (animation_gif if kind=='gif' else animation_mp4)(drawing,target,self.cache,int(request.get('fps',60)),request.get('resolution','1080p'))
                    finally:
                        drawing.close()
                else:
                    asset = self.package.assets[int(request['asset'])]
                    if asset.kind != '视频': raise ValueError('请选择动画或视频素材')
                    if kind=='gif':video_gif(asset,target,self.cache,request.get('resolution','720p'))
                    else:video_mp4(asset,target,self.cache)
            elif kind == "frame":
                index=int(request['animation']);drawing=self.new_renderer(self.package.animations[index],request.get('renderer','gpu'))
                try:
                    image=crop_frame(drawing.render(max(0,min(int(request.get('frame',0)),drawing.animation.length-1))))
                    with target.open('xb') as handle:
                        from PySide6.QtCore import QBuffer,QIODevice
                        buffer=QBuffer();buffer.open(QIODevice.OpenModeFlag.WriteOnly);image.save(buffer,'PNG');handle.write(bytes(buffer.data()))
                finally:drawing.close()
            elif kind in {"webp", "sequence"}:
                renderer = self.new_renderer(self.package.animations[int(request["animation"])])
                try:
                    with native_animation(renderer):export_animation(renderer, target, kind == "webp")
                finally:
                    renderer.close()
            elif kind == "textures":
                target.mkdir(exist_ok=False)
                for i, asset in enumerate(a for a in self.package.assets if a.kind == "图片"):
                    write_new(target / f"{i + 1:05}_{safe_name(Path(asset.name).name,replaced=self.change_count>0)}", asset.read())
            elif kind == "audio":
                for parent in list(self.package.assets):
                    if parent.kind == "音频包":
                        expand_tracks(self.package, parent)
                tracks = [a for a in self.package.assets if a.kind == "音频"]
                if not tracks:
                    raise ValueError("未找到音频")
                target.mkdir(exist_ok=False)
                used = set()
                for i, asset in enumerate(tracks):
                    name, data = original_audio(asset,replaced=self.change_count>0)
                    while name.casefold() in used:
                        name = f"{i + 1:05}_{name}"
                    used.add(name.casefold())
                    write_new(target / name, data)
                if self.package.format == "ssp":
                    import json
                    write_new(target / "index.json", json.dumps(self.package.archive.manifest(), ensure_ascii=False, indent=2).encode("utf8"))
            else:
                raise ValueError("未知导出格式")
            return {"path": str(target)}
        raise ValueError("未知操作")
