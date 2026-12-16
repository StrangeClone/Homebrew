"""
evaluate.py

Measures how Earth-like the altitudes of generated worlds are. Earth is the only baseline, so the
comparison uses statistics that any Earth-like planet should share, all measured on the same kind of
sample (a Fibonacci sphere of N points, about 52 km apart for N = 200,000) so that resolution does not
bias the result:

* hypsometry: the distribution of altitudes over the whole surface (Earth's is bimodal: continents just
  above sea level, ocean floors around -4,500 m); compared with the Wasserstein distance, in metres;
* land fraction, land altitude percentiles and share of land above 1, 2 and 3 km;
* ocean: mean depth and share of shallow seas (shelves, above -200 m);
* coasts: altitude of the land within 100 km of the sea (90th percentile), to catch steep coasts;
* slopes: steepest drop to a neighbouring sample (m per km), median and 99th percentile on land;
* landmasses: number of landmasses over 1 million km² and share of the land in the largest one.

Earth's values come from earth_reference.json, computed once from the GMT/ETOPO grid earth_relief_15m
(SRTM15+ elevations, 15 arc-minutes): python evaluate.py --make-reference earth_relief_15m_g.grd

    python evaluate.py --seeds 1-24 [--plates 25] [--sea 70] [--set key=value ...] [--points 200000]

prints, for each metric, Earth's value and the mean and spread over the seeds, and a single score
(0 = Earth; see score()). --set overrides the generator's parameters (map_generator.DEFAULT_PARAMS).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components
from scipy.spatial import cKDTree

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from map_generator import DEFAULT_PARAMS, WorldManager   # noqa: E402
from region_manager import fibonacci_sphere              # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
REFERENCE = os.path.join(HERE, 'earth_reference.json')
N_QUANTILES = 1000

#: metric -> (label, format) in the order they are printed
LABELS = {
    'hypsometry_distance_m': ('Hypsometry: distance from Earth (m)', '{:.0f}'),
    'land_fraction': ('Land fraction', '{:.3f}'),
    'land_median_m': ('Land altitude, median (m)', '{:.0f}'),
    'land_p90_m': ('Land altitude, 90th percentile (m)', '{:.0f}'),
    'land_p99_m': ('Land altitude, 99th percentile (m)', '{:.0f}'),
    'land_above_1km': ('Land above 1,000 m (share of land)', '{:.3f}'),
    'land_above_2km': ('Land above 2,000 m (share of land)', '{:.3f}'),
    'land_above_3km': ('Land above 3,000 m (share of land)', '{:.3f}'),
    'ocean_mean_m': ('Ocean mean depth (m)', '{:.0f}'),
    'ocean_median_m': ('Ocean median depth (m)', '{:.0f}'),
    'shelf_fraction': ('Ocean shallower than 200 m (share of ocean)', '{:.3f}'),
    'coast100_p90_m': ('Land within 100 km of the sea, 90th pct (m)', '{:.0f}'),
    'slope_median': ('Land slope, median (m/km)', '{:.2f}'),
    'slope_p99': ('Land slope, 99th percentile (m/km)', '{:.1f}'),
    'big_landmasses': ('Landmasses over 1 million km²', '{:.1f}'),
    'largest_landmass_share': ('Share of land in the largest landmass', '{:.2f}'),
}

#: metrics compared by ratio in the score (|log(value / Earth)|); hypsometry and land fraction are added apart
SCORED = ['land_median_m', 'land_p90_m', 'land_above_2km', 'ocean_mean_m', 'shelf_fraction', 'coast100_p90_m',
          'slope_p99', 'largest_landmass_share']


def metrics(points: np.ndarray, heights: np.ndarray, radius_km: float = 6371.0, reference: dict | None = None) -> dict:
    """The statistics above for altitudes ``heights`` (m) at unit-sphere ``points`` (evenly spread)."""
    h = np.asarray(heights, dtype=float)
    land = h > 0
    L, O = h[land], h[~land]
    q = np.quantile(h, (np.arange(N_QUANTILES) + 0.5) / N_QUANTILES)
    out = {
        'land_fraction': float(land.mean()),
        'land_median_m': float(np.median(L)),
        'land_p90_m': float(np.percentile(L, 90)),
        'land_p99_m': float(np.percentile(L, 99)),
        'land_above_1km': float((L > 1000).mean()),
        'land_above_2km': float((L > 2000).mean()),
        'land_above_3km': float((L > 3000).mean()),
        'ocean_mean_m': float(O.mean()),
        'ocean_median_m': float(np.median(O)),
        'shelf_fraction': float((O > -200).mean()),
    }
    # coasts: distance of every land sample to the nearest sea sample
    dist_km = cKDTree(points[~land]).query(points[land])[0] * radius_km
    near = dist_km < 100
    out['coast100_p90_m'] = float(np.percentile(L[near], 90)) if near.any() else 0.0
    # slopes: steepest drop to one of the 6 nearest samples
    tree = cKDTree(points)
    d, idx = tree.query(points, 7)
    grad = np.abs(h[idx[:, 1:]] - h[:, None]) / (d[:, 1:] * radius_km)
    s = grad.max(axis=1)[land]
    out['slope_median'] = float(np.median(s))
    out['slope_p99'] = float(np.percentile(s, 99))
    # landmasses: connected land samples (6 neighbours)
    li = np.where(land)[0]
    pos = -np.ones(len(h), dtype=np.int64)
    pos[li] = np.arange(len(li))
    a = np.repeat(np.arange(len(li)), 6)
    b = pos[idx[li, 1:]].ravel()
    keep = b >= 0
    graph = coo_matrix((np.ones(keep.sum()), (a[keep], b[keep])), shape=(len(li), len(li)))
    _, labels = connected_components(graph, directed=False)
    sizes = np.bincount(labels) * (4 * np.pi * radius_km ** 2 / len(h))
    out['big_landmasses'] = float((sizes > 1e6).sum())
    out['largest_landmass_share'] = float(sizes.max() / sizes.sum())
    if reference is not None:
        out['hypsometry_distance_m'] = float(np.abs(q - np.array(reference['quantiles'])).mean())
    out['_quantiles'] = q
    return out


def score(m: dict, earth: dict) -> float:
    """0 for Earth, larger when farther: hypsometry distance / 1000 m + |land fraction error| / 0.05
    + mean |log(value / Earth)| of the SCORED metrics."""
    ratios = [abs(np.log(max(m[k], 1e-6) / earth[k])) if k != 'ocean_mean_m' else abs(np.log(m[k] / earth[k]))
              for k in SCORED]
    return float(m['hypsometry_distance_m'] / 1000 + abs(m['land_fraction'] - earth['land_fraction']) / 0.05
                 + np.mean(ratios))


def make_reference(grid_path: str, n_points: int) -> dict:
    """Earth's metrics from a GMT earth_relief grid (netCDF 4, gridline registered), saved to earth_reference.json."""
    import h5py
    with h5py.File(grid_path, 'r') as f:
        lon, lat = f['lon'][:], f['lat'][:]
        z = f['z'][:].astype(float) * float(f['z'].attrs.get('scale_factor', [1])[0])
    points = fibonacci_sphere(n_points)
    plat = np.degrees(np.arcsin(np.clip(points[:, 1], -1, 1)))
    plon = np.degrees(np.arctan2(points[:, 0], points[:, 2]))
    i = np.clip(np.rint((plat - lat[0]) / (lat[1] - lat[0])).astype(int), 0, len(lat) - 1)
    j = np.clip(np.rint((plon - lon[0]) / (lon[1] - lon[0])).astype(int), 0, len(lon) - 1)
    m = metrics(points, z[i, j], 6371.0)
    ref = {k: v for k, v in m.items() if not k.startswith('_')}
    ref['quantiles'] = [round(float(x), 1) for x in m['_quantiles']]
    ref['source'] = f'{os.path.basename(grid_path)} sampled at {n_points} Fibonacci points'
    with open(REFERENCE, 'w') as f:
        json.dump(ref, f, indent=1)
    return ref


def evaluate(seeds, plates=25, sea=70, params=None, n_points=200_000, verbose=False) -> list[dict]:
    """Generate one world per seed and measure it."""
    with open(REFERENCE) as f:
        earth = json.load(f)
    points = fibonacci_sphere(n_points)
    results = []
    for seed in seeds:
        t = time.time()
        world = WorldManager()
        world.generate(seed, plates, sea, params=params)
        m = metrics(points, world.point_height(points), WorldManager.RADIUS, earth)
        m.pop('_quantiles')
        m['seed'] = seed
        m['score'] = score(m, earth)
        results.append(m)
        if verbose:
            print(f'  seed {seed}: score {m["score"]:.2f}, land {m["land_fraction"]:.2f} ({time.time() - t:.1f} s)', file=sys.stderr)
    return results


def summary(results: list[dict]) -> dict:
    keys = [k for k in LABELS if k in results[0]] + ['score']
    return {k: (float(np.mean([r[k] for r in results])), float(np.std([r[k] for r in results]))) for k in keys}


def print_table(columns: dict[str, dict], earth: dict):
    """columns: name -> summary()."""
    names = list(columns)
    print(f'{"":46s}{"Earth":>10s}' + ''.join(f'{n:>22s}' for n in names))
    for k, (label, fmt) in [*LABELS.items(), ('score', ('Score (0 = Earth)', '{:.2f}'))]:
        e = fmt.format(earth[k]) if k in earth else ('0' if k == 'hypsometry_distance_m' else '0.00')
        cells = ''.join(f'{fmt.format(c[k][0]) + " ± " + fmt.format(c[k][1]):>22s}' for c in columns.values())
        print(f'{label:46s}{e:>10s}{cells}')


def parse_value(v: str):
    try:
        return json.loads(v)
    except json.JSONDecodeError:
        return v


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    ap.add_argument('--make-reference', metavar='GRID', help='compute earth_reference.json from a GMT earth_relief grid')
    ap.add_argument('--seeds', default='1-24', help='e.g. 1-24 or 3,7,23')
    ap.add_argument('--plates', type=int, default=25)
    ap.add_argument('--sea', type=int, default=70, help='sea_percentage of WorldManager.generate')
    ap.add_argument('--points', type=int, default=200_000)
    ap.add_argument('--set', action='append', default=[], metavar='KEY=VALUE', help='override a generator parameter')
    ap.add_argument('--json', help='also write every seed\'s metrics to this file')
    args = ap.parse_args(argv)
    if args.make_reference:
        ref = make_reference(args.make_reference, args.points)
        print(json.dumps({k: v for k, v in ref.items() if k != 'quantiles'}, indent=1))
        return
    if '-' in args.seeds:
        a, b = map(int, args.seeds.split('-'))
        seeds = list(range(a, b + 1))
    else:
        seeds = [int(s) for s in args.seeds.split(',')]
    params = {}
    for kv in args.set:
        k, v = kv.split('=', 1)
        if k not in DEFAULT_PARAMS:
            sys.exit(f'unknown parameter {k}; known: {", ".join(DEFAULT_PARAMS)}')
        params[k] = parse_value(v)
    results = evaluate(seeds, args.plates, args.sea, params, args.points, verbose=True)
    with open(REFERENCE) as f:
        earth = json.load(f)
    print_table({'generated': summary(results)}, earth)
    if args.json:
        with open(args.json, 'w') as f:
            json.dump({'params': params, 'plates': args.plates, 'sea': args.sea, 'results': results}, f, indent=1)


if __name__ == '__main__':
    main()
