import numpy as np
import networkx as nx
import heapq

from scipy.spatial import KDTree
from map_generator import WorldManager
from map_plugin import MapPlugin

class HydrographyManager(MapPlugin):

    def __init__(self, world: WorldManager, major_rivers_count : int = 100):
        super().__init__('hydrography')

        self.world = world
        self.__rng   = np.random.default_rng(world.seed + 42)
        self.__river_graph = nx.DiGraph()

        self.__initialize_points()
        self.__lakes_indices = []
        self.__build(major_rivers_count)

        max_iterations = 5
        i = 0
        while len(self.__lakes_indices) > 0 and i < max_iterations:
            self.__lakes_generation()
            self.__build(int(major_rivers_count / 2), exp=(0.5 ** i+2))
            i += 1

    @property
    def river_graph(self) -> nx.DiGraph:
        """Directed river graph; nodes carry 'pos' (3-D unit-sphere) and 'height'."""
        return self.__river_graph
    
    __NUM_FIBONACCI_POINT = 40_000
    
    def __initialize_points(self):
        self.__points_cache = HydrographyManager.__fibonacci_sphere(HydrographyManager.__NUM_FIBONACCI_POINT)
        
        self.__heights_cache = self.world.point_height(self.__points_cache)
        mask = self.__heights_cache > -100
        self.__points_cache = self.__points_cache[mask]
        self.__heights_cache = self.__heights_cache[mask]

        tree = KDTree(self.__points_cache)
        distances, indices = tree.query(self.__points_cache, k=9)
        self.__adjacency_cache = indices[:, 1:]
        self.__distances_cache = distances[:, 1:]

        self.__max_river_id = 0

    def __build(self, n_rivers : int, exp : float = 0.5):
        weights = np.pow(np.where(self.__heights_cache > 0, self.__heights_cache, 0), exp)
        weights /= weights.sum()

        rivers_indices = self.__rng.choice(weights.shape[0], (n_rivers), replace=False, p=weights)
        rivers_indices = rivers_indices[self.__heights_cache[rivers_indices].argsort()[::-1]]
        previous_indices = np.full(shape=rivers_indices.shape, fill_value=-1)
    
        river_ids = np.arange(n_rivers) + self.__max_river_id
        self.__max_river_id += n_rivers

        while rivers_indices.shape[0] > 0:
            rivers_indices, previous_indices, river_ids = self.__step(rivers_indices, previous_indices, river_ids)

    def __step(self, current_points : np.ndarray, previous_points : np.ndarray, river_ids : np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        heights = self.__heights_cache[self.__adjacency_cache[current_points]]

        heights_order = heights.argsort(axis=-1)
        sorted_neighbours = self.__adjacency_cache[current_points][np.arange(current_points.shape[0])[:, None], heights_order]
        step_selection = sorted_neighbours[:, 0]
        points_to_replace = step_selection == previous_points
        step_selection[points_to_replace] = sorted_neighbours[points_to_replace, 1]

        # Look up the distance for the actually chosen neighbour by finding its
        # slot in the adjacency cache — distances are stored in the same slot order.
        chosen_neighbour_slots = np.where(
            self.__adjacency_cache[current_points] == step_selection[:, None]
        )[1]
        distances = self.__distances_cache[current_points, chosen_neighbour_slots]

        rivers_to_merge, rivers_to_lake = self.__add_river_segments(self.__points_cache[current_points], self.__heights_cache[current_points],
                                                                     self.__points_cache[step_selection], self.__heights_cache[step_selection], 
                                                                     distances, river_ids)
        
        self.__lakes_indices += current_points[rivers_to_lake].tolist()
        
        next_step_indices = (self.__heights_cache[step_selection] > 0) & ~rivers_to_merge & ~rivers_to_lake
        return step_selection[next_step_indices], current_points[next_step_indices], river_ids[next_step_indices]
    
    def __lakes_generation(self):
        nodes_limit = 250

        spillover_indices  = []   # Fibonacci index of each spillover point
        spillover_previous = []   # Fibonacci index of the node just before the spillover

        for stuck_idx in self.__lakes_indices:
            stuck_key = tuple(self.__points_cache[stuck_idx])
            flooded   = {stuck_idx}
            heap      = []

            for nbr_idx in self.__adjacency_cache[stuck_idx]:
                heapq.heappush(heap, (self.__heights_cache[nbr_idx], int(nbr_idx), stuck_idx))

            while heap and len(flooded) < nodes_limit:
                h, idx, came_from = heapq.heappop(heap)

                if idx in flooded:
                    continue

                neighbours = self.__adjacency_cache[idx]
                outside_lower = any(
                    n not in flooded and self.__heights_cache[n] < h
                    for n in neighbours
                )

                if outside_lower:
                    # Record the spillover — edge from stuck node to spillover added here,
                    # descent will be batched below.
                    spillover_pos = self.__points_cache[idx]
                    spillover_h   = self.__heights_cache[idx]
                    dist          = float(self.__distances_cache[
                        came_from,
                        np.where(self.__adjacency_cache[came_from] == idx)[0][0]
                    ])
                    spillover_key = tuple(spillover_pos)
                    if spillover_key not in self.__river_graph:
                        self.__river_graph.add_node(spillover_key, pos=spillover_pos,
                                                    height=spillover_h, river_id=self.__max_river_id)
                        self.__max_river_id += 1
                    if stuck_key not in self.__river_graph:
                        self.__river_graph.add_node(stuck_key, pos=self.__points_cache[stuck_idx],
                                                    height=self.__heights_cache[stuck_idx])
                    self.__river_graph.add_edge(stuck_key, spillover_key, weight=dist)

                    spillover_indices.append(idx)
                    spillover_previous.append(came_from)
                    break

                # Not a spillover — mark as lake and expand frontier
                flooded.add(idx)
                node_key = tuple(self.__points_cache[idx])
                if node_key not in self.__river_graph:
                    self.__river_graph.add_node(node_key, pos=self.__points_cache[idx],
                                                height=h, river_id=-1, lake=True)
                for nbr_idx in neighbours:
                    if nbr_idx not in flooded:
                        heapq.heappush(heap, (self.__heights_cache[nbr_idx], int(nbr_idx), idx))

        self.__lakes_indices = []

        if len(spillover_indices) == 0:
            return

        # Assign a fresh river_id to each spillover and run a single batched descent
        spillover_ids = np.array([
            self.__river_graph.nodes[tuple(self.__points_cache[idx])]['river_id']
            for idx in spillover_indices
        ])

        current  = np.array(spillover_indices)
        previous = np.array(spillover_previous)
        ids      = spillover_ids

        while current.shape[0] > 0:
            current, previous, ids = self.__step(current, previous, ids)

    def __add_river_segments(self, from_pos : np.ndarray, from_h : np.ndarray, to_pos : np.ndarray, to_h : np.ndarray, dist : np.ndarray, river_ids : np.ndarray):
        confluences = []
        lakes = []
        for i in range(from_pos.shape[0]):
            key_from = tuple(from_pos[i])
            key_to = tuple(to_pos[i])
            if key_from not in self.__river_graph:
                self.__river_graph.add_node(key_from, pos=from_pos[i], height=from_h[i], river_id=river_ids[i])
            if from_h[i] < to_h[i]:
                self.__river_graph.nodes[key_from]['lake'] = True
            if key_to not in self.__river_graph:
                self.__river_graph.add_node(key_to, pos=to_pos[i], height=to_h[i], river_id=river_ids[i])
            else:
                to_node = self.__river_graph.nodes[key_to]
                if to_node.get('lake') or to_node['river_id'] == river_ids[i]:
                    lakes.append(i)
                else:
                    confluences.append(i)
            self.__river_graph.add_edge(key_from, key_to, weight=dist[i])
        
        confluence_map = np.full(from_h.shape, fill_value=False)
        confluence_map[confluences] = True
        lake_map = np.full(from_h.shape, fill_value=False)
        lake_map[lakes] = True
        return confluence_map, lake_map

    name = 'hydrography'

    def save(self, directory):
        g = self.__river_graph
        nodes = list(g.nodes())
        node_index = {n: i for i, n in enumerate(nodes)}

        positions  = np.array([g.nodes[n]['pos']       for n in nodes], dtype=np.float64)  # (N, 3)
        heights    = np.array([g.nodes[n]['height']    for n in nodes], dtype=np.float64)  # (N,)
        river_ids  = np.array([g.nodes[n]['river_id']  for n in nodes], dtype=np.int32)    # (N,)
        lake_flags = np.array([g.nodes[n].get('lake', False) for n in nodes], dtype=bool)  # (N,)

        edges = np.array([[node_index[u], node_index[v]] for u, v in g.edges()], dtype=np.int32)

        np.savez(directory + '/graph.npz',
                 positions=positions, heights=heights,
                 river_ids=river_ids, lake_flags=lake_flags,
                 edges=edges)

    def load(self, directory, **kwargs):
        self.world = kwargs['world']
        self.__rng = np.random.default_rng(self.world.seed + 42)
        self.__initialize_points()
        self.__lakes_indices = []

        data = np.load(directory + '/graph.npz')
        positions  = data['positions']   # (N, 3)
        heights    = data['heights']     # (N,)
        river_ids  = data['river_ids']   # (N,)
        lake_flags = data['lake_flags']  # (N,)
        edges      = data['edges']       # (E, 2)

        self.__river_graph = nx.DiGraph()
        keys = []
        for i in range(len(positions)):
            key = tuple(positions[i])
            keys.append(key)
            attrs = {'pos': positions[i], 'height': float(heights[i]), 'river_id': int(river_ids[i])}
            if lake_flags[i]:
                attrs['lake'] = True
            self.__river_graph.add_node(key, **attrs)

        for u_idx, v_idx in edges:
            self.__river_graph.add_edge(keys[u_idx], keys[v_idx])

        self.__max_river_id = int(river_ids.max()) + 1 if len(river_ids) > 0 else 0

    @staticmethod
    def __fibonacci_sphere(n: int) -> np.ndarray:
        phi = (1 + np.sqrt(5)) / 2
        i = np.arange(n)
        
        lat = np.arcsin(2 * i / (n - 1) - 1)
        lon = 2 * np.pi * i / phi
        
        x = np.cos(lat) * np.sin(lon)
        y = np.sin(lat)
        z = np.cos(lat) * np.cos(lon)
        return np.stack([x, y, z], axis=-1)   # (n, 3)
    
    FEATURE_NONE  = 0
    FEATURE_RIVER = 1
    FEATURE_LAKE  = 2

    def feature_map(self, points: np.ndarray, heights_map: np.ndarray, dimensions : tuple[int, int]) -> np.ndarray:
        W, H = points.shape[:2]
        result = np.zeros((W, H), dtype=np.uint8)

        # Precompute flat points array for projection
        pts_flat = points.reshape(-1, 3)  # (W*H, 3)

        MIN_ANGLE = 1 / WorldManager.RADIUS

        def project(pos3d: np.ndarray, margin : float = MIN_ANGLE) -> tuple[int, int] | None:
            """Project a 3D unit-sphere point onto the pixel grid.
            Returns (w, h) pixel indices or None if the point is outside the map."""
            dots = pts_flat @ pos3d
            idx  = int(np.argmax(dots))
            # Verify the point is actually visible on this map patch
            x = idx // H
            y = idx % H
            if x == W - 1 or x == 0 or y == 0 or y == H - 1:
                if np.arccos(np.clip(dots[idx], -1, 1)) > margin:
                    return None
            return x, y
        
        def project_special(pos0 : np.ndarray, p0 : tuple[int, int], pos1 : np.ndarray) -> tuple[tuple[int, int], tuple[int, int]]:
            """Given pos0 (inside, already projected to p0) and pos1 (outside),
            binary-search the great-circle arc for the boundary crossing and
            return (p0, p_boundary)."""
            lo, hi = pos0, pos1
            p_boundary = p0
            for _ in range(16):   # 16 bisection steps give sub-pixel accuracy
                # Slerp midpoint on the unit sphere
                mid = lo + hi
                norm = np.linalg.norm(mid)
                if norm < 1e-10:
                    break
                mid /= norm
                p_mid = project(mid)
                if p_mid is None:
                    # midpoint is outside — boundary is between lo and mid
                    hi = mid
                else:
                    # midpoint is inside — boundary is between mid and hi
                    lo = mid
                    p_boundary = p_mid
            return p0, p_boundary
            

        # ---- River rendering: constrained Dijkstra on pixel grid ----
        # For each edge in the river graph, find the lowest-cost downhill path
        # between the two projected endpoints.
        RIVER_TOLERANCE = 50.0   # metres — allow slight uphill to handle LOD artifacts
        UPHILL_PENALTY  = 150.0   # extra cost per metre of uphill gain, strongly discourages climbing

        def dijkstra_river(w0, h0, w1, h1):
            """Return list of (w, h) pixels on the constrained shortest path.
            Always runs from the higher pixel to the lower, reversing if needed."""
            # Ensure we always start from the higher end so the downhill
            # constraint is meaningful and consistent.
            flipped = heights_map[w0, h0] < heights_map[w1, h1]
            if flipped:
                w0, h0, w1, h1 = w1, h1, w0, h0

            h_ceiling = heights_map[w0, h0] + RIVER_TOLERANCE

            dist   = np.full((W, H), np.inf)
            prev   = {}   # (w,h) -> (w,h)
            dist[w0, h0] = 0.0
            heap   = [(0.0, w0, h0)]
            target = (w1, h1)
            while heap:
                d, w, h = heapq.heappop(heap)
                if (w, h) == target:
                    path, cur = [], (w, h)
                    while cur in prev:
                        path.append(cur)
                        cur = prev[cur]
                    path.append((w0, h0))
                    if flipped:
                        path.reverse()
                    return path
                if d > dist[w, h]:
                    continue
                for dw, dh in [(-1,0),(1,0),(0,-1),(0,1),(-1,-1),(-1,1),(1,-1),(1,1)]:
                    nw, nh = w + dw, h + dh
                    if not (0 <= nw < W and 0 <= nh < H):
                        continue
                    # Forbid steps that rise above the starting pixel's height
                    # plus tolerance — prevents the path from climbing over ridges.
                    if heights_map[nw, nh] > h_ceiling:
                        continue
                    height_gain = max(0.0, heights_map[nw, nh] - heights_map[w, h])
                    step_cost = np.sqrt(dw*dw + dh*dh) + height_gain * UPHILL_PENALTY
                    nd = d + step_cost
                    if nd < dist[nw, nh]:
                        dist[nw, nh] = nd
                        prev[(nw, nh)] = (w, h)
                        heapq.heappush(heap, (nd, nw, nh))
            return []   # no path found

        for u, v in self.__river_graph.edges():
            u_data = self.__river_graph.nodes[u]
            v_data = self.__river_graph.nodes[v]

            # Skip lake-interior edges — lakes are handled separately
            if u_data.get('lake') and v_data.get('lake'):
                continue

            p0 = project(u_data['pos'])
            p1 = project(v_data['pos'])
            if p0 is None and p1 is None:
                # outside
                continue
            elif p0 is None or p1 is None:
                # partially outside — find boundary crossing
                if p0 is None:
                    # u is outside, v is inside (projected to p1)
                    p1, p0 = project_special(v_data['pos'], p1, u_data['pos'])
                else:
                    # v is outside, u is inside (projected to p0)
                    p0, p1 = project_special(u_data['pos'], p0, v_data['pos'])
            if p0 == p1:
                result[p0] = HydrographyManager.FEATURE_RIVER
                continue

            path = dijkstra_river(p0[0], p0[1], p1[0], p1[1])
            for pw, ph in path:
                if result[pw, ph] != HydrographyManager.FEATURE_LAKE:
                    result[pw, ph] = HydrographyManager.FEATURE_RIVER

        # ---- Lake rendering: BFS flood fill ----
        # Find all lake nodes in the river graph. For each connected component of
        # lake nodes, determine the outlet height (first non-lake successor) and
        # flood all pixels below that threshold starting from the projected seed.
        lake_nodes = [
            n for n in self.__river_graph.nodes()
            if self.__river_graph.nodes[n].get('lake')
        ]

        AREA_PER_NODE = (4 * np.pi * WorldManager.RADIUS ** 2) / HydrographyManager.__NUM_FIBONACCI_POINT
        AREA_PER_PIXEL = dimensions[0] * dimensions[1] / (W * H)
        LAKE_PIXELS_LIMIT = int(AREA_PER_NODE / AREA_PER_PIXEL)

        for lake_node in lake_nodes:
            seed = project(self.__river_graph.nodes[lake_node]['pos'])
            if seed is None:
                continue

            # Find outlet height: project the lowest non-lake successor onto the
            # pixel grid and read its height from heights_map so the scale matches
            # the BFS comparison below.
            outlet_h = None
            for successor in self.__river_graph.successors(lake_node):
                if not self.__river_graph.nodes[successor].get('lake'):
                    s_px = project(self.__river_graph.nodes[successor]['pos'])
                    if s_px is None:
                        continue
                    h = heights_map[s_px[0], s_px[1]]
                    if outlet_h is None or h < outlet_h:
                        outlet_h = h
            if outlet_h is None:
                continue   # no outlet found, skip

            # The seed pixel's interpolated height may differ from the Fibonacci
            # node's point_height value due to LOD interpolation error. Clamp
            # outlet_h upward so it is at least as high as the seed pixel itself,
            # guaranteeing the seed is always included in the flood fill.
            seed_h = heights_map[seed[0], seed[1]]
            outlet_h = max(outlet_h, seed_h)

            # BFS flood fill on pixel grid up to outlet height ceiling
            visited = set()
            queue   = [seed]
            visited.add(seed)
            while queue and len(visited) < LAKE_PIXELS_LIMIT:
                next_queue = []
                for (w, h) in queue:
                    result[w, h] = HydrographyManager.FEATURE_LAKE
                    for dw, dh in [(-1,0),(1,0),(0,-1),(0,1)]:
                        nw, nh = w + dw, h + dh
                        if not (0 <= nw < W and 0 <= nh < H):
                            continue
                        if (nw, nh) in visited:
                            continue
                        if heights_map[nw, nh] <= outlet_h:
                            visited.add((nw, nh))
                            next_queue.append((nw, nh))
                queue = next_queue

        return result
