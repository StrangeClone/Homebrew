"""What every map cell of a territory contains: terrain, climate, water and geology.

A **cell** is a point of the Fibonacci mesh of the regions plugin (``RegionManager.mesh_owner``, one
million points on the sphere, so about 570 km² and 25 km across each). ``CellMap.sample(map_regions)``
reads, for every cell of the given map regions, everything the later stages need from the saved world
(``mcp_servers/fantasy_maps``), using only public functions of its modules:

* height, local relief (height range over the cell and its neighbours) and a typical slope;
* temperature (°C), rainfall index (0 desert to 1 rainforest) and biome, exactly as the biome plugin
  computes them (same moisture field);
* water: river (and its flow, the number of river points upstream), lake, coast, shallow sea nearby;
* geology: distance to the mountain ranges, rifts and subduction zones of the world;
* terrain classes (``TERRAIN_CLASSES``): exactly one of mountains / hills / plains, plus any of the
  other tags. The thresholds are in ``TERRAIN_PARAMS``, so they can be tuned in one place.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field

import numpy as np

MAPS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "fantasy_maps")
if MAPS_DIR not in sys.path:
    sys.path.insert(0, MAPS_DIR)

from scipy.spatial import cKDTree  # noqa: E402

PLANET_RADIUS_KM = 6_750.0

#: Terrain classes, in the order of the bits of ``Cells.classes`` (bit i = class i). Same names as
#: core/schemas/resource.schema.json ($defs/terrain).
TERRAIN_CLASSES = ("mountains", "hills", "plains", "floodplain", "river", "lake", "coast", "shelf_sea",
                   "volcanic_belt", "convergent_boundary", "divergent_boundary", "old_shield",
                   "sedimentary_basin", "arid_basin")

#: Thresholds of the classifier (first version, tunable).
TERRAIN_PARAMS = {
    "relief_rings": 2,              # relief = height range over the cell and its neighbours up to this many rings (~25 km each)
    "mountains_relief_m": 600.0,    # relief above this: mountains
    "hills_relief_m": 200.0,        # relief above this (and not mountains): hills
    "mountains_height_m": 2500.0,   # ... or a cell this high is mountains whatever its relief
    "slope_length_m": 3000.0,       # typical slope = atan(relief / this): hillsides are much shorter than a cell
    "floodplain_max_relief_m": 150.0,  # a river cell with less relief than this over itself and its 6 neighbours: floodplain
    "river_min_flow": 1,            # river points upstream (the source included) for a cell to count as on a river
    "river_snap_km": 14.0,          # a river passing this close to the cell centre crosses the cell
    "lake_km": 18.0,                # a lake point of the river network this close: lake
    "shelf_depth_m": 200.0,         # a coastal cell where most of the sea within shelf_rings rings is
    "shelf_rings": 2,               # shallower than this: shelf_sea
    "boundary_km": 300.0,           # within this of a mountain range / rift: convergent / divergent boundary
    "volcanic_km": 250.0,           # within this of the mountains of a subduction zone: volcanic_belt
    "shield_km": 900.0,             # farther than this from every boundary, with low relief: old_shield
    "shield_max_relief_m": 400.0,
    "basin_km": 500.0,              # lowland farther than this from every boundary: sedimentary_basin
    "basin_max_height_m": 500.0,
    "arid_rings": 3,                # a desert cell no more than arid_margin_m above the lowest cell this many rings
    "arid_margin_m": 40.0,          # around it is an arid (endorheic) basin
}


def _bit(name: str) -> int:
    return 1 << TERRAIN_CLASSES.index(name)


def cell_area_km2(n_mesh: int) -> float:
    return 4 * np.pi * PLANET_RADIUS_KM ** 2 / n_mesh


def fibonacci_points(indices: np.ndarray, n: int) -> np.ndarray:
    """Points ``indices`` of fibonacci_sphere(n) (region_manager), without building the whole mesh."""
    i = np.asarray(indices, dtype=np.float64)
    phi = (1 + np.sqrt(5)) / 2
    lat = np.arcsin(2 * i / (n - 1) - 1)
    lon = 2 * np.pi * i / phi
    return np.stack([np.cos(lat) * np.sin(lon), np.sin(lat), np.cos(lat) * np.cos(lon)], axis=-1)


def lat_lon_deg(points: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Latitude and longitude in degrees, with the conventions of fantasy_maps (lon = atan2(x, z))."""
    lat = np.degrees(np.arcsin(np.clip(points[..., 1], -1, 1)))
    lon = np.degrees(np.arctan2(points[..., 0], points[..., 2]))
    return lat, lon


def _chord(km: float) -> float:
    """Chord length on the unit sphere of an arc of ``km``."""
    return 2 * np.sin(km / PLANET_RADIUS_KM / 2)


def _arc_km(chord: np.ndarray) -> np.ndarray:
    return 2 * np.arcsin(np.clip(chord / 2, 0, 1)) * PLANET_RADIUS_KM


@dataclass
class Cells:
    """Arrays over the cells of a territory, all of length n (the order of ``index``)."""
    index: np.ndarray          # int32: mesh point of each cell
    n_mesh: int                # size of the mesh
    region: np.ndarray         # int32: map region (RegionManager id)
    points: np.ndarray         # (n, 3) unit vectors
    height: np.ndarray         # float32, metres
    relief: np.ndarray         # float32, metres
    slope: np.ndarray          # float32, degrees (typical)
    temperature: np.ndarray    # float32, mean yearly °C
    rainfall: np.ndarray       # float32, 0..1
    biome: np.ndarray          # int16, biome_plugin.Biome
    river_flow: np.ndarray     # int32, river points upstream (0: no river)
    dist_convergent: np.ndarray  # float32, km
    dist_divergent: np.ndarray   # float32, km
    dist_volcanic: np.ndarray    # float32, km
    classes: np.ndarray        # uint16 bit mask over TERRAIN_CLASSES
    world_seed: int = 0
    params: dict = field(default_factory=dict)

    def __len__(self) -> int:
        return len(self.index)

    @property
    def area_km2(self) -> float:
        """Area of one cell."""
        return cell_area_km2(self.n_mesh)

    @property
    def is_sea(self) -> np.ndarray:
        return self.height < 0

    @property
    def latitude(self) -> np.ndarray:
        return lat_lon_deg(self.points)[0]

    @property
    def longitude(self) -> np.ndarray:
        return lat_lon_deg(self.points)[1]

    def has(self, name: str) -> np.ndarray:
        """Boolean array: cells with the terrain class ``name``."""
        return (self.classes & _bit(name)) != 0

    def class_names(self, i: int) -> list[str]:
        return [c for k, c in enumerate(TERRAIN_CLASSES) if self.classes[i] & (1 << k)]

    def biome_names(self) -> list[str]:
        from biome_plugin import Biome
        return [Biome(int(b)).name.lower() for b in self.biome]

    ARRAYS = ("index", "region", "height", "relief", "slope", "temperature", "rainfall", "biome", "river_flow",
              "dist_convergent", "dist_divergent", "dist_volcanic", "classes")

    def arrays(self) -> dict[str, np.ndarray]:
        return {k: getattr(self, k) for k in self.ARRAYS}

    @classmethod
    def from_arrays(cls, arrays, n_mesh: int, world_seed: int = 0, params: dict | None = None) -> "Cells":
        data = {k: np.asarray(arrays[k]) for k in cls.ARRAYS}
        return cls(points=fibonacci_points(data["index"], n_mesh), n_mesh=n_mesh, world_seed=world_seed,
                   params=params or {}, **data)


class CellMap:
    """A saved world (``settings/<S>/world``), ready to describe any set of its cells.

    >>> cells = CellMap(world_dir).sample([12, 13, 40])     # every cell of map regions 12, 13 and 40
    """

    def __init__(self, world_dir: str, params: dict | None = None):
        from map_generator import WorldManager
        from map_plugin import MapPlugin
        from region_manager import RegionManager
        from biome_plugin import BiomePlugin
        self.world_dir = world_dir
        self.params = {**TERRAIN_PARAMS, **(params or {})}
        self.world = WorldManager()
        self.world.load(world_dir, with_plugins=False)
        self.regions = RegionManager.__new__(RegionManager)
        MapPlugin.__init__(self.regions, "regions")
        self.regions.load(os.path.join(world_dir, "plugins", "regions"), world=self.world)
        self.biomes = BiomePlugin.__new__(BiomePlugin)
        MapPlugin.__init__(self.biomes, "biomes")
        self.biomes.load(os.path.join(world_dir, "plugins", "biomes"), world=self.world)
        self.n_mesh = len(self.regions.mesh_owner)
        self._mesh_tree = None
        self._rivers = None
        self._features = None

    # ------------------------------------------------------------------ helpers
    @property
    def mesh_tree(self) -> cKDTree:
        if self._mesh_tree is None:
            from region_manager import fibonacci_sphere
            self._mesh_tree = cKDTree(fibonacci_sphere(self.n_mesh))
        return self._mesh_tree

    def _heights(self, points: np.ndarray) -> np.ndarray:
        return np.concatenate([self.world.point_height(points[i:i + 50_000]) for i in range(0, len(points), 50_000)])

    def _river_network(self):
        """(tree of densified river points, their flow, tree of lake points) from plugins/hydrography."""
        if self._rivers is None:
            path = os.path.join(self.world_dir, "plugins", "hydrography", "graph.npz")
            if not os.path.isfile(path):
                self._rivers = (None, None, None)
                return self._rivers
            g = np.load(path)
            pos, edges, lake = g["positions"], g["edges"].astype(int), g["lake_flags"].astype(bool)
            n = len(pos)
            # flow = river points upstream of each point (itself included): propagate from the highest down
            flow = np.ones(n)
            heights = g["heights"]
            down: list[list[int]] = [[] for _ in range(n)]
            for a, b in edges:
                down[a].append(b)
            for a in np.argsort(-heights, kind="stable"):
                for b in down[a]:
                    flow[b] += flow[a]
            # densify every edge to about 5 km so that a cell can find the river crossing it
            p0, p1 = pos[edges[:, 0]], pos[edges[:, 1]]
            seg = np.arccos(np.clip(np.einsum("ij,ij->i", p0, p1), -1, 1)) * PLANET_RADIUS_KM
            k = np.maximum(1, np.ceil(seg / 5.0).astype(int))
            t = np.concatenate([np.arange(m) / m for m in k])[:, None]
            dense = np.repeat(p0, k, axis=0) * (1 - t) + np.repeat(p1, k, axis=0) * t
            dense /= np.linalg.norm(dense, axis=1, keepdims=True)
            dense_flow = np.repeat(flow[edges[:, 0]], k)
            lakes = cKDTree(pos[lake]) if lake.any() else None
            self._rivers = (cKDTree(dense), dense_flow, lakes)
        return self._rivers

    def _feature_trees(self):
        """KD-trees of the points of convergent ranges, rifts and subduction mountains."""
        if self._features is None:
            conv, div, volc = [], [], []
            for f in self.world.geological_features:
                kind = type(f).__name__
                if kind == "Subduction":
                    volc.append(np.asarray(f.mounts))
                    conv.append(np.asarray(f.mounts))
                elif getattr(f, "height", 0) >= 0:
                    conv.append(np.asarray(f.positions))
                else:
                    div.append(np.asarray(f.positions))
            tree = lambda arrs: cKDTree(np.vstack(arrs)) if arrs else None
            self._features = (tree(conv), tree(div), tree(volc))
        return self._features

    @staticmethod
    def _dist_km(tree, points) -> np.ndarray:
        if tree is None:
            return np.full(len(points), np.inf, dtype=np.float32)
        return _arc_km(tree.query(points, workers=-1)[0]).astype(np.float32)

    # ------------------------------------------------------------------ sampling
    def cells_of(self, map_regions) -> np.ndarray:
        """Mesh indices of the cells of the given map regions."""
        return np.nonzero(np.isin(self.regions.mesh_owner, np.asarray(list(map_regions), dtype=int)))[0].astype(np.int32)

    def sample(self, map_regions) -> Cells:
        """Every cell of the given map regions, described."""
        from biome_plugin import _latitude, _temperature_index, _precipitation_index, _classify
        P = self.params
        idx = self.cells_of(map_regions)
        if len(idx) == 0:
            raise ValueError("no cell in these map regions")
        pts = fibonacci_points(idx, self.n_mesh)

        # neighbours up to the widest ring needed (6, 18, 36 points for 1, 2, 3 rings)
        rings = max(P["relief_rings"], P["shelf_rings"], P["arid_rings"])
        k = 1 + 3 * rings * (rings + 1)
        _, nb = self.mesh_tree.query(pts, k=k, workers=-1)                  # (n, k), nb[:, 0] = the cell itself
        uniq, inv = np.unique(nb, return_inverse=True)
        h_all = self._heights(fibonacci_points(uniq, self.n_mesh))
        hn = h_all[inv.reshape(nb.shape)]                                    # (n, k) heights of the neighbourhood
        h = hn[:, 0]
        ring = lambda r: 1 + 3 * r * (r + 1)

        relief = hn[:, :ring(P["relief_rings"])].max(1) - hn[:, :ring(P["relief_rings"])].min(1)
        land = h >= 0
        relief_land = np.where(land, relief, 0.0)
        slope = np.degrees(np.arctan(relief_land / P["slope_length_m"]))

        lat = _latitude(pts)
        t_index = _temperature_index(lat, h)
        temperature = -30.0 + 62.0 * t_index                                  # the inverse of _temperature_index
        rain = _precipitation_index(lat, h, self.biomes.moisture_at(pts))
        biome = _classify(h, t_index, rain, lat, pts).astype(np.int16)

        # water
        dense_tree, dense_flow, lakes = self._river_network()
        flow = np.zeros(len(idx), dtype=np.int32)
        lake = np.zeros(len(idx), bool)
        if dense_tree is not None:
            d, j = dense_tree.query(pts, distance_upper_bound=_chord(P["river_snap_km"]), workers=-1)
            hit = np.isfinite(d)
            flow[hit] = dense_flow[j[hit]]
            if lakes is not None:
                lake = np.isfinite(lakes.query(pts, distance_upper_bound=_chord(P["lake_km"]), workers=-1)[0])
        flow[~land] = 0
        river = land & (flow >= P["river_min_flow"])
        coast = land & (hn[:, 1:ring(1)] < 0).any(1)
        near = hn[:, 1:ring(P["shelf_rings"])]
        sea_near = (near < 0).sum(1)
        shelf = coast & (((near < 0) & (near > -P["shelf_depth_m"])).sum(1) * 2 >= sea_near)

        # geology
        conv_t, div_t, volc_t = self._feature_trees()
        d_conv, d_div, d_volc = (self._dist_km(t, pts) for t in (conv_t, div_t, volc_t))
        d_any = np.minimum(d_conv, d_div)

        # relief class: exactly one of mountains, hills, plains
        mountains = land & ((relief >= P["mountains_relief_m"]) | (h >= P["mountains_height_m"]))
        hills = land & ~mountains & (relief >= P["hills_relief_m"])
        plains = land & ~mountains & ~hills

        from biome_plugin import Biome
        desert = np.isin(biome, [Biome.HOT_DESERT, Biome.COLD_DESERT])
        lowest = hn[:, :ring(P["arid_rings"])].min(1)
        classes = {
            "mountains": mountains, "hills": hills, "plains": plains,
            "floodplain": river & ~mountains & (hn[:, :ring(1)].max(1) - hn[:, :ring(1)].min(1) < P["floodplain_max_relief_m"]),
            "river": river, "lake": land & lake, "coast": coast, "shelf_sea": shelf,
            "volcanic_belt": land & (d_volc <= P["volcanic_km"]),
            "convergent_boundary": land & (d_conv <= P["boundary_km"]),
            "divergent_boundary": land & (d_div <= P["boundary_km"]),
            "old_shield": land & (d_any > P["shield_km"]) & (relief < P["shield_max_relief_m"]),
            "sedimentary_basin": land & (((h < P["basin_max_height_m"]) & (d_any > P["basin_km"]))
                                         | (biome == Biome.WETLAND)),
            "arid_basin": land & desert & (h <= lowest + P["arid_margin_m"]) & ~mountains,
        }
        mask = np.zeros(len(idx), dtype=np.uint16)
        for name, sel in classes.items():
            mask[sel] |= _bit(name)

        return Cells(index=idx, n_mesh=self.n_mesh, region=self.regions.mesh_owner[idx].astype(np.int32), points=pts,
                     height=h.astype(np.float32), relief=relief_land.astype(np.float32), slope=slope.astype(np.float32),
                     temperature=temperature.astype(np.float32), rainfall=rain.astype(np.float32), biome=biome,
                     river_flow=flow, dist_convergent=d_conv, dist_divergent=d_div, dist_volcanic=d_volc,
                     classes=mask, world_seed=int(self.world.seed), params=dict(P))
