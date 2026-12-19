# fantasy_kingdoms: the kingdom generator

Generates the political territories ("domains": kingdoms, empires, republics...) of a setting's world in
five stages: resources, tech level and species, population, settlements and roads, economy. The full plan
is in [DESIGN.md](DESIGN.md) (it says "kingdom" where the data now says "domain": a nation of kind
`domain`, whose government field says what kind of state it is).

**Done so far: stage 1**, what every map cell of a domain contains.

| File | |
| --- | --- |
| `kingdomgen/cells.py` | `CellMap(world_dir).sample(map_regions)` → `Cells`: per cell height, relief, slope, temperature (°C), rainfall index, biome, river flow, distances to plate boundaries, and terrain classes (bit mask over `TERRAIN_CLASSES`). Thresholds in `TERRAIN_PARAMS`. |
| `kingdomgen/resources.py` | `occurrence_score(resource, cells)` and `ResourcePass(resources, cells).run()`: a score per cell for land and cultivated resources, deposit sites for deposits |
| `kingdomgen/domain.py` | `generate(request)` runs both and saves the result; `load_domain(dir)` reads it back |
| `generate_domain.py` | command line, used by the data editor's **Generate regions & resources** button |
| `tests/` | `python -m pytest Homebrew/mcp_servers/fantasy_kingdoms/tests` |

Needs numpy and scipy (and the world modules of `../fantasy_maps`).

## Cells

A cell is a point of the regions plugin's Fibonacci mesh (`RegionManager.mesh_owner`): one million points
on the sphere, about 573 km² and 25 km across each. A domain of 8 map regions is about 1,500 cells and
takes about 2 seconds.

| Class | Rule (first version, see `TERRAIN_PARAMS`) |
| --- | --- |
| `mountains` / `hills` / `plains` | exactly one per land cell: relief (height range over the cell and its neighbours up to 2 rings, ~50 km) ≥ 600 m or height ≥ 2,500 m / ≥ 200 m / the rest |
| `river` | a river of the hydrography plugin passes within 14 km of the cell centre |
| `floodplain` | river cell, not mountains, with less than 150 m relief over itself and its 6 neighbours |
| `lake` | within 18 km of a lake point of the river network |
| `coast` / `shelf_sea` | a sea neighbour / and most of the sea within 2 rings is shallower than 200 m |
| `convergent_boundary` / `divergent_boundary` | within 300 km of a mountain range (or subduction mountains) / of a rift |
| `volcanic_belt` | within 250 km of the mountains of a subduction zone |
| `old_shield` | more than 900 km from every boundary, relief below 400 m |
| `sedimentary_basin` | below 500 m and more than 500 km from every boundary, or wetland |
| `arid_basin` | hot or cold desert, not mountains, within 40 m of the lowest cell 3 rings around |

Slope is an estimate (atan(relief / 3 km)): a cell is much larger than a hillside. Temperature,
rainfall and biome come from `biome_plugin` itself, with the world's moisture field, so they match the
biome map of the globe.

## Resources

`score = biome weight × the weight of every terrain class the cell has × temperature factor × rainfall
factor`, or 0 where a hard limit fails. With no `biomes` list, every land biome counts as 1. A cultivated
resource with `irrigation` gets rainfall factor 1 on a dry river, floodplain or lake cell (flagged in
`irrigated`; stage 2 will require the tech for it). Deposits: chance `1 − e^(−frequency × 573/10,000 ×
score)` per cell, drawn from a hash of (world seed, cell, resource id), so changing one resource never
moves the others; richness leans towards rich where the score is above the resource's usual one.
`requires_tech` and `known_by` are not applied yet (stage 2).

## Saved files

`settings/<S>/world/domains/<domain id>/`: `cells.npz` (all the `Cells` arrays plus `scores`, `irrigated`,
`resource_ids`, `resource_kinds`), `deposits.json`, `summary.json` (totals and one row per map region,
shown by the editor), `geo.png` (biomes, relief, rivers, borders), `map.png` (the same with the deposits) and `res_<id>.png`, and `request.json` (the inputs, written by the editor).
