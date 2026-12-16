"""
texture.py

Renders a saved world (a folder written by WorldManager.save_manager_state) as an equirectangular
PNG coloured by altitude, ready to be used as the texture of a globe.

Only altitudes are used (no plugins). Pixel (column, row) = (longitude, latitude): the left edge is
longitude -180°, the top row is the north pole (latitude +90°), as expected by a standard
equirectangular texture.

    python texture.py <world_dir> <out.png> [--height 1024] [--lod 4]
    python texture.py <world_dir> <out.png> --regions [--height 1024]

With --regions it renders instead a transparent overlay of the region borders cached by the regions
plugin (plugins/regions), on the same equirectangular grid, to be drawn over the altitude texture.

    python texture.py <world_dir> <out.png> --region-ids <info.json> [--height 1024]

With --region-ids it renders a map of region ids, for picking regions with the mouse: the RGB of
every pixel is id + 1 as a 24-bit number (R high byte, B low byte; 0 = no region), and info.json
lists every region (kind, area, dominant biome, centre) so a client needs no other file.

    python texture.py <world_dir> <out.png> --biomes [--height 1024] [--lod 1]

With --biomes it renders the biome of every pixel (biome_plugin.BiomePlugin, with the world's moisture
field if plugins/biomes has one) as an RGBA overlay: land in BIOME_COLOURS, sea transparent.
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import sys
import zlib

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from map_generator import WorldManager   # noqa: E402

# (altitude in metres, RGB): same palette as map_test.py
HEIGHT_STOPS = [
    (-6000, (  0,  10,  40)),
    (-4000, (  0,  20,  80)),
    (-2000, (  0,  50, 120)),
    ( -500, (  0,  80, 160)),
    (    0, ( 90, 170, 230)),   # sea level
    (    1, ( 50, 120,  50)),   # coastal plain
    (  400, ( 80, 160,  80)),   # plain
    ( 1000, (190, 185, 100)),   # hills
    ( 2000, (140, 100,  60)),   # mountains
    ( 3000, (240, 240, 240)),   # peaks
    ( 5000, (255, 255, 255)),   # high peaks
]


def colour_heights(heights: np.ndarray, stops=HEIGHT_STOPS) -> np.ndarray:
    """Altitudes of any shape -> uint8 RGB of shape (..., 3), linear between the stops."""
    alts = np.array([a for a, _ in stops], dtype=np.float64)
    cols = np.array([c for _, c in stops], dtype=np.float64)
    h = np.clip(heights, alts[0], alts[-1])
    rgb = np.stack([np.interp(h, alts, cols[:, k]) for k in range(3)], axis=-1)
    return np.clip(rgb, 0, 255).astype(np.uint8)


def encode_png(rgb: np.ndarray) -> bytes:
    """Minimal PNG encoder (8-bit RGB or RGBA, no filtering) so that no imaging library is needed."""
    rows, cols, channels = rgb.shape
    raw = np.concatenate([np.zeros((rows, 1), dtype=np.uint8), rgb.reshape(rows, cols * channels)], axis=1).tobytes()

    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xffffffff)

    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('>IIBBBBB', cols, rows, 8, 6 if channels == 4 else 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw, 6))
            + chunk(b'IEND', b''))


def world_texture(world: WorldManager, height: int = 1024, lod: int = 4) -> np.ndarray:
    """Equirectangular RGB image of shape (height, 2 * height, 3), north up, longitude -180° on the left."""
    _, heights = world.world_map(height, lod)        # (width, height): [longitude, latitude from south]
    image_heights = heights.T[::-1]                   # rows = latitude from north, columns = longitude
    return colour_heights(image_heights)


def render_world_dir(world_dir: str, height: int = 1024, lod: int = 4) -> bytes:
    world = WorldManager()
    world.load(world_dir, with_plugins=False)
    return encode_png(world_texture(world, height, lod))


def biome_overlay(world_dir: str, height: int = 1024, lod: int = 1) -> np.ndarray:
    """RGBA image (height, 2 * height, 4), north up, of the biome of every land pixel; the sea is transparent."""
    from biome_plugin import BiomePlugin, Biome
    from map_plugin import MapPlugin
    world = WorldManager()
    world.load(world_dir, with_plugins=False)
    biomes = BiomePlugin.__new__(BiomePlugin)
    MapPlugin.__init__(biomes, 'biomes')
    biomes.load(os.path.join(world_dir, 'plugins', 'biomes'), world=world)
    points, heights = world.world_map(height, lod)          # (width, height): [longitude, latitude from south]
    b = biomes.feature_map(points, heights, heights.shape).T[::-1]
    rgba = np.zeros(b.shape + (4,), dtype=np.uint8)
    rgba[..., :3] = BiomePlugin.to_rgb(b)
    rgba[..., 3] = np.where((b == Biome.OCEAN) | (b == Biome.DEEP_OCEAN), 0, 255)
    return rgba


# RGBA of each border kind in the overlay: land borders, coastlines, borders between seas
BORDER_COLOURS = {1: (40, 28, 18, 210), 2: (20, 22, 35, 235), 3: (170, 210, 245, 150)}


def regions_overlay(world_dir: str, height: int = 1024) -> np.ndarray:
    """RGBA image (height, 2 * height, 4), north up, of the cached region borders; transparent elsewhere."""
    regions = _load_regions(world_dir)
    width = 2 * height
    lat = np.linspace(-np.pi / 2, np.pi / 2, height, endpoint=False)   # same grid as WorldManager.world_map
    lon = np.linspace(-np.pi, np.pi, width, endpoint=False)
    coords = np.stack(np.meshgrid(lat, lon), axis=-1)                   # (width, height, 2)
    points = WorldManager.coordinates_to_point(coords)
    mask = regions.feature_map(points, None, None).T[::-1]               # rows north -> south
    # thicken by one pixel (keeping the strongest kind) so borders survive the globe's mipmaps
    thick = mask.copy()
    for axis in (0, 1):
        for shift in (1, -1):
            moved = np.roll(mask, shift, axis=axis)
            thick = np.where((thick == 0) | ((moved == 2) & (thick != 2)), np.maximum(thick, moved), thick)
    rgba = np.zeros(mask.shape + (4,), dtype=np.uint8)
    for kind, colour in BORDER_COLOURS.items():
        rgba[thick == kind] = colour
    return rgba


def _load_regions(world_dir: str):
    from region_manager import RegionManager
    from map_plugin import MapPlugin
    regions = RegionManager.__new__(RegionManager)
    MapPlugin.__init__(regions, 'regions')
    regions.load(os.path.join(world_dir, 'plugins', 'regions'))
    return regions


def _grid_points(height: int) -> np.ndarray:
    """Unit vectors of the equirectangular grid, shape (height, 2 * height, 3), rows north -> south."""
    lat = np.linspace(-np.pi / 2, np.pi / 2, height, endpoint=False)   # same grid as WorldManager.world_map
    lon = np.linspace(-np.pi, np.pi, 2 * height, endpoint=False)
    coords = np.stack(np.meshgrid(lat, lon), axis=-1)                   # (width, height, 2)
    return WorldManager.coordinates_to_point(coords).transpose(1, 0, 2)[::-1]


def region_ids(world_dir: str, height: int = 1024) -> tuple[np.ndarray, dict]:
    """(RGB id map of shape (height, 2 * height, 3), info) of the regions cached in plugins/regions."""
    from biome_plugin import Biome
    from region_manager import fibonacci_sphere
    regions = _load_regions(world_dir)
    ids = regions.region_at(_grid_points(height)) + 1
    rgb = np.stack([(ids >> 16) & 255, (ids >> 8) & 255, ids & 255], axis=-1).astype(np.uint8)
    # centre of each region: mean of its mesh points, pushed back onto the sphere
    owner = regions.mesh_owner.astype(np.int64)
    mesh = fibonacci_sphere(len(owner))
    n = regions.n_regions
    centre = np.stack([np.bincount(owner, weights=mesh[:, k], minlength=n) for k in range(3)], axis=1)
    centre /= np.linalg.norm(centre, axis=1, keepdims=True)
    lat = np.degrees(np.arcsin(np.clip(centre[:, 1], -1, 1)))
    lon = np.degrees(np.arctan2(centre[:, 0], centre[:, 2]))
    from biome_plugin import BIOME_COLOURS
    names = {b.value: b.name.lower() for b in Biome}
    share = regions.biome_share
    info = {'params': regions.params,
            'biome_colours': {b.name.lower(): list(map(int, c)) for b, c in BIOME_COLOURS.items()},
            'regions': [
        {'id': r, 'kind': 'sea' if regions.is_sea[r] else 'land', 'area_km2': round(float(regions.area_km2[r])),
         'mean_height': round(float(regions.mean_height[r])), 'biome': names.get(int(regions.biome[r]), str(regions.biome[r])),
         'biomes': {names[b]: round(float(share[r, b]), 3) for b in np.nonzero(share[r] >= 0.0005)[0]},
         'lat': round(float(lat[r]), 3), 'lon': round(float(lon[r]), 3)} for r in range(n)]}
    return rgb, info


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument('world_dir')
    ap.add_argument('out')
    ap.add_argument('--height', type=int, default=1024, help='image height in pixels (width is twice that)')
    ap.add_argument('--lod', type=int, default=4, help='evaluate one point every LOD pixels, interpolate the rest')
    ap.add_argument('--regions', action='store_true', help='render the region borders overlay instead')
    ap.add_argument('--biomes', action='store_true', help='render the biome overlay instead')
    ap.add_argument('--region-ids', metavar='INFO_JSON',
                    help='render the map of region ids instead, and write the list of regions to INFO_JSON')
    args = ap.parse_args(argv)
    if args.region_ids:
        rgb, info = region_ids(args.world_dir, args.height)
        png = encode_png(rgb)
        tmp = args.region_ids + '.tmp'
        with open(tmp, 'w') as f:
            json.dump(info, f, separators=(',', ':'))
        os.replace(tmp, args.region_ids)
    elif args.biomes:
        png = encode_png(biome_overlay(args.world_dir, args.height, args.lod))
    elif args.regions:
        png = encode_png(regions_overlay(args.world_dir, args.height))
    else:
        png = render_world_dir(args.world_dir, args.height, args.lod)
    tmp = args.out + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(png)
    os.replace(tmp, args.out)


if __name__ == '__main__':
    main()
