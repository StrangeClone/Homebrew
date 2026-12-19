# Fantasy Kingdoms: design

Status: **draft for review** (December 2026). Nothing is implemented yet; this folder holds the design,
the draft JSON Schemas (`schemas/`, all valid JSON Schema 2020-12, with every example validated against them)
and example data (`examples/`). The examples are illustrations, not Elerin canon.

A generator for the land, people, settlements, roads and economy of one **political entity** (kingdom,
empire, tribe, city state, confederation...). It works between the two other world tools:

```
mcp_servers/
├── fantasy_maps/        world scale: plates, heights, rivers, biomes, regions        (whole planet, ~24 km mesh)
├── fantasy_kingdoms/    kingdom scale: resources, people, settlements, roads, trade  (one nation's regions)  ← this folder
│   ├── DESIGN.md
│   ├── schemas/         draft schemas; they move to core/schemas once accepted
│   └── examples/        tech levels, resources, goods, a kingdom spec, a generated excerpt, an edits file
└── fantasy_cities/      city scale: site, wards, streets, lots, contents             (one settlement, metres)
```

`fantasy_maps` says what the land is. `fantasy_kingdoms` says who lives on it, where their towns are,
how they are linked and what they make and trade. `fantasy_cities` then draws each town. Like the city
generator, it only *reads* the world, the generator is a plain Python package (`kingdomgen/`), and a thin
FastMCP wrapper sits on top (ROADMAP principle 4).

The five steps are the ones Joe listed:

| Stage | What it decides |
|---|---|
| 1 `resources` | natural resources of every cell and region: farmland, pasture, forest, fishing, and point deposits (ores, salt, stone, gems...) |
| 2 tech + species | the tech level (primitive, ancient, medieval, industrial) and the species living there, with their habitats. These are inputs, so stage 2 resolves them rather than generating them |
| 3 `population` | carrying capacity and population of every cell, then every region; species mix |
| 4 `settlements`, `roads` | where the towns and cities are, how big, and the roads, rivers and sea lanes between them |
| 5 `economy` | what each settlement produces and consumes, what it imports and exports, local prices, income and wealth |

Then everything is saved, and can be edited in the data editor without losing the edits on regeneration (§6).

---

## 1. Goals and non-goals

**Goals**

1. **Plausible numbers.** Populations, town sizes, distances and prices come from simple, tunable
   models with historical anchors (densities, urban shares, rank-size rule, transport costs), so a
   medieval kingdom looks medieval and an industrial one does not.
2. **Cause and effect you can read.** A town is where it is because of a ford, a harbour or a silver
   lode; it is rich because it holds the only salt works; it is hungry because grain must cross a pass.
   The generator records these as short structural `facts` for the LLM.
3. **Data, not code.** Tech levels, resources and goods are JSON lists in `core/data` that settings add
   to, override or remove (so Elerin can add a magical resource without touching code).
4. **Consistent world.** Deposits come from the world seed only, so two neighbouring kingdoms generated
   separately agree on where the iron is.
5. **Deterministic, editable.** Same world + spec + seed = same kingdom. Hand edits and LLM annotations
   are stored apart and re-applied after every regeneration; regenerating from a stage only recomputes
   that stage and the later ones.
6. **Small tool results.** The engine produces structure and numbers; the LLM names and describes them
   lazily. Play tools stay under the 500-token budget.

**Non-goals (for now)**

- Drawing borders. The territory is the nation's `map_regions`, chosen on the globe in the editor.
  Generating borders between several polities is a later step (§10, question 6).
- Simulating history year by year. A kingdom is a snapshot of one era; older eras can be generated as
  separate snapshots whose settlements become ruins (§7).
- Villages as individual map points. They stay counts per cell until play needs one (§2).

---

## 2. Scale: what is placed and what is counted

The world has about **1,000,000 mesh points** (the Fibonacci mesh of `RegionManager`, about 24 km apart,
so one **cell** ≈ 570 km²). With the default 5,000 region seeds and 70 % sea, a land region averages
about **115,000 km²** (planet radius 6,750 km): a medieval kingdom is 2 to 10 regions, i.e. 400 to 2,000 cells.

| Thing | Resolution | Why |
|---|---|---|
| Land resources, capacity, population, species mix | per cell (arrays in `cells.npz`), summed per region | fine enough for terrain, cheap enough for a continent |
| Deposits | points, at most one per resource per cell | a mine is a place you can visit |
| Settlements of `town_min` people or more | points, at most one per cell, position refined inside the cell | medieval England had roughly one town of 1,000+ per 1,400 km²: about one per 2–3 cells |
| Villages and hamlets | a count per cell and per settlement's hinterland | hundreds per region; placed lazily at finer scale only when play goes there |
| Roads | polylines over the mesh graph | same graph and Dijkstra machinery as region borders |

---

## 3. Data model

New data, all following the existing layering (`core/data` for everything, `settings/<s>/data` to add,
override or remove by id):

| Kind | File | What it is | Schema |
|---|---|---|---|
| **Tech level** | `<layer>/tech_levels.json` | densities per land use, urban share, town sizes, rank-size exponent, site weights, transport speeds and costs | [`tech_level`](schemas/tech_level.schema.json) |
| **Resource** | `<layer>/resources.json` | `land` resources (farmland, grazing, woodland, fishing...) and `deposit`s (iron, salt, silver...): where they occur and what goods they yield | [`resource`](schemas/resource.schema.json) |
| **Good** | `<layer>/goods.json` | anything traded: base price, unit, weight, recipe (for crafted goods), demand per person | [`good`](schemas/good.schema.json) |
| **Kingdom spec** | `<layer>/kingdoms/<nation id>.json` | the authoring input: nation, tech level, species and shares, development, capital and fixed settlements, deposit edits, trade partners, seed | [`kingdom`](schemas/kingdom.schema.json) |
| **Kingdom edits** | `<layer>/kingdom_edits/<nation id>.json` | every hand edit and LLM annotation of the generated kingdom | [`kingdom_overrides`](schemas/kingdom_overrides.schema.json) |

Shared definitions (biomes, stages, ranks, site features, richness, wealth, habitat, occurrence) are in
[`kingdomgen_common.schema.json`](schemas/kingdomgen_common.schema.json). Rank and site vocabulary match
the city generator, so a settlement can become a city spec without translation.

Generated output is not setting data: it lives with the world, under
`settings/<setting>/world/kingdoms/<nation id>/` ([`kingdom_state`](schemas/kingdom_state.schema.json), §6).
**Rule:** everything a person or the LLM wrote is in `data/`; everything in `world/kingdoms/` can be
deleted and rebuilt.

How it hooks into what exists:

- The **nation** entry (`nation.schema.json`) gives the territory (`map_regions`), and keeps the prose.
  After generation its `population`, `capital` and `economy` text can be filled from the result.
- **Species** need a habitat. Until `species.schema.json` gets an optional `habitat` field (§10), the
  kingdom spec carries one per species.
- **Region** entries (lore regions) can be linked to map regions with an optional `map_regions` field, so
  the result is reported per lore region too.
- **Places**: a settlement can point to a place entry (`place`), and a fixed settlement in the spec is a
  place. Places need an optional `position` (`{lat, lon}`); the city design asks for the same field.
- **Eras**: a spec can name its `era`.

Examples: [4 tech levels](examples/tech_levels.json), [17 resources](examples/resources.json) (including
an illustrative magical one), [25 goods](examples/goods.json), the kingdom spec
[`vaskar`](examples/kingdoms/vaskar.json), an excerpt of its [generated state](examples/generated/vaskar/kingdom.json)
and its [edits](examples/kingdom_edits/vaskar.json).

---

## 4. The pipeline

```
 world map ──► 0 Sample ──► 1 Resources ──► 2 Tech + species ──► 3 Population
                                                                     │
        economy ◄── 5 Trade + wealth ◄── 4b Roads ◄── 4a Settlements ◄┘
```

Every stage takes a seeded `numpy.random.Generator` derived from `hash(world_seed, nation_id, stage)`
(deposits: `hash(world_seed, cell, resource)`), so changing one stage does not reshuffle the others, and
records a hash of its inputs, so the editor knows which stages are out of date.

### 4.0 Sampling the world

For every mesh cell of the territory (plus a margin of one day's travel, for catchments and border
roads), read from `fantasy_maps`:

- **height** and **slope** (`point_height`, neighbours on the mesh), **local relief** (height range
  within 25 km);
- **biome** (`BiomePlugin` classifier on the cell), **temperature and precipitation indices**;
- **water**: river order and flow direction (nearest edges of `hydrography.river_graph`), lake, coast
  (a sea neighbour), shelf sea (shallow sea neighbour);
- **map region** (`RegionManager.mesh_owner`);
- **terrain classes**, used by resource occurrence:

| Class | Rule (first version, tunable) |
|---|---|
| `mountains` / `hills` / `plains` | relief above 600 m / 200–600 m / below 200 m |
| `floodplain` | river cell with slope below 2° |
| `river`, `lake`, `coast`, `shelf_sea` | from the hydrography and the heights |
| `convergent_boundary` / `divergent_boundary` | within 300 km of a `MountainRange` with positive / negative height (`world.geological_features`) |
| `volcanic_belt` | the convergent cells with the highest relief (top quarter) |
| `old_shield` | more than 1,500 km from any plate boundary, relief below 400 m |
| `sedimentary_basin` | lowland (below 500 m) more than 500 km from boundaries, or wetland |
| `arid_basin` | desert biome and a local height minimum (endorheic) |

This uses only public methods of `WorldManager`, `HydrographyManager`, `BiomePlugin` and `RegionManager`;
no change to `fantasy_maps` is needed.

### 4.1 Stage 1: natural resources

**Land resources** (`kind: land`) give every cell a value per land use:

```
occ_r(c) = biome_weight_r(biome(c)) × (terrain_weight_r if c has a listed terrain else 1) × slope_ok_r(c) × elevation_ok_r(c)
```

**Cultivated resources** (`kind: cultivated`): domesticated crops and livestock (wheat, rice, olives,
sheep, cattle, horses). They do not appear at random: they share the farmed and grazed land of every cell.
Each has growing conditions in its `occurrence` (biomes, terrain, slope, and two climate trapezoids,
`temperature_c` and `rainfall`, each `[min, best from, best to, max]`), plus `staple`, `max_share`,
`priority` and `known_by` (the cultures that farm it). The land resources above say *how much* of a cell
is farmland or pasture; the cultivated ones say *what is grown on it*. Per cell and land use:

```
suit_i(c) = occurrence score of species i (0 if its culture does not know it or the tech is too low)
1. staples first: share_i ∝ priority_i × suit_i², until the land feeds the cell's people
2. the rest of the land: every species, share_i ∝ priority_i × suit_i², each capped at max_share_i
output_i(c) = land area × share_i × suit_i × yields_i
```

Squaring the suitability makes each species dominate where it grows best (wheat on temperate plains,
sheep on the hills) while mixed farming stays possible. Shares are computed in stage 3, once the
population is known, and they drive the economy's production in stage 5. Dye plants or horse studs
with a low `max_share` stay a specialty of the regions that suit them, which is where the economic or
military advantage (`effects`) comes from.

**Deposits** (`kind: deposit`) are drawn once per cell and resource, with a generator seeded by
`(world_seed, cell, resource)` only:

```
λ = frequency_r / 10,000 km² × area(c) × occ_r(c)
present  ~ Bernoulli(1 − e^(−λ))
richness ~ poor 40 % · average 35 % · rich 20 % · exceptional 5 %   (shifted up where occ is high)
hidden   ~ Bernoulli(hidden_chance_r)
position = a point inside the cell (same generator)
```

So metals cluster on old mountain belts and plate boundaries, salt on coasts and dry basins, coal in
sedimentary lowlands, gold also as placers in rivers below the mountains. Hidden deposits are for the GM:
unworked, absent from the player view, ready to be "discovered" in play.

The spec can add deposits by hand (`deposits: [{resource, position | map_region, richness}]`) or forbid a
resource in the territory (`forbid: true`).

Output: per-cell land values (arrays) and a list of deposits with stable ids `d<cell>_<resource>`.

### 4.2 Stage 2: tech level and species

Both are **inputs** from the spec; this stage resolves and checks them.

- **Tech level** (`tech_levels.json`): people per km² of each land use, how much forest can be cleared,
  irrigation, urban share, town and city thresholds, rank-size exponent, settlement site weights, and
  transport (speeds for travel times, costs per ton-km for trade). The four examples are calibrated on
  rough historical figures:

| | farming density | urban share | town placed from | land / river / sea cost per t·km | road speed |
|---|---|---|---|---|---|
| primitive | 4 /km² (foraging 0.3) | 3 % | 300 | 0.15 / 0.05 / 0.04 (coastal only) | 20 km/day |
| ancient | 30 | 8 % | 1,000 | 0.12 / 0.03 / 0.006 (coastal only) | 30 |
| medieval | 40 | 10 % | 1,000 | 0.10 / 0.025 / 0.008 | 30 |
| industrial | 120 | 35 % | 5,000 | 0.08 / 0.015 / 0.004, rail 0.01 | 50, rail 500 |

  Resources and recipes with a higher `requires_tech` are ignored (coal is not worked by a primitive
  kingdom, but stays on the map for a later era).

- **Species**: a list of `{species, share, habitat, urban, tech_level}`. The habitat gives a
  suitability `hab_s(c)` from biome weights, a comfortable altitude band (linear falloff over 1,000 m
  outside it) and a near-water bonus. Two flags change the land itself: `subterranean` species farm
  mountains and hills (fungus halls, tunnels) and mine with fewer workers; `aquatic` species get
  fishing at farming density. A species can live at a different tech level from the kingdom (a forager
  minority inside a medieval realm).

### 4.3 Stage 3: population

**Carrying capacity**, per cell and species:

```
d_s(c)   = best land use + a quarter of the others + fishing
         = max_u D[u]·L_u(c)  +  0.25·Σ_(other u) D[u]·L_u(c)  +  D[fish]·L_fish(c)
L_u(c)   = Σ over land resources r with land_use u of occ_r(c)
           × forest_clearing (arable on forest biomes) × irrigation (arable on dry floodplains and oases)
cap_s(c) = area(c) × d_s(c) × hab_s(c)  +  workers of the worked deposits in c
cap(c)   = max_s cap_s(c)
```

where `D[u]` are the tech level's densities. "Best use plus a quarter of the others" stands for
mixed farming without solving a land-allocation problem per cell.

**Settlement of the land**:

```
P(c) = cap(c) × saturation_tech × development × (1 − core_periphery × min(1, dist(c, core) / dist_max)) × noise(c)
```

- `development` (spec, 0.2 frontier … 0.9 old crowded realm) and `core_periphery` (how much emptier
  the borderlands are) shape the map; the core is the fixed capital, or else the capacity-weighted
  centre of the territory.
- `noise` is a spatially smoothed log-normal field (σ ≈ 0.2), so neighbouring cells are alike but the
  map is not a pure function of biome.

**Species mix** per cell: `m_s(c) ∝ share_s × cap_s(c)²` (each species gathers where it does best).
The kingdom-wide shares are then compared with the spec's and the `share_s` weights adjusted in 2–3
fixed-point iterations, so a spec asking for 20 % Taaz gets about 20 % Taaz, living in the mountains.

Output: per-cell capacity, population and species shares (`cells.npz`), and per region: area, biome and
land-use shares, capacity, population, species.

### 4.4 Stage 4a: settlements

**How many, and how big.** Urban population `U = Σ P × urban_share × Σ_s m_s·urban_s`. Sizes follow the
rank-size rule `P_k = P_1 / k^q` (q from the tech level, 1 = Zipf), with the capital at `primacy × P_1`
(1 = rule, 2–3 for a dominant imperial capital, below 1 for a confederation of equals). The smallest
placed settlement is `town_min`, which fixes the count `N` and `P_1`:

```
P_N = town_min   and   P_1 × (primacy + Σ_(k=2..N) k^(−q)) = U
```

Settlements of `city_min` or more are cities. The capital is capped at `max_settlement`. Fixed
settlements from the spec take their slots (and their populations) first.

**Where.** Every land cell gets a site score, `Σ w_t × term_t(c)`, with the weights from the tech level
(overridable in the spec) and every term normalised to 0..1:

| Term | Meaning |
|---|---|
| `catchment` | people within one day's travel not already served by another settlement |
| `river`, `confluence`, `ford` | river order at the cell; two rivers meeting; a small river on flat ground where routes cross |
| `coast`, `harbour` | sea next to the cell; a sheltered bay (30–60 % sea within 50 km) |
| `resource` | value of workable deposits within one day |
| `defensible` | local height above the surrounding ring |
| `flat` | 1 − slope / 15° |
| `crossroads` | how many trunk roads pass through (second pass only) |
| `centrality` | closeness to the middle of the territory (capital only) |
| `species` | best habitat suitability |

Placement is greedy, in this order:

1. **Fixed settlements** from the spec (exact position, or best site of the right kind inside the given
   region), then the **capital** (score × centrality, unless fixed).
2. **Pass A, cities**: highest score first. Each placed settlement of size P lowers the scores around it
   within `r(P) = r_0 × √(P / town_min)` (r_0 = half a day's travel), which spaces towns out the way
   central-place theory expects.
3. **Trunk roads** between capital and cities (4b, first pass).
4. **Pass B, towns**: same, now with `crossroads` active and catchments reduced by the cities'.

Sizes: the k-th placed settlement gets the k-th rank-size target, then is nudged towards what its own
catchment supports (`P = target^0.7 × local^0.3`) and everything is renormalised to U. The townspeople
are taken from the rural population of their catchment, so totals hold. Villages per cell =
rural population / typical village size (smaller and more scattered in pastoral and forest land).

**Exact position.** Inside its cell, a settlement's site is refined at about 500 m with
`WorldManager.height_map`, looking for the feature it was chosen for (the river bank by the ford, the hill
over the confluence, the inner shore of the bay). This is the same code as the city generator's site
analysis (city design §3.1) and should be shared.

**Roles** (from the site and the neighbourhood): `capital`, `port`, `mining`, `fortress` (a pass or a
border on defensible ground), `market`, `crossroads` (three or more roads, after 4b), `frontier` (near
the border), `holy_city` (fixed in the spec, or a setting hook). **Hierarchy**: each settlement's
`parent` is the nearest (by travel time) settlement of higher rank, which gives the GM "the market town
looks to the city, the city to the capital".

### 4.5 Stage 4b: roads, rivers and sea lanes

Roads are least-cost paths over the mesh graph (each cell linked to its 6 neighbours), the same
multi-source Dijkstra machinery `RegionManager` uses for borders:

```
cost(edge) = length × (1 + k·slope²) × biome_factor × altitude_factor + crossing
```

with `biome_factor` such as forest 1.5, wetland 3, desert 1.5, alpine 4, and `crossing` a bridge (if the
tech level has `bridges`), a ford (small rivers only) or a ferry (large rivers, expensive). Saddles above
1,500 m on a route are recorded as `pass`.

1. **Candidate links**: a Delaunay triangulation of the settlements on the sphere (natural neighbours),
   plus a link from each border settlement towards each trade partner.
2. **Importance** of a link: `P_a × P_b / cost²` (gravity).
3. **Greedy spanner**: links are taken in order of importance; a link is built only if the road network
   built so far does not already join its two ends within 1.3 × its own cost. This gives a sparse,
   realistic network, not a complete graph.
4. **Road reuse**: every built road lowers the cost of its mesh edges (× 0.5), so later roads join it and
   trunk roads form, as in the city generator's main roads.
5. **Waterways**: navigable rivers (river order ≥ the tech level's `min_river_order`) link the
   settlements on them, with downstream and upstream speeds. **Sea lanes** link ports by the shortest
   sea path (hugging the coast when the tech level is `coastal_only`).
6. **Industrial** kingdoms also get **railways** between cities and coal or iron towns where the gravity
   is highest.
7. **Border crossings**: where a road leaves for a partner nation. If that nation has a generated
   kingdom, the road continues to its nearest settlement; otherwise it ends at a crossing point.

Tiers (`main`, `secondary`, `track`) are first set by the ranks they join, then updated from the
yearly flow of goods once the economy step has run (stage 5 only relabels them; it does not move them).
Each road stores length, travel days (terrain-adjusted), crossings and a simplified polyline.

### 4.6 Stage 5: economy

**a. Hinterlands.** A multi-source Dijkstra by travel cost from every settlement assigns each cell to its
nearest market. A settlement's hinterland is its cells; their rural people, land resources and deposits
supply it.

**b. Production.** Land resources yield goods per km² (scaled by the tech level's density for that land
use), deposits yield goods per 1,000 workers × richness (poor 0.5, average 1, rich 2, exceptional 4).
Crafted goods (`recipe`) can be made in settlements of at least `min_rank`, up to a craft capacity
proportional to their population.

**c. Demand.** People need goods `per_capita` (scaled by the tech level's `demand_scale`): staples, salt,
fuel, cloth, tools, building stone in towns. `elite` goods (wine, spices, gems) grow with income. The
army (`population × militarization`) needs arms.

**d. Trade as one linear program.** For each good, on the graph of settlements, roads, waterways, sea
lanes and border or port nodes:

```
minimise   Σ transport cost (cost per t·km of the mode × weight × km × flow)
         + Σ labour cost of crafting
         + Σ imports × base price × (1 + import_markup)
         − Σ exports × base price × (1 − export_discount)
         + Σ shortages × penalty
such that, for every settlement and good:
         local output + crafted − recipe inputs + inflow − outflow + imports − exports + shortage = demand
         crafting ≤ craft capacity;  perishable goods travel at most perishable_km by land
```

With about 100 settlements, 300 links and 25 goods this is about 15,000 variables, which
`scipy.optimize.linprog` (HiGHS) solves in well under a second. No new dependency.

The **dual values** of the balance constraints are the **local prices** of every good in every settlement:
grain is cheap in the breadbasket and dear in the mining town over the pass. These prices can feed the
roadmap's *Inventory & Economy* server (shop prices) directly. A good nobody can supply or import is a
**shortage**: it lowers wealth and becomes a fact and a warning ("famine risk in hard winters").

**e. Income and wealth.** Per settlement, at local prices:

| Source | What |
|---|---|
| land | value of the hinterland's farm, pasture, forest and fishing output (landlords and markets in town) |
| mining | value of the deposits it serves |
| crafts | value added (output − inputs) |
| trade | `toll` × value of the goods passing through it (markets, tolls, inns, ports) |
| administration | the capital (and regional centres) keep a tax share of the kingdom's output |

`income_per_capita` compared with the tech level's `income_baseline` gives `wealth`: destitute, poor,
modest, prosperous, rich. Kingdom totals: output, trade balance, top exports and imports, army size
(capped by arms and income).

**f. Facts for the LLM.** Simple rules turn the numbers into short, structural statements (never prose):
*only source of X in the kingdom*, *depends on imported X*, *toll town on the main road*, *rival ports
sharing a hinterland*, *boom town (silver)*, *cannot feed itself*. They are hooks: the LLM writes the
story, the engine guarantees it is consistent with the map.

---

## 5. Worked example

[`vaskar`](examples/kingdoms/vaskar.json) is an illustrative medieval kingdom over two map regions
(about 214,000 km²): a river plain (region 1201, where the city generator's example Saar Kesh lies) and
a mountain region (1222). The spec asks for 80 % Kasun and 20 % Taaz (a placeholder species id),
development 0.65, a dominant capital (`primacy` 1.5), fixes Saar Kesh as an 18,000-people city, plants a
hidden starglass deposit in the mountains, and forbids coal.

What the generator would produce ([excerpt](examples/generated/vaskar/kingdom.json)):

1. **Resources**: farmland and grazing on the plain, woodland and pasture in the mountains, rich salt works
   on the plain, a silver lode in the mountains, the hidden starglass.
2. **Population**: about 2.85 million (13 per km²): the plain at 63 % of its capacity, the mountains
   at 56 % (further from the core). The Taaz end up as 58 % of the mountain people and 3 % of the plain's.
3. **Settlements**: urban population 296,000 → with `town_min` 1,000 and `primacy` 1.5, about 58
   settlements: a capital of about 87,000 at a confluence on the plain, 4 cities (Saar Kesh third),
   53 towns, including a Taaz silver town in a mountain valley.
4. **Roads**: a gravel main road and the river between the capital and Saar Kesh (5.6 days on foot, 4.1
   by barge downstream), a track over a pass to the silver town (14.5 days), a crossing to the neighbour.
5. **Economy**: the plain exports grain and cloth; Saar Kesh is *prosperous* (the only salt works, and
   every road from the mountains crosses its ford); the silver town is *poor* and short of grain;
   the kingdom imports iron, wine and spices and exports wool, silver and salt.

---

## 6. Saving and editing

### 6.1 Files

```
<layer>/kingdoms/<nation id>.json          the spec (authoring input)                        ← data, edited in the editor
<layer>/kingdom_edits/<nation id>.json     every hand edit and LLM annotation                ← data, written by the editor and MCP

settings/<setting>/world/kingdoms/<nation id>/                                               ← generated, can be rebuilt
├── kingdom.json    regions, deposits, settlements (with economy and facts), roads, border crossings,
│                   totals, warnings, seeds, code version and the input hash of every stage; edits applied
├── cells.npz       per-cell arrays: land values, capacity, population, species shares, hinterland owner
└── map.png         renders for the GM (and a player version without hidden deposits)
```

### 6.2 Edits survive regeneration

An edit is an entry `{target, op, fields, anchor}` in the edits file:

- `set` changes fields (rename a town, change its population, make a deposit richer, retier a road);
- `lock` also pins the item's position and size: on regeneration it becomes an **anchor**, placed first,
  like a fixed settlement in the spec;
- `delete` removes a generated item; `add` adds one (a town, a deposit, a road the generator did not make).

After each stage, the generator applies the edits that target that stage's items, then runs the later
stages on the edited result. So editing a deposit's richness recomputes population, settlements, roads
and economy around it, while locked settlements stay where they are.

Ids are stable while spec and seed do not change (`s<cell>` for settlements, `d<cell>_<resource>` for
deposits, `r_<a>_<b>` for roads). If they do change, edits are re-attached by their `anchor` position to
the nearest item of the same kind, and the ones that cannot be re-attached are reported, as in the city
design.

### 6.3 Stages and staleness

Each stage stores the hash of everything it read (spec fields, data files, edits for it, the previous
stage's hash). The editor compares hashes and shows which stages are **out of date**, and offers
**Regenerate from…** that stage. Editing a road only makes `economy` stale; editing the tech level makes
everything stale.

### 6.4 In the data editor

- **Specs** get a form for free once `kingdom.schema.json` is in `core/schemas` (a new *Kingdoms* category
  under *World*, next to Nations). The nation's Read view links to its kingdom.
- **Kingdom view**: the globe (already in the editor) with new layers drawn the same way as `regions.png`:
  population density, deposits (icons), settlements (dots sized by population), roads by tier and mode,
  hinterlands. Tables of regions, settlements and the economy beside it.
- **Editing on the map**: click a settlement, deposit or road to open a small form (name, rank,
  population, roles, richness, hidden, tier, locked); drag a settlement to move it; *Add town* and
  *Add deposit* on a cell. Every change is written as an edit entry, never into `kingdom.json`.
- **Generate / Regenerate from…** runs `kingdomgen` in the editor's Python (it already needs numpy and
  scipy for the globe), shows progress and the warnings.
- **Make a place entry**: turns a settlement into a `place` (kind from rank, region, population text,
  position) and links it, so the rest of the system (city generator, lookups, lore) sees it.

The editor already writes only `.json` inside `core/data` and `settings/*/data`; since edits live in
`data/`, it needs no new write permission. It needs to *read* `world/kingdoms/`.

---

## 7. Integration

- **City generator.** Each settlement can produce a **city spec** stub: `place`, `position`, `rank`,
  `population`, `site_preference` (from `site`), the entry-road bearings (from the roads, which decide the
  gates), the urban style from the main species, `capital` landmarks for the capital, and ward-mix hints
  from the economy (a mining town gets an industry ward, a port gets docks, a salt town a warehouse
  district). The two generators can be developed in parallel because this hand-off is only data.
- **History.** Two specs for the same nation in two eras (or two nations over the same regions) give two
  snapshots: the older one's settlements that the newer one does not reuse become `ruin` places, with the
  older tech level and species. That fits Elerin's cycles of rise and collapse, and the city generator's
  historical layers.
- **Calendar.** `travel` (below) returns days, which the GM passes to the calendar's `increase_time`.
- **Rules engine.** Local prices and shortages can drive shop prices and availability once the Inventory
  & Economy server exists; the army estimate and wealth inform encounters and NPC templates.
- **LLM.** Names, descriptions, rulers, factions and secrets are left empty; the LLM writes them when
  play reaches them and stores them with `annotate` (an edit with `by: "llm"`).

---

## 8. MCP tools (draft)

Few, coarse tools, as in the roadmap, with the `play` / `author` profiles.

**author**
- `generate_kingdom(nation, from_stage?, seed?)` → summary: population, settlements by rank, top exports
  and imports, warnings.
- `preview_kingdom(nation, layer?, player_view?)` → path to a rendered PNG.
- `edit_kingdom(nation, target, op, fields?)` → stores an edit, recomputes the stale stages, returns what changed.

**play** (each result under 500 tokens)
- `kingdom_overview(nation)` → regions with population and character in one line each, capital, main
  cities, main roads, exports and imports, wealth, army.
- `settlement_info(id or place)` → rank, population, species, roles, wealth, known for, key local prices,
  imports and exports, roads out with days, facts.
- `travel(from, to, mode?)` → route, km, days by land, river or sea, crossings (passes, fords, ferries).
- `market_price(settlement, good)` → local price and whether it is in short supply.
- `annotate(nation, target, fields)` → the LLM stores the names and descriptions it invents.

---

## 9. Implementation plan (once the design is agreed)

1. Schemas in `core/schemas`; tech levels, resources and goods in `core/data` (from the examples), with
   setting overrides. Tests: schema validation and cross-references (every yield and recipe input is a
   good, every `requires_tech` a tech level).
2. `kingdomgen` package, stages 0–3 on a **synthetic** mesh (a small grid with hand-made heights, biomes
   and a river), so tests need no world. Seeded snapshot tests: totals within tolerance, species shares
   matching the spec, deposits identical across two overlapping kingdoms.
3. Stage 4 (settlements, roads) and a render script (matplotlib, like `map_test.py`) to eyeball the
   result.
4. Stage 5 (the trade LP and wealth), with tests on a 3-settlement toy economy whose prices can be
   checked by hand.
5. On the real world (`fantasy_maps`), edits and staleness, then the MCP wrapper with the token budget
   test, then the editor's kingdom view.

Dependencies: `numpy`, `scipy` (Dijkstra, Delaunay, `linprog`/HiGHS) and `networkx`, all already used.

---

## 10. Open questions for Joe

1. **Granularity.** Placed settlements down to `town_min` (1,000 people for medieval), villages as counts.
   Enough, or do you want villages placed too (much bigger files and maps)?
2. **Where edits live.** This design keeps edits in `data/kingdom_edits/` (so `world/` is pure cache and the
   editor needs no new permission). The city design put its overrides in `world/cities/.../overrides.json`;
   should the city design follow the same rule?
3. **Species habitat.** Add an optional `habitat` to `species.schema.json` (biomes, altitude band,
   near water, subterranean, aquatic), so specs do not have to repeat it?
4. **Magic.** Elerin is high-magic. Is a magical resource (like the example *starglass*) enough, or do you
   want a `magic_level` that changes the economy (magical farming, teleport trade, mages as a craft)?
5. **One tech level per kingdom**, with per-species exceptions, or per region (a modern core and a primitive
   hinterland)?
6. **Several polities at once.** Next step after this: generate a continent of neighbouring kingdoms in one
   run (shared roads, trade between them), and later propose their borders from population and terrain.
7. **Currency.** Prices are in an abstract base coin. Should it be tied to the item prices of the rules
   (gold or silver pieces) so shop prices and kingdom prices match?
