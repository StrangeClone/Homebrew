"""Tests for region_manager.py on a small world: python -m pytest mcp_servers/fantasy_maps/test_region_manager.py"""
import os
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from map_generator import WorldManager  # noqa: E402
from map_plugin import MapPlugin  # noqa: E402
from region_manager import BORDER_COAST, RegionManager, fibonacci_sphere  # noqa: E402


@pytest.fixture(scope="module")
def world():
    w = WorldManager()
    w.generate(23, 12)
    return w


@pytest.fixture(scope="module")
def regions(world):
    return RegionManager(world, n_seeds=300, n_mesh=30_000)


def test_every_mesh_point_has_a_region(regions):
    owner = regions.mesh_owner
    assert owner.min() >= 0 and owner.max() < regions.n_regions
    assert np.bincount(owner, minlength=regions.n_regions).min() > 0


def test_land_and_sea_never_mix(world, regions):
    land = world.point_height(fibonacci_sphere(len(regions.mesh_owner))) > 0
    assert np.all(regions.is_sea[regions.mesh_owner] == ~land)


def test_sea_regions_are_fewer_and_larger(regions):
    sea = regions.is_sea
    assert 0 < sea.sum() < (~sea).sum()
    assert regions.area_km2[sea].mean() > regions.area_km2[~sea].mean()


def test_borders_separate_neighbours(regions):
    lines = regions.borders()
    assert lines
    for a, b, pts in lines:
        assert a != b and len(pts) >= 2
        assert np.allclose(np.linalg.norm(pts, axis=1), 1, atol=1e-5)
    a, b, _ = lines[0]
    assert b in regions.neighbours(a)


def test_save_load_round_trip(tmp_path, world, regions):
    regions.save(str(tmp_path))
    loaded = RegionManager.__new__(RegionManager)
    MapPlugin.__init__(loaded, "regions")
    loaded.load(str(tmp_path), world=world)
    pts, _ = world.world_map(32)
    assert np.array_equal(loaded.region_at(pts), regions.region_at(pts))
    assert len(loaded.borders()) == len(regions.borders())


def test_feature_map_draws_coastlines(world, regions):
    pts, heights = world.world_map(64)
    mask = regions.feature_map(pts, heights, None)
    assert mask.shape == heights.shape
    assert (mask == BORDER_COAST).any()
