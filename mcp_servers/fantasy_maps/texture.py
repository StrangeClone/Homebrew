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
"""

from __future__ import annotations

import argparse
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


# RGBA of each border kind in the overlay: land borders, coastlines, borders between seas
BORDER_COLOURS = {1: (40, 28, 18, 210), 2: (20, 22, 35, 235), 3: (170, 210, 245, 150)}


def regions_overlay(world_dir: str, height: int = 1024) -> np.ndarray:
    """RGBA image (height, 2 * height, 4), north up, of the cached region borders; transparent elsewhere."""
    from region_manager import RegionManager
    from map_plugin import MapPlugin
    regions = RegionManager.__new__(RegionManager)
    MapPlugin.__init__(regions, 'regions')
    regions.load(os.path.join(world_dir, 'plugins', 'regions'))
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


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument('world_dir')
    ap.add_argument('out')
    ap.add_argument('--height', type=int, default=1024, help='image height in pixels (width is twice that)')
    ap.add_argument('--lod', type=int, default=4, help='evaluate one point every LOD pixels, interpolate the rest')
    ap.add_argument('--regions', action='store_true', help='render the region borders overlay instead')
    args = ap.parse_args(argv)
    if args.regions:
        png = encode_png(regions_overlay(args.world_dir, args.height))
    else:
        png = render_world_dir(args.world_dir, args.height, args.lod)
    tmp = args.out + '.tmp'
    with open(tmp, 'wb') as f:
        f.write(png)
    os.replace(tmp, args.out)


if __name__ == '__main__':
    main()
