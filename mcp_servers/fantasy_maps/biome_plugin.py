"""
biome_plugin.py

A MapPlugin that classifies every pixel into a biome based on altitude and
latitude, following a simplified Whittaker scheme.

Inputs (from WorldManager.world_map)
--------------------------------------
points      : (W, H, 3)  unit-sphere XYZ  — latitude = arcsin(y)
heights_map : (W, H)     altitude in metres (negative ⟹ below sea level)

Climate proxies
---------------
temperature : latitude baseline (hottest at equator) reduced by altitude
              lapse rate (~6.5 °C / 1000 m above sea level).
              Ocean cells use the surface SST proxy (altitude-independent).

precipitation : a piecewise latitude function approximating the real-world
                Hadley/Ferrel/Polar cell pattern, with an orographic
                dampening term that reduces moisture on high terrain.
                When the plugin has a moisture field (build_moisture), the
                baseline is also scaled by how far each point is from the sea
                in the direction the prevailing wind comes from: trade winds
                (from the east) below 30°, westerlies between 30° and 60°,
                polar easterlies above. Mountains on the way cast a rain
                shadow. Windward coasts get wetter, interiors and lee sides
                drier.

Moisture cache (plugins/biomes/moisture.npz)
--------------------------------------------
moisture  (n_mesh,) float16  moisture index in [0, 1] of every point of the
                             Fibonacci mesh (region_manager.fibonacci_sphere);
                             1 on the sea, decaying inland
params    JSON of the parameters used

Biome classification
--------------------
Ocean cells are classified first by depth:
  DEEP_OCEAN   h < -3000
  OCEAN        -3000 ≤ h < 0
  ICE_PACK     sea where the mean sea-level temperature (± an irregular edge) is below ICE_TEMP_C (−15 °C)

Land biomes (14) are picked by temperature × precipitation thresholds:
  TROPICAL_RAINFOREST
  TROPICAL_SEASONAL_FOREST
  TROPICAL_SAVANNA
  HOT_DESERT
  SUBTROPICAL_SHRUBLAND
  TEMPERATE_RAINFOREST
  TEMPERATE_DECIDUOUS_FOREST
  TEMPERATE_GRASSLAND
  COLD_DESERT
  BOREAL_FOREST           (Taiga)
  TUNDRA
  ICE_CAP                 (polar land below ICE_TEMP_C at sea level: ice sheets,
                           whatever the precipitation; also very cold, dry plateaus)
  ALPINE                  (very high altitude regardless of latitude)
  WETLAND                 (low, flat, coastal — heuristic)

Output
------
feature_map returns an integer array of shape (W, H) with values equal to
the Biome enum.  A colour palette (BIOME_COLOURS) is provided for rendering.
"""

from __future__ import annotations

import json
import os
from enum import IntEnum

import numpy as np

from map_plugin import MapPlugin


# ---------------------------------------------------------------------------
# Biome enumeration
# ---------------------------------------------------------------------------

class Biome(IntEnum):
    DEEP_OCEAN                  =  0
    OCEAN                       =  1
    TROPICAL_RAINFOREST         =  2
    TROPICAL_SEASONAL_FOREST    =  3
    TROPICAL_SAVANNA            =  4
    HOT_DESERT                  =  5
    SUBTROPICAL_SHRUBLAND       =  6
    TEMPERATE_RAINFOREST        =  7
    TEMPERATE_DECIDUOUS_FOREST  =  8
    TEMPERATE_GRASSLAND         =  9
    COLD_DESERT                 = 10
    BOREAL_FOREST               = 11
    TUNDRA                      = 12
    ICE_CAP                     = 13
    ALPINE                      = 14
    WETLAND                     = 15
    ICE_PACK                    = 16    # frozen sea


# RGB colours for each biome (for quick visualisation)
BIOME_COLOURS: dict[Biome, tuple[int, int, int]] = {
    Biome.DEEP_OCEAN:                  (  0,  20,  80),
    Biome.OCEAN:                       (  0,  80, 160),
    Biome.TROPICAL_RAINFOREST:         ( 10, 120,  30),
    Biome.TROPICAL_SEASONAL_FOREST:    ( 50, 140,  50),
    Biome.TROPICAL_SAVANNA:            (180, 180,  50),
    Biome.HOT_DESERT:                  (230, 210, 130),
    Biome.SUBTROPICAL_SHRUBLAND:       (160, 190,  90),
    Biome.TEMPERATE_RAINFOREST:        ( 30, 100,  60),
    Biome.TEMPERATE_DECIDUOUS_FOREST:  ( 70, 150,  60),
    Biome.TEMPERATE_GRASSLAND:         (140, 190,  80),
    Biome.COLD_DESERT:                 (190, 175, 130),
    Biome.BOREAL_FOREST:               ( 50, 100,  80),
    Biome.TUNDRA:                      (160, 175, 160),
    Biome.ICE_CAP:                     (230, 240, 255),
    Biome.ALPINE:                      (210, 205, 200),
    Biome.WETLAND:                     ( 70, 130, 100),
    Biome.ICE_PACK:                    (200, 222, 240),
}

#: mean sea-level temperature (°C) below which the sea freezes into pack ice and polar land is under an ice sheet
ICE_TEMP_C = -15.0


ICE_EDGE_NOISE_C = 5.0     # amplitude (°C) of the noise that makes the ice edge irregular
ICE_UPLAND_C = 3.0         # land up to this much warmer at sea level is iced where its altitude makes it cold enough
_ICE_RNG = np.random.default_rng(271828)
_ICE_DIRS = _ICE_RNG.standard_normal((6, 3))
_ICE_DIRS /= np.linalg.norm(_ICE_DIRS, axis=1, keepdims=True)
_ICE_FREQ = _ICE_RNG.uniform(4.0, 14.0, 6)
_ICE_PHASE = _ICE_RNG.uniform(0, 2 * np.pi, 6)


def _ice_edge_noise(points: np.ndarray) -> np.ndarray:
    """Smooth noise in [-1, 1] on the unit sphere (sum of a few plane waves), fixed for every world."""
    n = np.sin((points @ _ICE_DIRS.T) * _ICE_FREQ + _ICE_PHASE).sum(axis=-1)
    return n / np.sqrt(len(_ICE_FREQ) / 2) / 2.5


def _polar_ice(lat_rad: np.ndarray, altitude: np.ndarray | None = None, points: np.ndarray | None = None) -> np.ndarray:
    """
    True where there is polar ice: the sea-level temperature of _temperature_index (plus the edge noise,
    with ``points``) below ICE_TEMP_C. With ``altitude`` the land uses its own temperature (lapse rate),
    within ICE_TEMP_C + ICE_UPLAND_C at sea level: low polar coasts can be ice-free and the uplands near the
    edge are iced, like Greenland.
    """
    t0 = -30.0 + 62.0 * np.cos(lat_rad) ** 2
    if points is not None:
        t0 = t0 + ICE_EDGE_NOISE_C * _ice_edge_noise(points)
    if altitude is None:
        return t0 < ICE_TEMP_C
    t = np.where(altitude > 0, t0 - 0.0065 * np.maximum(altitude, 0), t0)
    return np.where(altitude > 0, (t < ICE_TEMP_C) & (t0 < ICE_TEMP_C + ICE_UPLAND_C), t0 < ICE_TEMP_C)


# ---------------------------------------------------------------------------
# Climate helpers (all vectorised, operate on flat arrays)
# ---------------------------------------------------------------------------

def _latitude(points: np.ndarray) -> np.ndarray:
    """Latitude in radians from unit-sphere XYZ.  Shape: same as points[..., 0]."""
    return np.arcsin(np.clip(points[..., 1], -1.0, 1.0))


def _temperature_index(lat_rad: np.ndarray, altitude: np.ndarray) -> np.ndarray:
    """
    Dimensionless temperature proxy in [0, 1].
    0 = polar cold,  1 = equatorial hot.

    Formula
    -------
    base   = cos²(lat)          — simple equator-pole gradient
    lapse  = 6.5°C / 1000 m     — adiabatic lapse for land above sea level
    We map the final effective temperature to [0, 1] assuming a range of
    −30 °C (pole, high altitude) to +32 °C (equator, sea level).
    """
    T_RANGE = 62.0           # degrees C across the full 0-1 range
    T_MIN   = -30.0          # 0 → −30 °C
    LAPSE   = 6.5 / 1000.0  # °C/m

    # Equatorial sea level = T_MIN + T_RANGE = 32 °C, polar sea level = T_MIN = −30 °C
    base_temp = T_MIN + T_RANGE * np.cos(lat_rad) ** 2
    # then subtract lapse for positive altitude on land
    land_mask = altitude > 0
    effective_temp = base_temp.copy()
    effective_temp[land_mask] -= LAPSE * altitude[land_mask]

    return np.clip((effective_temp - T_MIN) / T_RANGE, 0.0, 1.0)


def _precipitation_index(lat_rad: np.ndarray, altitude: np.ndarray,
                         moisture: np.ndarray | None = None) -> np.ndarray:
    """
    Dimensionless precipitation proxy in [0, 1].
    Approximates real-world latitude bands:
      • ITCZ equatorial band   ≈ very wet
      • subtropical ~20-35°   ≈ dry (desert belt)
      • temperate  ~40-60°    ≈ moderate to wet
      • polar      >65°       ≈ dry (cold desert / tundra)

    An orographic penalty reduces precipitation for high terrain (rain-shadow
    approximation): tall mountains receive less moisture from the model's
    perspective, nudging high plateaux toward cold desert / alpine.
    """
    abs_lat = np.abs(lat_rad)

    # Piecewise latitude baseline (values hand-tuned to match Earth broadly)
    #   0°  → 1.0  (ITCZ, wet)
    #  15°  → 0.85
    #  25°  → 0.15 (subtropical dry: hot deserts where the sea is far upwind)
    #  35°  → 0.55
    #  50°  → 0.75 (temperate wet)
    #  65°  → 0.4
    #  90°  → 0.15 (polar dry)
    LAT_KNOTS  = np.array([0.0,  15.0, 25.0, 35.0, 50.0, 65.0, 90.0]) * (np.pi / 180)
    PREC_KNOTS = np.array([1.0,  0.85, 0.15, 0.55, 0.75, 0.40, 0.15])

    precip = np.interp(abs_lat, LAT_KNOTS, PREC_KNOTS)

    # Distance from the sea upwind (see compute_moisture): moisture 1 on a windward coast
    # makes dry belts wetter, moisture near 0 (far interior, lee of a range) cuts the baseline (_moist_floor)
    if moisture is not None:
        m = np.clip(moisture, 0.0, 1.0)
        floor = _moist_floor(lat_rad)
        precip = precip * (floor + (1 - floor) * m) + MOIST_BOOST * m * (1 - precip)

    # Orographic rain-shadow: above 1500 m, reduce precipitation linearly
    SHADOW_START = 1500.0
    SHADOW_END   = 5000.0
    orographic_factor = np.where(
        altitude > SHADOW_START,
        1.0 - 0.65 * np.clip((altitude - SHADOW_START) / (SHADOW_END - SHADOW_START), 0.0, 1.0),
        1.0
    )
    return np.clip(precip * orographic_factor, 0.0, 1.0)


# ---------------------------------------------------------------------------
# Moisture: distance from the sea in the direction the wind comes from
# ---------------------------------------------------------------------------

PLANET_RADIUS_KM = 6_750.0
MOIST_BOOST = 0.40      # how far full moisture pulls precipitation towards 1
MOISTURE_PARAMS = {
    'n_mesh': 250_000,      # Fibonacci mesh the field is stored on (about 48 km between points)
    'step_km': 50.0,        # march step
    'max_km': 4000.0,       # stop marching after this distance (moisture ~ exp(-max/decay))
    'decay_km': 1500.0,     # moisture e-folding distance over land
    'barrier_m': 1500.0,    # e-folding height of the rain shadow cast by higher ground upwind
    'fan_deg': 25.0,        # rays are cast at -2, -1, 0, +1, +2 times this angle around the wind
    'blend_deg': 3.0,       # width of the change of wind regime at 30° and 60°
    'smooth_passes': 2,     # neighbour-averaging passes over the result
}


def _moist_floor(lat_rad: np.ndarray) -> np.ndarray:
    """
    Share of the latitude baseline kept with no moisture at all: 0.45 in general, rising to 0.8 at
    the equator, where rain comes mostly from local convection (so equatorial interiors stay wet).
    """
    return 0.45 + 0.35 * np.exp(-(np.degrees(lat_rad) / 12.0) ** 2)


def _sigmoid(x):
    return 1.0 / (1.0 + np.exp(-x))


def _wind_regimes(points: np.ndarray, blend_deg: float):
    """
    The two wind regimes as (upwind unit tangent vectors (n, 3), weights (n,)).
    Easterlies (trade winds below 30°, polar easterlies above 60°) come from the east and the
    pole side; westerlies (30° to 60°) from the west and the equator side. The weights change
    smoothly across 30° and 60°, so the moisture field has no seam there.
    """
    axis = np.array([0.0, 1.0, 0.0])                       # latitude = arcsin(y)
    east = np.cross(axis, points)
    east_n = np.linalg.norm(east, axis=1, keepdims=True)
    east = np.where(east_n > 1e-9, east / np.maximum(east_n, 1e-12), np.array([1.0, 0.0, 0.0]))
    north = np.cross(points, east)
    lat = np.degrees(_latitude(points))
    a = np.abs(lat)
    pole_side = (np.sign(lat) + (lat == 0))[:, None]
    d_east = east + 0.5 * pole_side * north
    d_east /= np.linalg.norm(d_east, axis=1, keepdims=True)
    w_east = _sigmoid((30 - a) / blend_deg) + _sigmoid((a - 60) / blend_deg)
    return [(d_east, w_east), (-d_east, 1.0 - w_east)]


def compute_moisture(mesh: np.ndarray, heights: np.ndarray, verbose: bool = False, **params) -> np.ndarray:
    """
    Moisture index in [0, 1] of every mesh point (unit vectors (n, 3), altitudes (n,)).

    From each land point a fan of rays is cast in straight lines (great circles) against the
    prevailing wind (both regimes, weighted, near 30° and 60°). Each ray stops at the sea and gives
        exp(-distance / decay_km) * exp(-max(0, highest ground on the way - own height) / barrier_m)
    (rays that meet no sea within max_km use max_km). The moisture of a point is the weighted mean of
    its rays, smoothed over neighbouring land points. Sea points get 1. Pack ice (_polar_ice) is no
    source of moisture: rays cross it as if it were land.
    """
    from scipy.spatial import cKDTree
    p = {**MOISTURE_PARAMS, **params}
    moisture = np.ones(len(mesh))
    land = np.flatnonzero(heights > 0)
    if not len(land):
        return moisture
    tree = cKDTree(mesh)
    wet = (heights <= 0) & ~_polar_ice(_latitude(mesh), heights, mesh)          # open sea
    pts = mesh[land]
    fan = np.radians(p['fan_deg']) * np.array([-2, -1, 0, 1, 2])
    fan_w = np.array([0.5, 1.0, 1.0, 1.0, 0.5])
    ray_pt, ray_dir, ray_w = [], [], []
    for d, w in _wind_regimes(pts, p['blend_deg']):
        side = np.cross(pts, d)
        for th, fw in zip(fan, fan_w):
            sel = np.flatnonzero(w > 0.01)
            ray_pt.append(sel)
            ray_dir.append(np.cos(th) * d[sel] + np.sin(th) * side[sel])
            ray_w.append(w[sel] * fw)
    ray_pt = np.concatenate(ray_pt); ray_dir = np.concatenate(ray_dir); ray_w = np.concatenate(ray_w)
    start = pts[ray_pt]
    dist = np.full(len(ray_pt), p['max_km'])
    hmax = heights[land][ray_pt].astype(np.float64)
    active = np.arange(len(ray_pt))
    step = p['step_km'] / PLANET_RADIUS_KM
    n_steps = int(np.ceil(p['max_km'] / p['step_km']))
    if verbose:
        print(f'[moisture] {len(land)} land points, {len(ray_pt)} rays', flush=True)
    for k in range(1, n_steps + 1):
        t = k * step
        idx = tree.query(np.cos(t) * start[active] + np.sin(t) * ray_dir[active], workers=-1)[1]
        h = heights[idx]
        sea = wet[idx]
        dist[active[sea]] = k * p['step_km']
        keep = ~sea
        hmax[active[keep]] = np.maximum(hmax[active[keep]], h[keep])
        active = active[keep]
        if verbose and k % 20 == 0:
            print(f'[moisture] step {k}/{n_steps}: {len(active)} rays still inland', flush=True)
        if not len(active):
            break
    barrier = np.maximum(0.0, hmax - heights[land][ray_pt])
    ray_m = np.exp(-dist / p['decay_km']) * np.exp(-barrier / p['barrier_m'])
    m = np.bincount(ray_pt, weights=ray_w * ray_m, minlength=len(land)) / \
        np.maximum(np.bincount(ray_pt, weights=ray_w, minlength=len(land)), 1e-12)
    moisture[land] = m
    if p['smooth_passes'] > 0:
        nbr = tree.query(pts, k=7, workers=-1)[1]                 # itself and 6 neighbours
        for _ in range(int(p['smooth_passes'])):
            moisture[land] = moisture[nbr].mean(axis=1)
    return moisture


# ---------------------------------------------------------------------------
# Classification
# ---------------------------------------------------------------------------

def _classify(
    altitude: np.ndarray,
    temperature: np.ndarray,
    precipitation: np.ndarray,
    lat_rad: np.ndarray | None = None,
    points: np.ndarray | None = None,
) -> np.ndarray:
    """
    Classify pixels into Biome values.
    All input arrays are flat (1-D) with the same length. With ``lat_rad`` the polar ice is added:
    ICE_PACK on the sea and ICE_CAP on the land (see _polar_ice; pass the unit-sphere ``points`` too for an irregular edge).
    """
    result = np.full(altitude.shape, Biome.OCEAN, dtype=np.int32)

    # --- Ocean ---
    ocean_mask = altitude < 0
    result[ocean_mask & (altitude < -3000)] = Biome.DEEP_OCEAN
    result[ocean_mask & (altitude >= -3000)] = Biome.OCEAN

    # --- Land: work only on land pixels ---
    land = ~ocean_mask
    T = temperature   # short aliases
    P = precipitation

    # Alpine — very high altitude (temperature so low it overrides everything)
    alpine = land & (T < 0.10)
    result[alpine] = Biome.ALPINE

    # Ice cap — very cold AND low precipitation (high-lat plateau / polar)
    ice = land & ~alpine & (T < 0.18) & (P < 0.30)
    result[ice] = Biome.ICE_CAP
    polar = _polar_ice(lat_rad, altitude, points) if lat_rad is not None else np.zeros(altitude.shape, bool)

    # Tundra — cold, slightly more precipitation than ice
    tundra = land & ~alpine & (T < 0.25) & ~ice
    result[tundra] = Biome.TUNDRA

    # Boreal forest (Taiga)
    boreal = land & ~alpine & (T >= 0.25) & (T < 0.40) & (P >= 0.35)
    result[boreal] = Biome.BOREAL_FOREST

    # Cold desert — cool & dry
    cold_desert = land & ~alpine & (T >= 0.20) & (T < 0.45) & (P < 0.35)
    result[cold_desert] = Biome.COLD_DESERT

    # Temperate zone (T in [0.40, 0.65])
    temp_zone = land & ~alpine & (T >= 0.40) & (T < 0.65)
    result[temp_zone & (P >= 0.70)] = Biome.TEMPERATE_RAINFOREST
    result[temp_zone & (P >= 0.45) & (P < 0.70)] = Biome.TEMPERATE_DECIDUOUS_FOREST
    result[temp_zone & (P >= 0.25) & (P < 0.45)] = Biome.TEMPERATE_GRASSLAND
    result[temp_zone & (P < 0.25)] = Biome.COLD_DESERT

    # Subtropical zone (T in [0.65, 0.80])
    sub_zone = land & ~alpine & (T >= 0.65) & (T < 0.80)
    result[sub_zone & (P >= 0.55)] = Biome.TEMPERATE_DECIDUOUS_FOREST
    result[sub_zone & (P >= 0.30) & (P < 0.55)] = Biome.SUBTROPICAL_SHRUBLAND
    result[sub_zone & (P < 0.30)] = Biome.HOT_DESERT

    # Tropical zone (T >= 0.80)
    trop_zone = land & ~alpine & (T >= 0.80)
    result[trop_zone & (P >= 0.75)] = Biome.TROPICAL_RAINFOREST
    result[trop_zone & (P >= 0.50) & (P < 0.75)] = Biome.TROPICAL_SEASONAL_FOREST
    result[trop_zone & (P >= 0.30) & (P < 0.50)] = Biome.TROPICAL_SAVANNA
    result[trop_zone & (P < 0.30)] = Biome.HOT_DESERT

    # Wetland heuristic — low-lying coastal land (altitude 0–80 m) with high precip
    wetland_candidate = land & ~alpine & (altitude >= 0) & (altitude < 80) & (P >= 0.65)
    # Only apply where the current biome is a forest or grassland (avoid deserts)
    forest_grassland = np.isin(result, [
        Biome.TROPICAL_RAINFOREST, Biome.TROPICAL_SEASONAL_FOREST,
        Biome.TEMPERATE_RAINFOREST, Biome.TEMPERATE_DECIDUOUS_FOREST,
        Biome.BOREAL_FOREST, Biome.TEMPERATE_GRASSLAND,
    ])
    result[wetland_candidate & forest_grassland] = Biome.WETLAND

    # Polar ice: pack ice on the sea, ice sheets on the land (cold enough at sea level, so the
    # mountains under them are ice too rather than alpine)
    result[ocean_mask & polar] = Biome.ICE_PACK
    result[land & polar] = Biome.ICE_CAP

    return result


# ---------------------------------------------------------------------------
# BiomePlugin
# ---------------------------------------------------------------------------

class BiomePlugin(MapPlugin):
    """
    Classifies every map pixel into a Biome based on altitude and latitude.

    Usage
    -----
    >>> plugin = BiomePlugin()
    >>> biomes = plugin.feature_map(points, heights, (width, height))
    # biomes is an int32 array of shape (W, H) with Biome enum values.

    Rendering helper
    ----------------
    >>> rgb = plugin.to_rgb(biomes)   # (W, H, 3) uint8
    """

    SAVE_FILENAME = 'biome_plugin.json'

    MOISTURE_FILENAME = 'moisture.npz'

    def __init__(self):
        super().__init__('biomes')
        self.__moisture = None
        self.__moisture_params = None
        self.__tree = None

    # ------------------------------------------------------------------
    @property
    def moisture(self) -> np.ndarray | None:
        """Moisture of every Fibonacci mesh point (region_manager.fibonacci_sphere), or None."""
        return self.__moisture

    def build_moisture(self, world, verbose: bool = False, **params) -> np.ndarray:
        """Compute and keep the moisture field of ``world`` (saved with the plugin)."""
        from region_manager import fibonacci_sphere, _chunked
        p = {**MOISTURE_PARAMS, **params}
        mesh = fibonacci_sphere(int(p['n_mesh']))
        heights = _chunked(world.point_height, mesh)
        self.__moisture = compute_moisture(mesh, heights, verbose=verbose, **p)
        self.__moisture_params = p
        self.__tree = None
        return self.__moisture

    def moisture_at(self, points: np.ndarray) -> np.ndarray | None:
        """Moisture at unit-sphere points (..., 3) from the nearest mesh point, or None without a field."""
        if self.__moisture is None:
            return None
        if self.__tree is None:
            from scipy.spatial import cKDTree
            from region_manager import fibonacci_sphere
            self.__tree = cKDTree(fibonacci_sphere(len(self.__moisture)))
        pts = np.asarray(points, dtype=np.float64)
        idx = self.__tree.query(pts.reshape(-1, 3), workers=-1)[1]
        return self.__moisture[idx].reshape(pts.shape[:-1])

    # ------------------------------------------------------------------
    def feature_map(
        self,
        points: np.ndarray,
        heights_map: np.ndarray,
        dimensions: tuple[int, int],
    ) -> np.ndarray:
        """
        Parameters
        ----------
        points      : (W, H, 3)  unit-sphere coordinates
        heights_map : (W, H)     altitude in metres
        dimensions  : (W, H)     expected output shape (used for validation)

        Returns
        -------
        biomes : (W, H)  int32 array of Biome values
        """
        W, H = points.shape[:-1]
        flat_points  = points.reshape(-1, 3)
        flat_heights = heights_map.reshape(-1)

        lat  = _latitude(flat_points)
        T    = _temperature_index(lat, flat_heights)
        P    = _precipitation_index(lat, flat_heights, self.moisture_at(flat_points))

        flat_biomes = _classify(flat_heights, T, P, lat, flat_points)
        return flat_biomes.reshape(W, H)

    # ------------------------------------------------------------------
    @staticmethod
    def to_rgb(biomes: np.ndarray) -> np.ndarray:
        """
        Convert a biome int array of shape (W, H) to a uint8 RGB image (W, H, 3).
        """
        palette = np.zeros((len(Biome), 3), dtype=np.uint8)
        for biome, colour in BIOME_COLOURS.items():
            palette[int(biome)] = colour

        return palette[biomes]

    # ------------------------------------------------------------------
    def save(self, directory: str):
        """Saves the moisture field, if one was built."""
        if self.__moisture is not None:
            os.makedirs(directory, exist_ok=True)
            np.savez_compressed(os.path.join(directory, self.MOISTURE_FILENAME),
                                moisture=self.__moisture.astype(np.float16),
                                params=json.dumps(self.__moisture_params))

    # ------------------------------------------------------------------
    def load(self, directory: str, **kwargs) -> 'BiomePlugin':
        """Loads the moisture field if the world has one (worlds saved before it classify by latitude only)."""
        self.__moisture = None
        self.__moisture_params = None
        self.__tree = None
        path = os.path.join(directory, self.MOISTURE_FILENAME)
        if os.path.exists(path):
            d = np.load(path)
            self.__moisture = d['moisture'].astype(np.float32)
            self.__moisture_params = json.loads(str(d['params']))
        return self
