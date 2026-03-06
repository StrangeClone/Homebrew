import numpy as np
import networkx as nx
import heapq

from scipy.spatial import KDTree
from map_generator import WorldManager


class HydrographyManager:
    

    def __init__(self, world: WorldManager, major_rivers_count : int = 100):
        self.__world = world
        self.__rng   = np.random.default_rng(world.seed + 42)
        self.__river_graph = nx.DiGraph()

        self.__initialize_points()
        self.__build(major_rivers_count)

        max_iterations = 5
        i = 0
        while len(self.__lakes_indices) > 0 and i < max_iterations:
            self.__lakes_generation()
            i += 1

    @property
    def river_graph(self) -> nx.DiGraph:
        """Directed river graph; nodes carry 'pos' (3-D unit-sphere) and 'height'."""
        return self.__river_graph
    
    def __initialize_points(self):
        self.__points_cache = HydrographyManager.__fibonacci_sphere(40_000)
        
        self.__heights_cache = self.__world.point_height(self.__points_cache)
        self.__points_cache = self.__points_cache[self.__heights_cache > -100]
        self.__heights_cache = self.__heights_cache[self.__heights_cache > -100]

        tree = KDTree(self.__points_cache)
        distances, indices = tree.query(self.__points_cache, k=9)
        self.__adjacency_cache = indices[:, 1:]
        self.__distances_cache = distances[:, 1:]

    def __build(self, n_rivers : int, exp : float = 0.5):
        weights = np.pow(np.where(self.__heights_cache > 0, self.__heights_cache, 0), exp)
        weights /= weights.sum()

        rivers_indices = self.__rng.choice(weights.shape[0], (n_rivers), replace=False, p=weights)
        rivers_indices = rivers_indices[self.__heights_cache[rivers_indices].argsort()[::-1]]
        previous_indices = np.full(shape=rivers_indices.shape, fill_value=-1)
    
        river_ids = np.arange(n_rivers)
        self.__lakes_indices = []

        while rivers_indices.shape[0] > 0:
            rivers_indices, previous_indices, river_ids = self.__step(rivers_indices, previous_indices, river_ids)

    def __step(self, current_points : np.ndarray, previous_points : np.ndarray, river_ids : np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        heights = self.__heights_cache[self.__adjacency_cache[current_points]]

        heights_order = heights.argsort(axis=-1)
        sorted_neighbours = self.__adjacency_cache[current_points][np.arange(current_points.shape[0])[:, None], heights_order]
        step_selection = sorted_neighbours[:, 0]
        points_to_replace = step_selection == previous_points
        step_selection[points_to_replace] = sorted_neighbours[points_to_replace, 1]

        chosen_rank = np.zeros(current_points.shape[0], dtype=int)
        chosen_rank[points_to_replace] = 1
        distances = self.__distances_cache[current_points][np.arange(current_points.shape[0]), heights_order[np.arange(current_points.shape[0]), chosen_rank]]

        rivers_to_merge, rivers_to_lake = self.__add_river_segments(self.__points_cache[current_points], self.__heights_cache[current_points],
                                                                     self.__points_cache[step_selection], self.__heights_cache[step_selection], 
                                                                     distances, river_ids)
        
        self.__lakes_indices += current_points[rivers_to_lake].tolist()
        
        next_step_indices = (self.__heights_cache[step_selection] > 0) & ~rivers_to_merge & ~rivers_to_lake
        return step_selection[next_step_indices], current_points[next_step_indices], river_ids[next_step_indices]
    
    def __lakes_generation(self):
        nodes_limit = 250
        next_river_id = self.__river_graph.number_of_nodes()

        spillover_indices  = []   # Fibonacci index of each spillover point
        spillover_previous = []   # Fibonacci index of the node just before the spillover
        spillover_stuck    = []   # Fibonacci index of the original stuck node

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
                                                    height=spillover_h, river_id=next_river_id)
                        next_river_id += 1
                    self.__river_graph.add_edge(stuck_key, spillover_key, weight=dist)

                    spillover_indices.append(idx)
                    spillover_previous.append(came_from)
                    spillover_stuck.append(stuck_idx)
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
                if self.__river_graph.nodes[key_to]['river_id'] == river_ids[i]:
                    lakes.append(i)
                else:
                    confluences.append(i)
            self.__river_graph.add_edge(key_from, key_to, weight=dist[i])
        
        confluence_map = np.full(from_h.shape, fill_value=False)
        confluence_map[confluences] = True
        lake_map = np.full(from_h.shape, fill_value=False)
        lake_map[lakes] = True
        return confluence_map, lake_map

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
