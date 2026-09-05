"""
region_manager.py

A MapPlugin that partitions the globe into named cultural/geographical regions
using a SphericalVoronoi tessellation.

Architecture
------------
RegionManager is both the data model (graph of regions, biomes, cultural stubs)
and the MapPlugin renderer (boundary mask in feature_map).

Region graph
------------
Nodes  — one per Voronoi seed; carry:
    pos      : (3,) float64   unit-sphere position of the seed
    height   : float          altitude from WorldManager.point_height
    biome    : Biome          dominant biome (from biome_plugin climate functions)
    culture  : str | None     stub — to be populated externally
    language : str | None     stub — to be populated externally

Edges  — one per pair of adjacent Voronoi regions; carry:
    weight              : float           great-circle arc length between seeds (radians)
    boundary_waypoints  : ndarray | None  (k+2, 3) unit-sphere waypoints along the
                          Voronoi boundary arc (A, p1, …, pk, B), lazily computed
                          on first feature_map call and stored for reuse.
                          None until first render.
    _shared_vertices    : list[int]       indices into sv.vertices of the two shared
                          Voronoi vertices; used to build boundary_waypoints.

Boundary rendering (feature_map)
---------------------------------
For each edge the boundary is drawn as a sequence of terrain-following pixel
paths.  On every feature_map call:

  1. boundary_waypoints are built lazily if not yet present (pure arc points
     between the two shared Voronoi vertices, no perturbation).
  2. Each consecutive waypoint pair (wᵢ, wᵢ₊₁) is projected to pixel
     coordinates (r₀,c₀) and (r₁,c₁).
  3. A terrain-aware Dijkstra finds the cheapest pixel path between them.
     Cost function: step_cost(A→B) = base_dist / (1 + max(0, h[B]))
     so high ground is cheap and valleys are expensive — the path hugs ridges.
     A corridor constraint limits search to pixels within a band around the
     sub-arc, preventing the path from wandering globally.
  4. Consecutive pixels in the path are connected with Bresenham lines.

The feature_map returns a uint8 array of shape (W, H):
    1  — boundary pixel
    0  — interior pixel
"""

from __future__ import annotations

import heapq
import json
import os

import numpy as np
import networkx as nx
from scipy.spatial import SphericalVoronoi

from map_plugin import MapPlugin
from map_generator import WorldManager
from biome_plugin import BiomePlugin, Biome, _latitude, _temperature_index, _precipitation_index, _classify


# ---------------------------------------------------------------------------
# Tunables
# ---------------------------------------------------------------------------

# Waypoints per radian of Voronoi boundary arc length.
# ~5 waypoints/rad → one sub-arc every ~11°, giving localised Dijkstra searches.
_WAYPOINTS_PER_RADIAN = 5.0 / np.pi

# Dijkstra corridor half-width as a multiple of the sub-arc angular length.
# The search is restricted to pixels within this angular distance of the
# straight sub-arc, keeping each Dijkstra local.
_CORRIDOR_FACTOR = 1.5


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _random_dirs(n: int, rng: np.random.Generator) -> np.ndarray:
    """Return n unit vectors drawn uniformly on the sphere. Shape (n, 3)."""
    while True:
        dirs = rng.standard_normal((n, 3))
        norms = np.linalg.norm(dirs, axis=-1, keepdims=True)
        if not np.any(norms < 1e-10):
            return dirs / norms


def _arc_points(p0: np.ndarray, p1: np.ndarray, n: int) -> np.ndarray:
    """
    Return n points evenly spaced along the great-circle arc from p0 to p1,
    endpoints *included*.  Shape (n, 3).
    """
    alpha = np.arccos(np.clip(p0 @ p1, -1.0, 1.0))
    cross = np.cross(p0, p1)
    cross_norm = np.linalg.norm(cross)
    if cross_norm < 1e-10:
        return np.tile(p0, (n, 1))
    normal = cross / cross_norm
    ts = np.linspace(0.0, alpha, n)
    cos_t = np.cos(ts)[:, None]
    sin_t = np.sin(ts)[:, None]
    return p0[None] * cos_t + np.cross(normal, p0)[None] * sin_t   # (n, 3)


# ---------------------------------------------------------------------------
# RegionManager
# ---------------------------------------------------------------------------

class RegionManager(MapPlugin):
    """
    Partitions the globe into cultural/geographical regions via SphericalVoronoi.

    Parameters
    ----------
    world     : WorldManager   the world to partition
    n_regions : int            number of Voronoi seed points (default 1000)
    """

    name = 'regions'

    def __init__(self, world: WorldManager, n_regions: int = 1000):
        super().__init__(RegionManager.name)
        self.__world = world
        self.__rng = np.random.default_rng(world.seed + 7)
        self.__build(n_regions)

    # ------------------------------------------------------------------
    # Public graph access
    # ------------------------------------------------------------------

    @property
    def region_graph(self) -> nx.Graph:
        """Undirected graph of regions. Nodes and edges as described in module docstring."""
        return self.__graph

    # ------------------------------------------------------------------
    # MapPlugin interface
    # ------------------------------------------------------------------

    def feature_map(self, points: np.ndarray, heights_map: np.ndarray,
                    dimensions: tuple[int, int]) -> np.ndarray:
        """
        Return a uint8 boundary mask of shape (W, H).
        1 = boundary pixel, 0 = interior.

        Waypoints are built lazily on the first call and reused on subsequent
        calls.  The Dijkstra paths are recomputed fresh every call so the
        boundary always matches the current pixel-grid resolution exactly.
        """
        W, H = points.shape[:2]
        result = np.zeros((W, H), dtype=np.uint8)

        pts_flat = points.reshape(-1, 3)   # (W*H, 3)

        # Angular size of one pixel (approximate)
        pixel_angle = np.pi / max(W, H)

        # ------------------------------------------------------------------
        # Local helpers
        # ------------------------------------------------------------------

        def project(pos3d: np.ndarray) -> tuple[int, int] | None:
            """Map a unit-sphere point to (row, col), or None if off-map."""
            dots = pts_flat @ pos3d
            idx = int(np.argmax(dots))
            if np.arccos(np.clip(dots[idx], -1.0, 1.0)) > pixel_angle * 4:
                return None
            return idx // H, idx % H

        def draw_line(r0: int, c0: int, r1: int, c1: int):
            """Bresenham line — marks pixels in result in-place."""
            dr = abs(r1 - r0); dc = abs(c1 - c0)
            sr = 1 if r0 < r1 else -1
            sc = 1 if c0 < c1 else -1
            err = dr - dc
            r, c = r0, c0
            for _ in range(dr + dc + 1):
                if 0 <= r < W and 0 <= c < H:
                    result[r, c] = 1
                if r == r1 and c == c1:
                    break
                e2 = 2 * err
                if e2 > -dc:
                    err -= dc; r += sr
                if e2 < dr:
                    err += dr; c += sc

        def dijkstra_ridge(r0: int, c0: int, r1: int, c1: int,
                           corridor_pts: np.ndarray, corridor_angle: float) -> list[tuple[int, int]]:
            """
            Terrain-aware Dijkstra from (r0,c0) to (r1,c1) on the pixel grid.

            Cost function
            -------------
            step_cost(A → B) = base_dist / (1 + max(0, h[B]))

            High pixels are cheap (ridges preferred), low/ocean pixels are
            expensive.  base_dist is 1 for cardinal steps, √2 for diagonals.

            Corridor constraint
            -------------------
            Only pixels whose 3-D position is within `corridor_angle` of at
            least one point in `corridor_pts` (the sub-arc midpoints) are
            considered, keeping each search strictly local.

            Returns the pixel path as a list of (row, col) tuples, or an
            empty list if no path is found (e.g. both endpoints off-map).
            """
            # Build a boolean corridor mask on the pixel grid.
            # corridor_pts: (m, 3) unit vectors along the sub-arc.
            # A pixel at pts_flat[i] is inside the corridor iff
            #   min_j angle(pts_flat[i], corridor_pts[j]) ≤ corridor_angle
            # which is equivalent to max_j dot ≥ cos(corridor_angle).
            cos_thresh = np.cos(corridor_angle)
            # (W*H, m) dot products; keep pixel if any column exceeds threshold
            in_corridor_flat = (pts_flat @ corridor_pts.T).max(axis=1) >= cos_thresh
            in_corridor = in_corridor_flat.reshape(W, H)

            dist = np.full((W, H), np.inf)
            prev: dict[tuple[int, int], tuple[int, int]] = {}
            dist[r0, c0] = 0.0
            heap: list[tuple[float, int, int]] = [(0.0, r0, c0)]
            target = (r1, c1)

            while heap:
                d, r, c = heapq.heappop(heap)
                if (r, c) == target:
                    # Reconstruct path
                    path: list[tuple[int, int]] = []
                    cur: tuple[int, int] = (r, c)
                    while cur in prev:
                        path.append(cur)
                        cur = prev[cur]
                    path.append((r0, c0))
                    path.reverse()
                    return path
                if d > dist[r, c]:
                    continue
                for dr, dc_ in [(-1, 0), (1, 0), (0, -1), (0, 1),
                                 (-1, -1), (-1, 1), (1, -1), (1, 1)]:
                    nr, nc = r + dr, c + dc_
                    if not (0 <= nr < W and 0 <= nc < H):
                        continue
                    if not in_corridor[nr, nc]:
                        continue
                    base = 1.0 if (dr == 0 or dc_ == 0) else 1.4142135623730951
                    h_val = heights_map[nr, nc]
                    step_cost = base / (1.0 + max(0.0, float(h_val)))
                    nd = d + step_cost
                    if nd < dist[nr, nc]:
                        dist[nr, nc] = nd
                        prev[(nr, nc)] = (r, c)
                        heapq.heappush(heap, (nd, nr, nc))

            return []   # target unreachable within corridor

        # ------------------------------------------------------------------
        # Main loop over edges
        # ------------------------------------------------------------------

        for u, v, edata in self.__graph.edges(data=True):

            # Lazy waypoint initialisation
            waypoints = edata.get('boundary_waypoints')
            if waypoints is None:
                waypoints = self.__make_boundary_waypoints(u, v)
                self.__graph[u][v]['boundary_waypoints'] = waypoints

            # Project all waypoints to pixel coordinates.
            # waypoints shape: (k+2, 3) — includes the two Voronoi vertex endpoints.
            px_waypoints: list[tuple[tuple[int, int], np.ndarray]] = []
            for wp in waypoints:
                px = project(wp)
                if px is not None:
                    px_waypoints.append((px, wp))

            if len(px_waypoints) < 2:
                continue   # edge entirely outside the visible map patch

            # Run Dijkstra for each consecutive pair of projected waypoints
            for i in range(len(px_waypoints) - 1):
                (r0, c0), wp0 = px_waypoints[i]
                (r1, c1), wp1 = px_waypoints[i + 1]

                if (r0, c0) == (r1, c1):
                    result[r0, c0] = 1
                    continue

                # Sub-arc angular length drives the corridor width
                sub_arc_len = float(np.arccos(np.clip(wp0 @ wp1, -1.0, 1.0)))
                corridor_angle = max(sub_arc_len * _CORRIDOR_FACTOR, pixel_angle * 3)

                # Corridor reference points: a handful of points along the sub-arc
                n_ref = max(2, int(sub_arc_len / pixel_angle / 4))
                corridor_pts = _arc_points(wp0, wp1, n_ref)   # (n_ref, 3)

                path = dijkstra_ridge(r0, c0, r1, c1, corridor_pts, corridor_angle)

                if not path:
                    # Dijkstra found no path (corridor too tight or endpoints
                    # are the same pixel) — fall back to a straight Bresenham line
                    draw_line(r0, c0, r1, c1)
                    continue

                # Connect path pixels with Bresenham (path is already pixel-contiguous,
                # but draw_line handles the single-pixel case cleanly too)
                for j in range(len(path) - 1):
                    draw_line(path[j][0], path[j][1], path[j + 1][0], path[j + 1][1])

        return result

    # ------------------------------------------------------------------
    # Save / Load
    # ------------------------------------------------------------------

    def save(self, directory: str):
        os.makedirs(directory, exist_ok=True)
        g = self.__graph

        nodes = list(g.nodes())
        node_index = {n: i for i, n in enumerate(nodes)}

        positions = np.array([g.nodes[n]['pos']         for n in nodes], dtype=np.float64)
        heights   = np.array([g.nodes[n]['height']      for n in nodes], dtype=np.float64)
        biomes    = np.array([int(g.nodes[n]['biome'])  for n in nodes], dtype=np.int32)

        cultures  = {str(i): g.nodes[n]['culture']  for i, n in enumerate(nodes) if g.nodes[n]['culture']  is not None}
        languages = {str(i): g.nodes[n]['language'] for i, n in enumerate(nodes) if g.nodes[n]['language'] is not None}

        edge_u, edge_v, edge_w = [], [], []
        wp_index: dict[int, int] = {}   # edge index → position in wp_arrays
        wp_arrays: list[np.ndarray] = []

        for ei, (u, v, edata) in enumerate(g.edges(data=True)):
            edge_u.append(node_index[u])
            edge_v.append(node_index[v])
            edge_w.append(edata['weight'])
            wp = edata.get('boundary_waypoints')
            if wp is not None:
                wp_index[ei] = len(wp_arrays)
                wp_arrays.append(wp)

        edges_arr = np.array([edge_u, edge_v, edge_w], dtype=np.float64).T   # (E, 3)

        if wp_arrays:
            wp_concat  = np.concatenate(wp_arrays, axis=0)                          # (total_pts, 3)
            wp_lengths = np.array([len(w) for w in wp_arrays], dtype=np.int32)
            wp_offsets = np.concatenate([[0], np.cumsum(wp_lengths)])                # (n_arrays+1,)
            wp_edge_map = np.array(sorted(wp_index.items()), dtype=np.int32)         # (n, 2)
        else:
            wp_concat   = np.empty((0, 3), dtype=np.float64)
            wp_offsets  = np.array([0], dtype=np.int32)
            wp_edge_map = np.empty((0, 2), dtype=np.int32)

        np.savez(
            os.path.join(directory, 'regions_graph.npz'),
            positions=positions,
            heights=heights,
            biomes=biomes,
            edges=edges_arr,
            wp_concat=wp_concat,
            wp_offsets=wp_offsets,
            wp_edge_map=wp_edge_map,
        )

        with open(os.path.join(directory, 'regions_meta.json'), 'w') as f:
            json.dump({'cultures': cultures, 'languages': languages}, f, indent=2)

    def load(self, directory: str, **kwargs):
        self.__world = kwargs['world']
        self.__rng   = np.random.default_rng(self.__world.seed + 7)

        data = np.load(os.path.join(directory, 'regions_graph.npz'))
        positions   = data['positions']    # (N, 3)
        heights     = data['heights']      # (N,)
        biomes      = data['biomes']       # (N,)
        edges_arr   = data['edges']        # (E, 3)
        wp_concat   = data['wp_concat']    # (total_pts, 3)
        wp_offsets  = data['wp_offsets']   # (n_arrays+1,)
        wp_edge_map = data['wp_edge_map']  # (n, 2)

        with open(os.path.join(directory, 'regions_meta.json')) as f:
            meta = json.load(f)
        cultures  = meta.get('cultures',  {})
        languages = meta.get('languages', {})

        wp_lookup: dict[int, np.ndarray] = {}
        for edge_idx, arr_idx in wp_edge_map:
            lo = int(wp_offsets[arr_idx])
            hi = int(wp_offsets[arr_idx + 1])
            wp_lookup[int(edge_idx)] = wp_concat[lo:hi]

        self.__graph = nx.Graph()
        keys: list[tuple] = []
        for i in range(len(positions)):
            key = tuple(positions[i])
            keys.append(key)
            self.__graph.add_node(key,
                pos=positions[i],
                height=float(heights[i]),
                biome=Biome(int(biomes[i])),
                culture=cultures.get(str(i)),
                language=languages.get(str(i)),
            )

        for ei, (ui, vi, w) in enumerate(edges_arr):
            u = keys[int(ui)]
            v = keys[int(vi)]
            wp = wp_lookup.get(ei)
            # _shared_vertices is not needed after load — waypoints are already built
            self.__graph.add_edge(u, v,
                weight=float(w),
                boundary_waypoints=wp,
                _shared_vertices=None,
            )

        # Restore the SphericalVoronoi so __make_boundary_waypoints can be called
        # for any edge that still has boundary_waypoints=None after loading.
        # The seed positions are the node positions themselves.
        sv = SphericalVoronoi(positions)
        sv.sort_vertices_of_regions()
        self.__sv = sv

    # ------------------------------------------------------------------
    # Internal build
    # ------------------------------------------------------------------

    def __build(self, n_regions: int):
        # ---- Ensure BiomePlugin is available ----
        biome_plugin = self.__world.get_plugin('biomes')
        if biome_plugin is None:
            biome_plugin = BiomePlugin()
            self.__world.add_plugin(biome_plugin)

        # ---- Seed points and Voronoi tessellation ----
        seeds = _random_dirs(n_regions, self.__rng)
        sv = SphericalVoronoi(seeds)
        sv.sort_vertices_of_regions()
        self.__sv = sv

        # ---- Heights and biomes at each seed ----
        heights = self.__world.point_height(seeds)   # (N,)
        lat = _latitude(seeds)
        T   = _temperature_index(lat, heights)
        P   = _precipitation_index(lat, heights)
        biomes = _classify(heights, T, P)            # (N,) int32

        # ---- Build adjacency graph ----
        self.__graph = nx.Graph()
        keys: list[tuple] = []
        for i, pos in enumerate(seeds):
            key = tuple(pos)
            keys.append(key)
            self.__graph.add_node(key,
                pos=pos,
                height=float(heights[i]),
                biome=Biome(int(biomes[i])),
                culture=None,
                language=None,
            )

        regions = sv.regions
        min_idx = [min(r) for r in regions]
        max_idx = [max(r) for r in regions]

        for i in range(len(regions)):
            for j in range(i + 1, len(regions)):
                if min_idx[j] > max_idx[i]:
                    continue
                if min_idx[i] > max_idx[j]:
                    continue
                shared = list(set(regions[i]) & set(regions[j]))
                if len(shared) >= 2:
                    arc_len = float(np.arccos(np.clip(seeds[i] @ seeds[j], -1.0, 1.0)))
                    self.__graph.add_edge(keys[i], keys[j],
                        weight=arc_len,
                        boundary_waypoints=None,
                        _shared_vertices=shared,
                    )

    def __make_boundary_waypoints(self, u: tuple, v: tuple) -> np.ndarray:
        """
        Build waypoints for the boundary arc between regions u and v.

        The two shared Voronoi vertices A and B are the fixed endpoints.
        k interior waypoints are placed evenly on the great-circle arc A→B,
        with k proportional to arc length (so short edges get few waypoints).

        Returns shape (k+2, 3) — A, p1, …, pk, B.
        """
        edata = self.__graph[u][v]
        shared_indices = edata['_shared_vertices']

        v0 = self.__sv.vertices[shared_indices[0]]
        v1 = self.__sv.vertices[shared_indices[1]]

        arc_len = float(np.arccos(np.clip(v0 @ v1, -1.0, 1.0)))

        # Total points including both endpoints; minimum 2 (just A and B)
        n_total = max(2, int(arc_len * _WAYPOINTS_PER_RADIAN) + 2)

        return _arc_points(v0, v1, n_total)   # (n_total, 3)
