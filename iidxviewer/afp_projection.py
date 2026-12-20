"""AP2 camera placement for stage movies with nested, tilted sprite planes."""
from math import isfinite
from struct import unpack_from


def camera_at_start(timeline):
    """Use a movie's stage camera only when the first frame defines a complete one."""
    if not timeline.frames:
        return
    first,count = timeline.frames[0]
    for kind,data in timeline.tags[first:first+count]:
        if kind != 136 or len(data)<20:
            continue
        flags,_,x,y,z,f = unpack_from('<HHiiii',data)
        if flags & 3 == 3 and f > 0:
            return x/20,y/20,z/20,f/20


def local_camera(timeline, matrix, cache):
    """Place a sprite's camera in the enclosing affine coordinate system."""
    key = id(timeline)
    if key not in cache:
        cache[key] = camera_at_start(timeline)
    camera = cache[key]
    if not camera:
        return None
    # Projection commutes with an affine XY transform if the eye is
    # transformed too. A mirrored child must also mirror its camera.
    cx,cy,z,f = camera
    a,b,c,d,x,y = matrix
    return a*cx+c*cy+x, b*cx+d*cy+y, z, f


def model(parent, flat, spec):
    """Column-major affine matrix. Retain Z all the way to each mesh."""
    if parent is None:
        a,b,c,d,x,y = flat
        parent = a,b,0, c,d,0, 0,0,1, x,y,0
    sx,sy = spec.get('scale',(1,1))
    b,c = spec.get('skew',(0,0))
    axes = spec.get('basis',(sx,b,0, c,sy,0, 0,0,1))
    px,py = spec.get('position',(0,0))
    ox,oy = spec.get('origin',(0,0))
    z,oz = spec.get('z',0),spec.get('origin_z',0)
    def rotate(x,y,z):
        return tuple(x*parent[j]+y*parent[j+3]+z*parent[j+6] for j in range(3))
    result = rotate(*axes[:3])+rotate(*axes[3:6])+rotate(*axes[6:])
    position = rotate(px,py,z)
    return result+tuple(parent[9+j]+position[j]-ox*result[j]-oy*result[j+3]-oz*result[j+6]
                        for j in range(3))


def _clip_near(points, near):
    """Keep the visible part of a convex polygon, including any UV coordinates."""
    if not all(isfinite(k) for p in points for k in p[:3]):
        return ()
    if all(p[2]>=near for p in points):
        return points
    visible = []
    last = points[-1]
    for point in points:
        if (point[2]<near) != (last[2]<near):
            t = (near-last[2])/(point[2]-last[2])
            visible.append(tuple(a+t*(b-a) for a,b in zip(last,point)))
        if point[2]>=near:
            visible.append(point)
        last = point
    return visible


def projected_mask(corners, matrix, camera):
    """Project a local mask through the same camera as its sprite."""
    cx,cy,cz,focal = camera
    a,b,c,d,e,f,_,_,_,x,y,z = matrix
    points = [(a*s+d*t+x-cx,b*s+e*t+y-cy,c*s+f*t+z-cz) for s,t in corners]
    return tuple((cx+dx*(focal/depth),cy+dy*(focal/depth))
                 for dx,dy,depth in _clip_near(points,max(.01,focal*.001)))


def project(vertices, matrix, camera):
    """Clip against the eye plane before division. Bound the approximation
    error on textured planes, since both renderers consume affine UVs."""
    cx,cy,cz,focal = camera
    a,b,c,d,e,f,_,_,_,x,y,z = matrix
    near = max(.01,focal*.001)
    result = []
    def emit(p,q,r,depth):
        if depth and max(p[2],q[2],r[2]) > 1.35*min(p[2],q[2],r[2]):
            # Bisect the edge with the largest perspective variation.
            for _ in range(2):
                if abs(p[2]-r[2]) >= max(abs(p[2]-q[2]),abs(q[2]-r[2])):
                    break
                p,q,r = q,r,p
            mid = tuple((u+v)*.5 for u,v in zip(p,r))
            emit(p,q,mid,depth-1)
            emit(mid,q,r,depth-1)
            return
        for dx,dy,distance,u,v in (p,q,r):
            scale = focal/distance
            result.append((cx+dx*scale,cy+dy*scale,u,v))
    for i in range(0,len(vertices)-2,3):
        tri = [(a*s+d*t+x-cx,b*s+e*t+y-cy,c*s+f*t+z-cz,u,v)
               for s,t,u,v in vertices[i:i+3]]
        tri = _clip_near(tri,near)
        for n in range(2,len(tri)):
            emit(tri[0],tri[n-1],tri[n],4 if len(vertices)<=48 else 0)
    # Release the recursive closure and its vertex buffer in this frame.
    del emit
    return tuple(result)
