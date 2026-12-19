"""Stage 1: the natural resources of every cell (DESIGN.md §4.1).

Every resource entry (core/schemas/resource.schema.json) gets an **occurrence score** per cell:

    score = biome weight × the weight of every terrain class the cell has × temperature factor × rainfall factor

or 0 where a hard limit fails (requires, excludes, elevation_m, max_slope, latitude, only_in, not_in).
What the score is used for depends on the kind:

* ``land``: the score itself, saved per cell (how good the cell is for it);
* ``cultivated``: the suitability, saved per cell; stage 3 shares the farmed and grazed land among the
  crops and animals by it, once the population is known;
* ``deposit``: point sites, drawn once per cell with chance 1 − e^(−frequency × cell area / 10,000 km² × score).
  The draw only depends on (world seed, cell, resource id), so editing one resource, or the domain's
  borders, never moves the deposits of the others.

Tech levels (``requires_tech``) and cultures (``known_by``) are not applied here: stage 2 does it.
"""
from __future__ import annotations

import zlib
from dataclasses import dataclass, field

import numpy as np

from .cells import Cells, TERRAIN_CLASSES, _bit, lat_lon_deg, PLANET_RADIUS_KM

RICHNESS = ("poor", "average", "rich", "exceptional")
RICHNESS_SHARE = (0.40, 0.35, 0.20, 0.05)
SCORED_KINDS = ("land", "cultivated")


def trapezoid(x: np.ndarray, t) -> np.ndarray:
    """1 between t[1] and t[2], linear down to 0 at t[0] and t[3], 0 outside."""
    lo, a, b, hi = (float(v) for v in t)
    up = np.clip((x - lo) / (a - lo), 0, 1) if a > lo else (x >= lo).astype(float)
    down = np.clip((hi - x) / (hi - b), 0, 1) if hi > b else (x <= hi).astype(float)
    return np.minimum(up, down)


def _area_mask(cells: Cells, f: dict | None, nations: dict[str, list[int]]) -> np.ndarray | None:
    """Cells inside an area_filter ({nations, map_regions}), or None if the filter is empty."""
    if not f or not (f.get("nations") or f.get("map_regions")):
        return None
    regions = set(f.get("map_regions") or [])
    for nid in f.get("nations") or []:
        regions |= set(nations.get(nid, []))
    return np.isin(cells.region, list(regions))


def occurrence_score(resource: dict, cells: Cells, nations: dict[str, list[int]] | None = None,
                     with_irrigation: bool = True) -> tuple[np.ndarray, np.ndarray]:
    """(score per cell, irrigated per cell). ``irrigated``: cultivated resources with ``irrigation``
    whose rainfall factor was lifted to 1 because the cell is on a river, floodplain or lake."""
    o = resource.get("occurrence") or {}
    n = len(cells)
    names = cells.biome_names()
    if "biomes" in o:
        weights = o.get("biomes") or {}
        other = float(o.get("other_biomes", 0))
        score = np.array([float(weights.get(b, other)) for b in names])
    else:   # no biome list: every land biome is normal
        score = np.full(n, float(o.get("other_biomes", 1)))
    score[cells.is_sea] = 0.0

    for cls, w in (o.get("terrain") or {}).items():
        if cls in TERRAIN_CLASSES:
            score = np.where(cells.has(cls), score * float(w), score)

    ok = np.ones(n, bool)
    req = [c for c in o.get("requires") or [] if c in TERRAIN_CLASSES]
    if req:
        ok &= (cells.classes & sum(_bit(c) for c in req)) != 0
    exc = [c for c in o.get("excludes") or [] if c in TERRAIN_CLASSES]
    if exc:
        ok &= (cells.classes & sum(_bit(c) for c in exc)) == 0
    if o.get("elevation_m"):
        lo, hi = o["elevation_m"]
        ok &= (cells.height >= lo) & (cells.height <= hi)
    if o.get("max_slope") is not None:
        ok &= cells.slope <= float(o["max_slope"])
    if o.get("latitude"):
        lo, hi = o["latitude"]
        lat = np.abs(cells.latitude)
        ok &= (lat >= lo) & (lat <= hi)
    nations = nations or {}
    inside = _area_mask(cells, o.get("only_in"), nations)
    if inside is not None:
        ok &= inside
    outside = _area_mask(cells, o.get("not_in"), nations)
    if outside is not None:
        ok &= ~outside

    if o.get("temperature_c"):
        score = score * trapezoid(cells.temperature, o["temperature_c"])
    irrigated = np.zeros(n, bool)
    if o.get("rainfall"):
        rain = trapezoid(cells.rainfall, o["rainfall"])
        if with_irrigation and o.get("irrigation"):
            wet = (cells.classes & (_bit("river") | _bit("floodplain") | _bit("lake"))) != 0
            too_dry = cells.rainfall < float(o["rainfall"][1])
            irrigated = wet & too_dry & (rain < 1)
            rain = np.where(irrigated, 1.0, rain)
        score = score * rain
    score = np.where(ok, score, 0.0)
    return score.astype(np.float32), irrigated & (score > 0)


def _uniform(seed: int, cells: np.ndarray, resource_id: str, salt: int) -> np.ndarray:
    """Deterministic uniforms in [0, 1) from (world seed, cell, resource, salt): a splitmix64 hash."""
    m = np.uint64
    with np.errstate(over="ignore"):
        x = (m(seed & 0xFFFFFFFF) * m(0x9E3779B97F4A7C15)
             ^ np.asarray(cells).astype(np.uint64) * m(0xBF58476D1CE4E5B9)
             ^ m(zlib.crc32(resource_id.encode("utf-8"))) * m(0x94D049BB133111EB)
             ^ m(salt) * m(0xD6E8FEB86659FD93))
        x = (x ^ (x >> m(30))) * m(0xBF58476D1CE4E5B9)
        x = (x ^ (x >> m(27))) * m(0x94D049BB133111EB)
        x = x ^ (x >> m(31))
    return (x >> m(11)).astype(np.float64) / float(1 << 53)


@dataclass
class ResourceResult:
    ids: list[str]                         # resources with a score per cell (land and cultivated)
    kinds: list[str]
    scores: np.ndarray                     # (n_cells, len(ids)) float32
    irrigated: np.ndarray                  # (n_cells, len(ids)) bool
    deposits: list[dict] = field(default_factory=list)
    skipped: list[dict] = field(default_factory=list)   # resources not used, and why


class ResourcePass:
    """Stage 1 over a set of cells. ``resources``: the merged list of the setting (core + setting)."""

    def __init__(self, resources: list[dict], cells: Cells, nations: dict[str, list[int]] | None = None):
        self.resources = resources
        self.cells = cells
        self.nations = nations or {}

    def run(self) -> ResourceResult:
        c = self.cells
        ids, kinds, cols, irr, deposits, skipped = [], [], [], [], [], []
        for r in self.resources:
            kind = r.get("kind")
            if not r.get("id") or kind not in ("land", "cultivated", "deposit"):
                skipped.append({"id": r.get("id"), "why": f"unknown kind {kind!r}"})
                continue
            score, irrigated = occurrence_score(r, c, self.nations)
            if kind in SCORED_KINDS:
                ids.append(r["id"]); kinds.append(kind); cols.append(score); irr.append(irrigated)
            else:
                deposits += self.draw_deposits(r, score)
        n = len(c)
        return ResourceResult(ids, kinds,
                              np.stack(cols, axis=1) if cols else np.zeros((n, 0), np.float32),
                              np.stack(irr, axis=1) if irr else np.zeros((n, 0), bool),
                              deposits, skipped)

    def draw_deposits(self, r: dict, score: np.ndarray) -> list[dict]:
        c = self.cells
        freq = float(r.get("frequency", 1.0))
        p = 1.0 - np.exp(-freq * c.area_km2 / 10_000.0 * score)
        rid = r["id"]
        present = (_uniform(c.world_seed, c.index, rid, 1) < p) & (score > 0)
        if not present.any():
            return []
        sel = np.nonzero(present)[0]
        cell = c.index[sel]
        # richness: where the score is above the resource's usual one, the draw is pushed towards the rich end
        usual = float(np.median(score[score > 0]))
        lift = np.clip(np.log(score[sel] / usual), 0, 2)
        ur = _uniform(c.world_seed, cell, rid, 2) ** (1.0 / (1.0 + 0.3 * lift))
        rich = np.searchsorted(np.cumsum(RICHNESS_SHARE)[:-1], ur, side="right")
        hidden = _uniform(c.world_seed, cell, rid, 3) < float(r.get("hidden_chance", 0.0))
        # position: a point inside the cell (up to half the cell spacing from its centre)
        a = _uniform(c.world_seed, cell, rid, 4) * 2 * np.pi
        d = np.sqrt(_uniform(c.world_seed, cell, rid, 5)) * 0.5 * np.sqrt(c.area_km2) / PLANET_RADIUS_KM
        pts = c.points[sel]
        east = np.cross([0.0, 1.0, 0.0], pts)
        east /= np.maximum(np.linalg.norm(east, axis=1, keepdims=True), 1e-9)
        north = np.cross(pts, east)
        pos = pts + (np.cos(a)[:, None] * east + np.sin(a)[:, None] * north) * d[:, None]
        pos /= np.linalg.norm(pos, axis=1, keepdims=True)
        lat, lon = lat_lon_deg(pos)
        return [{"id": f"d{int(cell[j])}_{rid}", "resource": rid, "cell": int(cell[j]),
                 "map_region": int(c.region[i]), "lat": round(float(lat[j]), 4), "lon": round(float(lon[j]), 4),
                 "richness": RICHNESS[int(rich[j])], "hidden": bool(hidden[j]), "score": round(float(score[i]), 3)}
                for j, i in enumerate(sel)]
