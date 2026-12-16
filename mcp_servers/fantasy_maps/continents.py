"""
continents.py

Groups the land regions of a saved world (regions plugin, plugins/regions) by tectonic plate and writes one
"continent" nation entry for every continental plate, ready to be renamed in the data editor.

A plate is continental when the mean altitude of its Voronoi cells (regions.npz of the world: points,
heights, assignments) is above sea level (0). A region belongs to the plate under most of its mesh points.
Sea regions are never included; land regions lying on oceanic plates are left out and reported.

    python continents.py <world_dir> <nations_dir> [--force]

Writes <nations_dir>/continent_<n>.json (n = 1 for the largest continent), with kind "continent" and the
region ids in "map_regions". Existing continent_<n>.json files are not overwritten without --force.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

import numpy as np
from scipy.spatial import cKDTree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from region_manager import fibonacci_sphere   # noqa: E402
from texture import _load_regions             # noqa: E402


def region_plates(world_dir: str):
    """(regions, plate of every region, mean altitude of every plate)."""
    cells = np.load(os.path.join(world_dir, 'regions.npz'))
    points = cells['points'] / np.linalg.norm(cells['points'], axis=1, keepdims=True)
    assignments = cells['assignments'].astype(int)
    n_plates = assignments.max() + 1
    plate_height = np.bincount(assignments, weights=cells['heights'], minlength=n_plates) / \
        np.maximum(np.bincount(assignments, minlength=n_plates), 1)
    regions = _load_regions(world_dir)
    owner = regions.mesh_owner.astype(np.int64)
    mesh_plate = assignments[cKDTree(points).query(fibonacci_sphere(len(owner)))[1]]
    votes = np.zeros((regions.n_regions, n_plates), dtype=np.int64)
    np.add.at(votes, (owner, mesh_plate), 1)
    return regions, votes.argmax(axis=1), plate_height


def continents(world_dir: str) -> tuple[list[dict], dict]:
    """The continents (largest first) as {plate, regions, area_km2}, and a report of what was left out."""
    regions, plate, plate_height = region_plates(world_dir)
    land = ~regions.is_sea
    out = []
    for p in np.where(plate_height > 0)[0]:
        ids = np.where(land & (plate == p))[0]
        if len(ids):
            out.append({'plate': int(p), 'regions': [int(i) for i in ids],
                        'area_km2': float(regions.area_km2[ids].sum())})
    out.sort(key=lambda c: -c['area_km2'])
    left = land & (plate_height[plate] <= 0)
    report = {'plates': len(plate_height), 'continental_plates': int((plate_height > 0).sum()),
              'land_regions': int(land.sum()), 'left_out': int(left.sum()),
              'left_out_km2': float(regions.area_km2[left].sum())}
    return out, report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument('world_dir')
    ap.add_argument('nations_dir')
    ap.add_argument('--force', action='store_true', help='overwrite existing continent_<n>.json files')
    args = ap.parse_args(argv)
    found, report = continents(args.world_dir)
    paths = [os.path.join(args.nations_dir, f'continent_{n}.json') for n in range(1, len(found) + 1)]
    existing = [p for p in paths if os.path.exists(p)]
    if existing and not args.force:
        sys.exit(f'already there (use --force to overwrite): {", ".join(existing)}')
    os.makedirs(args.nations_dir, exist_ok=True)
    for n, (c, path) in enumerate(zip(found, paths), start=1):
        entry = {'id': f'continent_{n}', 'name': f'Continent {n}', 'kind': 'continent',
                 'summary': f'The land regions of continental plate {c["plate"]}.',
                 'map_regions': c['regions']}
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(entry, f, indent=2, ensure_ascii=False)
            f.write('\n')
        print(f'continent_{n}: plate {c["plate"]}, {len(c["regions"])} regions, {c["area_km2"]:,.0f} km²')
    print(f'{report["continental_plates"]} continental plates out of {report["plates"]}; '
          f'{report["left_out"]} of {report["land_regions"]} land regions ({report["left_out_km2"]:,.0f} km²) '
          f'lie on oceanic plates and are in no continent')


if __name__ == '__main__':
    main()
