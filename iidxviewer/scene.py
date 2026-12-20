"""Prepare ordered triangles; GPU resources and pixel operations live elsewhere."""
from dataclasses import dataclass, replace
from functools import lru_cache
import math

from .afp import read_shape
from . import afp_projection
from .layers import texture_key
from .playback import Playback

IDENTITY = (1., 0., 0., 1., 0., 0.)
# AFP's enum differs from Cubism's internal modes 5/6.
AFP_BLENDS = {0:0,3:3,4:8,5:10,6:11,8:8,9:9,13:0,0x46:9,0x4f:8}
LOCAL_TEXTURE_UVS = 0x40  # GE2D coordinates within a sprite's uvrect.


def compose(parent, child):
    a, b, c, d, x, y = parent
    e, f, g, h, u, v = child
    return a*e+c*f, b*e+d*f, a*g+c*h, b*g+d*h, a*u+c*v+x, b*u+d*v+y


@dataclass
class Draw:
    texture: str | None
    vertices: tuple
    matrix: tuple = IDENTITY
    multiply: tuple = (1., 1., 1., 1.)
    add: tuple = (0., 0., 0., 0.)
    blend: int = 0
    masks: tuple = ()
    layer: str = ''
    inverted_mask: bool = False
    package: object = None


def title_backdrop(draw, spec, length):
    """Some HD titles retain a centered 720p solid behind 1080p artwork."""
    if (draw.matrix == (1, 0, 0, 1, 320, 180)
            and draw.multiply == (0, 0, 0, 1) and draw.add == (0, 0, 0, 0)
            and not (draw.texture or draw.blend or draw.masks)
            and spec.get("start") == 0 and spec.get("end") == length
            and len(draw.vertices) == 6
            and {(x, y) for x, y, _, _ in draw.vertices} == {(0, 0), (1280, 0), (0, 720), (1280, 720)}):
        draw.matrix = (1.5, 0, 0, 1.5, 0, 0)


@lru_cache(maxsize=24)
def contour_path(points):
    from PySide6.QtGui import QPainterPath
    path = QPainterPath()
    path.moveTo(*points[0][:2])
    for i,a in enumerate(points):
        b = points[(i+1)%len(points)]
        if len(a)==6 and any((a[4],a[5],b[2],b[3])):
            path.cubicTo(a[0]+a[4],a[1]+a[5],b[0]+b[2],b[1]+b[3],b[0],b[1])
        else:
            path.lineTo(b[0],b[1])
    path.closeSubpath()
    return path


@lru_cache(maxsize=64)
def clip_sprite(vertices, contour):
    """Clip a textured AP2 quad once, in its local coordinate system.

    A crack can have a concave Bezier outline. Between consecutive vertex
    heights each filled interval is a trapezoid. Clip the original triangles
    against those strips to preserve UVs on the CPU and GPU without per-frame
    mask textures or readbacks.
    """
    if len(vertices)!=6 or not contour or len(contour)>1024:
        return vertices
    points = [(p.x(),p.y()) for p in contour_path(contour).toFillPolygon()]
    if len(points)>1024:
        return vertices
    levels = sorted({y for _,y in points})
    edges = [(x,y,(u-x)/(v-y),v) for (x,y),(u,v) in zip(points,points[1:]) if v!=y]
    result = []
    triangles = vertices[:3],vertices[3:]
    # Bound work for malformed, repeatedly self-intersecting outlines.
    budget = 4096
    for top,bottom in zip(levels,levels[1:]):
        mid = (top+bottom)/2
        hits = sorted((x+(mid-y)*m,x+(top-y)*m,x+(bottom-y)*m)
                      for x,y,m,v in edges if min(y,v)<mid<max(y,v))
        budget -= len(hits)//2
        if budget<0:
            return vertices
        for (_,a,c),(_,b,d) in zip(hits[::2],hits[1::2]):
            bounds = mask_edges(((a,top),(b,top),(d,bottom),(c,bottom)))
            for tri in triangles:
                poly = clip_edges(tri,bounds)
                for i in range(1,len(poly)-1):
                    a0,b0,c0 = poly[0],poly[i],poly[i+1]
                    area = (b0[0]-a0[0])*(c0[1]-a0[1])-(b0[1]-a0[1])*(c0[0]-a0[0])
                    if abs(area)>1e-8:
                        result.extend((a0,b0,c0))
    return tuple(result)


def mask_edges(polygon):
    pairs = tuple(zip(polygon, polygon[1:] + polygon[:1]))
    area = sum(x*v-y*u for (x,y),(u,v) in pairs)
    if abs(area) < 1e-8:
        return ()
    sign = 1 if area > 0 else -1
    return tuple((x,y,sign*(u-x),sign*(v-y)) for (x,y),(u,v) in pairs)


def clip_polygon(vertices, polygon):
    """Clip XY/UV vertices against an affine rectangle in world coordinates."""
    return clip_edges(vertices, mask_edges(polygon))


def clip_edges(vertices, edges):
    if not edges or not vertices:
        return []
    for x,y,dx,dy in edges:
        previous = vertices[-1]
        d0 = dx*(previous[1]-y) - dy*(previous[0]-x)
        output = []
        for current in vertices:
            d1 = dx*(current[1]-y) - dy*(current[0]-x)
            if (d0>=0) != (d1>=0):
                t = d0/(d0-d1)
                output.append(tuple(a+(b-a)*t for a,b in zip(previous,current)))
            if d1>=0:
                output.append(current)
            previous, d0 = current, d1
        if not output:
            return []
        vertices = output
    return vertices


class Scene:
    stage_cameras = None

    def close(self):
        if self.gauge_scene:self.gauge_scene.close();self.gauge_scene=None
        if self.actor and self.owns_actor:self.actor.close()
        self.actor=None
        if self.playback:
            self.playback.close()
        self.playback = self.package = self.animation = self.controls = None
        self.texture_sources.clear(); self.geometry.clear(); self.images.clear(); self.sizes.clear(); self.atlases.clear(); self.masks.clear();self.rect_masks.clear()

    def __init__(self, package, animation):
        self.package, self.animation = package, animation
        self.issues = set(animation.movie.warnings)
        self.texture_sources, self.geometry = {}, {}
        self.sizes, self.images = {}, {}
        self.masks = {}
        self.rect_masks={}
        self.next_mask = 1
        resolver = getattr(package, "afp_resolver", None)
        if resolver is not None:
            resolver.prepare(animation.movie)
        self.playback = None if getattr(animation,"legacy",False) else Playback(package,animation,self.issues)
        from .afp_hosts import canvas,military_actor,motion_clip
        self.rect=canvas(package,animation)
        self.hd_title = (self.rect == (0, 1920, 0, 1080) and animation.name.casefold() == "title"
                         and self.playback is not None and animation.timeline is animation.movie.root)
        self.actor_index=military_actor(package) if motion_clip(animation.name) else None
        self.actor=None
        self.owns_actor=True
        self.host_frame=None
        self.gauge_scene=None
        self.show_host_gauge=self.actor_index is not None
        self.suppress_host_gauge=False
        self.controls = None
        self.atlases = {}

    def atlas(self, package):
        key = id(package)
        if key not in self.atlases:
            regions = dict(package.atlas_regions)
            for asset in package.assets:
                if asset.kind == "图集" and hasattr(asset.source, "images"):
                    for sprite in asset.source.images:
                        regions[sprite.name.removesuffix(".png")] = (
                            asset.source.img_size, (sprite.imgrect[0], sprite.imgrect[2]))
            self.atlases[key] = regions
        return self.atlases[key]

    def texture_package(self, name, owner):
        key = id(owner), name
        if key not in self.texture_sources:
            self.texture_sources[key] = self.package.texture_source(name, owner) or owner
        return self.texture_sources[key]

    def texture(self, name, owner=None):
        image = (owner or self.package).texture(name)
        if image is None:
            self.issues.add("缺少纹理：" + name)
        return image

    def size(self, name, owner=None):
        key = id(owner), name
        if key not in self.sizes:
            image = self.texture(name, owner)
            self.sizes[key] = image.size if image is not None else None
        return self.sizes[key]

    def image_geometry(self, name, owner):
        key = id(owner), name
        if key not in self.images:
            source = self.texture_package(name, owner)
            size = self.size(name, source)
            geometry = None
            if size:
                w, h = size
                geometry = ((0,0,0,0),(w,0,1,0),(0,h,0,1),(0,h,0,1),(w,0,1,0),(w,h,1,1)), source
            self.images[key] = geometry
        return self.images[key]

    def shape(self, name, owner=None):
        owner = owner or self.package
        key = id(owner), name
        if key in self.geometry:
            return self.geometry[key]
        match = self.package.lookup_file("geo/" + name, owner)
        if match is None:
            self.issues.add("缺少几何：" + name)
            self.geometry[key] = []
            return []
        source, asset = match
        if self.package.afp_resolver:
            shape = read_shape(*self.package.afp_resolver.shape_data(source, asset))
        else:
            magic = source.files.get("magic")
            shape = read_shape(asset.read(), ">" if magic and magic.read() == b"NGPF" else "<")
        draws = []
        for kind, flags, tex, color, indices in shape.primitives:
            if kind == 4:
                triangles = [indices[i:i+3] for i in range(0, len(indices)-2, 3)]
            elif kind == 5:
                triangles = [indices[i:i+3] for i in range(len(indices)-2)]
            elif kind == 6:
                triangles = [(indices[0], indices[i], indices[i+1]) for i in range(1, len(indices)-1)]
            else:
                self.issues.add(f"未还原的几何图元：{kind}")
                continue
            name = shape.names[tex] if tex < len(shape.names) and shape.uvs else None
            texture_owner = self.texture_package(name, source) if name else None
            image = self.texture(name, texture_owner) if name else None
            if name and image is None:
                continue
            if name and flags & LOCAL_TEXTURE_UVS:
                # Language packs can place the sprite anywhere on their atlas.
                # GE2D already uses sprite-relative UVs for this primitive.
                texture = texture_owner.files.get("tex/" + name.removesuffix(".png") + ".png")
                image_rect = getattr(texture.source, "imgrect", None) if texture else None
                uv_rect = getattr(texture.source, "uvrect", None) if texture else None
                if image_rect and uv_rect:
                    x0, x1, y0, y1 = uv_rect
                    scale = x1 - x0, y1 - y0
                    offset = x0 - image_rect[0], y0 - image_rect[2]
                else:
                    scale, offset = image.size, (0, 0)
            elif name:
                scale, origin = self.atlas(texture_owner).get(name, (image.size, (0, 0)))
                offset = -origin[0], -origin[1]
            vertices = []
            for tri in triangles:
                if name and any(i >= len(shape.uvs) for i in tri):
                    self.issues.add("几何 UV 索引不完整")
                    continue
                for i in tri:
                    x, y = shape.vertices[i]
                    u, v = shape.uvs[i] if name else (.5, .5)
                    vertices.append((x, y, (u*scale[0]+offset[0])/image.width if name else .5,
                                     (v*scale[1]+offset[1])/image.height if name else .5))
            draws.append((name, tuple(vertices), tuple(c/255 for c in color), texture_owner))
        self.geometry[key] = draws
        return draws

    def timeline(self, clip, matrix, multiply, add, blend, depth, output, inherited_masks=(), digit=None, plane=None, camera=None):
        if depth > 32:
            self.issues.add("动画递归超出限制")
            return
        if self.stage_cameras is not None and plane is None and clip.timeline:
            # A child timeline can supply its own stage camera without
            # changing its parent or a sibling on the same frame.
            camera = afp_projection.local_camera(clip.timeline,matrix,self.stage_cameras) or camera
        if clip.rect_mask is not None:
            x0,x1,y0,y1=clip.rect_mask
            corners = ((x0,y0),(x1,y0),(x1,y1),(x0,y1))
            if plane is not None:
                polygon = afp_projection.projected_mask(corners,plane,camera)
            else:
                a,b,c,d,tx,ty=matrix
                polygon=tuple((a*x+c*y+tx,b*x+d*y+ty) for x,y in corners)
            mask_id=-len(self.rect_masks)-1
            self.rect_masks[mask_id]=mask_edges(polygon)
            inherited_masks=inherited_masks+(mask_id,)
        active_masks=[]
        for child_depth, child in sorted(clip.children.items()):
            if active_masks:
                active_masks=[item for item in active_masks if item[0]>=child_depth]
            obj = child.render_spec()
            if obj is None:continue
            mask_end=obj.get('clip',0)
            is_mask=mask_end>child_depth
            masks=inherited_masks+tuple(mask for end,mask in active_masks) if active_masks else inherited_masks
            target=output
            if is_mask:
                if self.next_mask>32:
                    self.issues.add('动画遮罩数量超出限制');continue
                mask_id=self.next_mask;self.next_mask+=1
                target=self.masks[mask_id]=[]
                masks=()
            if self.controls and child.layer_key in self.controls.hidden:
                if is_mask:
                    active_masks.append((mask_end, mask_id))
                continue
            definition = child.definition
            sx, sy = obj.get("scale", (1, 1)); b, c = obj.get("skew", (0, 0))
            x, y = obj.get("position", (0, 0)); ox, oy = obj.get("origin", (0, 0))
            transform = compose(matrix, (sx, b, c, sy, x-sx*ox-c*oy, y-b*ox-sy*oy))
            own_mul, own_add = obj.get("multiply", (1, 1, 1, 1)), obj.get("add", (0, 0, 0, 0))
            mul = multiply if own_mul == (1,1,1,1) else tuple(a*b for a, b in zip(multiply, own_mul))
            plus = add if own_add == (0,0,0,0) else tuple(a*b+c for a, b, c in zip(own_add, multiply, add))
            mode = obj.get("blend", blend)
            if mode not in AFP_BLENDS:self.issues.add(f'未识别的 AFP 混合模式：{mode}')
            spatial = None
            if camera and (plane is not None or obj.get('flags',0) & 0x04000000):
                spatial = afp_projection.model(plane,matrix,obj)
            kind, data = definition
            number=getattr(child,'hp_digit',digit)
            if child.name=='body' and self.actor_index is not None:
                self.draw_actor(child,transform,mul,plus,masks,target)
            elif kind == "sprite":
                self.timeline(child, transform, mul, plus, mode, depth+1, target, masks,number,spatial,camera)
            elif kind == "image":
                geometry = self.image_geometry(data, child.movie.asset_package(self.package))
                if geometry:
                    vertices, texture_owner = geometry
                    if spatial:
                        vertices = afp_projection.project(vertices,spatial,camera)
                        transform = IDENTITY
                    if not vertices: continue
                    target.append(Draw(data, vertices, transform, mul, plus, AFP_BLENDS.get(mode,0), masks, child.layer_key,
                                       package=texture_owner if texture_owner is not self.package else None))
            else:
                owner = child.movie.asset_package(self.package)
                for name, vertices, color, texture_owner in self.shape(data, owner):
                    if number is not None and name=='hp_num0':
                        name=f'hp_num{number}'
                        texture_owner=self.texture_package(name, texture_owner)
                    key = texture_key(child.layer_key, name) if name else child.layer_key
                    if self.controls and key in self.controls.hidden:
                        continue
                    if name and 'contour_texture' in obj:
                        vertices = clip_sprite(vertices,obj['contour'])
                        if not vertices: continue
                    tint = mul if name else tuple(a*b for a,b in zip(mul,color))
                    if spatial:
                        vertices = afp_projection.project(vertices,spatial,camera)
                        if not vertices: continue
                    draw = Draw(name, vertices, IDENTITY if spatial else transform, tint, plus, AFP_BLENDS.get(mode,0), masks, key,
                                package=texture_owner if texture_owner is not self.package else None)
                    if self.hd_title and not depth and not output and not is_mask and child_depth == min(clip.children):
                        title_backdrop(draw, obj, len(clip.timeline.frames))
                    target.append(draw)
            if is_mask:active_masks.append((mask_end,mask_id))

    def draw_actor(self, marker, matrix, multiply, add, masks, output):
        # The game hides the m00..m10 'body' marker (virtual texture 100) and
        # copies its transform/colour onto the separate, continuously running 01.
        if self.actor is None:self.actor=Scene(self.package,self.package.animations[self.actor_index])
        frame=self.host_frame if self.host_frame is not None else self.render_frame
        if getattr(self.actor.animation,'legacy',False):frame%=self.actor.animation.length
        draws=self.actor.draws(frame)
        remap={key:self.next_mask+i for i,key in enumerate(self.actor.masks)}
        self.next_mask+=len(remap)
        if self.next_mask>33:
            self.issues.add('动画遮罩数量超出限制');return
        def mapped(draw, matte=False):
            mul=draw.multiply if matte else tuple(a*b for a,b in zip(multiply,draw.multiply))
            plus=draw.add if matte else tuple(a*b+c for a,b,c in zip(draw.add,multiply,add))
            return replace(draw,matrix=compose(matrix,draw.matrix),multiply=mul,add=plus,
                           masks=tuple(remap[key] for key in draw.masks) if matte else masks+tuple(remap[key] for key in draw.masks),layer=marker.layer_key)
        for key,entries in self.actor.masks.items():self.masks[remap[key]]=[mapped(draw,True) for draw in entries]
        output.extend(mapped(draw) for draw in draws)
        self.issues.update(self.actor.issues)

    def draws(self, frame):
        result = []
        self.render_frame=frame
        self.masks={};self.rect_masks={};self.next_mask=1
        if getattr(self.animation, "legacy", False):
            hidden = self.controls.hidden if self.controls else frozenset()
            if 'root' in hidden:
                return result
            if hasattr(self.animation,'draw_commands'):
                for layer,(name,(w,h),matrix,alpha,blend) in self.animation.draw_commands(frame,hidden):
                    if name=='@host/100' and self.actor_index is not None:
                        from types import SimpleNamespace
                        self.draw_actor(SimpleNamespace(layer_key=layer),matrix,(1,1,1,alpha),(0,0,0,0),(),result);continue
                    if name.startswith('@host/'):
                        ident=int(name.rsplit('/',1)[1]);fraction=max(0,min(100,getattr(self,'gauge',100)))/100
                        if 4001<=ident<=4008:
                            maximum=getattr(self,'gauge_max',1000)
                            value=round(fraction*maximum) if ident<=4004 else maximum
                            power=4004-ident if ident<=4004 else 4008-ident
                            name=f'HP_{value//10**power%10}'
                            image=self.texture(name)
                            if image is None:continue
                            w,h=image.size
                        elif ident==4009:
                            name='HP_GAUGE';image=self.texture(name)
                            if image is None:continue
                            w,h=image.size;a,b,c,d,x,y=matrix;matrix=(a*fraction,b*fraction,c,d,x,y)
                        else:continue
                    if self.size(name) is None:continue
                    vertices=((0,0,0,0),(w,0,1,0),(0,h,0,1),(0,h,0,1),(w,0,1,0),(w,h,1,1))
                    result.append(Draw(name,vertices,matrix,(1,1,1,alpha),blend=8 if blend=='add' else 9 if blend=='subtract' else 0,layer=layer))
                if self.animation.name.casefold()=='hp':result=self.layout_legacy_gauge(result)
                return self.host_gauge(result,frame)
            for layer, node in self.animation.draw_layers(frame, hidden):
                name, x, y, w, h, pivot, angle, alpha, blend = node
                if self.size(name) is None:
                    continue
                rad=math.radians(angle); c,s=math.cos(rad),math.sin(rad); px,py=pivot
                transform=(c,s,-s,c,px-c*px+s*py,py-s*px-c*py)
                vertices=((x,y,0,0),(x+w,y,1,0),(x,y+h,0,1),(x,y+h,0,1),(x+w,y,1,0),(x+w,y+h,1,1))
                result.append(Draw(name,vertices,transform,(1,1,1,alpha),blend=8 if blend=="add" else 9 if blend=="subtract" else 0,layer=layer))
        else:
            root=self.playback.frame(frame)
            if hasattr(self,'gauge'):
                def update(clip):
                    if clip.name=='gauge_hp':clip.variables['_xscale']=self.gauge
                    elif clip.name.startswith(('hp_num','hpmax_num')):
                        digits=clip.name.rsplit('num',1)[-1]
                        if digits.isdecimal() and int(digits)>0:
                            hp=10000 if clip.name.startswith('hpmax') else round(100*self.gauge)
                            clip.hp_digit=hp//int(digits)%10
                    for child in list(clip.children.values()):update(child)
                update(root)
            if self.controls and 'root' in self.controls.hidden:
                return result
            spec=root.render_spec()
            if spec is not None:
                sx,sy=spec.get('scale',(1,1));b,c=spec.get('skew',(0,0));x,y=spec.get('position',(0,0))
                self.timeline(root,(sx,b,c,sy,x,y),spec.get('multiply',(1,1,1,1)),spec.get('add',(0,0,0,0)),0,0,result)
        if self.rect_masks:
            if self.stage_cameras is not None:
                # Mask geometry still participates in the scene, but hidden
                # scenery doesn't need per-triangle clipping. Preserve erasers.
                result=[d for d in result if d.multiply[3] or d.add[3] or d.blend == 11]
            result=self.clip_rectangles(result)
            self.masks={key:self.clip_rectangles(entries) for key,entries in self.masks.items()}
        return self.host_gauge(result,frame)

    def host_gauge(self, draws, frame):
        if not self.show_host_gauge or self.suppress_host_gauge:return draws
        if self.controls and not self.controls.visible('root/host-hp'):return draws
        animation=next((a for a in self.package.animations if a.name.casefold()=='hp' and '/' not in a.name),None)
        if animation is not None:
            if self.gauge_scene is None:self.gauge_scene=Scene(self.package,animation)
            self.gauge_scene.gauge=getattr(self,'gauge',100)
            self.gauge_scene.gauge_max=getattr(self,'gauge_max',1000)
            self.gauge_scene.rect=self.rect
            draws.extend(replace(draw,layer='root/host-hp') for draw in self.gauge_scene.draws(frame%max(1,animation.length)))
        return draws

    def layout_legacy_gauge(self, draws):
        """The game's HP overlay stretches the original skin across the viewport."""
        frame=next((draw for draw in draws if draw.texture=='HP_WAKU'),None)
        if frame is None:return draws
        a,b,c,d,x,y=frame.matrix
        xs=[a*u+c*v+x for u,v,_,_ in frame.vertices]
        left,right=min(xs),max(xs)
        if right<=left:return draws
        x0,x1,y0,y1=self.rect;width=x1-x0;sx=width*.98/(right-left)
        parent=(sx,0,0,(y1-y0)/480,x0+width*.01-left*sx,y0)
        return [replace(draw,matrix=compose(parent,draw.matrix)) for draw in draws]

    def clip_rectangles(self, draws):
        # AEP compositions use many independent rect masks. Geometric clipping
        # avoids allocating a full-size GPU texture for each of those bounds.
        result=[]
        for draw in draws:
            rectangles=[self.rect_masks[key] for key in draw.masks if key<0]
            if not rectangles:
                result.append(draw);continue
            a,b,c,d,tx,ty=draw.matrix
            vertices=[(a*x+c*y+tx,b*x+d*y+ty,u,v) for x,y,u,v in draw.vertices]
            clipped=[]
            for start in range(0,len(vertices)-2,3):
                polygon=vertices[start:start+3]
                for rect in rectangles:
                    polygon=clip_edges(polygon,rect)
                    if not polygon:break
                for i in range(1,len(polygon)-1):clipped.extend((polygon[0],polygon[i],polygon[i+1]))
            if clipped:result.append(replace(draw,vertices=tuple(clipped),matrix=IDENTITY,masks=tuple(key for key in draw.masks if key>0)))
        return result
