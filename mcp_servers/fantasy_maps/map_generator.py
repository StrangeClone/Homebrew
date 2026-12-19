import numpy as np
import heapq
import json
import os
import importlib
import geological_features as geo_sim
import networkx as nx

from geological_features import MountainRange, Subduction, GeologicalFeature
from map_plugin import MapPlugin
from scipy.spatial import SphericalVoronoi
from scipy.interpolate import RegularGridInterpolator

#: Every tunable number of the altitude algorithm. generate(..., params={...}) overrides any of them; the values
#: used are saved in meta.json, so a saved world always reloads with its own. With these defaults the
#: algorithm gives exactly the maps it gave before the parameters existed.
DEFAULT_PARAMS = {
    # plates: the sphere is split into tectonic_plates * cells_per_plate Voronoi cells, grouped into plates
    'cells_per_plate': 10,
    'plate_noise_scale': 1.5,        # base height of each plate: Perlin noise at this frequency...
    'plate_noise_octaves': 2,        # ...with these octaves
    'cell_jitter': 0.1,              # random relative change of each cell's height (std, as a fraction of the heights' std)
    'land_mean_altitude': 1000.0,    # cell heights are scaled so that land cells average this (m)
    'ocean_mean_depth': None,        # if set (m, positive), ocean cells are scaled separately to average -this
    'idw_power': 3.0,                # altitude between cells: inverse-distance weighting with this power
    # tectonics: features along the borders between plates
    'convergence_threshold': 0.1,    # relative speed below which a border makes no feature
    'mountain_mean_altitude': 1000.0,       # height of a range per unit of relative speed (m)
    'mountain_altitude_deviation': 200.0,   # its random deviation per unit of speed (m)
    'mountain_spread': np.pi / 50,          # decay of a range's height with distance (radians)
    'subduction_height_factor': 0.5,        # subduction heights relative to mountain ranges
    'subduction_spread': np.pi / 150,       # decay of a subduction's mountains and trench (radians)
    'subduction_offset': 2.0,               # distance of mountains and trench from the border, in units of 2π/100 rad
    'feature_step': 2 * np.pi / 100,        # spacing of the peaks along a range (radians); keep it below ~2 spreads
    # roughness of the features (geological_features.line_roughness): 0 = straight lines of equal peaks
    'feature_meander': 0.0,                 # sideways wandering of a feature's line (std, radians)
    'feature_meander_scale': 0.06,          # its wavelength (radians)
    'feature_jitter': 0.0,                  # random shift of each peak along the line (fraction of feature_step)
    'feature_height_variation': 0.0,        # variation of the peaks' heights (fraction): summits and passes
    'feature_height_scale': 0.04,           # its wavelength (radians)
    # small-scale detail: fractal Perlin noise added everywhere
    'detail_noise_scale': 5.0,
    'detail_noise_octaves': 16,
    'detail_noise_lacunarity': 3.0,
    'detail_noise_persistence': 0.5,
    'detail_noise_amplitude': 250.0,        # standard deviation (m)
    'detail_noise_altitude_gain': 0.0,      # noise multiplied by 1 + gain * (altitude before noise, km); 0 = uniform noise
}

#: Earth-like parameters: tuned with evaluate.py (score 1.51 instead of 3.05 over seeds 1-24, 0 being Earth), then
#: adjusted by eye: collision heights halved (no 10 km peaks, fewer ranges rising out of the ocean), detail noise
#: 200 m growing with altitude (rugged mountains, flat plains).
#: Use them with sea_percentage=EARTHLIKE_SEA_PERCENTAGE: generate(seed, 25, EARTHLIKE_SEA_PERCENTAGE, params=EARTHLIKE_PARAMS)
EARTHLIKE_PARAMS = {
    'ocean_mean_depth': 3360.0,
    'land_mean_altitude': 345.0,
    'mountain_mean_altitude': 2120.0,
    'mountain_spread': 0.010,
    'subduction_spread': 0.027,
    'idw_power': 4.3,
    'detail_noise_amplitude': 200.0,
    'detail_noise_altitude_gain': 1.0,
    'feature_step': 0.010,
    'feature_meander': 0.012,
    'feature_jitter': 0.3,
    'feature_height_variation': 0.35,
}
EARTHLIKE_SEA_PERCENTAGE = 68


class WorldManager:

    def __init__(self):
        self.params = dict(DEFAULT_PARAMS)

    def generate(self, seed : int, tectonic_plates : int, sea_percentage : int = 70, hash_table_dimension : int = 256,
                 params : dict | None = None):
        unknown = set(params or {}) - set(DEFAULT_PARAMS)
        if unknown:
            raise ValueError(f'unknown parameters: {sorted(unknown)}')
        self.params = {**DEFAULT_PARAMS, **(params or {})}
        P = self.params
        self.__hash_table_dimension = hash_table_dimension
        self.__seed = seed
        self.__n_of_plates = tectonic_plates
        self.__plugins : list[MapPlugin] = []

        self.regions_rng = np.random.default_rng(seed)

        points = self.__random_dirs(tectonic_plates * P['cells_per_plate'], self.regions_rng)

        self.__sv = SphericalVoronoi(points=points)
        self.__sv.sort_vertices_of_regions()

        plates_indices = self.regions_rng.choice(self.__sv.points.shape[0], size=(tectonic_plates), replace=False)
        plates_heights = self.__perlin(self.__sv.points[plates_indices] * P['plate_noise_scale'], P['plate_noise_octaves'])

        self.__adjacency_graph_cache = None

        self.__assignments = self.__assign_regions_to_plates(plates_indices, plates_heights)

        self.__sea_level = np.percentile(self.__seeds_heights, sea_percentage)

        self.__seeds_heights = (self.__seeds_heights - self.__sea_level)
        land = self.__seeds_heights > 0
        average_altitude = self.__seeds_heights[land].mean()
        if P['ocean_mean_depth'] is None:
            self.__seeds_heights = self.__seeds_heights / average_altitude * P['land_mean_altitude']
        else:
            average_depth = -self.__seeds_heights[~land].mean()
            self.__seeds_heights = np.where(land, self.__seeds_heights / average_altitude * P['land_mean_altitude'],
                                            self.__seeds_heights / average_depth * P['ocean_mean_depth'])
        self.__sea_level = 0

        self.__mountain_mean_altitude = P['mountain_mean_altitude']
        self.__mountain_altitude_deviation = P['mountain_altitude_deviation']

        self.tectonic_rng = np.random.default_rng(seed + 1)
        self.__geological_features : list[GeologicalFeature] = []
        self.__simulate_tectonics(plates_indices)
        self.roughen_features()

        # Compute fixed Perlin noise statistics on a large reference set so that
        # point_height() always normalises by the same mean and std regardless
        # of the number or positions of the points it is called with.
        self.__compute_perlin_noise_stats()

    def add_plugin(self, plugin : MapPlugin):
        self.__plugins.append(plugin)

    def get_plugin(self, name : str) -> MapPlugin | None:
        """
        Returns the first registered plugin with the given name, or None.
        """
        for plugin in self.__plugins:
            if plugin.name == name:
                return plugin
        return None

    def save_manager_state(self, dir_name : str):
        """
        Saves all relevant data in the directory passed as parameter (creating it if it doesn't exist)
        """
        os.makedirs(dir_name, exist_ok=True)
        
        with open(dir_name + '/meta.json', 'w') as f:
            json_str = json.dumps({
                'seed' : self.__seed,
                'hash_table_dim' : self.__hash_table_dimension,
                'n_of_plates' : self.__n_of_plates,
                'params' : self.params,
                'plugins' : {plugin.name : {'class': plugin.__class__.__name__, 'module': plugin.__class__.__module__} for plugin in self.__plugins}
            })
            f.write(json_str)
        np.savez(dir_name + '/regions.npz', points=self.__sv.points, heights=self.__seeds_heights, assignments=self.__assignments)
        
        geo_dir = dir_name + '/geological_features'
        os.makedirs(geo_dir, exist_ok=True)
        jsons = []
        for i, feature in enumerate(self.__geological_features):
            meta, arrays = feature.to_json()
            jsons.append(meta)
            np.savez(f'{geo_dir}/feature_{i}.npz', **arrays)
        with open(geo_dir + '/meta.json', 'w') as f:
            json.dump(jsons, f)
        
        plugins_dir = dir_name + '/plugins'
        os.makedirs(plugins_dir, exist_ok=True)
        for plugin in self.__plugins:
            plugin_dir = plugins_dir + '/' + plugin.name
            os.makedirs(plugin_dir, exist_ok=True)
            plugin.save(plugin_dir)

    def load(self, dir_name : str, with_plugins : bool = True):
        """
        Loads a world saved with save_manager_state. With ```with_plugins=False``` the plugins listed in meta.json
        are not loaded (faster, and enough when only altitudes are needed)
        """
        with open(dir_name + '/meta.json', 'r') as f:
            meta = json.load(f)

        self.__seed = meta['seed']
        self.__hash_table_dimension = meta['hash_table_dim']
        self.__n_of_plates = meta['n_of_plates']
        self.params = {**DEFAULT_PARAMS, **meta.get('params', {})}

        data = np.load(dir_name + '/regions.npz')
        
        self.__sv = SphericalVoronoi(np.array(data['points']))
        self.__seeds_heights = np.array(data['heights'])
        self.__assignments = np.array(data['assignments'])
        self.__sea_level = 0
        
        self.__geological_features = []
        geo_dir = dir_name + '/geological_features'
        with open(geo_dir + '/meta.json', 'r') as f:
            data = json.load(f)

        for i, feature in enumerate(data):
            class_name = feature.pop('class')
            c = getattr(geo_sim, class_name)
            arrays = np.load(geo_dir + f'/feature_{i}.npz')
            for entry in arrays.items():
                feature[entry[0]] = entry[1]
            self.__geological_features.append(c(**feature))

        self.__compute_perlin_noise_stats()

        self.__plugins = []
        if not with_plugins:
            return
        plugins_meta = meta.get('plugins', {})
        for plugin_name, plugin_info in plugins_meta.items():
            module = importlib.import_module(plugin_info['module'])
            cls = getattr(module, plugin_info['class'])
            plugin = cls.__new__(cls)   # create instance without calling __init__
            MapPlugin.__init__(plugin, plugin_name)
            plugin.load(dir_name + '/plugins/' + plugin_name, world=self)
            self.__plugins.append(plugin)


    @property
    def n_of_plates(self) -> int:
        """
        returns the number of tectonic plates
        """
        return self.__n_of_plates
    
    @property
    def seed(self) -> int:
        return self.__seed
    
    @property
    def seeds_positions(self) -> np.ndarray:
        return self.__sv.points
    
    def roughen_features(self):
        """
        Breaks the straight lines of the geological features (meander, jitter, varying peak heights) with the
        feature_* parameters. Called by generate(); it can also be applied once to a world saved without it,
        after setting those parameters: the result is the same as generating it with them.
        """
        P = self.params
        if not (P['feature_meander'] or P['feature_jitter'] or P['feature_height_variation']):
            return
        rng = np.random.default_rng(self.__seed + 3)
        for feature in self.__geological_features:
            feature.roughen(rng, meander=P['feature_meander'], meander_scale=P['feature_meander_scale'],
                            jitter=P['feature_jitter'], height_variation=P['feature_height_variation'],
                            height_scale=P['feature_height_scale'])

    @property
    def geological_features(self) -> list[GeologicalFeature]:
        """
        returns a list of all geological features
        """
        return self.__geological_features
    
    def plate_of_region(self, region : int) -> int:
        """
        returns to which plate a regions has been assigned
        """
        return self.__assignments[region]

    def __assign_regions_to_plates(self, plates_indices, plates_heights):
        """
        given the indices of the regions being pivots of the plates, assign each other region to a plate,
        then defines the heights of the various regions
        """
        adjacency_graph = self.regions_adjacency_graph()
        assignments = self.__regions_plate_assignment(plates_indices, adjacency_graph)

        self.__seeds_heights = np.zeros(self.__sv.points.shape[0])
        self.__seeds_heights = plates_heights[assignments]
        self.__seeds_heights *= 1 + self.regions_rng.normal(0, self.__seeds_heights.std() * self.params['cell_jitter'], size=(self.__seeds_heights.shape))

        return assignments

    @staticmethod
    def __random_dirs(n : int, rng : np.random.Generator):
        """
        returns *n* directions in shape ```(n, 3)```
        """
        while True:
            dirs = rng.standard_normal((n, 3))
            norms = np.linalg.norm(dirs, axis=-1, keepdims=True)
            if not np.any(norms < 1e-10):
                return dirs / norms
    
    def __perlin(self, p : np.ndarray, octaves : int, lacunarity : float = 2.0, persistence : float = 0.5, rng : np.random.Generator = None) -> np.ndarray:
        """
        applies 3D Perlin Noise to the points ```p```
        """
        if rng is None:
            rng = self.regions_rng

        gradients = self.__random_dirs(self.__hash_table_dimension, rng)
        hash_table = rng.permutation(self.__hash_table_dimension)

        result = 0
        for k in range(octaves):
            result += pow(persistence, k) * self.__F(pow(lacunarity, k) * p, gradients, hash_table)
        return result
    
    def __F(self, p : np.ndarray, gradients : np.ndarray, hash_table : np.ndarray):
        """
        Function to calculate an octave of the Perlin Noise
        """
        l0 = WorldManager.__get_lattice(p)
        l = np.expand_dims(l0, axis=-2)
        c = l + WorldManager.__cube
        d = np.expand_dims(p, axis=-2) - c
        w = np.einsum('ncd,ncd->nc', gradients[self.__get_lattice_hash(c, hash_table)], d)
        u = self.__phi(p - l0)

        dimensions_ = p.shape[-1] - 1
        def r(axis, previous):
            if axis == 0:
                return WorldManager.__lerp(u[..., axis], w[..., previous], w[..., previous + (1 << dimensions_)])
            else:
                return WorldManager.__lerp(u[..., axis], 
                                           r(axis - 1, previous),
                                           r(axis - 1, previous + (1 << (dimensions_ - axis))))
        return r(dimensions_, 0)

    @staticmethod
    def __get_lattice(p : np.ndarray):
        """
        Get lattice of a sequence of real points
        """
        return np.floor(p).astype(int)
    
    def __get_lattice_hash(self, l : np.ndarray, hash_table : np.ndarray):
        """
        returns the hash(es) of one or more lattices
        """
        h = hash_table[l[..., 0] % self.__hash_table_dimension]
        h = hash_table[(l[..., 1] + h) % self.__hash_table_dimension]
        h = hash_table[(l[..., 2] + h) % self.__hash_table_dimension]
        return h
    
    @staticmethod
    def __phi(p : np.ndarray):
        """
        phi function used in octave calculation
        """
        return 6 * np.pow(p, 5) - 15 * np.pow(p, 4) + 10 * np.pow(p, 3)
    
    @staticmethod
    def __lerp(t : np.ndarray, a : np.ndarray, b : np.ndarray):
        """
        linear interpolation function used in octave calculation
        """
        return a + t * (b - a)

    __cube = np.expand_dims(np.array([
        [0, 0, 0],
        [0, 0, 1],
        [0, 1, 0],
        [0, 1, 1],
        [1, 0, 0],
        [1, 0, 1],
        [1, 1, 0],
        [1, 1, 1]
    ]), axis=0)
    
    def __simulate_tectonics(self, plates_indices : np.ndarray):
        """
        given the plates, determines their velocities and their effects on the altitudes (i.e. determines geological features like
        mountain ranges, rifts and subductions)
        """
        adjacency_graph = self.regions_adjacency_graph()

        regions_plate_assignments = self.__assignments

        plate_velocities = self.__tangent_velocity(self.__sv.points[plates_indices], self.tectonic_rng)
        region_velocities = np.zeros(self.__sv.points.shape)
        region_velocities = plate_velocities[regions_plate_assignments]

        for region_a, region_b in adjacency_graph.edges():

            sA = self.__sv.points[region_a]
            sB = self.__sv.points[region_b]
            normal = (sB - (sB @ sA) * sA)
            normal /= np.linalg.norm(normal, axis=-1)

            delta = (region_velocities[region_a] - region_velocities[region_b]) @ normal

            edges = list(set(self.__sv.regions[region_a]) & set(self.__sv.regions[region_b]))
            extremes = self.__sv.vertices[edges]

            if abs(delta) > self.params['convergence_threshold']:
                if (self.__seeds_heights[region_a] > 0) == (self.__seeds_heights[region_b] > 0):
                    self.__geological_features.append(MountainRange(extremes=extremes,   # or rift if delta < 0
                            height=self.tectonic_rng.normal(self.__mountain_mean_altitude * delta, self.__mountain_altitude_deviation * abs(delta)), 
                            spread=self.params['mountain_spread'], step=self.params['feature_step']))
                else:
                    self.__geological_features.append(Subduction(extremes=extremes,
                            direction_from_ocean=normal if self.__seeds_heights[region_a] < self.__sea_level else -normal,
                            height=self.tectonic_rng.normal(self.__mountain_mean_altitude * abs(delta) * self.params['subduction_height_factor'], self.__mountain_altitude_deviation * abs(delta)), 
                            spread=self.params['subduction_spread'], offset=self.params['subduction_offset'],
                            step=self.params['feature_step']))

    def regions_adjacency_graph(self):
        """
        calculates and returns a copy of the adjacency graph between the regions
        """
        if self.__adjacency_graph_cache is not None:
            return self.__adjacency_graph_cache

        regions = self.__sv.regions

        min_indices = [min(indices) for indices in regions]
        max_indices = [max(indices) for indices in regions]

        adjacency_graph = nx.Graph()
        adjacency_graph.add_nodes_from(range(len(regions)))
        
        for i in range(len(regions)):
            for j in range(i + 1, len(regions)):
                if min_indices[j] > max_indices[i]:
                    continue
                if min_indices[i] > max_indices[j]:
                    continue
                if len(set(regions[i]) & set(regions[j])) > 1:
                    edge_len = np.arccos(np.clip(
                        self.__sv.points[i] @ self.__sv.points[j], -1, 1
                    ))
                    adjacency_graph.add_edge(i, j, weight=edge_len.item())
        
        self.__adjacency_graph_cache = adjacency_graph
        return adjacency_graph
    
    def __regions_plate_assignment(self, plate_indices, adjacency_graph):
        """
        assigns regions to plates using a weighted floor fill algorithm
        """
        assignments = np.full(self.__sv.points.shape[:-1], -1, dtype=int)
        dists = np.full(self.__sv.points.shape[:-1], np.inf)
        heap = []

        for plate_index, seed_index in enumerate(plate_indices):
            assignments[seed_index] = plate_index
            dists[seed_index] = 0
            heapq.heappush(heap, (dists[seed_index], seed_index, plate_index))

        while heap:
            d, region, plate_id = heapq.heappop(heap)
            if d > dists[region]:
                continue
            for neighbour in adjacency_graph[region]:
                edge_len = adjacency_graph[region][neighbour]['weight']
                new_dist = dists[region] + edge_len
                if new_dist < dists[neighbour]:
                    dists[neighbour] = new_dist
                    assignments[neighbour] = plate_id
                    heapq.heappush(heap, (dists[neighbour], neighbour, plate_id))
        return assignments
    
    def __tangent_velocity(self, p : np.ndarray, rng : np.random.Generator):
        """
        returns a random velocity tangent to one or more points
        """
        r = self.__random_dirs(p.shape[0], rng)
        return r - np.einsum('nd,nd->n', r, p)[:, None] * p
        
    @staticmethod
    def distance_in_radians(p1 : np.ndarray, p2 : np.ndarray):
        """
        returns a matrix containing distances between points ```p1``` and ```p2```
        """
        return np.arccos(np.clip(np.einsum('...n,bn->...b', p1, p2), -1, 1))
    
    @staticmethod
    def __in_spherical_triangle(p : np.ndarray, a : np.ndarray, b : np.ndarray, c : np.ndarray) -> bool:
        """
        returns a matrix containing if points ```p``` are contained by triangles ```(a,b,c)```
        """
        n_ab = np.cross(a,b)
        n_bc = np.cross(b,c)
        n_ca = np.cross(c,a)

        c_check = (n_ab @ p.T) * np.einsum('tn,tn->t', n_ab, c)[:, None] >= 0
        a_check = (n_bc @ p.T) * np.einsum('tn,tn->t', n_bc, a)[:, None] >= 0
        b_check = (n_ca @ p.T) * np.einsum('tn,tn->t', n_ca, b)[:, None] >= 0
        return np.logical_and(np.logical_and(a_check, b_check), c_check)
    
    def __compute_perlin_noise_stats(self):
        """Evaluate Perlin noise on a fixed large reference set and store its
        mean and std so point_height() can normalise consistently."""
        ref_rng = np.random.default_rng(self.__seed + 2)
        ref_points = self.__random_dirs(10_000, ref_rng)   # uniform sphere sample
        one_time_rng = np.random.default_rng(self.__seed + 2)
        P = self.params
        n_ref = self.__perlin(ref_points * P['detail_noise_scale'], P['detail_noise_octaves'], lacunarity=P['detail_noise_lacunarity'],
                              persistence=P['detail_noise_persistence'], rng=one_time_rng)
        self.__perlin_noise_mean = float(n_ref.mean())
        self.__perlin_noise_std  = float(n_ref.std())

    def point_height(self, p : np.ndarray) -> np.ndarray:
        """
        given a set of points, returns their altitudes according to the plates, the geological features and some noise
        """
        
        distances_from_plates = WorldManager.distance_in_radians(p, self.__sv.points)

        P = self.params
        weights = 1 / np.pow(np.clip(distances_from_plates, min=1e-6), P['idw_power'])

        s = (self.__seeds_heights * weights).sum(axis=1) / weights.sum(axis=1)

        t = np.zeros(s.shape)
        for feature in self.__geological_features:
            t += feature.height_influence(p)

        one_time_rng = np.random.default_rng(self.__seed + 2)   # to get same results at every generation
        factor = P['detail_noise_amplitude']
        n = self.__perlin(p * P['detail_noise_scale'], P['detail_noise_octaves'], lacunarity=P['detail_noise_lacunarity'],
                          persistence=P['detail_noise_persistence'], rng=one_time_rng)
        # Normalise using the fixed reference statistics computed during generate()
        # so the result is independent of the number and position of input points.
        n = (n - self.__perlin_noise_mean) / self.__perlin_noise_std
        n *= factor
        if P['detail_noise_altitude_gain']:
            # rugged mountains, flat plains: the noise grows with the altitude the point has before it
            n *= 1 + P['detail_noise_altitude_gain'] * np.maximum(s + t, 0) / 1000

        return s + t + n
    
    RADIUS = 6_750
    
    def height_map(self, p : np.ndarray, width : float, height : float = None, d : float = None, lod : int = 1) -> np.ndarray:
        """
        Given a point ```p```, returns a height map of the world in an area of ```width``` by ```height``` (```height``` value, if left null, will be 
        the same as width). The points in the map will be spaced by ```d``` (by default it will be ```width/100```).
        
        The ```lod``` (level of detail) argument introduces, optionally, an interpolation: only the heights of ```(width / (d * lod), 
        height / (d * lod))``` points will be evaluated completely, the other will be interpolated cubically. This is useful for 
        performance

        Returns both the coordinates of the points with shape ```(width / d, height / d, 2)``` and their heights with shape ```(width / d, 
        height / d)``` in a tuple
        """
        CIRCUMFERENCE = 2 * WorldManager.RADIUS * np.pi

        if height is None:
            height = width
        if d is None:
            d = width / 100

        height_axis = np.cross(p, np.array([1, 0, 0]))
        width_axis = np.cross(p, height_axis)

        width_angle = (width / CIRCUMFERENCE) * 2 * np.pi
        width_n_points = int(width // d)
        width_thethas = np.linspace(-width_angle / 2, width_angle / 2, width_n_points)
        cos_t = np.cos(width_thethas)[:, None]
        sin_t = np.sin(width_thethas)[:, None]
        width_points = p * cos_t + np.cross(width_axis, p) * sin_t

        height_angle = (height / CIRCUMFERENCE) * 2 * np.pi
        height_n_points = int(height // d)
        height_thethas = np.linspace(-height_angle / 2, height_angle / 2, height_n_points)
        cos_t = np.cos(height_thethas)[:, None, None]
        sin_t = np.sin(height_thethas)[:, None, None]
        points = width_points[None] * cos_t + np.cross(height_axis, width_points)[None] * sin_t
        points /= np.linalg.norm(points, axis=-1)[..., None]

        sparse_points = points[::lod, ::lod, :]
        sparse_heights = self.point_height(sparse_points.reshape(-1, 3)).reshape(sparse_points.shape[:2])

        h_idx = np.arange(sparse_points.shape[0])
        w_idx = np.arange(sparse_points.shape[1])
        interp = RegularGridInterpolator((h_idx, w_idx), sparse_heights, method='cubic')

        full_h = np.linspace(0, sparse_points.shape[0] - 1, points.shape[0])
        full_w = np.linspace(0, sparse_points.shape[1] - 1, points.shape[1])
        grid_h, grid_w = np.meshgrid(full_h, full_w, indexing='ij')
        heights = interp(np.stack([grid_h, grid_w], axis=-1))

        plugins_feature = dict()
        for plugin in self.__plugins:
            plugins_feature[plugin.name] = plugin.feature_map(points, heights, (width, height))

        return points, heights, plugins_feature

    def world_map(self, height: int, lod: int = 1) -> tuple[np.ndarray, np.ndarray]:
        """
        Generates a world map of shape ```(width, height)``` where ```width = height * 2```,
        containing altitudes for every point on the globe.

        The ```lod``` (level of detail) argument controls the subsampling factor:
        only ```(width // lod, height // lod)``` points are evaluated with ```point_height```;
        the remaining points are recovered via cubic interpolation.

        Returns a tuple ```(points, heights)``` where:
        - ```points``` has shape ```(width, height, 3)``` — unit-sphere coordinates of every pixel
        - ```heights``` has shape ```(width, height)``` — altitude at each pixel
        """
        width = height * 2

        latitudes  = np.linspace(-np.pi / 2, np.pi / 2, height, endpoint=False)
        longitudes = np.linspace(-np.pi,      np.pi,     width,  endpoint=False)

        # Full points grid — always built, needed for the return value
        full_coords = np.empty((width, height, 2), dtype=np.float64)
        full_coords[:, :, 0] = latitudes[None, :]
        full_coords[:, :, 1] = longitudes[:, None]
        points = WorldManager.coordinates_to_point(full_coords)   # (width, height, 3)

        sparse_lat = latitudes [::lod]
        sparse_lon = longitudes[::lod]
        sparse_h   = len(sparse_lat)
        sparse_w   = len(sparse_lon)

        coords = np.empty((sparse_w, sparse_h, 2), dtype=np.float64)
        coords[:, :, 0] = sparse_lat[None, :]
        coords[:, :, 1] = sparse_lon[:, None]

        sparse_points  = WorldManager.coordinates_to_point(coords)
        sparse_heights = self.point_height(sparse_points.reshape(-1, 3))
        sparse_heights = sparse_heights.reshape(sparse_w, sparse_h)

        if lod == 1:
            return points, sparse_heights

        w_idx = np.arange(sparse_w)
        h_idx = np.arange(sparse_h)
        interp = RegularGridInterpolator(
            (w_idx, h_idx), sparse_heights, method='cubic', bounds_error=False, fill_value=None
        )

        full_w = np.linspace(0, sparse_w - 1, width)
        full_h = np.linspace(0, sparse_h - 1, height)
        grid_w, grid_h = np.meshgrid(full_w, full_h, indexing='ij')

        return points, interp(np.stack([grid_w, grid_h], axis=-1))
    
    @staticmethod
    def coordinates_to_point(coordinates : np.ndarray) -> np.ndarray:
        """
        given a sequence a points in coordinate (latitude/longitude), returns their positions on unit sphere
        """
        coordinates = np.clip(coordinates, a_min=np.array([[-np.pi/2, -np.pi]]), a_max=np.array([[np.pi/2, np.pi]]))

        y = np.sin(coordinates[..., 0])
        d = np.cos(coordinates[..., 0])

        x = d * np.sin(coordinates[..., 1])
        z = d * np.cos(coordinates[..., 1])
        return np.stack(
            [x, y, z], axis=-1
        )
    
    @staticmethod
    def point_to_coordinate(points : np.ndarray) -> np.ndarray:
        """
        given a sequence of points on unit sphere, returns their latitude/longitude coordinates
        """
        lat = np.arcsin(points[..., 1])
        lon = np.arctan2(points[..., 0], points[..., 2])
        return np.stack(
            [lat, lon], axis=-1
        )