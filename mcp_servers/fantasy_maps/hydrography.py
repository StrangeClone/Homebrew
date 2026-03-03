import numpy as np
import networkx as nx

from map_generator import WorldManager

class HydrographyManager:

    def __init__(self, world : WorldManager):
        self.__world = world
        self.__rng = np.random.default_rng(world.seed + 4)

        self.__river_graph = nx.DiGraph()
        self.__generate_major_rivers()

        self.__refine(10)
        self.__refine(8)

    @property
    def river_graph(self) -> nx.DiGraph:
        """Returns the directed river graph. Each node has 'pos' (3D unit sphere) and 'height' attributes."""
        return self.__river_graph

    def __generate_major_rivers(self):
        points = self.__world.seeds_positions
        heights = self.__world.point_height(points)
        regions_graph = self.__world.regions_adjacency_graph()

        for node in regions_graph:
            if heights[node] < 0:
                continue
            else:
                next_node = max(regions_graph[node], key=lambda neighbour : (heights[node] - heights[neighbour]) / regions_graph[node][neighbour]['weight'])
                if heights[next_node] >= heights[node]:  # all neighbours are uphill, skip
                    continue
                HydrographyManager.__add_river_segment(self.__river_graph, points[node], heights[node], 
                                                       points[next_node], heights[next_node], regions_graph[node][next_node]['weight'])

    def __refine(self, k : int):
        
        p1, p2 = [], []
        for i, j in self.__river_graph.edges:
            p1.append(i)
            p2.append(j)
        p1 = np.stack(p1)
        p2 = np.stack(p2)

        dists = np.arccos(np.clip((p1 * p2).sum(axis=-1), -1, 1))
        extra_points = self.__sample_points_gaussian(p1, p2, k, dists / 2)
        point_heights = self.__world.point_height(extra_points.reshape(-1, 3)).reshape((p1.shape[0], k))
        
        refined = nx.DiGraph()

        for i in range(extra_points.shape[0]):
            subgraph = nx.DiGraph()
            
            index_a = tuple(p1[i])
            index_b = tuple(p2[i])

            h_a = self.__river_graph.nodes[index_a]['height']
            h_b = self.__river_graph.nodes[index_b]['height']

            subgraph.add_node(index_a, pos=self.__river_graph.nodes[index_a]['pos'], height=h_a)
            subgraph.add_node(index_b, pos=self.__river_graph.nodes[index_b]['pos'], height=h_b)

            mask = point_heights[i] > h_b
            subgraph_points  = np.concatenate([extra_points[i][mask], p1[i][None, :], p2[i][None, :]], axis=0)
            subgraph_heights = np.concatenate([point_heights[i][mask], [h_a], [h_b]], axis=0)

            edge_dists = WorldManager.distance_in_radians(subgraph_points, subgraph_points)
            np.fill_diagonal(edge_dists, np.inf)

            # Only allow connections within a threshold distance — use the
            # original edge arc length so the scale is relative to the edge.
            dist_threshold = dists[i] / 2
            steepness = (subgraph_heights[:, None] - subgraph_heights[None, :]) / edge_dists
            steepness[edge_dists > dist_threshold] = -np.inf
            selection = steepness.argmax(axis=-1)
            best_steepness = steepness[np.arange(selection.shape[0]), selection]

            outlet_idx = subgraph_points.shape[0] - 1
            for node_from, node_to in zip(np.arange(selection.shape[0]), selection):
                if node_from == outlet_idx:          # outlet has no outgoing edge
                    continue
                if best_steepness[node_from] <= 0:   # no downhill neighbour exists
                    continue
                HydrographyManager.__add_river_segment(subgraph, subgraph_points[node_from], subgraph_heights[node_from],
                                                       subgraph_points[node_to], subgraph_heights[node_to], edge_dists[node_from, node_to])

            # Remove edges where both endpoints are underwater — these are
            # artefacts of sampled points that happen to lie below sea level.
            # Iterate over a snapshot of the edge list since we modify while checking.
            underwater_edges = [
                (u, v) for u, v in subgraph.edges()
                if subgraph.nodes[u]['height'] < 0 and subgraph.nodes[v]['height'] < 0
            ]
            subgraph.remove_edges_from(underwater_edges)
            # Also prune the resulting isolated underwater nodes
            isolated_underwater = [
                n for n in subgraph.nodes()
                if subgraph.nodes[n]['height'] < 0 and subgraph.degree(n) == 0
            ]
            subgraph.remove_nodes_from(isolated_underwater)

            refined = nx.compose(refined, subgraph)

        self.__river_graph = refined

    @staticmethod
    def __sample_arc(p1 : np.ndarray, p2 : np.ndarray, k : int) -> np.ndarray:
        """
        Returns k evenly spaced points along the great-circle arc from p1 to p2,
        endpoints excluded. p1, p2 have shape (..., 3), output has shape (..., k, 3).
        """
        alpha = np.arccos(np.clip((p1 * p2).sum(axis=-1), -1, 1))   # (...,)
        n = np.cross(p1, p2)                                          # (..., 3)
        n_norm = np.linalg.norm(n, axis=-1, keepdims=True)
        n = np.where(n_norm > 1e-10, n / n_norm, n)                  # safe normalise

        thetas = np.linspace(0, 1, k + 2)[1:-1]                      # (k,) in [0,1]
        thetas = alpha[..., None] * thetas                            # (..., k)

        cos_t = np.cos(thetas)[..., None]                             # (..., k, 1)
        sin_t = np.sin(thetas)[..., None]
        p1_exp = p1[..., None, :]                                     # (..., 1, 3)
        n_exp  = n[..., None, :]                                      # (..., 1, 3)
        return p1_exp * cos_t + np.cross(n_exp, p1_exp) * sin_t      # (..., k, 3)

    def __sample_points_gaussian(self, p1 : np.ndarray, p2 : np.ndarray, k : int, std : np.ndarray) -> np.ndarray:
        """
        Returns k perturbed points per edge. Each point starts on the great-circle
        arc between p1 and p2, then receives an independent Gaussian perturbation
        in its own local tangent plane with std = dist/k.
        p1, p2 have shape (..., 3), std has shape (...,), output has shape (..., k, 3).
        """
        base = HydrographyManager.__sample_arc(p1, p2, k)            # (..., k, 3)

        e_1 = np.where(np.abs(base[..., 1])[..., None] < 0.9,
            np.cross(base, np.array([0, 1, 0])),
            np.cross(base, np.array([1, 0, 0]))
        )
        e_1 /= np.linalg.norm(e_1, axis=-1)[..., None]

        e_2 = np.cross(base, e_1)                                     # already unit length

        # One 2D sample per arc point; std broadcast to (..., k)
        rand = self.__rng.normal(0, std[..., None, None], (*p1.shape[:-1], k, 2))  # (..., k, 2)
        t = e_1 * rand[..., 0, None] + e_2 * rand[..., 1, None]      # (..., k, 3)

        abs_t = np.linalg.norm(t, axis=-1)[..., None]                 # (..., k, 1)
        return np.cos(abs_t) * base + np.sin(abs_t) * t / np.where(abs_t > 1e-9, abs_t, 1e-9)

    @staticmethod
    def __add_river_segment(river_graph : nx.DiGraph, high_pos : np.ndarray, high_height : float, low_pos : np.ndarray, low_height : float, dist : float):
        if high_height <= low_height:
            return
        key_from = tuple(high_pos)
        key_to = tuple(low_pos)
        if key_from not in river_graph:
            river_graph.add_node(key_from, pos=high_pos, height=high_height)
        if key_to not in river_graph:
            river_graph.add_node(key_to, pos=low_pos, height=low_height)
        river_graph.add_edge(key_from, key_to, weight=dist)