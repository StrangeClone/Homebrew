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

Biome classification
--------------------
Ocean cells are classified first by depth:
  DEEP_OCEAN   h < -3000
  OCEAN        -3000 ≤ h < 0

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
  ICE_CAP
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
}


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

    base_temp = 32.0 * np.cos(lat_rad) ** 2 + T_MIN + T_RANGE * 0.0
    # Shift so that equatorial sea level ≈ 32 °C, pole sea level ≈ −25 °C
    # then subtract lapse for positive altitude on land
    land_mask = altitude > 0
    effective_temp = base_temp.copy()
    effective_temp[land_mask] -= LAPSE * altitude[land_mask]

    return np.clip((effective_temp - T_MIN) / T_RANGE, 0.0, 1.0)


def _precipitation_index(lat_rad: np.ndarray, altitude: np.ndarray) -> np.ndarray:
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
    #  25°  → 0.3  (subtropical dry)
    #  35°  → 0.55
    #  50°  → 0.75 (temperate wet)
    #  65°  → 0.4
    #  90°  → 0.15 (polar dry)
    LAT_KNOTS  = np.array([0.0,  15.0, 25.0, 35.0, 50.0, 65.0, 90.0]) * (np.pi / 180)
    PREC_KNOTS = np.array([1.0,  0.85, 0.30, 0.55, 0.75, 0.40, 0.15])

    precip = np.interp(abs_lat, LAT_KNOTS, PREC_KNOTS)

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
# Classification
# ---------------------------------------------------------------------------

def _classify(
    altitude: np.ndarray,
    temperature: np.ndarray,
    precipitation: np.ndarray,
) -> np.ndarray:
    """
    Classify pixels into Biome values.
    All input arrays are flat (1-D) with the same length.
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

    def __init__(self):
        super().__init__('biomes')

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
        P    = _precipitation_index(lat, flat_heights)

        flat_biomes = _classify(flat_heights, T, P)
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
        """Save plugin metadata (palette + enum names) to directory."""
        os.makedirs(directory, exist_ok=True)
        payload = {
            'name': self.name,
            'biomes': {b.name: int(b) for b in Biome},
            'colours': {b.name: list(BIOME_COLOURS[b]) for b in Biome},
        }
        with open(os.path.join(directory, self.SAVE_FILENAME), 'w') as f:
            json.dump(payload, f, indent=2)

    # ------------------------------------------------------------------
    @classmethod
    def load(cls, directory: str, **kwargs) -> 'BiomePlugin':
        """Load a previously saved BiomePlugin (currently stateless, so just re-instantiate)."""
        path = os.path.join(directory, cls.SAVE_FILENAME)
        if not os.path.exists(path):
            raise FileNotFoundError(f'BiomePlugin save file not found: {path}')
        # The plugin has no trained state; loading just validates the file exists.
        return cls()
