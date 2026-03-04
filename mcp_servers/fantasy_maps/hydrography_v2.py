import numpy as np
import networkx as nx

from scipy.spatial import KDTree
from map_generator import WorldManager


class HydrographyManagerV2:
    

    def __init__(self, world: WorldManager, major_rivers_count : int = 100):
        self.__world = world
        self.__rng   = np.random.default_rng(world.seed + 42)
        self.__river_graph = nx.DiGraph()

        self.__build(major_rivers_count)

    @property
    def river_graph(self) -> nx.DiGraph:
        """Directed river graph; nodes carry 'pos' (3-D unit-sphere) and 'height'."""
        return self.__river_graph
    
    def __build(self, n_rivers : int):
        self.__points_cache = HydrographyManagerV2.__fibonacci_sphere(40_000)
        
        self.__heights_cache = self.__world.point_height(self.__points_cache)
        self.__points_cache = self.__points_cache[self.__heights_cache > -100]
        self.__heights_cache = self.__heights_cache[self.__heights_cache > -100]

        tree = KDTree(self.__points_cache)
        distances, indices = tree.query(self.__points_cache, k=9)
        self.__adjacency_cache = indices[:, 1:]
        self.__distances_cache = distances[:, 1:]
        
        weights = np.sqrt(np.where(self.__heights_cache > 0, self.__heights_cache, 0))
        weights /= weights.sum()

        rivers_indices = self.__rng.choice(weights.shape[0], (n_rivers), replace=False, p=weights)
        rivers_indices = rivers_indices[self.__heights_cache[rivers_indices].argsort()[::-1]]
        previous_indices = np.full(shape=rivers_indices.shape, fill_value=-1)
        prev_previous_indices = np.full(shape=rivers_indices.shape, fill_value=-1)

        while rivers_indices.shape[0] > 0:
            rivers_indices, previous_indices, prev_previous_indices = self.__step(rivers_indices, previous_indices, prev_previous_indices)

    def __step(self, current_points : np.ndarray, previous_points : np.ndarray, prev_previous_points : np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        heights = self.__heights_cache[self.__adjacency_cache[current_points]]

        heights_order = heights.argsort(axis=-1)
        sorted_neighbours = self.__adjacency_cache[current_points][np.arange(current_points.shape[0])[:, None], heights_order]
        step_selection = sorted_neighbours[:, 0]
        points_to_replace = step_selection == previous_points
        step_selection[points_to_replace] = sorted_neighbours[points_to_replace, 1]
        looping = step_selection == prev_previous_points

        chosen_rank = np.zeros(current_points.shape[0], dtype=int)
        chosen_rank[points_to_replace] = 1
        distances = self.__distances_cache[current_points][np.arange(current_points.shape[0]), heights_order[np.arange(current_points.shape[0]), chosen_rank]]

        rivers_to_merge = self.__add_river_segments(self.__points_cache[current_points], self.__heights_cache[current_points],
                                                    self.__points_cache[step_selection], self.__heights_cache[step_selection], 
                                                    distances)
        
        next_step_indices = (self.__heights_cache[step_selection] > 0) & ~rivers_to_merge & ~looping
        return step_selection[next_step_indices], current_points[next_step_indices], previous_points[next_step_indices]

    def __add_river_segments(self, from_pos : np.ndarray, from_h : float, to_pos : np.ndarray, to_h : float, dist : np.ndarray):
        rivers_to_merge = []
        for i in range(from_pos.shape[0]):
            key_from = tuple(from_pos[i])
            key_to = tuple(to_pos[i])
            if key_from not in self.__river_graph:
                self.__river_graph.add_node(key_from, pos=from_pos[i], height=from_h[i])
            if from_h[i] < to_h[i]:
                self.__river_graph.nodes[key_from]['lake'] = True
            if key_to not in self.__river_graph:
                self.__river_graph.add_node(key_to, pos=to_pos[i], height=to_h[i])
            else:
                rivers_to_merge.append(i)
            self.__river_graph.add_edge(key_from, key_to, weight=dist[i])
        
        merge_map = np.full(from_h.shape, fill_value=False)
        merge_map[rivers_to_merge] = True
        return merge_map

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
