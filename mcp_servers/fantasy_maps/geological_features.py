import numpy as np
from abc import abstractmethod


def smooth_noise_1d(t: np.ndarray, scale: float, rng: np.random.Generator) -> np.ndarray:
    """Smooth random curve sampled at positions ``t`` (radians along a line): normal values at knots ``scale``
    apart, joined by smoothstep interpolation. Standard deviation about 0.8."""
    t0 = t.min() if len(t) else 0.0
    n = int(np.ceil((t.max() - t0) / scale)) + 2 if len(t) else 2
    knots = rng.standard_normal(n)
    x = (t - t0) / scale
    i = np.clip(np.floor(x).astype(int), 0, n - 2)
    f = x - i
    f = f * f * (3 - 2 * f)
    return knots[i] * (1 - f) + knots[i + 1] * f


def line_roughness(points: np.ndarray, rng: np.random.Generator, meander: float = 0.0, meander_scale: float = 0.06,
                   jitter: float = 0.0, height_variation: float = 0.0, height_scale: float = 0.04,
                   taper: float = 0.03) -> tuple[np.ndarray, np.ndarray]:
    """
    Roughening of a feature line given as ordered points on the unit sphere (n, 3).

    Returns (displacement (n, 3), height factors (n,)):
    * the displacement makes the line wander sideways (smooth noise, standard deviation about ``meander``
      radians, wavelength about ``meander_scale``) and moves each point along the line by up to ``jitter``
      times the spacing of the points. It fades to 0 within ``taper`` radians of the two ends, so lines
      meeting at a plate corner stay joined;
    * the factors (mean about 1, between 0.3 and 1.7) scale the height of each point: smooth noise of
      amplitude ``height_variation`` and wavelength about ``height_scale`` (summits and passes), plus an
      eighth of that as independent noise per point.
    """
    n = len(points)
    disp = np.zeros_like(points)
    if n < 2:
        return disp, np.ones(n)
    seg = np.arccos(np.clip(np.einsum('ij,ij->i', points[:-1], points[1:]), -1, 1))
    t = np.concatenate([[0.0], np.cumsum(seg)])
    length = t[-1]
    tangent = np.gradient(points, axis=0)
    tangent -= np.einsum('ij,ij->i', tangent, points)[:, None] * points
    tangent /= np.maximum(np.linalg.norm(tangent, axis=1, keepdims=True), 1e-12)
    side = np.cross(points, tangent)
    tp = min(taper, length / 2)
    w = np.clip(np.minimum(t, length - t) / max(tp, 1e-9), 0, 1)
    w = w * w * (3 - 2 * w)
    off = meander * (smooth_noise_1d(t, meander_scale, rng) + 0.4 * smooth_noise_1d(t, meander_scale / 2.5, rng))
    along = jitter * (length / (n - 1)) * rng.uniform(-1, 1, n)
    disp = (w * off)[:, None] * side + (w * along)[:, None] * tangent
    factors = 1 + height_variation * (smooth_noise_1d(t, height_scale, rng) + rng.uniform(-1, 1, n) / 8)
    return disp, np.clip(factors, 0.3, 1.7)


def _move(points: np.ndarray, disp: np.ndarray) -> np.ndarray:
    q = points + disp
    return q / np.linalg.norm(q, axis=-1, keepdims=True)

class GeologicalFeature:
    """
    This abstract class represents a feature like a Mountain range, that influence the height of a point
    """

    delta = np.pi * 2 / 100

    def __init__(self):
        self.positions = None
    
    def dist(self, p : np.ndarray) -> np.ndarray:
        return np.arccos(np.clip(self.positions @ p.T, -1, 1)).min(axis=0)
    
    @staticmethod
    def points_on_arc(extremes: np.ndarray, step: float | None = None) -> np.ndarray:
        """points along the arc between two extremes, at most ```step``` radians apart (default: delta)"""
        alpha = np.arccos(np.clip(extremes[0] @ extremes[1], -1, 1))
        n_extra_peaks = int(alpha / (step or GeologicalFeature.delta))

        a = extremes[0]
        b = extremes[1]
        n = np.cross(a, b)
        n /= np.linalg.norm(n)

        thetas = np.linspace(0, alpha, n_extra_peaks + 2)[1:-1]

        cos_t = np.cos(thetas)[:, None]
        sin_t = np.sin(thetas)[:, None]
        
        extra_peaks = (a * cos_t + np.cross(n, a) * sin_t)
        return np.concat(
            [
                a[None, :],
                extra_peaks,
                b[None, :]
            ], axis = 0
        )
    
    def roughen(self, rng: np.random.Generator, **kwargs):
        """Breaks the straight line of the feature (see line_roughness for the arguments)."""
        pass

    @abstractmethod
    def to_json(self) -> tuple[dict, dict[str, np.ndarray]]:
        pass
    
    @abstractmethod
    def height_influence(self, p : np.ndarray) -> np.ndarray:
        pass

class MountainRange(GeologicalFeature):
    """
    This class represents a mountain range between two convergent plates or a rift between two divergent ones, according to the sign of the height
    """

    def __init__(self, **args):
        super().__init__()
        self.height = args['height']
        self.spread = args['spread']

        if 'extremes' in args:
            self.positions = GeologicalFeature.points_on_arc(args['extremes'], args.get('step'))
        else:
            self.positions = args['positions']
        self.factors = args.get('factors')      # height factor of each point (None: all 1)

    def roughen(self, rng, **kwargs):
        disp, self.factors = line_roughness(self.positions, rng, **kwargs)
        self.positions = _move(self.positions, disp)

    def height_influence(self, p) -> np.ndarray:
        if self.factors is None:
            dist = self.dist(p)
            return self.height * np.exp(-dist / (self.spread * 2))
        # the highest of the peaks' contributions (a rift: the deepest, as height < 0)
        d = np.arccos(np.clip(self.positions @ p.T, -1, 1))
        return self.height * (np.exp(-d / (self.spread * 2)) * self.factors[:, None]).max(axis=0)
    
    def to_json(self):
        return {
            'class' : __class__.__name__,
            'height' : self.height,
            'spread' : self.spread
        }, {
            'positions' : self.positions,
            **({'factors': self.factors} if self.factors is not None else {})
        }
    
class Subduction(GeologicalFeature):
    """
    This class represents a mountain range on the side of the continent and a trench on the ocean side
    """

    def __init__(self, **args):
        super().__init__()
        self.height = args['height']
        self.spread = args['spread']
        
        if 'extremes' in args:
            direction_from_ocean = args['direction_from_ocean']
            base = GeologicalFeature.points_on_arc(args['extremes'], args.get('step'))
        
            offset = args.get('offset', 2.0)   # distance of mountains and trench from the border, in steps of delta
            self.mounts = base + direction_from_ocean * GeologicalFeature.delta * offset
            self.mounts /= np.linalg.norm(self.mounts, axis=-1, keepdims=True)
            self.depths = base - direction_from_ocean * GeologicalFeature.delta * offset
            self.depths /= np.linalg.norm(self.depths, axis=-1, keepdims=True)
        else:
            self.mounts = args['mounts']
            self.depths = args['depths']
        self.mount_factors = args.get('mount_factors')   # height factor of each mountain / trench point (None: all 1)
        self.depth_factors = args.get('depth_factors')

    def roughen(self, rng, **kwargs):
        # mountains and trench wander together (parallel to the border), their heights vary independently
        base = _move(self.mounts, self.depths)            # normalised midpoints: the border
        disp, self.mount_factors = line_roughness(base, rng, **kwargs)
        _, self.depth_factors = line_roughness(base, rng, **{**kwargs, 'meander': 0.0, 'jitter': 0.0})
        self.mounts = _move(self.mounts, disp)
        self.depths = _move(self.depths, disp)

    def dist(self, p):
        m = np.arccos(np.clip(self.mounts @ p.T, -1, 1)).min(axis=0)
        d = np.arccos(np.clip(self.depths @ p.T, -1, 1)).min(axis=0)
        return np.stack([m, d])

    def height_influence(self, p):
        if self.mount_factors is None:
            dist = self.dist(p)
            return self.height * (np.exp(-dist[0] / (self.spread * 2)) - np.exp(-dist[1] / (self.spread * 2)))
        k = 1 / (self.spread * 2)
        m = (np.exp(-np.arccos(np.clip(self.mounts @ p.T, -1, 1)) * k) * self.mount_factors[:, None]).max(axis=0)
        d = (np.exp(-np.arccos(np.clip(self.depths @ p.T, -1, 1)) * k) * self.depth_factors[:, None]).max(axis=0)
        return self.height * (m - d)
    
    def to_json(self):
        return {
            'class' : __class__.__name__,
            'height' : self.height,
            'spread' : self.spread
        }, {
            'mounts': self.mounts,
            'depths': self.depths,
            **({'mount_factors': self.mount_factors, 'depth_factors': self.depth_factors}
               if self.mount_factors is not None else {})
        }