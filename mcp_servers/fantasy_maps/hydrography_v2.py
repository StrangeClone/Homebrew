import numpy as np
import networkx as nx


from map_generator import WorldManager


class HydrographyManagerV2:
    """
    Watershed-tree hydrography.

    Algorithm
    ---------
    1.  Build a *drainage graph* on the Voronoi seed nodes: every land node
        is connected to its steepest downhill neighbour (D8-style).  This
        produces a proper directed *forest* (one tree per drainage basin) with
        no disconnected isolated edges.

    2.  Prune low-order tributaries so only the most significant rivers are kept.

    3.  Subdivide each surviving edge into a chain of arc-sampled points that
        follow the real height surface, inserting slight meander noise so the
        result looks natural.  The subdivision preserves connectivity because
        every inserted point is linked to exactly one upstream and one
        downstream node.
    """

    def __init__(self, world: WorldManager, min_upstream_nodes: int = 3, subdivisions: int = 8):
        self.__world = world
        self.__rng   = np.random.default_rng(world.seed + 42)
        self.__min_upstream = min_upstream_nodes
        self.__subdivisions = subdivisions

        self.__river_graph = nx.DiGraph()
        self.__build()

    # ------------------------------------------------------------------
    @property
    def river_graph(self) -> nx.DiGraph:
        """Directed river graph; nodes carry 'pos' (3-D unit-sphere) and 'height'."""
        return self.__river_graph

    # ------------------------------------------------------------------
    def __build(self):
        points  = self.__world.seeds_positions           # (N, 3)
        heights = self.__world.point_height(points)      # (N,)
        adj     = self.__world.regions_adjacency_graph() # undirected

        # ---- Step 1: build D8-style drainage forest ----
        # Each land node drains to its single steepest downhill neighbour.
        # Nodes with no downhill neighbour (local sinks or ocean) are roots.
        parent  = {}   # node -> downstream node
        for node in adj.nodes():
            if heights[node] < 0:
                continue  # ocean, skip
            best_nbr, best_slope = None, 0.0
            for nbr in adj[node]:
                d = adj[node][nbr]['weight']
                slope = (heights[node] - heights[nbr]) / d
                if slope > best_slope:
                    best_slope, best_nbr = slope, nbr
            if best_nbr is not None:
                parent[node] = best_nbr

        # ---- Step 2: compute upstream count (Strahler order proxy) ----
        upstream_count = {n: 0 for n in adj.nodes()}
        for node in parent:
            cur = parent.get(node)
            while cur is not None:
                upstream_count[cur] += 1
                cur = parent.get(cur)

        # ---- Step 3: keep only edges with enough upstream nodes ----
        kept_edges = [
            (u, v) for u, v in parent.items()
            if upstream_count[u] >= self.__min_upstream
        ]

        # ---- Step 4: subdivide each kept edge with smooth arcs ----
        draft = nx.DiGraph()
        for u, v in kept_edges:
            self.__subdivide_edge(draft, points[u], heights[u], points[v], heights[v])

        self.__river_graph = draft

    # ------------------------------------------------------------------
    def __subdivide_edge(self, graph: nx.DiGraph,
                         p_up: np.ndarray, h_up: float,
                         p_dn: np.ndarray, h_dn: float):
        """
        Insert `subdivisions` intermediate nodes between p_up and p_dn along the
        great-circle arc, each slightly perturbed (meander), heights queried from
        the world model.  Connects them into a chain upstream->downstream.
        """
        k = self.__subdivisions
        arc = self.__sample_arc(p_up, p_dn, k)  # (k, 3)

        # Tiny tangential meander noise proportional to arc length
        arc_len = np.arccos(np.clip(p_up @ p_dn, -1, 1))
        noise_std = arc_len / (k * 4)
        arc = self.__perturb(arc, noise_std)     # still unit-sphere

        mid_heights = self.__world.point_height(arc)  # (k,)

        # Force monotone decrease along the chain so we never get uphill segments
        chain_h = np.concatenate([[h_up], mid_heights, [h_dn]])
        chain_p = np.concatenate([p_up[None], arc, p_dn[None]], axis=0)
        chain_h = self.__enforce_monotone(chain_h)

        for i in range(len(chain_h) - 1):
            if chain_h[i] > chain_h[i + 1]:  # sanity - must be downhill
                self.__add_seg(graph,
                               chain_p[i],   chain_h[i],
                               chain_p[i+1], chain_h[i+1])

    # ------------------------------------------------------------------
    @staticmethod
    def __enforce_monotone(h: np.ndarray) -> np.ndarray:
        """Clamp heights so they never increase downstream (left to right)."""
        out = h.copy()
        for i in range(1, len(out)):
            if out[i] > out[i - 1]:
                out[i] = out[i - 1]
        return out

    # ------------------------------------------------------------------
    @staticmethod
    def __sample_arc(p1: np.ndarray, p2: np.ndarray, k: int) -> np.ndarray:
        """k evenly-spaced points on the great-circle arc from p1 to p2, endpoints excluded."""
        alpha = np.arccos(np.clip(p1 @ p2, -1, 1))
        n = np.cross(p1, p2)
        nn = np.linalg.norm(n)
        if nn < 1e-10:
            n = np.array([1, 0, 0]) if abs(p1[0]) < 0.9 else np.array([0, 1, 0])
        else:
            n /= nn
        thetas = np.linspace(0, 1, k + 2)[1:-1] * alpha  # (k,)
        cos_t = np.cos(thetas)[:, None]
        sin_t = np.sin(thetas)[:, None]
        return p1[None] * cos_t + np.cross(n, p1)[None] * sin_t  # (k, 3)

    # ------------------------------------------------------------------
    def __perturb(self, pts: np.ndarray, std: float) -> np.ndarray:
        """Nudge each point in its tangent plane; re-normalise to unit sphere."""
        ref = np.array([0, 1, 0])
        e1 = np.cross(pts, ref)
        bad = np.linalg.norm(e1, axis=-1) < 1e-6
        e1[bad] = np.cross(pts[bad], np.array([1, 0, 0]))
        e1 /= np.linalg.norm(e1, axis=-1, keepdims=True)
        e2  = np.cross(pts, e1)

        noise = self.__rng.normal(0, std, (pts.shape[0], 2))
        delta = noise[:, 0:1] * e1 + noise[:, 1:2] * e2
        moved = pts + delta
        norms = np.linalg.norm(moved, axis=-1, keepdims=True)
        return moved / np.where(norms > 1e-10, norms, 1.0)

    # ------------------------------------------------------------------
    @staticmethod
    def __add_seg(graph: nx.DiGraph,
                  pos_up: np.ndarray, h_up: float,
                  pos_dn: np.ndarray, h_dn: float):
        ku = tuple(pos_up)
        kd = tuple(pos_dn)
        if ku not in graph:
            graph.add_node(ku, pos=pos_up, height=h_up)
        if kd not in graph:
            graph.add_node(kd, pos=pos_dn, height=h_dn)
        graph.add_edge(ku, kd)
