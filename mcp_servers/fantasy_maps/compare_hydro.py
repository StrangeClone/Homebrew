"""
compare_hydro.py
Renders two side-by-side world maps:
  left  = old HydrographyManager   (disconnected edges)
  right = new HydrographyManagerV2 (watershed tree)
Saves result to compare_hydro_output.png in the same directory.
"""
import time, os
import numpy as np
import networkx as nx
from PIL import Image, ImageDraw, ImageFont

from map_generator import WorldManager
from hydrography import HydrographyManager
from hydrography_v2 import HydrographyManagerV2

# ── world ──────────────────────────────────────────────────────────────────
print("Generating world...")
manager = WorldManager()
manager.generate(23, 25)

HEIGHT = 450
WIDTH  = HEIGHT * 2
print(f"Building height map ({WIDTH}x{HEIGHT})...")
points, heights = manager.world_map(HEIGHT, 3)

# ── colour map ─────────────────────────────────────────────────────────────
M_SCALE, m_scale = 5000.0, -6000.0
heights_m = np.clip(heights, m_scale, M_SCALE)

STOPS = [
    (-6000, np.array([  0,  10,  40])),
    (-4000, np.array([  0,  20,  80])),
    (-2000, np.array([  0,  50, 120])),
    ( -500, np.array([  0,  80, 160])),
    (    0, np.array([ 90, 170, 230])),
    (    1, np.array([ 50, 120,  50])),
    (  400, np.array([ 80, 160,  80])),
    ( 1000, np.array([190, 185, 100])),
    ( 2000, np.array([140, 100,  60])),
    ( 3000, np.array([240, 240, 240])),
    ( 5000, np.array([255, 255, 255])),
]

def apply_colour(h, stops):
    img = np.zeros((*h.shape, 3), dtype=np.float32)
    for i in range(len(stops) - 1):
        lo_a, lo_c = stops[i]; hi_a, hi_c = stops[i+1]
        mask = (h >= lo_a) & (h < hi_a)
        t = (h[mask] - lo_a) / (hi_a - lo_a)
        img[mask] = lo_c + t[:, None] * (hi_c - lo_c)
    img[h >= stops[-1][0]] = stops[-1][1]
    return np.clip(img, 0, 255).astype(np.uint8)

base_img = apply_colour(heights_m, STOPS)   # (W, H, 3) — width-first from world_map
base_img = base_img.transpose(1, 0, 2)      # → (H, W, 3) for PIL

RIVER_COLOR = np.array([64, 164, 223], dtype=np.uint8)

# ── drawing helpers ─────────────────────────────────────────────────────────
pts_flat = points.reshape(-1, 3)  # (W*H, 3)

def point_to_pixel(p3d):
    idx = np.argmax(pts_flat @ p3d)
    # points is (W, H, 3); after reshape idx = row*H + col
    row = idx // HEIGHT
    col = idx %  HEIGHT
    return row, col   # row = longitudinal pixel, col = latitudinal pixel

def draw_line(arr, r0, c0, r1, c1, color):
    H_a, W_a = arr.shape[:2]
    dr = abs(r1-r0); dc = abs(c1-c0)
    sr = 1 if r0<r1 else -1; sc = 1 if c0<c1 else -1
    err = dr - dc; r, c = r0, c0
    for _ in range(dr+dc+2):
        if 0<=r<H_a and 0<=c<W_a:
            arr[r, c] = color
        if r==r1 and c==c1: break
        e2 = 2*err
        if e2 > -dc: err -= dc; r += sr
        if e2 <  dr: err += dr; c += sc

def render(river_graph, base):
    img = base.copy()
    H_i, W_i = img.shape[:2]
    for u, v in river_graph.edges():
        r0,c0 = point_to_pixel(river_graph.nodes[u]['pos'])
        r1,c1 = point_to_pixel(river_graph.nodes[v]['pos'])
        dr = r1 - r0
        if abs(dr) > W_i//2:
            r0e = W_i-1 if dr<0 else 0; r1e = 0 if dr<0 else W_i-1
            total = (r1 + (W_i if dr>0 else -W_i)) - r0
            t = (r0e-r0)/total if total else 0.5
            cb = round(c0+t*(c1-c0))
            draw_line(img,r0,c0,r0e,cb,RIVER_COLOR)
            draw_line(img,r1e,cb,r1,c1,RIVER_COLOR)
        else:
            draw_line(img,r0,c0,r1,c1,RIVER_COLOR)
    return img

# ── run both algorithms ─────────────────────────────────────────────────────
print("\nRunning OLD HydrographyManager...")
t0 = time.time()
hydro_old = HydrographyManager(manager)
t_old = time.time() - t0
g_old = hydro_old.river_graph
cc_old = nx.number_weakly_connected_components(g_old)
print(f"  {t_old:.1f}s | edges {g_old.number_of_edges()} | nodes {g_old.number_of_nodes()} | components {cc_old}")

print("\nRunning NEW HydrographyManagerV2...")
t0 = time.time()
hydro_new = HydrographyManagerV2(manager)
t_new = time.time() - t0
g_new = hydro_new.river_graph
cc_new = nx.number_weakly_connected_components(g_new)
print(f"  {t_new:.1f}s | edges {g_new.number_of_edges()} | nodes {g_new.number_of_nodes()} | components {cc_new}")

# ── render ──────────────────────────────────────────────────────────────────
print("\nRendering images...")
img_old = render(g_old, base_img)
img_new = render(g_new, base_img)

H_px, W_px = base_img.shape[:2]
LABEL_H = 44; PAD = 6
canvas = np.ones((H_px + LABEL_H, W_px*2 + PAD, 3), dtype=np.uint8) * 20
canvas[LABEL_H:, :W_px]      = img_old
canvas[LABEL_H:, W_px+PAD:]  = img_new

out = Image.fromarray(canvas)
draw = ImageDraw.Draw(out)
try:
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 20)
except:
    font = ImageFont.load_default()

lbl_old = f"OLD  –  {g_old.number_of_edges()} edges, {cc_old} disconnected components"
lbl_new = f"NEW  –  {g_new.number_of_edges()} edges, {cc_new} components (watershed tree)"
draw.text((10, 10),            lbl_old, fill=(255,200,80),  font=font)
draw.text((W_px+PAD+10, 10),  lbl_new, fill=(80,220,120), font=font)

out_path = os.path.join(os.path.dirname(__file__), "compare_hydro_output.png")
out.save(out_path)
print(f"\nSaved -> {out_path}")
