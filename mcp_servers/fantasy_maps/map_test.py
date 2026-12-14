import numpy as np

from map_generator import WorldManager
from biome_plugin import BiomePlugin
from region_manager import RegionManager

manager = WorldManager()

manager.load('mcp_servers/fantasy_maps/basic')
if manager.get_plugin('regions') is None:      # regions are cached in the world folder once built
    manager.add_plugin(RegionManager(manager, verbose=True))

height = 400
width = height * 2
# points, heights = manager.world_map(height, 3)
points, heights, features = manager.height_map(WorldManager.coordinates_to_point(np.array([0, -3 * np.pi / 8])), 4000, d=10, lod=2)
hydrography = features['hydrography']
regions_boundary = features['regions'] > 0

# clip heights to a fixed metre-like scale for colour lookup
M_SCALE =  5000.0
m_scale = -6000.0
heights_m = np.clip(heights, a_min=m_scale, a_max=M_SCALE)

# Colour stops: (altitude_threshold, RGB)
# Ocean: dark deep blue → light coastal blue
# Land:  coastal green → plain green → hills yellow → mountain grey → peak white
STOPS = [
    (-6000, np.array([  0,  10,  40])),
    (-4000, np.array([  0,  20,  80])),
    (-2000, np.array([  0,  50, 120])),
    ( -500, np.array([  0,  80, 160])),
    (    0, np.array([ 90, 170, 230])),  # sea level
    (    1, np.array([ 50, 120,  50])),  # coastal plain
    (  400, np.array([ 80, 160,  80])),  # plain
    ( 1000, np.array([190, 185, 100])),  # hills
    ( 2000, np.array([140, 100,  60])),  # mountains
    ( 3000, np.array([240, 240, 240])),  # peaks
    ( 5000, np.array([255, 255, 255])),  # high peaks
]

def apply_colour_stops(heights_m, stops):
    img = np.zeros((*heights_m.shape, 3), dtype=np.float32)
    for i in range(len(stops) - 1):
        lo_alt, lo_col = stops[i]
        hi_alt, hi_col = stops[i + 1]
        mask = (heights_m >= lo_alt) & (heights_m < hi_alt)
        t = (heights_m[mask] - lo_alt) / (hi_alt - lo_alt)  # [0, 1]
        img[mask] = lo_col + t[:, None] * (hi_col - lo_col)
    # handle anything at or above the last stop
    img[heights_m >= stops[-1][0]] = stops[-1][1]

    img[np.logical_or(hydrography == 1, hydrography == 2)] = np.array([64, 164, 223], dtype=np.uint8)
    img[regions_boundary] = np.array([0,0,0], dtype=np.uint8)

    return np.clip(img, 0, 255).astype(np.uint8)

img_array = apply_colour_stops(heights_m, STOPS)

# --- Draw rivers ---
# river_graph = hydro.river_graph

# points has shape (H_px, W_px, 3); we need to map 3D positions to pixel coords.
# For each river edge, find the pixel closest to each node using dot product.

# RIVER_COLOR = np.array([64, 164, 223], dtype=np.uint8)  # blue

# def point_to_pixel(p3d):
#     """Return (row, col) pixel index for a 3D unit-sphere point."""
#     dots = points @ p3d
#     idx = np.argmax(dots)
#     row = idx // height
#     col = idx % height
#     return row, col

# def draw_line(img_arr, r0, c0, r1, c1, color):
#     """Bresenham-style line draw on img_arr (shape H, W, 3)."""
#     dr = abs(r1 - r0); dc = abs(c1 - c0)
#     sr = 1 if r0 < r1 else -1
#     sc = 1 if c0 < c1 else -1
#     err = dr - dc
#     r, c = r0, c0
#     max_steps = dr + dc + 1
#     for _ in range(max_steps):
#         if 0 <= r < img_arr.shape[0] and 0 <= c < img_arr.shape[1]:
#             img_arr[r, c] = color
#         if r == r1 and c == c1:
#             break
#         e2 = 2 * err
#         if e2 > -dc:
#             err -= dc; r += sr
#         if e2 < dr:
#             err += dr; c += sc

# for u, v in river_graph.edges():
#     pos_u = river_graph.nodes[u]['pos']
#     pos_v = river_graph.nodes[v]['pos']
#     r0, c0 = point_to_pixel(pos_u)
#     r1, c1 = point_to_pixel(pos_v)
#     # If the longitudinal gap is more than half the image width, the edge crosses
#     # the antimeridian boundary. Draw two wrapped segments instead of one diagonal.
#     # Longitude maps to the row axis (first index, range 0..width).
#     dr = r1 - r0
#     if abs(dr) > width // 2:
#         # Determine which side each endpoint exits through
#         if dr < 0:  # u is near the right/east edge, v is near the left/west edge
#             r0_exit = width - 1
#             r1_exit = 0
#         else:       # u is near the left/west edge, v is near the right/east edge
#             r0_exit = 0
#             r1_exit = width - 1
#         # Interpolate the column at the boundary using the unwrapped delta
#         total_dr = (r1 + (width if dr > 0 else -width)) - r0
#         t = (r0_exit - r0) / total_dr
#         c_boundary = round(c0 + t * (c1 - c0))
#         draw_line(img_array, r0, c0, r0_exit, c_boundary, RIVER_COLOR)
#         draw_line(img_array, r1_exit, c_boundary, r1, c1, RIVER_COLOR)
#     else:
#         draw_line(img_array, r0, c0, r1, c1, RIVER_COLOR)

from PIL import Image
img = Image.fromarray(img_array.transpose(1, 0, 2))
img.show()