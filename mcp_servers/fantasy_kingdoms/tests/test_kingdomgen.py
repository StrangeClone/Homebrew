"""Tests of stage 1: python -m pytest Homebrew/mcp_servers/fantasy_kingdoms/tests"""
import json
import os
import sys
from pathlib import Path

import numpy as np
import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

from kingdomgen.cells import Cells, TERRAIN_CLASSES, _bit, fibonacci_points  # noqa: E402
from kingdomgen.resources import ResourcePass, occurrence_score, trapezoid  # noqa: E402

ELERIN = HERE.parents[1] / "settings" / "Elerin" / "world"


def fake_cells(n=6, biome=9, classes=("plains",), temperature=12.0, rainfall=0.4, height=200.0):
    """n cells of map region 5 (biome 9 = temperate grassland)."""
    idx = np.arange(1000, 1000 + n, dtype=np.int32)
    mask = np.uint16(sum(_bit(c) for c in classes))
    f = lambda v, t=np.float32: np.full(n, v, dtype=t)
    return Cells(index=idx, n_mesh=1_000_000, region=f(5, np.int32), points=fibonacci_points(idx, 1_000_000),
                 height=f(height), relief=f(100.0), slope=f(2.0), temperature=f(temperature), rainfall=f(rainfall),
                 biome=f(biome, np.int16), river_flow=f(0, np.int32), dist_convergent=f(1e4), dist_divergent=f(1e4),
                 dist_volcanic=f(1e4), classes=np.full(n, mask, np.uint16), world_seed=23)


def test_trapezoid():
    assert list(trapezoid(np.array([0, 5, 10, 20, 25, 30]), [0, 10, 20, 30])) == [0, 0.5, 1, 1, 0.5, 0]


def test_score_biomes_terrain_and_limits():
    c = fake_cells(classes=("hills", "river"))
    r = {"id": "x", "kind": "land", "occurrence": {"biomes": {"temperate_grassland": 2}, "terrain": {"hills": 3, "river": 0.5}}}
    assert np.allclose(occurrence_score(r, c)[0], 3.0)
    assert np.allclose(occurrence_score({**r, "occurrence": {**r["occurrence"], "excludes": ["river"]}}, c)[0], 0)
    assert np.allclose(occurrence_score({**r, "occurrence": {**r["occurrence"], "requires": ["coast"]}}, c)[0], 0)
    assert np.allclose(occurrence_score({"id": "y", "kind": "land", "occurrence": {"biomes": {"hot_desert": 1}}}, c)[0], 0)
    assert np.allclose(occurrence_score({"id": "z", "kind": "land"}, c)[0], 1)     # no biome list: everywhere
    only = {"id": "o", "kind": "land", "occurrence": {"only_in": {"nations": ["far"]}}}
    assert np.allclose(occurrence_score(only, c, {"far": [99]})[0], 0)
    assert np.allclose(occurrence_score(only, c, {"far": [5]})[0], 1)


def test_irrigation_lifts_dry_river_cells():
    dry = {"id": "w", "kind": "cultivated", "occurrence": {"rainfall": [0.3, 0.5, 0.7, 0.9], "irrigation": True}}
    s, irr = occurrence_score(dry, fake_cells(rainfall=0.1, classes=("plains", "river")))
    assert np.allclose(s, 1) and irr.all()
    s, irr = occurrence_score(dry, fake_cells(rainfall=0.1))
    assert np.allclose(s, 0) and not irr.any()


def test_deposits_are_stable_per_resource():
    c = fake_cells(n=400, classes=("mountains",))
    iron = {"id": "iron", "kind": "deposit", "frequency": 50, "hidden_chance": 0.2}
    gold = {"id": "gold", "kind": "deposit", "frequency": 5}
    a = ResourcePass([iron], c).run().deposits
    b = ResourcePass([gold, iron], c).run().deposits
    assert a and [d for d in b if d["resource"] == "iron"] == a                   # another resource changes nothing
    assert all(d["id"] == f"d{d['cell']}_iron" for d in a)
    assert 0 < sum(d["hidden"] for d in a) < len(a)


@pytest.mark.skipif(not (ELERIN / "meta.json").is_file(), reason="no saved world in settings/Elerin")
def test_elerin_domain(tmp_path):
    pytest.importorskip("scipy")
    from kingdomgen.domain import generate, load_domain
    core = json.loads((HERE.parents[1] / "core" / "data" / "resources.json").read_text())
    regions = json.loads((ELERIN / "plugins" / "regions" / "regions_meta.json").read_text())["regions"]
    land = [r["id"] for r in regions if r["kind"] == "land"][:3]
    s = generate({"world_dir": str(ELERIN), "out_dir": str(tmp_path), "domain": {"id": "t", "map_regions": land},
                  "resources": core, "inputs_hash": "h"})
    assert s["inputs_hash"] == "h" and {r["map_region"] for r in s["regions"]} == set(land)
    cells, res = load_domain(str(tmp_path))
    assert len(cells) == s["total"]["cells"] and res["scores"].shape == (len(cells), len(res["resource_ids"]))
    rel = cells.classes & (_bit("mountains") | _bit("hills") | _bit("plains"))
    land_cells = ~cells.is_sea
    assert np.all(np.isin(rel[land_cells], [_bit("mountains"), _bit("hills"), _bit("plains")]))   # exactly one
    assert (tmp_path / "map.png").is_file()
