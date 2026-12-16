import numpy as np
from abc import abstractmethod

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

    def height_influence(self, p) -> np.ndarray:
        dist = self.dist(p)
        return self.height * np.exp(-dist / (self.spread * 2))
    
    def to_json(self):
        return {
            'class' : __class__.__name__,
            'height' : self.height,
            'spread' : self.spread
        }, {
            'positions' : self.positions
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

    def dist(self, p):
        m = np.arccos(np.clip(self.mounts @ p.T, -1, 1)).min(axis=0)
        d = np.arccos(np.clip(self.depths @ p.T, -1, 1)).min(axis=0)
        return np.stack([m, d])

    def height_influence(self, p):
        dist = self.dist(p)
        return self.height * (np.exp(-dist[0] / (self.spread * 2)) - np.exp(-dist[1] / (self.spread * 2)))
    
    def to_json(self):
        return {
            'class' : __class__.__name__,
            'height' : self.height,
            'spread' : self.spread
        }, {
            'mounts': self.mounts, 
            'depths': self.depths
        }