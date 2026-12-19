"""Run stage 1 for one domain and save it, so that it never has to be computed again.

Files written in ``settings/<S>/world/domains/<domain id>/`` (next to the world they come from):

* ``cells.npz``: every cell of the domain (``Cells`` arrays) and the score of every land and cultivated
  resource in it (``scores``, ``irrigated``, ``resource_ids``, ``resource_kinds``);
* ``deposits.json``: the deposit sites, with stable ids ``d<cell>_<resource>``;
* ``summary.json``: totals and one row per map region, read by the editor;
* ``geo.png``: biomes, relief, rivers and region borders; ``map.png``: the same with the deposits;
  ``res_<id>.png``: where a land or cultivated resource does well.

Load them back with :func:`load_domain`.
"""
from __future__ import annotations

import datetime as _dt
import json
import os

import numpy as np

from .cells import CellMap, Cells, TERRAIN_CLASSES, fibonacci_points, lat_lon_deg, _chord
from .resources import ResourcePass, RICHNESS

FORMAT = 1
#: colour of the deposit markers by resource category
CATEGORY_COLOURS = {"metal": (90, 90, 100), "precious": (235, 190, 20), "fuel": (30, 30, 30),
                    "material": (150, 110, 70), "food": (220, 120, 40), "luxury": (190, 60, 160),
                    "magical": (120, 60, 220), "special": (220, 40, 40)}


def generate(request: dict, verbose: bool = False) -> dict:
    """``request``: {world_dir, out_dir, domain: {id, name, map_regions}, resources: [...],
    nations: {id: map_regions} (for only_in / not_in), params: {...} (TERRAIN_PARAMS overrides),
    inputs_hash: any string, saved in the summary so the caller can tell when its inputs changed}."""
    log = (lambda *a: print("[domain]", *a, flush=True)) if verbose else (lambda *a: None)
    dom = request["domain"]
    cmap = CellMap(request["world_dir"], request.get("params"))
    cells = cmap.sample(dom["map_regions"])
    log(f"{len(cells)} cells")
    res = ResourcePass(request.get("resources") or [], cells, request.get("nations") or {}).run()
    log(f"{len(res.ids)} scored resources, {len(res.deposits)} deposits")

    out = request["out_dir"]
    os.makedirs(out, exist_ok=True)
    np.savez_compressed(os.path.join(out, "cells.npz"), **cells.arrays(), n_mesh=cells.n_mesh,
                        world_seed=cells.world_seed, terrain_classes=np.array(TERRAIN_CLASSES),
                        params=json.dumps(cells.params), scores=res.scores.astype(np.float16),
                        irrigated=res.irrigated, resource_ids=np.array(res.ids, dtype=str),
                        resource_kinds=np.array(res.kinds, dtype=str), format=FORMAT)
    _write_json(os.path.join(out, "deposits.json"), res.deposits)

    by_id = {r["id"]: r for r in request.get("resources") or [] if r.get("id")}
    images = render_maps(cmap, cells, res, by_id, out)
    summary = summarize(cells, res, by_id, dom, request, images)
    _write_json(os.path.join(out, "summary.json"), summary)
    return summary


def load_domain(out_dir: str) -> tuple[Cells, dict]:
    """(cells, {"scores", "irrigated", "resource_ids", "resource_kinds", "deposits"}) of a saved domain."""
    d = np.load(os.path.join(out_dir, "cells.npz"))
    cells = Cells.from_arrays(d, int(d["n_mesh"]), int(d["world_seed"]), json.loads(str(d["params"])))
    with open(os.path.join(out_dir, "deposits.json"), encoding="utf-8") as f:
        deposits = json.load(f)
    return cells, {"scores": d["scores"].astype(np.float32), "irrigated": d["irrigated"],
                   "resource_ids": [str(x) for x in d["resource_ids"]],
                   "resource_kinds": [str(x) for x in d["resource_kinds"]], "deposits": deposits}


# ---------------------------------------------------------------------------------------- summary
def _shares(mask_by_name: dict[str, np.ndarray], sel: np.ndarray) -> dict[str, float]:
    n = max(int(sel.sum()), 1)
    return {k: round(float(m[sel].sum()) / n, 3) for k, m in mask_by_name.items() if m[sel].any()}


def _climate(t: float, rain: float) -> str:
    warm = ("arctic" if t < -5 else "cold" if t < 3 else "cool" if t < 10 else "temperate" if t < 17
            else "warm" if t < 23 else "hot")
    wet = "arid" if rain < 0.2 else "dry" if rain < 0.35 else "moderately wet" if rain < 0.6 else "wet" if rain < 0.8 else "very wet"
    return f"{warm}, {wet} (mean {t:.0f} °C, rainfall {rain:.2f})"


def summarize(cells: Cells, res, by_id: dict, dom: dict, request: dict, images: dict) -> dict:
    land = ~cells.is_sea
    names = np.array(cells.biome_names())
    biome_masks = {b: names == b for b in sorted(set(names[land]))}
    class_masks = {c: cells.has(c) for c in TERRAIN_CLASSES}
    area = cells.area_km2

    dep_by_region: dict[int, dict[str, int]] = {}
    dep_totals: dict[str, dict] = {}
    for d in res.deposits:
        dep_by_region.setdefault(d["map_region"], {}).setdefault(d["resource"], 0)
        dep_by_region[d["map_region"]][d["resource"]] += 1
        t = dep_totals.setdefault(d["resource"], {"count": 0, "hidden": 0, **{r: 0 for r in RICHNESS}})
        t["count"] += 1
        t["hidden"] += int(d["hidden"])
        t[d["richness"]] += 1

    def resource_stats(sel):
        out = {}
        for k, rid in enumerate(res.ids):
            s = res.scores[sel & land, k]
            if len(s) and (s > 0).any():
                out[rid] = {"share": round(float((s > 0).mean()), 3), "mean": round(float(s.mean()), 3),
                            "best": round(float(s.max()), 3)}
        return out

    def block(sel):
        ls = sel & land
        n_land = int(ls.sum())
        if n_land == 0:
            return {"cells": int(sel.sum()), "land_cells": 0, "area_km2": round(float(sel.sum()) * area)}
        relief = max(("mountains", "hills", "plains"), key=lambda c: class_masks[c][ls].sum())
        t, r = float(cells.temperature[ls].mean()), float(cells.rainfall[ls].mean())
        top_biomes = sorted(_shares(biome_masks, ls).items(), key=lambda kv: -kv[1])
        return {"cells": int(sel.sum()), "land_cells": n_land, "area_km2": round(float(sel.sum()) * area),
                "height_m": {"min": round(float(cells.height[ls].min())), "mean": round(float(cells.height[ls].mean())),
                             "max": round(float(cells.height[ls].max()))},
                "relief_m": round(float(cells.relief[ls].mean())), "relief_class": relief,
                "temperature_c": {"min": round(float(cells.temperature[ls].min()), 1), "mean": round(t, 1),
                                  "max": round(float(cells.temperature[ls].max()), 1)},
                "rainfall": round(r, 2), "climate": _climate(t, r),
                "terrain": f"{relief}, {top_biomes[0][0].replace('_', ' ')}" if top_biomes else relief,
                "biomes": dict(top_biomes), "classes": _shares(class_masks, ls),
                "resources": resource_stats(sel)}

    regions = []
    frac = images.get("region_xy", {})
    for rid in sorted(set(int(x) for x in cells.region)):
        sel = cells.region == rid
        row = {"map_region": rid, **block(sel), "deposits": dep_by_region.get(rid, {})}
        if rid in frac:
            row["xy"] = frac[rid]
        regions.append(row)

    missing = sorted(set(int(x) for x in dom["map_regions"]) - {r["map_region"] for r in regions})
    return {"format": FORMAT, "domain": dom["id"], "name": dom.get("name", dom["id"]),
            "generated_at": _dt.datetime.now().isoformat(timespec="seconds"),
            "inputs_hash": request.get("inputs_hash"), "world_seed": cells.world_seed,
            "cell_area_km2": round(area, 1), "params": cells.params,
            "total": {**block(np.ones(len(cells), bool)), "deposits": {k: v["count"] for k, v in dep_totals.items()}},
            "resources": [{"id": rid, "kind": kind, "name": by_id.get(rid, {}).get("name", rid),
                           "image": images.get("resources", {}).get(rid)}
                          for rid, kind in zip(res.ids, res.kinds)],
            "deposits": [{"id": rid, "name": by_id.get(rid, {}).get("name", rid),
                          "category": by_id.get(rid, {}).get("category"),
                          "colour": list(_deposit_colour(by_id.get(rid, {}))), **t}
                         for rid, t in sorted(dep_totals.items())],
            "deposit_resources": [r["id"] for r in by_id.values() if r.get("kind") == "deposit"],
            "skipped": res.skipped, "empty_map_regions": missing,
            "images": {"map": images.get("map"), "geo": images.get("geo"), "bounds": images.get("bounds")},
            "regions": regions}


def _deposit_colour(r: dict) -> tuple[int, int, int]:
    return CATEGORY_COLOURS.get(r.get("category"), (220, 40, 40))


def _write_json(path: str, obj) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------------------- images
def render_maps(cmap: CellMap, cells: Cells, res, by_id: dict, out: str, max_side: int = 1000) -> dict:
    """map.png and res_<id>.png. Returns their file names, the bounds and each region's label position."""
    from texture import encode_png
    from biome_plugin import BIOME_COLOURS, Biome
    from scipy.spatial import cKDTree

    lat, lon = lat_lon_deg(cells.points)
    centre = cells.points.mean(0)
    lon0 = float(np.degrees(np.arctan2(centre[0], centre[2])))
    rel = (lon - lon0 + 180) % 360 - 180
    pad = 1.0
    la0, la1 = float(lat.min()) - pad, float(lat.max()) + pad
    lo0, lo1 = float(rel.min()) - pad, float(rel.max()) + pad
    k = np.cos(np.radians(np.clip((la0 + la1) / 2, -80, 80)))
    w_deg, h_deg = (lo1 - lo0) * k, la1 - la0
    scale = max_side / max(w_deg, h_deg)
    W, H = max(int(w_deg * scale), 50), max(int(h_deg * scale), 50)
    gy, gx = np.mgrid[0:H, 0:W]
    plat = la1 - (gy + 0.5) / H * (la1 - la0)
    plon = np.radians(lon0 + lo0 + (gx + 0.5) / W * (lo1 - lo0))
    plat_r = np.radians(plat)
    pts = np.stack([np.cos(plat_r) * np.sin(plon), np.sin(plat_r), np.cos(plat_r) * np.cos(plon)], -1).reshape(-1, 3)

    spacing = np.sqrt(cells.area_km2)
    d, j = cKDTree(cells.points).query(pts, distance_upper_bound=_chord(0.8 * spacing), workers=-1)
    inside = np.isfinite(d)
    j = np.where(inside, j, 0)
    # outside the domain: land or sea from the regions plugin
    _, mj = cmap.mesh_tree.query(pts[~inside], workers=-1)
    out_sea = cmap.regions.is_sea[cmap.regions.mesh_owner[mj]]

    palette = np.zeros((len(Biome), 3), np.float32)
    for b, c in BIOME_COLOURS.items():
        palette[int(b)] = c
    shade = np.where(cells.has("mountains"), 0.72, np.where(cells.has("hills"), 0.88, 1.0)).astype(np.float32)
    rgb = palette[cells.biome[j]] * shade[j][:, None]
    rgb[cells.river_flow[j] > 0] = rgb[cells.river_flow[j] > 0] * 0.35 + np.array([40, 90, 200]) * 0.65

    def background(img):
        img[~inside] = np.where(out_sea[:, None], [205, 222, 236], [228, 225, 218])
        return img

    region = np.where(inside, cells.region[j], -1).reshape(H, W)
    border = np.zeros((H, W), bool)
    border[:, 1:] |= region[:, 1:] != region[:, :-1]
    border[1:, :] |= region[1:, :] != region[:-1, :]
    edge = np.zeros((H, W), bool)
    ins = inside.reshape(H, W)
    edge[:, 1:] |= ins[:, 1:] != ins[:, :-1]
    edge[1:, :] |= ins[1:, :] != ins[:-1, :]

    def finish(img):
        img = background(img).reshape(H, W, 3)
        img[border] = img[border] * 0.2 + np.array([40, 28, 20]) * 0.8
        img[edge] = (20, 15, 10)
        return img

    def to_px(la, lo):
        x = ((lo - lon0 - lo0 + 180) % 360 - 180) / (lo1 - lo0) * W
        y = (la1 - la) / (la1 - la0) * H
        return x, y

    img = finish(rgb.copy())
    _write_png(os.path.join(out, "geo.png"), encode_png(np.clip(img, 0, 255).astype(np.uint8)))
    for dep in res.deposits:
        x, y = to_px(dep["lat"], dep["lon"])
        x, y = int(x), int(y)
        col = _deposit_colour(by_id.get(dep["resource"], {}))
        img[max(y - 2, 0):min(y + 3, H), max(x - 2, 0):min(x + 3, W)] = (255, 255, 255)
        img[max(y - 1, 0):min(y + 2, H), max(x - 1, 0):min(x + 2, W)] = col
        if dep["hidden"]:       # hidden deposits: a white dot in the middle
            img[y:y + 1, x:x + 1] = (255, 255, 255)
    files = {"map": "map.png", "geo": "geo.png", "resources": {}}
    _write_png(os.path.join(out, "map.png"), encode_png(np.clip(img, 0, 255).astype(np.uint8)))

    grey = (palette[cells.biome[j]].mean(1, keepdims=True) * 0.25 + 175) * shade[j][:, None]
    lo_c, hi_c = np.array([246, 236, 160], np.float32), np.array([20, 110, 40], np.float32)
    for k_, rid in enumerate(res.ids):
        s = res.scores[:, k_]
        top = float(s.max())
        im = np.repeat(grey, 3, axis=1)
        if top > 0:
            v = (s / top)[j]
            on = v > 0
            im[on] = (lo_c + (hi_c - lo_c) * v[on, None]) * shade[j][on, None]
        name = f"res_{rid}.png"
        _write_png(os.path.join(out, name), encode_png(np.clip(finish(im), 0, 255).astype(np.uint8)))
        files["resources"][rid] = name

    # label position of each region: its cell nearest to the mean of its cells
    xy = {}
    for rid in np.unique(cells.region):
        sel = np.nonzero(cells.region == rid)[0]
        m = cells.points[sel].mean(0)
        best = sel[np.argmax(cells.points[sel] @ m)]
        x, y = to_px(lat[best], lon[best])
        xy[int(rid)] = [round(float(x) / W, 4), round(float(y) / H, 4)]
    files["region_xy"] = xy
    files["bounds"] = {"lat": [la0, la1], "lon_centre": lon0, "lon": [lo0, lo1], "width": W, "height": H}
    return files


def _write_png(path: str, data: bytes) -> None:
    with open(path + ".tmp", "wb") as f:
        f.write(data)
    os.replace(path + ".tmp", path)
