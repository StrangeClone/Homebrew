"""The world map side of the data editor: finds a setting's saved world and renders, once, the images the
globe needs. The rendering is done by mcp_servers/fantasy_maps/texture.py in a separate process (it needs
numpy, scipy and networkx), so the editor itself stays standard-library only.

Files written next to the world data (settings/<S>/world/), each rendered again whenever the saved data
is newer than it:

* ``texture.png``: altitudes, equirectangular, north up, longitude -180° on the left;
* ``regions.png``: transparent overlay of the region borders (regions plugin, plugins/regions);
* ``biomes.png``: transparent overlay of the biome of every land pixel (biomes plugin, plugins/biomes);
* ``region_ids.png`` and ``region_info.json``: the region under every pixel (RGB = id + 1) and the list
  of regions (kind, area, biome, centre), used to pick regions with the mouse.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
from pathlib import Path

#: height in pixels of the altitude texture (its width is twice that)
TEXTURE_HEIGHT = 1024


class WorldFiles:
    def __init__(self, root: Path, settings_dir: Path):
        self.root = root
        self.settings_dir = settings_dir
        self.lock = threading.Lock()

    def maps_dir(self) -> Path:
        return self.root / "mcp_servers" / "fantasy_maps"

    def world_dir(self, setting: str | None) -> Path | None:
        """The saved world shown on the globe: settings/<S>/world if the setting has one, else the
        example world mcp_servers/fantasy_maps/basic."""
        if setting and (setting.startswith(".") or Path(setting).name != setting
                        or not (self.settings_dir / setting).is_dir()):
            raise ValueError(f"unknown setting '{setting}'")
        candidates = ([self.settings_dir / setting / "world"] if setting else []) + [self.maps_dir() / "basic"]
        return next((d for d in candidates if (d / "meta.json").is_file()), None)

    def _world(self, setting: str | None) -> Path:
        world = self.world_dir(setting)
        if world is None:
            raise FileNotFoundError("no saved world map found (expected settings/<setting>/world or "
                                    "mcp_servers/fantasy_maps/basic)")
        return world

    @staticmethod
    def _region_sources(world: Path) -> list[Path]:
        sources = list((world / "plugins" / "regions").glob("regions*"))
        if not sources:
            raise FileNotFoundError("this world has no regions yet: build them with the regions plugin "
                                    "(region_manager.RegionManager) and save them in plugins/regions")
        return sources

    def texture(self, setting: str | None, layer: str = "heights") -> Path:
        """Path of one of the globe's images, rendered first if missing or older than the world data.
        ``layer``: "heights" (texture.png), "regions" (regions.png), "biomes" (biomes.png) or "ids"
        (region_ids.png, which also writes region_info.json)."""
        world = self._world(setting)
        outputs = []
        if layer == "regions":
            sources = self._region_sources(world)
            # twice the resolution of the altitudes, so that borders stay thin when zooming in
            image, extra = world / "regions.png", ["--regions", "--height", str(2 * TEXTURE_HEIGHT)]
        elif layer == "ids":
            sources = self._region_sources(world)
            info = world / "region_info.json"
            image, extra = world / "region_ids.png", ["--region-ids", str(info), "--height", str(TEXTURE_HEIGHT)]
            outputs = [info]
        elif layer == "biomes":
            sources = [world / "meta.json", *world.glob("*.npz"), *(world / "geological_features").glob("*"),
                       *(world / "plugins" / "biomes").glob("*")]
            # exact altitudes (lod 1), so the biome coastlines match the altitude texture
            image, extra = world / "biomes.png", ["--biomes", "--height", str(TEXTURE_HEIGHT), "--lod", "1"]
        elif layer == "heights":
            sources = [world / "meta.json", *world.glob("*.npz"), *(world / "geological_features").glob("*")]
            # every pixel computed exactly (lod 1): interpolated altitudes would move the coastlines
            # away from the ones of the regions plugin, which uses exact altitudes
            image, extra = world / "texture.png", ["--height", str(TEXTURE_HEIGHT), "--lod", "1"]
        else:
            raise ValueError(f"unknown globe layer '{layer}'")
        data_time = max(p.stat().st_mtime for p in sources)
        with self.lock:
            if any(not p.is_file() or p.stat().st_mtime < data_time for p in [image, *outputs]):
                proc = subprocess.run([sys.executable, str(self.maps_dir() / "texture.py"), str(world), str(image),
                                       *extra], capture_output=True, text=True, timeout=600)
                if proc.returncode != 0 or not image.is_file():
                    last = (proc.stderr.strip().splitlines() or ["unknown error"])[-1]
                    hint = (" Install the map generator's packages: pip install numpy scipy networkx"
                            if "ModuleNotFoundError" in proc.stderr else "")
                    raise RuntimeError(f"rendering the world map failed: {last}.{hint}")
        return image

    def region_info(self, setting: str | None) -> dict:
        """Every region of the setting's world: {"params": ..., "regions": [{id, kind, area_km2, ...}]}."""
        self.texture(setting, "ids")
        return json.loads((self._world(setting) / "region_info.json").read_text(encoding="utf-8"))
