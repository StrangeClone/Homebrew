"""JSON Schema helpers for the files in ``core/schemas``.

Validation needs the optional ``jsonschema`` and ``referencing`` packages; without them
:func:`validate` returns ``None`` (nothing checked) and callers fall back to their own checks.
"""
from __future__ import annotations

import copy
import json
from functools import lru_cache
from pathlib import Path

DEFAULT_SCHEMAS_DIR = Path(__file__).resolve().parents[1] / "schemas"
COMMON = "common.schema.json"

try:  # optional
    import jsonschema
    import referencing
except ImportError:  # pragma: no cover
    jsonschema = None
    referencing = None


def available() -> bool:
    return jsonschema is not None and referencing is not None


@lru_cache(maxsize=8)
def _load_all(schemas_dir: str) -> dict[str, dict]:
    return {p.name: json.loads(p.read_text(encoding="utf-8")) for p in Path(schemas_dir).glob("*.json")}


def load(name: str, schemas_dir: str | Path = DEFAULT_SCHEMAS_DIR) -> dict:
    """One schema by file name (``"creature"`` or ``"creature.schema.json"``)."""
    file = name if name.endswith(".json") else f"{name}.schema.json"
    return copy.deepcopy(_load_all(str(schemas_dir))[file])


def validate(obj, name: str, schemas_dir: str | Path = DEFAULT_SCHEMAS_DIR) -> str | None:
    """The first validation error as ``"path: message"``, or ``None`` if valid (or if jsonschema is missing)."""
    if not available():
        return None
    schemas = _load_all(str(schemas_dir))
    file = name if name.endswith(".json") else f"{name}.schema.json"
    registry = referencing.Registry().with_resources(
        (s["$id"], referencing.Resource.from_contents(s)) for s in schemas.values())
    validator = jsonschema.Draft202012Validator(schemas[file], registry=registry)
    errors = sorted(validator.iter_errors(obj), key=lambda e: (len(list(e.path)), list(map(str, e.path))))
    if not errors:
        return None
    where = ".".join(str(x) for x in errors[0].path) or "(top level)"
    return f"{where}: {errors[0].message}"


def bundled(name: str, schemas_dir: str | Path = DEFAULT_SCHEMAS_DIR) -> dict:
    """A schema with the definitions it uses from ``common.schema.json`` copied in, so it stands alone."""
    schema = load(name, schemas_dir)
    common = load(COMMON, schemas_dir).get("$defs", {})
    used: dict[str, dict] = {}

    def fix(node, inside_common: bool):
        if isinstance(node, dict):
            ref = node.get("$ref")
            key = None
            if isinstance(ref, str) and ref.startswith(COMMON + "#/$defs/"):
                key = ref.rsplit("/", 1)[1]
            elif inside_common and isinstance(ref, str) and ref.startswith("#/$defs/"):
                key = ref.rsplit("/", 1)[1]
            if key:
                node["$ref"] = f"#/$defs/{key}"
                if key not in used and key in common:
                    used[key] = copy.deepcopy(common[key])
                    fix(used[key], True)
            for k, value in node.items():
                if k != "$ref":
                    fix(value, inside_common)
        elif isinstance(node, list):
            for value in node:
                fix(value, inside_common)

    fix(schema, False)
    if used:
        schema.setdefault("$defs", {}).update(used)
    return schema
