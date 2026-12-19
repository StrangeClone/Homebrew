"""Kingdom generator (see ../DESIGN.md). Stage 1 so far: what every map cell of a domain contains.

    from kingdomgen import CellMap, ResourcePass
    cells = CellMap(world_dir).sample(map_regions)        # terrain, climate, water, geology per cell
    result = ResourcePass(resources, cells).run()         # land and cultivated scores, deposits
"""
from .cells import CellMap, Cells, TERRAIN_CLASSES, TERRAIN_PARAMS
from .resources import ResourcePass, occurrence_score
from .domain import generate, load_domain

__all__ = ["CellMap", "Cells", "TERRAIN_CLASSES", "TERRAIN_PARAMS", "ResourcePass", "occurrence_score", "generate", "load_domain"]
