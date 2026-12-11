import sys
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CORE))

from homebrew_rules import Creature, CreatureSheet, Ruleset, ScriptedRoller  # noqa: E402

HOMEBREW = CORE.parent
SETTINGS = HOMEBREW / "settings"
FIXTURE_SETTINGS = CORE / "tests" / "fixtures" / "settings"


@pytest.fixture(scope="session")
def rules():
    return Ruleset(setting="Elerin")


@pytest.fixture
def make(rules):
    """make('bandit', abilities={...}, skills={...}) -> a fresh Creature from a template or from scratch."""
    def _make(template=None, ruleset=None, **fields):
        rs = ruleset or rules
        base = dict(rs.templates[template]) if template else {
            "id": fields.get("id", "test"), "name": fields.get("name", "Test"), "kind": "npc",
            "abilities": {a: 10 for a in rs.abilities}, "skills": {}}
        for key, value in fields.items():
            if key == "abilities":
                base["abilities"] = {**base["abilities"], **value}
            else:
                base[key] = value
        return Creature(CreatureSheet.from_dict(base), None, rs)
    return _make


@pytest.fixture
def dice():
    return ScriptedRoller


@pytest.fixture(scope="session")
def example():
    """A test setting (tests/fixtures/settings/Example) that adds, overrides and removes core data."""
    return Ruleset(setting="Example", settings_dir=FIXTURE_SETTINGS)
