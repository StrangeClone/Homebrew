#!/usr/bin/env python3
"""Homebrew data editor: a small local web app to browse, edit and create the game's JSON data.

Run it from anywhere:

    python Homebrew/tools/data_editor/editor.py            # opens http://127.0.0.1:8765
    python Homebrew/tools/data_editor/editor.py --port 9000 --no-browser
    python Homebrew/tools/data_editor/editor.py --root /path/to/Homebrew

Only the Python standard library is needed. With ``jsonschema`` and ``referencing`` installed
(``pip install jsonschema referencing``) every save is validated against ``core/schemas``.

It edits the files themselves, layer by layer, exactly as the ``homebrew_rules`` loader reads them:

* ``core/data/<kind>.json`` and ``settings/<S>/data/<kind>.json``: lists of entries
  (abilities, mechanics, skills, conditions, techniques, items);
* ``.../spells/<school>.json``: lists of spells, one file per school;
* ``.../species/*.json`` and ``.../creatures/*.json``: one entry per file;
* ``settings/<S>/data/setting.json``: core entries removed in that setting.

Before a file is overwritten or deleted, a copy goes to ``Homebrew/.editor_backups/<date-time>/``.
The server listens on 127.0.0.1 only.
"""
from __future__ import annotations

import argparse
import datetime as _dt
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import webbrowser
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

HERE = Path(__file__).resolve().parent
DEFAULT_ROOT = HERE.parents[1]          # Homebrew/

#: kind -> layout, schema name, label, sidebar section, and whether setting.json can remove it.
#: layout "list": one JSON file holding a list; "multi_list": a folder of list files (spells, by school);
#: "folder": a folder with one entry per file; "calendar": settings/<S>/<S>.calendar.json.
def _k(layout, schema, label, section="Rules", removable=True, group_by=("school", "category", "kind", "group")):
    return {"layout": layout, "schema": schema, "label": label, "section": section, "removable": removable,
            "group_by": list(group_by)}


KINDS: dict[str, dict] = {
    "abilities":      _k("list", "ability", "Abilities"),
    "skills":         _k("list", "skill", "Skills"),
    "techniques":     _k("list", "technique", "Techniques"),
    "conditions":     _k("list", "condition", "Conditions"),
    "mechanics":      _k("list", "mechanic", "Mechanics"),
    "items":          _k("list", "item", "Items"),
    "spells":         _k("multi_list", "spell", "Spells"),
    "species":        _k("folder", "species", "Species", group_by=("group",)),
    "creatures":      _k("folder", "creature", "Creatures & NPCs"),
    "intros":         _k("folder", "intro", "Introductions", "Lore", False, ()),
    "species_groups": _k("folder", "species_group", "Species groups", "Lore", False),
    "pantheons":      _k("folder", "pantheon", "Pantheons", "Lore", False),
    "deities":        _k("folder", "deity", "Deities", "Lore", False, ("pantheon",)),
    "eras":           _k("folder", "era", "Eras", "Lore", False, ()),
    "events":         _k("folder", "event", "Events, wars & legends", "Lore", False, ("era",)),
    "nations":        _k("folder", "nation", "Nations & areas", "Lore", False, ("kind",)),
    "regions":        _k("folder", "region", "Regions", "Lore", False, ("nation",)),
    "places":         _k("folder", "place", "Cities & places", "Lore", False, ("region",)),
    "calendar":       _k("calendar", "calendar", "Calendar", "Lore", False),
}


def _n(key, label=None, *children):
    """A node of the editor's tree: a data kind (key in KINDS) or a pure category (any other key).
    Every node can have an introduction: intros/<key>.json."""
    return {"key": key, "label": label or KINDS[key]["label"], "kind": key if key in KINDS else None,
            "children": list(children)}


TREE: list[dict] = [
    {"section": "Rules", "nodes": [_n(k) for k in ("abilities", "skills", "techniques", "conditions", "mechanics",
                                                    "items", "spells", "creatures")]},
    {"section": "Lore", "nodes": [
        _n("world", "World", _n("nations", None, _n("regions", None, _n("places")))),
        _n("species_groups", None, _n("species")),
        _n("pantheons", None, _n("deities")),
        _n("history", "History", _n("eras"), _n("events")),
        _n("calendar"),
    ]},
]


# ---------------------------------------------------------------------------------------------- helpers
def slug(text: str) -> str:
    """Same normalisation the loader uses to match removals (lower case, spaces/dashes as _)."""
    out = "".join(c if c.isalnum() or c in "._" else "_" for c in str(text).strip().lower())
    while "__" in out:
        out = out.replace("__", "_")
    return out.strip("_")


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


class Store:
    """File-level access to core/data and settings/<S>/data, with backups and atomic writes."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.core_dir = self.root / "core"
        self.data_dir = self.core_dir / "data"
        self.settings_dir = self.root / "settings"
        self.schemas_dir = self.core_dir / "schemas"
        self.backup_root = self.root / ".editor_backups"
        self.session_stamp = _dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        self.lock = threading.Lock()
        self.texture_lock = threading.Lock()
        self.schemas = self._load_schemas_module()

    # ---- library reuse
    def _load_schemas_module(self):
        """``homebrew_rules/schemas.py`` loaded on its own, so the editor works even if the
        rest of the library can't be imported (e.g. while a rule file is half edited)."""
        path = self.core_dir / "homebrew_rules" / "schemas.py"
        if not path.is_file():
            return None
        spec = importlib.util.spec_from_file_location("_hb_schemas", path)
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except Exception:  # pragma: no cover
            return None
        return mod

    def schema(self, kind: str) -> dict | None:
        name = KINDS[kind]["schema"] if kind in KINDS else kind
        file = self.schemas_dir / f"{name}.schema.json"
        if not file.is_file():
            return None
        if self.schemas is not None:
            try:
                return self.schemas.bundled(name, self.schemas_dir)
            except Exception:
                pass
        return read_json(file)

    def validate(self, kind: str, data) -> str | None:
        name = KINDS[kind]["schema"] if kind in KINDS else kind
        if self.schemas is None or not (self.schemas_dir / f"{name}.schema.json").is_file():
            return None
        return self.schemas.validate(data, name, self.schemas_dir)

    def core_entry(self, kind: str, entry_id: str) -> dict | None:
        for e in self.entries_in(kind, self.data_dir):
            if e["data"].get("id") == entry_id:
                return e["data"]
        return None

    def validate_for_save(self, kind: str, data: dict, setting: str | None) -> str | None:
        """A setting entry with a core id only lists the fields it replaces: check the merged result."""
        if setting and KINDS.get(kind, {}).get("layout") != "calendar":
            base = self.core_entry(kind, data.get("id"))
            if base is not None:
                return self.validate(kind, {**base, **data})
        return self.validate(kind, data)

    def validation_available(self) -> bool:
        return bool(self.schemas and self.schemas.available())

    # ---- layers
    def settings(self) -> list[str]:
        if not self.settings_dir.is_dir():
            return []
        return sorted(p.name for p in self.settings_dir.iterdir() if p.is_dir() and not p.name.startswith("."))

    def layer_dir(self, setting: str | None) -> Path:
        if not setting:
            return self.data_dir
        if setting not in self.settings():
            raise ValueError(f"unknown setting '{setting}'")
        return self.settings_dir / setting / "data"

    def rel(self, path: Path) -> str:
        return path.resolve().relative_to(self.root).as_posix()

    def resolve(self, rel: str) -> Path:
        """A path given by the browser, refused unless it is a .json file inside a data folder."""
        path = (self.root / rel).resolve()
        allowed = [self.data_dir.resolve()] + [(self.settings_dir / s / "data").resolve() for s in self.settings()]
        calendars = {(self.settings_dir / s).resolve() for s in self.settings()}
        is_calendar = path.name.endswith(".calendar.json") and path.parent in calendars
        if path.suffix != ".json" or not (is_calendar or any(path.is_relative_to(a) for a in allowed)):
            raise PermissionError(f"not a data file: {rel}")
        return path

    def files(self, kind: str, layer: Path) -> list[Path]:
        lay = KINDS[kind]["layout"]
        if lay == "calendar":
            if layer == self.data_dir:
                return []
            own = layer.parent / f"{layer.parent.name}.calendar.json"
            return [own] if own.is_file() else sorted(layer.parent.glob("*.calendar.json"))[:1]
        if lay == "list":
            p = layer / f"{kind}.json"
            return [p] if p.is_file() else []
        folder = layer / kind
        return sorted(folder.glob("*.json")) if folder.is_dir() else []

    def entries_in(self, kind: str, layer: Path) -> list[dict]:
        """Every entry of a kind in one layer, with where it lives."""
        out = []
        for path in self.files(kind, layer):
            try:
                content = read_json(path)
            except Exception as exc:
                out.append({"file": self.rel(path), "index": None, "error": f"cannot read: {exc}",
                            "data": {"id": path.stem, "name": path.name}})
                continue
            if isinstance(content, list):
                for i, entry in enumerate(content):
                    if isinstance(entry, dict):
                        out.append({"file": self.rel(path), "index": i, "data": entry})
            elif isinstance(content, dict):
                if kind == "calendar":   # no id or name in the file: give the row one
                    out.append({"file": self.rel(path), "index": None, "data": content,
                                "row": {"id": "calendar", "name": f"{layer.parent.name} calendar"}})
                    continue
                out.append({"file": self.rel(path), "index": None, "data": content})
        return out

    def removals(self, setting: str | None) -> dict[str, list[str]]:
        if not setting:
            return {}
        path = self.layer_dir(setting) / "setting.json"
        if not path.is_file():
            return {}
        try:
            return read_json(path).get("remove", {}) or {}
        except Exception:
            return {}

    def catalog(self, setting: str | None) -> dict:
        """The list shown in the sidebar: core entries plus the setting's, flagged as the loader sees them."""
        removed_all = self.removals(setting)
        result = {}
        for kind in KINDS:
            core = self.entries_in(kind, self.data_dir)
            extra = self.entries_in(kind, self.layer_dir(setting)) if setting else []
            removed = {slug(r) for r in removed_all.get(kind, [])}
            extra_ids = {e["data"].get("id") for e in extra}
            rows = []
            for e in core:
                d = e["data"]
                is_removed = bool(setting) and (slug(d.get("id", "")) in removed or slug(d.get("name", "")) in removed)
                rows.append(self._row(kind, e, "core", removed=is_removed,
                                      overridden=bool(setting) and d.get("id") in extra_ids))
            core_ids = {e["data"].get("id") for e in core}
            for e in extra:
                rows.append(self._row(kind, e, "setting", overrides=e["data"].get("id") in core_ids))
            result[kind] = rows
        return result

    @staticmethod
    def _row(kind, e, layer, **flags) -> dict:
        d = {**e["data"], **e.get("row", {})}
        group = next((d[f] for f in KINDS[kind]["group_by"] if d.get(f)), "")
        return {"kind": kind, "layer": layer, "file": e["file"], "index": e["index"],
                "id": d.get("id", ""), "name": d.get("name", d.get("id", "")), "group": str(group),
                "order": d.get("order") if isinstance(d.get("order"), (int, float))
                else -d["years_ago"] if isinstance(d.get("years_ago"), int) else None,
                "summary": d.get("summary", "") if isinstance(d.get("summary", ""), str) else "",
                "status": d.get("status", ""), "error": e.get("error"), **flags}

    def get(self, rel: str, index) -> dict:
        content = read_json(self.resolve(rel))
        if index is None:
            return content
        return content[int(index)]

    # ---- writing
    def _backup(self, path: Path) -> None:
        if not path.is_file():
            return
        dest = self.backup_root / self.session_stamp / self.rel(path)
        if dest.exists():       # keep the oldest copy of this session: the file as it was before
            return
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)

    def _write(self, path: Path, content) -> None:
        self._backup(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(content, indent=2, ensure_ascii=False) + "\n"
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp_", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)

    def target_file(self, kind: str, setting: str | None, data: dict) -> Path:
        layer = self.layer_dir(setting)
        lay = KINDS[kind]["layout"]
        if lay == "calendar":
            if not setting:
                raise ValueError("a calendar belongs to a setting: pick one first")
            return layer.parent / f"{layer.parent.name}.calendar.json"
        if lay == "list":
            return layer / f"{kind}.json"
        if lay == "multi_list":
            school = slug(data.get("school", ""))
            if not school:
                raise ValueError("a spell needs a school before it can be saved")
            return layer / "spells" / f"{school}.json"
        return layer / kind / f"{slug(data.get('id', ''))}.json"

    def _ids_in(self, kind: str, layer: Path) -> dict[str, tuple[str, object]]:
        return {e["data"].get("id"): (e["file"], e["index"]) for e in self.entries_in(kind, layer)}

    def save(self, kind: str, data: dict, setting: str | None, file: str | None = None, index=None) -> dict:
        """Create (no file) or replace (file + index) an entry. Returns its new location."""
        if kind not in KINDS:
            raise ValueError(f"unknown kind '{kind}'")
        if KINDS[kind]["layout"] == "calendar":
            with self.lock:
                path = self.resolve(file) if file else self.target_file(kind, setting, data)
                if not file and path.exists():
                    raise ValueError(f"{self.rel(path)} already exists")
                self._write(path, data)
                return {"file": self.rel(path), "index": None}
        if not isinstance(data, dict) or not data.get("id"):
            raise ValueError("an entry needs an id")
        with self.lock:
            layer = self.layer_dir(setting)
            existing = self._ids_in(kind, layer)
            if data["id"] in existing and existing[data["id"]] != (file, None if index is None else int(index)):
                where = existing[data["id"]][0]
                raise ValueError(f"id '{data['id']}' is already used in {where}")
            lay = KINDS[kind]["layout"]
            if file is not None:
                path = self.resolve(file)
                if lay == "folder":
                    target = self.target_file(kind, setting, data)
                    if target.resolve() != path.resolve() and target.exists():
                        raise ValueError(f"{self.rel(target)} already exists")
                    self._write(target, data)
                    if target.resolve() != path.resolve():   # id changed: the file follows it
                        self._backup(path)
                        path.unlink()
                    return {"file": self.rel(target), "index": None}
                target = self.target_file(kind, setting, data) if lay == "multi_list" else path
                content = read_json(path)
                if target.resolve() == path.resolve():
                    content[int(index)] = data
                    self._write(path, content)
                    return {"file": self.rel(path), "index": int(index)}
                # spell moved to another school: remove here, append there
                content.pop(int(index))
                self._write(path, content)
                file, index = None, None
            path = self.target_file(kind, setting, data)
            if lay == "folder":
                if path.exists():
                    raise ValueError(f"{self.rel(path)} already exists")
                self._write(path, data)
                return {"file": self.rel(path), "index": None}
            content = read_json(path) if path.is_file() else []
            content.append(data)
            self._write(path, content)
            return {"file": self.rel(path), "index": len(content) - 1}

    def delete(self, file: str, index) -> None:
        with self.lock:
            path = self.resolve(file)
            if index is None:
                self._backup(path)
                path.unlink()
                return
            content = read_json(path)
            content.pop(int(index))
            self._write(path, content)

    def set_removed(self, setting: str, kind: str, entry_id: str, removed: bool) -> dict:
        if not setting:
            raise ValueError("pick a setting first")
        if not KINDS.get(kind, {}).get("removable"):
            raise ValueError(f"setting.json can't remove {kind}")
        with self.lock:
            path = self.layer_dir(setting) / "setting.json"
            content = read_json(path) if path.is_file() else {}
            rem = content.setdefault("remove", {})
            items = [x for x in rem.get(kind, []) if slug(x) != slug(entry_id)]
            if removed:
                items.append(entry_id)
            if items:
                rem[kind] = items
            else:
                rem.pop(kind, None)
            self._write(path, content)
            return content

    def derived(self, sheet: dict, setting: str | None) -> dict:
        """HP, MP and AC of a creature sheet, computed by homebrew_rules (never stored in the file)."""
        sys.path.insert(0, str(self.core_dir))
        try:
            from homebrew_rules import Ruleset, derived_stats  # noqa: WPS433
            rs = Ruleset(data_dir=self.data_dir, settings_dir=self.settings_dir, setting=setting)
            return {"stats": derived_stats(sheet, rs)}
        except Exception as exc:
            return {"error": f"{type(exc).__name__}: {exc}"}
        finally:
            sys.path.remove(str(self.core_dir))

    # ---- world map (rendered by mcp_servers/fantasy_maps, which needs numpy, scipy and networkx)
    def maps_dir(self) -> Path:
        return self.root / "mcp_servers" / "fantasy_maps"

    def world_dir(self, setting: str | None) -> Path | None:
        """The saved world shown on the globe: settings/<S>/world if the setting has one, else the
        example world mcp_servers/fantasy_maps/basic."""
        candidates = ([self.layer_dir(setting).parent / "world"] if setting else []) + [self.maps_dir() / "basic"]
        return next((d for d in candidates if (d / "meta.json").is_file()), None)

    TEXTURE_HEIGHT = 1024

    def world_texture(self, setting: str | None, layer: str = "heights") -> Path:
        """Path of a globe texture of the setting's world, rendered on first use and again whenever the
        saved data is newer than the image. ``layer`` "heights": <world>/texture.png (altitudes, no
        plugins); "regions": <world>/regions.png, a transparent overlay of the cached region borders.
        Rendering runs texture.py in a separate process, so the editor itself stays standard-library only."""
        world = self.world_dir(setting)
        if world is None:
            raise FileNotFoundError("no saved world map found (expected settings/<setting>/world or "
                                    "mcp_servers/fantasy_maps/basic)")
        if layer == "regions":
            sources = list((world / "plugins" / "regions").glob("regions*"))
            if not sources:
                raise FileNotFoundError("this world has no regions yet: build them with the regions plugin "
                                        "(region_manager.RegionManager) and save them in plugins/regions")
            # twice the resolution of the altitudes, so that borders stay thin when zooming in
            texture, extra = world / "regions.png", ["--regions", "--height", str(2 * self.TEXTURE_HEIGHT)]
        else:
            sources = [world / "meta.json", *world.glob("*.npz"), *(world / "geological_features").glob("*")]
            # every pixel computed exactly (lod 1): interpolated altitudes would move the coastlines
            # away from the ones of the regions plugin, which uses exact altitudes
            texture, extra = world / "texture.png", ["--lod", "1"]
        data_time = max(p.stat().st_mtime for p in sources)
        with self.texture_lock:
            if not texture.is_file() or texture.stat().st_mtime < data_time:
                proc = subprocess.run([sys.executable, str(self.maps_dir() / "texture.py"), str(world), str(texture),
                                       "--height", str(self.TEXTURE_HEIGHT), *extra],
                                      capture_output=True, text=True, timeout=600)
                if proc.returncode != 0 or not texture.is_file():
                    last = (proc.stderr.strip().splitlines() or ["unknown error"])[-1]
                    hint = (" Install the map generator's packages: pip install numpy scipy networkx"
                            if "ModuleNotFoundError" in proc.stderr else "")
                    raise RuntimeError(f"rendering the world map failed: {last}.{hint}")
        return texture

    def check_setting(self, setting: str | None) -> dict:
        """Load the whole layered ruleset with the real library and report what it says."""
        problems: list[str] = []
        for kind in KINDS:
            for layer_name, layer in [("core", self.data_dir)] + ([(setting, self.layer_dir(setting))] if setting else []):
                for e in self.entries_in(kind, layer):
                    if e.get("error"):
                        problems.append(f"{e['file']}: {e['error']}")
                        continue
                    # a setting entry may be a partial override of a core one: check the merged result
                    err = self.validate_for_save(kind, e["data"], None if layer_name == "core" else setting)
                    if err:
                        problems.append(f"{e['file']} [{e['data'].get('id', '?')}] {err}")
        result = {"problems": problems, "warnings": [], "loaded": None}
        sys.path.insert(0, str(self.core_dir))
        try:
            from homebrew_rules import Ruleset  # noqa: WPS433
            rs = Ruleset(data_dir=self.data_dir, settings_dir=self.settings_dir, setting=setting or None)
            result["warnings"] = list(rs.warnings)
            result["loaded"] = {"skills": len(rs.skills), "items": len(rs.items), "species": len(rs.species),
                                "creatures": len(rs.templates), "spells": len(rs.spells.all())}
        except Exception as exc:
            result["problems"].append(f"homebrew_rules could not load this data: {type(exc).__name__}: {exc}")
        finally:
            sys.path.remove(str(self.core_dir))
        return result


# ---------------------------------------------------------------------------------------------- HTTP
class Lifetime:
    """Stops the server when the editor's window or tab goes away.

    The page pings every few seconds and sends a goodbye when it closes. After a goodbye the
    server waits a moment (a reload pings again at once), then stops. If pings simply stop
    (browser killed, laptop asleep for long), it stops after IDLE_LIMIT seconds.
    """
    GRACE = 5.0
    IDLE_LIMIT = 180.0

    def __init__(self, enabled: bool):
        self.enabled = enabled
        self.server: ThreadingHTTPServer | None = None
        self.last_ping: float | None = None
        self.stopping = False
        self._lock = threading.Lock()

    def ping(self):
        with self._lock:
            self.last_ping = time.monotonic()

    def bye(self):
        if not self.enabled:
            return
        said = time.monotonic()

        def later():
            with self._lock:
                if self.last_ping is None or self.last_ping < said:
                    self.stop("the editor page was closed")
        threading.Timer(self.GRACE, later).start()

    def watch(self):
        while self.enabled and not self.stopping:
            time.sleep(5)
            with self._lock:
                idle = self.last_ping is not None and time.monotonic() - self.last_ping > self.IDLE_LIMIT
            if idle:
                self.stop("no editor page has been open for a while")

    def stop(self, why: str):
        if self.stopping or self.server is None:
            return
        self.stopping = True
        print(f"Stopping: {why}.")
        threading.Thread(target=self.server.shutdown, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    store: Store = None  # set in main()
    lifetime: Lifetime = None

    def log_message(self, fmt, *args):  # quieter console
        if os.environ.get("EDITOR_DEBUG"):
            super().log_message(fmt, *args)

    def _send(self, status, body: bytes, ctype: str):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, status=HTTPStatus.OK):
        self._send(status, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def _body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n).decode("utf-8") or "{}")

    def _guard(self, fn):
        try:
            fn()
        except (ValueError, KeyError, IndexError, PermissionError, FileNotFoundError, json.JSONDecodeError) as exc:
            self._json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
        except Exception as exc:  # pragma: no cover
            traceback.print_exc()
            self._json({"error": f"{type(exc).__name__}: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        s = self.store
        if url.path in ("/", "/index.html"):
            return self._send(HTTPStatus.OK, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")

        if url.path == "/favicon.ico":
            return self._send(HTTPStatus.NO_CONTENT, b"", "image/x-icon")

        if url.path == "/api/ping":
            self.lifetime.ping()
            return self._json({"ok": True})

        def run():
            if url.path == "/api/meta":
                self._json({"root": str(s.root), "settings": s.settings(), "validation": s.validation_available(),
                            "auto_stop": self.lifetime.enabled,
                            "kinds": [{"kind": k, **v, "has_schema": s.schema(k) is not None} for k, v in KINDS.items()],
                            "tree": TREE})
            elif url.path == "/api/catalog":
                self._json({"catalog": s.catalog(q.get("setting") or None),
                            "removed": s.removals(q.get("setting") or None)})
            elif url.path == "/api/entry":
                index = q.get("index")
                self._json({"data": s.get(q["file"], None if index in (None, "", "null") else int(index))})
            elif url.path == "/api/schema":
                self._json({"schema": s.schema(q["kind"])})
            elif url.path == "/api/check":
                self._json(s.check_setting(q.get("setting") or None))
            elif url.path == "/api/world/texture":
                self._send(HTTPStatus.OK, s.world_texture(q.get("setting") or None).read_bytes(), "image/png")
            elif url.path == "/api/world/regions":
                self._send(HTTPStatus.OK, s.world_texture(q.get("setting") or None, "regions").read_bytes(), "image/png")
            else:
                self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        self._guard(run)

    def do_POST(self):
        url = urlparse(self.path)
        s = self.store
        if url.path == "/api/bye":
            self.lifetime.bye()
            return self._json({"ok": True})
        if url.path == "/api/quit":
            self._json({"ok": True})
            return self.lifetime.stop("Quit was pressed")

        def run():
            b = self._body()
            if url.path == "/api/validate":
                self._json({"error": s.validate_for_save(b["kind"], b["data"], b.get("setting") or None)})
            elif url.path == "/api/save":
                err = s.validate_for_save(b["kind"], b["data"], b.get("setting") or None)
                if err and not b.get("force"):
                    return self._json({"error": err, "invalid": True}, HTTPStatus.BAD_REQUEST)
                self._json(s.save(b["kind"], b["data"], b.get("setting") or None, b.get("file"), b.get("index")))
            elif url.path == "/api/derived":
                self._json(s.derived(b["data"], b.get("setting") or None))
            elif url.path == "/api/delete":
                s.delete(b["file"], b.get("index"))
                self._json({"ok": True})
            elif url.path == "/api/remove":
                self._json(s.set_removed(b["setting"], b["kind"], b["id"], bool(b["removed"])))
            else:
                self._json({"error": "not found"}, HTTPStatus.NOT_FOUND)
        self._guard(run)


APP_BROWSERS = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "brave-browser",
                "microsoft-edge", "microsoft-edge-stable", "vivaldi")
PROFILE_DIR = Path.home() / ".cache" / "homebrew-data-editor" / "browser-profile"


def open_app_window(url: str) -> subprocess.Popen | None:
    """A Chromium-family browser in app mode: its own window, no tabs or address bar, and its own
    profile so that the process ends when the window is closed. ``None`` if no such browser."""
    for name in APP_BROWSERS:
        exe = shutil.which(name)
        if exe:
            PROFILE_DIR.mkdir(parents=True, exist_ok=True)
            return subprocess.Popen([exe, f"--app={url}", f"--user-data-dir={PROFILE_DIR}", "--no-first-run",
                                     "--no-default-browser-check", "--class=HomebrewDataEditor",
                                     "--window-size=1440,920"],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    return None


def install_launcher() -> None:
    """Adds 'Homebrew data editor' to the Linux applications menu."""
    apps = Path.home() / ".local" / "share" / "applications"
    apps.mkdir(parents=True, exist_ok=True)
    desktop = apps / "homebrew-data-editor.desktop"
    desktop.write_text("\n".join([
        "[Desktop Entry]", "Type=Application", "Name=Homebrew data editor",
        "Comment=Browse and edit the Homebrew RPG data",
        f'Exec="{sys.executable}" "{Path(__file__).resolve()}"',
        f"Icon={HERE / 'icon.svg'}", "Terminal=false", "Categories=Game;Utility;",
        "StartupWMClass=HomebrewDataEditor", ""]), encoding="utf-8")
    desktop.chmod(0o755)
    print(f"Added {desktop}. Look for 'Homebrew data editor' in your applications menu.")


def free_port(preferred: int) -> int:
    for port in (preferred, 0):
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)   # like the server itself
            try:
                sock.bind(("127.0.0.1", port))
                return sock.getsockname()[1]
            except OSError:
                continue
    raise SystemExit("no free port")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Browse and edit the Homebrew JSON data.")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="the Homebrew folder (default: two levels up)")
    ap.add_argument("--port", type=int, default=8765, help="preferred port; a free one is used if it is taken")
    ap.add_argument("--browser", action="store_true", help="open a normal browser tab instead of an app window")
    ap.add_argument("--no-browser", action="store_true", help="open nothing; just serve")
    ap.add_argument("--keep-running", action="store_true", help="don't stop when the editor window or tab closes")
    ap.add_argument("--install-launcher", action="store_true", help="add the editor to the Linux applications menu")
    args = ap.parse_args(argv)
    if args.install_launcher:
        return install_launcher()
    root = Path(args.root).expanduser()
    if not (root / "core" / "data").is_dir():
        sys.exit(f"{root} does not look like the Homebrew folder (no core/data inside)")
    Handler.store = Store(root)
    lifetime = Lifetime(enabled=not (args.keep_running or args.no_browser))
    Handler.lifetime = lifetime
    port = free_port(args.port)
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    lifetime.server = server
    url = f"http://127.0.0.1:{port}/"
    print(f"Homebrew data editor on {url}  (data: {root})")
    if not Handler.store.validation_available():
        print("Note: schema validation is off. Turn it on with: pip install jsonschema referencing")

    window = None
    if not args.no_browser:
        window = None if args.browser else open_app_window(url)
        if window is None:
            threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    if window is not None:
        def wait_window():
            window.wait()
            # Some browsers hand the window to an already running instance and exit at once;
            # then the page's own pings decide when to stop.
            if lifetime.last_ping is not None:
                lifetime.stop("the editor window was closed")
        threading.Thread(target=wait_window, daemon=True).start()
    threading.Thread(target=lifetime.watch, daemon=True).start()
    print("Close the editor window to stop it." if lifetime.enabled else "Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
        if window is not None and window.poll() is None:
            window.terminate()


if __name__ == "__main__":
    main()
