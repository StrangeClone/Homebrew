"""
region_manager.py

A MapPlugin that divides the globe into provinces (land regions) and named seas (sea regions).

Algorithm (run once, then cached)
---------------------------------
1. Seeds. ``n_seeds`` points (default 5000) are drawn uniformly on the sphere. Seeds on land are
   all kept; of the seeds at sea only ``sea_keep`` (default 10%) are kept, so seas get far larger
   regions than land. Sea regions exist to give names to seas and oceans.
2. Mesh. ``n_mesh`` points (default 1,000,000) on a Fibonacci sphere, about 24 km apart on a
   planet of radius 6,750 km, with their altitude from WorldManager.point_height. Each point is
   linked to its 6 nearest neighbours.
3. Cost-distance growth. Every region grows from its seed over the mesh with a multi-source
   Dijkstra (scipy.sparse.csgraph). Land regions only grow over land and sea regions only over sea,
   so the two are computed independently and coastlines are always borders. On land a step costs
   more over high ground, uphill and onto a river (if the world has a hydrography plugin), so
   borders settle on ridges and rivers. Land masses (islands) or water bodies (lakes, inland seas)
   that no seed reaches become regions of their own when they are big enough, otherwise they join
   the nearest region of the same kind.
4. Light domain warp. Each mesh point takes the owner of the mesh point nearest to
   ``p + warp_amplitude * noise(p)`` (if that point is of the same kind), which breaks up the
   regular look of borders across flat land.
5. Vector borders. Borders are extracted from the labelled mesh on its Delaunay triangulation
   (marching triangles: segments join the midpoints of edges whose ends belong to different
   regions) and chained into polylines, one or more for each pair of neighbouring regions.

Saved data (plugins/regions/)
-----------------------------
regions.npz
    owner        (n_mesh,) int16   region of every Fibonacci mesh point (region_at uses it)
    seeds        (R, 3)    float32 seed position of every region
    is_sea       (R,)      bool
    area_km2     (R,)      float32
    mean_height  (R,)      float32 mean altitude of the region's mesh points (metres)
    biome        (R,)      int16   dominant Biome (biome_plugin.Biome) of the region
    biome_share  (R, B)    float32 share of the region's area in each Biome (rows sum to 1)
    moisture     (R,)      float32 mean moisture index (biome_plugin.compute_moisture) of the region,
                                   or -1 if the world's biomes plugin has no moisture field
    vertices     (V, 3)    float32 border vertices on the unit sphere, polylines stored one after another
    line_offsets (L+1,)    int64   polyline k is vertices[line_offsets[k]:line_offsets[k+1]]
    line_pairs   (L, 2)    int16   the two regions on either side of polyline k
regions_meta.json
    the parameters used, plus a "regions" list (id, kind) where names and notes can be added by
    hand or by other tools; they are kept on load and save.

Rendering (feature_map) only draws the cached polylines: 0 = nothing, 1 = border between two land
regions, 2 = coastline (land against sea), 3 = border between two sea regions.
"""

from __future__ import annotations

import json
import os

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.csgraph import connected_components, dijkstra
from scipy.spatial import ConvexHull, cKDTree

from map_plugin import MapPlugin
from biome_plugin import Biome, _latitude, _temperature_index, _precipitation_index, _classify

BORDER_NONE, BORDER_LAND, BORDER_COAST, BORDER_SEA = 0, 1, 2, 3
PLANET_RADIUS_KM = 6_750.0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _random_dirs(n: int, rng: np.random.Generator) -> np.ndarray:
    """n unit vectors drawn uniformly on the sphere, shape (n, 3)."""
    d = rng.standard_normal((n, 3))
    return d / np.linalg.norm(d, axis=1, keepdims=True)


def fibonacci_sphere(n: int) -> np.ndarray:
    """n nearly evenly spaced points on the unit sphere (same layout as hydrography.py), shape (n, 3)."""
    i = np.arange(n)
    phi = (1 + np.sqrt(5)) / 2
    lat = np.arcsin(2 * i / (n - 1) - 1)
    lon = 2 * np.pi * i / phi
    return np.stack([np.cos(lat) * np.sin(lon), np.sin(lat), np.cos(lat) * np.cos(lon)], axis=-1)


def _normalize(v: np.ndarray) -> np.ndarray:
    return v / np.linalg.norm(v, axis=-1, keepdims=True)


def _chunked(fn, points: np.ndarray, chunk: int = 100_000) -> np.ndarray:
    return np.concatenate([fn(points[i:i + chunk]) for i in range(0, len(points), chunk)])


# ---------------------------------------------------------------------------
# RegionManager
# ---------------------------------------------------------------------------

class RegionManager(MapPlugin):
    """
    Provinces and seas of a world.

    Parameters
    ----------
    world          : WorldManager  the world to divide
    n_seeds        : int           seeds drawn on the whole sphere (5000 to 10000 recommended)
    n_mesh         : int           Fibonacci mesh points used for the growth
    sea_keep       : float         fraction of sea seeds kept
    warp_amplitude : float         domain warp strength, in radians (0 disables it)
    min_island     : int           mesh points an unseeded land mass or water body needs to become
                                   a region of its own
    seeds          : (R, 3) array  optional: grow the regions from these seeds, in this order, instead of
                                   drawing new ones (pass the ``seeds`` of a previous build to rebuild after
                                   the altitudes changed: region i stays region i). Islands or water bodies
                                   no seed reaches get new ids after them.
    seed_is_sea    : (R,) bool     with ``seeds``: the kind each region must keep. A seed that now lies on
                                   the other kind moves to the nearest mesh point of its own kind.
    """

    def __init__(self, world, n_seeds: int = 5000, n_mesh: int = 1_000_000, sea_keep: float = 0.1,
                 warp_amplitude: float = 0.006, min_island: int = 40, verbose: bool = False,
                 seeds: np.ndarray | None = None, seed_is_sea: np.ndarray | None = None):
        super().__init__('regions')
        self.__world = world
        self.__verbose = verbose
        self.__tree = None
        self.__params = {'n_seeds': n_seeds, 'n_mesh': n_mesh, 'sea_keep': sea_keep,
                         'warp_amplitude': warp_amplitude, 'min_island': min_island,
                         'world_seed': int(world.seed)}
        self.__notes: dict[int, dict] = {}
        self.__fixed_seeds = None if seeds is None else (np.asarray(seeds, dtype=np.float64),
                                                         np.asarray(seed_is_sea, dtype=bool))
        self.moved_seeds: dict[int, float] = {}    # with fixed seeds: region -> distance its seed moved (km)
        if seeds is not None:
            self.__params['fixed_seeds'] = True
        self.__build()

    # ------------------------------------------------------------------
    # Public data access
    # ------------------------------------------------------------------

    @property
    def params(self) -> dict:
        return dict(self.__params)

    @property
    def n_regions(self) -> int:
        return len(self.__seeds)

    @property
    def is_sea(self) -> np.ndarray:
        return self.__is_sea

    @property
    def area_km2(self) -> np.ndarray:
        return self.__area

    @property
    def mean_height(self) -> np.ndarray:
        return self.__mean_height

    @property
    def biome(self) -> np.ndarray:
        return self.__biome

    @property
    def moisture(self) -> np.ndarray:
        """Mean moisture index of every region, -1 where unknown."""
        return self.__moisture

    @property
    def biome_share(self) -> np.ndarray:
        """Share of each region's area in each Biome, shape (R, len(Biome)); rows sum to 1."""
        return self.__biome_share

    @property
    def seeds(self) -> np.ndarray:
        return self.__seeds

    @property
    def mesh_owner(self) -> np.ndarray:
        """Region of every point of the Fibonacci mesh (fibonacci_sphere(len(mesh_owner)))."""
        return self.__owner

    def borders(self) -> list[tuple[int, int, np.ndarray]]:
        """All border polylines as (region_a, region_b, points (k, 3))."""
        return [(int(a), int(b), self.__vertices[self.__offsets[k]:self.__offsets[k + 1]])
                for k, (a, b) in enumerate(self.__pairs)]

    def neighbours(self, region: int) -> list[int]:
        """Regions sharing a border with ``region``."""
        p = self.__pairs
        return sorted(set(p[p[:, 0] == region, 1].tolist()) | set(p[p[:, 1] == region, 0].tolist()))

    def region_at(self, points: np.ndarray) -> np.ndarray:
        """Region id of one or more unit-sphere points, shape (..., 3) -> (...)."""
        points = np.asarray(points, dtype=np.float64)
        _, idx = self.__mesh_tree().query(points.reshape(-1, 3))
        return self.__owner[idx].reshape(points.shape[:-1]).astype(int)

    # ------------------------------------------------------------------
    # MapPlugin interface
    # ------------------------------------------------------------------

    def feature_map(self, points: np.ndarray, heights_map: np.ndarray, dimensions) -> np.ndarray:
        """
        uint8 mask of the grid ``points`` (shape (A, B, 3)): BORDER_LAND, BORDER_COAST or BORDER_SEA
        where a cached border passes, BORDER_NONE elsewhere. Works for whole-world maps and local
        patches: borders are densified to half a pixel and snapped to the nearest grid point.
        """
        shape = points.shape[:-1]
        flat = points.reshape(-1, 3)
        result = np.zeros(len(flat), dtype=np.uint8)
        r, c = shape[0] // 2, shape[1] // 2
        steps = [np.arccos(np.clip(points[r, c] @ points[min(r + 1, shape[0] - 1), c], -1, 1)),
                 np.arccos(np.clip(points[r, c] @ points[r, min(c + 1, shape[1] - 1)], -1, 1))]
        pixel = max(max(steps), 1e-6)

        mean = flat.mean(axis=0)
        local = np.linalg.norm(mean) > 0.5            # a patch, not the whole globe
        if local:
            centre = _normalize(mean)
            radius = np.arccos(np.clip(flat @ centre, -1, 1)).max() + 0.02
        tree = cKDTree(flat)

        for a, b, line in self.borders():
            if local and np.arccos(np.clip(line @ centre, -1, 1)).min() > radius:
                continue
            seg_len = np.arccos(np.clip(np.einsum('ij,ij->i', line[:-1], line[1:]), -1, 1))
            n = (seg_len / (pixel * 0.5)).astype(int) + 1
            t = np.concatenate([np.arange(k) / k for k in n])[:, None]
            p0 = np.repeat(line[:-1], n, axis=0)
            p1 = np.repeat(line[1:], n, axis=0)
            dense = np.vstack([_normalize(p0 * (1 - t) + p1 * t), line[-1:]])
            dist, idx = tree.query(dense, distance_upper_bound=pixel)
            idx = idx[np.isfinite(dist)]
            sea_a, sea_b = self.__is_sea[a], self.__is_sea[b]
            if sea_a and sea_b:
                result[idx] = np.where(result[idx] == BORDER_NONE, BORDER_SEA, result[idx])
            elif sea_a or sea_b:
                result[idx] = BORDER_COAST
            else:
                result[idx] = np.where(result[idx] == BORDER_COAST, BORDER_COAST, BORDER_LAND)
        return result.reshape(shape)

    # ------------------------------------------------------------------
    # Save / Load
    # ------------------------------------------------------------------

    def save(self, directory: str):
        os.makedirs(directory, exist_ok=True)
        np.savez_compressed(os.path.join(directory, 'regions.npz'),
                            owner=self.__owner.astype(np.int16), seeds=self.__seeds.astype(np.float32),
                            is_sea=self.__is_sea, area_km2=self.__area.astype(np.float32),
                            mean_height=self.__mean_height.astype(np.float32), biome=self.__biome.astype(np.int16),
                            biome_share=self.__biome_share.astype(np.float32),
                            moisture=self.__moisture.astype(np.float32),
                            vertices=self.__vertices.astype(np.float32), line_offsets=self.__offsets,
                            line_pairs=self.__pairs.astype(np.int16))
        meta = {'params': self.__params,
                'regions': [{'id': i, 'kind': 'sea' if self.__is_sea[i] else 'land', **self.__notes.get(i, {})}
                            for i in range(self.n_regions)]}
        with open(os.path.join(directory, 'regions_meta.json'), 'w') as f:
            json.dump(meta, f, indent=1)

    def load(self, directory: str, **kwargs):
        self.__world = kwargs.get('world')
        self.__verbose = False
        self.__tree = None
        d = np.load(os.path.join(directory, 'regions.npz'))
        self.__owner = d['owner'].astype(np.int32)
        self.__seeds = d['seeds'].astype(np.float64)
        self.__is_sea = d['is_sea'].astype(bool)
        self.__area = d['area_km2'].astype(np.float64)
        self.__mean_height = d['mean_height'].astype(np.float64)
        self.__biome = d['biome'].astype(int)
        if 'biome_share' in d:
            self.__biome_share = d['biome_share'].astype(np.float64)
            if self.__biome_share.shape[1] < len(Biome):     # saved before biomes were added to the list
                self.__biome_share = np.pad(self.__biome_share, ((0, 0), (0, len(Biome) - self.__biome_share.shape[1])))
        else:   # saved before biome shares existed: the dominant biome only
            self.__biome_share = np.zeros((len(self.__biome), len(Biome)))
            self.__biome_share[np.arange(len(self.__biome)), self.__biome] = 1.0
        self.__moisture = d['moisture'].astype(np.float64) if 'moisture' in d else np.full(len(self.__biome), -1.0)
        self.__vertices = d['vertices'].astype(np.float64)
        self.__offsets = d['line_offsets'].astype(np.int64)
        self.__pairs = d['line_pairs'].astype(int).reshape(-1, 2)
        with open(os.path.join(directory, 'regions_meta.json')) as f:
            meta = json.load(f)
        self.__params = meta['params']
        self.__notes = {r['id']: {k: v for k, v in r.items() if k not in ('id', 'kind')} for r in meta['regions']}

    # ------------------------------------------------------------------
    # Build
    # ------------------------------------------------------------------

    def __log(self, *args):
        if self.__verbose:
            print('[regions]', *args, flush=True)

    def __mesh_tree(self) -> cKDTree:
        if self.__tree is None:
            self.__tree = cKDTree(fibonacci_sphere(len(self.__owner)))
        return self.__tree

    def __build(self):
        p = self.__params
        world = self.__world
        rng = np.random.default_rng(world.seed + 7)

        # ---- mesh and altitudes
        mesh = fibonacci_sphere(p['n_mesh'])
        heights = _chunked(world.point_height, mesh)
        land = heights > 0
        self.__log(f'mesh: {len(mesh)} points, {land.mean():.1%} land')

        tree = cKDTree(mesh)
        self.__tree = tree
        dist, nbr = tree.query(mesh, k=7)
        dist, nbr = dist[:, 1:], nbr[:, 1:]

        # ---- seeds: every land seed, sea_keep of the sea seeds (or the given ones, in their order)
        if self.__fixed_seeds is not None:
            seed_nodes = self.__place_fixed_seeds(mesh, tree, land)
        else:
            seeds = _random_dirs(p['n_seeds'], rng)
            seed_nodes = tree.query(seeds)[1]
            keep = land[seed_nodes] | (rng.random(len(seeds)) < p['sea_keep'])
            seed_nodes = np.unique(seed_nodes[keep])          # two seeds on one mesh point count once
        self.__log(f'seeds: {int(land[seed_nodes].sum())} land, {int((~land[seed_nodes]).sum())} sea')

        # ---- step costs; only edges joining two points of the same kind exist
        a = np.repeat(np.arange(len(mesh)), nbr.shape[1])
        b = nbr.ravel()
        d = dist.ravel()
        same = land[a] == land[b]
        a, b, d = a[same], b[same], d[same]
        ha, hb = heights[a], heights[b]
        cost = d.copy()
        on_land = land[a]
        cost[on_land] *= 1 + (np.maximum(ha, hb)[on_land].clip(0) / 800.0) ** 2   # highlands are hard to cross
        cost[on_land] += d[on_land] * 4 * np.maximum(0, hb - ha)[on_land] / 300.0  # climbing is hard
        river = self.__river_mask(world, tree, len(mesh))
        if river is not None:
            onto_river = on_land & river[b] & ~river[a]
            cost[onto_river] += d[onto_river] * 15                                  # rivers are natural borders
        graph = csr_matrix((cost, (a, b)), shape=(len(mesh), len(mesh)))

        # ---- multi-source growth (land and sea are disconnected, so they grow independently)
        _, _, owner_node = dijkstra(graph, directed=True, indices=seed_nodes, min_only=True,
                                    return_predecessors=True)
        owner_node = owner_node.astype(np.int64)        # mesh index of the winning seed, negative if unreached
        self.__log('growth done')

        # ---- land masses and water bodies that no seed reached
        n_comp, comp = connected_components(graph, directed=False)
        new_seed_nodes = []
        unreached = owner_node < 0
        if unreached.any():
            sizes = np.bincount(comp[unreached], minlength=n_comp)
            for c in np.flatnonzero(sizes >= p['min_island']):
                members = np.flatnonzero((comp == c) & unreached)
                centre = _normalize(mesh[members].mean(axis=0))
                node = members[np.argmax(mesh[members] @ centre)]
                owner_node[members] = node
                new_seed_nodes.append(node)
            rest = np.flatnonzero(owner_node < 0)
            for kind in (True, False):
                todo = rest[land[rest] == kind]
                done = np.flatnonzero((owner_node >= 0) & (land == kind))
                if len(todo) and len(done):
                    owner_node[todo] = owner_node[done[cKDTree(mesh[done]).query(mesh[todo])[1]]]
        all_seed_nodes = np.concatenate([seed_nodes, np.array(new_seed_nodes, dtype=np.int64)])
        region_of_node = np.full(len(mesh), -1)
        region_of_node[all_seed_nodes] = np.arange(len(all_seed_nodes))
        owner = region_of_node[owner_node]
        self.__log(f'regions: {len(all_seed_nodes)} ({len(new_seed_nodes)} for unseeded islands or water bodies)')

        # ---- light domain warp, never across the coast
        if p['warp_amplitude'] > 0:
            perlin = world._WorldManager__perlin
            freq = 0.5 / p['warp_amplitude']
            offset = np.stack([_chunked(lambda q, k=k: perlin(q * freq, 3, rng=np.random.default_rng(world.seed + 100 + k)),
                                        mesh) for k in range(3)], axis=-1)
            target = tree.query(_normalize(mesh + p['warp_amplitude'] * offset))[1]
            owner = np.where(land[target] == land, owner[target], owner)
            owner[all_seed_nodes] = np.arange(len(all_seed_nodes))    # a region always keeps its seed

        # ---- per-region data
        n_reg = len(all_seed_nodes)
        counts = np.bincount(owner, minlength=n_reg)
        self.__owner = owner.astype(np.int32)
        self.__seeds = mesh[all_seed_nodes]
        self.__is_sea = ~land[all_seed_nodes]
        self.__area = counts * (4 * np.pi * PLANET_RADIUS_KM ** 2 / len(mesh))
        self.__mean_height = np.bincount(owner, weights=heights, minlength=n_reg) / np.maximum(counts, 1)
        self.update_biomes(heights)

        # ---- vector borders
        self.__extract_borders(mesh, owner)
        self.__log(f'borders: {len(self.__pairs)} polylines, {len(self.__vertices)} vertices')

    def __place_fixed_seeds(self, mesh: np.ndarray, tree: cKDTree, land: np.ndarray) -> np.ndarray:
        """Mesh node of each given seed, on the kind (land / sea) its region must keep, two seeds never sharing one."""
        seeds, is_sea = self.__fixed_seeds
        nodes = tree.query(_normalize(seeds))[1]
        used: set[int] = set()
        kind_trees = {}
        for i in range(len(nodes)):
            want_land = not is_sea[i]
            node = int(nodes[i])
            if land[node] != want_land or node in used:
                if want_land not in kind_trees:
                    idx = np.flatnonzero(land == want_land)
                    kind_trees[want_land] = (idx, cKDTree(mesh[idx]))
                idx, kt = kind_trees[want_land]
                k = 8
                while True:
                    cand = idx[np.atleast_1d(kt.query(mesh[node], k=min(k, len(idx)))[1])]
                    free = [c for c in cand.tolist() if c not in used]
                    if free or k >= len(idx):
                        break
                    k *= 4
                new = free[0]
                self.moved_seeds[i] = float(np.arccos(np.clip(mesh[new] @ mesh[node], -1, 1)) * PLANET_RADIUS_KM)
                node = new
            used.add(node)
            nodes[i] = node
        self.__log(f'fixed seeds: {len(nodes)}, {len(self.moved_seeds)} moved to keep their kind')
        return nodes.astype(np.int64)

    def update_biomes(self, heights: np.ndarray | None = None):
        """
        (Re)computes biome, biome_share and moisture of every region from the world's altitudes and
        the moisture field of its biomes plugin (if any), leaving the regions themselves untouched.
        Call it after changing the biome model or building the moisture field, then save.
        ``heights`` are the mesh altitudes, computed from the world when not given.
        """
        world = self.__world
        owner = self.__owner.astype(np.int64)
        n_reg = len(self.__seeds)
        mesh = fibonacci_sphere(len(owner))
        if heights is None:
            heights = _chunked(world.point_height, mesh)
        bio = world.get_plugin('biomes') if hasattr(world, 'get_plugin') else None
        moisture = bio.moisture_at(mesh) if bio is not None and hasattr(bio, 'moisture_at') else None
        lat = _latitude(mesh)
        biomes = _classify(heights, _temperature_index(lat, heights), _precipitation_index(lat, heights, moisture), lat, mesh)
        n_b = len(Biome)
        per_biome = np.bincount(owner * n_b + biomes, minlength=n_reg * n_b).reshape(n_reg, n_b)
        self.__biome = per_biome.argmax(axis=1)
        self.__biome_share = per_biome / np.maximum(per_biome.sum(axis=1, keepdims=True), 1)
        counts = np.maximum(np.bincount(owner, minlength=n_reg), 1)
        self.__moisture = (np.bincount(owner, weights=moisture, minlength=n_reg) / counts
                           if moisture is not None else np.full(n_reg, -1.0))

    @staticmethod
    def __river_mask(world, tree: cKDTree, n: int):
        """Mesh points lying on a river of the world's hydrography plugin, or None without one."""
        hydro = world.get_plugin('hydrography') if hasattr(world, 'get_plugin') else None
        if hydro is None:
            return None
        g = hydro.river_graph
        pos = np.array([g.nodes[k]['pos'] for k in g.nodes if not g.nodes[k].get('lake')])
        mask = np.zeros(n, bool)
        if len(pos):
            mask[tree.query(pos)[1]] = True
        return mask

    def __extract_borders(self, mesh: np.ndarray, owner: np.ndarray):
        """Marching triangles on the mesh's Delaunay triangulation, then chaining into polylines."""
        tri = ConvexHull(mesh).simplices                                       # (T, 3)
        lab = owner[tri]
        T = len(tri)
        e = np.concatenate([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]])   # edge k of triangle t at k*T+t
        e.sort(axis=1)
        uniq, inv = np.unique(e, axis=0, return_inverse=True)
        inv = inv.ravel()
        diff = np.stack([lab[:, 0] != lab[:, 1], lab[:, 1] != lab[:, 2], lab[:, 2] != lab[:, 0]], axis=1)
        n_diff = diff.sum(axis=1)

        # nodes: midpoint of mesh edge i -> i; centre of triangle t -> len(uniq) + t
        seg_u, seg_v, seg_pair = [], [], []
        two = np.flatnonzero(n_diff == 2)          # one vertex differs from the other two
        if len(two):
            ks = np.argwhere(diff[two])[:, 1].reshape(-1, 2)
            seg_u.append(inv[ks[:, 0] * T + two])
            seg_v.append(inv[ks[:, 1] * T + two])
            agree = 3 - ks[:, 0] - ks[:, 1]       # the edge whose two ends share a region
            seg_pair.append(np.sort(np.stack([lab[two, agree], lab[two, (agree + 2) % 3]], 1), axis=1))
        three = np.flatnonzero(n_diff == 3)        # three regions meet: three segments to the centre
        for k in range(3):
            if len(three):
                seg_u.append(len(uniq) + three)
                seg_v.append(inv[k * T + three])
                seg_pair.append(np.sort(np.stack([lab[three, k], lab[three, (k + 1) % 3]], 1), axis=1))
        seg_u = np.concatenate(seg_u)
        seg_v = np.concatenate(seg_v)
        seg_pair = np.concatenate(seg_pair)
        node_pos = np.concatenate([_normalize(mesh[uniq[:, 0]] + mesh[uniq[:, 1]]),
                                   _normalize(mesh[tri].sum(axis=1))])

        # chain the segments of each pair of regions into polylines
        order = np.lexsort((seg_pair[:, 1], seg_pair[:, 0]))
        seg_u, seg_v, seg_pair = seg_u[order], seg_v[order], seg_pair[order]
        starts = np.flatnonzero(np.r_[True, np.any(seg_pair[1:] != seg_pair[:-1], axis=1)])
        ends = np.r_[starts[1:], len(seg_u)]
        chain: list[int] = []
        offsets = [0]
        pairs = []
        for s, t in zip(starts, ends):
            adj: dict[int, list[int]] = {}
            for u, v in zip(seg_u[s:t].tolist(), seg_v[s:t].tolist()):
                adj.setdefault(u, []).append(v)
                adj.setdefault(v, []).append(u)
            seen: set[tuple[int, int]] = set()
            for start in [n for n, nb in adj.items() if len(nb) != 2] + list(adj):   # open lines first, then loops
                for nxt in adj[start]:
                    if (start, nxt) in seen:
                        continue
                    line = [start]
                    prev, cur = start, nxt
                    seen.add((prev, cur)); seen.add((cur, prev))
                    while True:
                        line.append(cur)
                        if len(adj[cur]) != 2 or cur == start:
                            break
                        n2 = adj[cur][0] if adj[cur][0] != prev else adj[cur][1]
                        if (cur, n2) in seen:
                            break
                        seen.add((cur, n2)); seen.add((n2, cur))
                        prev, cur = cur, n2
                    chain.extend(line)
                    offsets.append(len(chain))
                    pairs.append(seg_pair[s])
        self.__vertices = node_pos[np.array(chain, dtype=np.int64)]
        self.__offsets = np.array(offsets, dtype=np.int64)
        self.__pairs = np.array(pairs, dtype=int).reshape(-1, 2)
