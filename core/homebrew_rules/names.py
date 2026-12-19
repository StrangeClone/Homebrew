"""Culture-based name generation: Markov chains trained on lists of real (or invented) names.

A **name list** (``<layer>/name_lists/<id>.json``, schema ``name_list.schema.json``) holds the names
of one culture, split by kind: ``male``, ``female``, ``unisex``, ``surname``, ``settlement``, or any
other kind a setting wants (``river``, ``tavern``...). A **species** points to one or more lists
through its ``naming`` field, so the map, city and kingdom generators, and the GM, can name a
species' settlements and people in that culture's style::

    from homebrew_rules.names import NameBook

    book = NameBook(setting="Elerin")                    # core/data + settings/Elerin/data
    book.for_species("kasun", "settlement", count=5)     # ['Varneşti', 'Călmara', ...]
    book.generate("japanese", "female", count=3, seed=7)

The generator is a character-level Markov model of order *n* with a simplified Katz back-off to the
lower orders and a small Dirichlet prior, after Jeffrey Lund's article "Names from a high order
Markov Process and a simplified Katz back-off scheme" (RogueBasin) and Sam Twidale's MIT-licensed
``markov-namegen`` library. It only needs the standard library.
"""
from __future__ import annotations

import json
import random
import re
from collections import defaultdict
from pathlib import Path
from typing import Iterable

DEFAULT_DATA_DIR = Path(__file__).resolve().parents[1] / "data"
DEFAULT_SETTINGS_DIR = DEFAULT_DATA_DIR.parents[1] / "settings"
FOLDER = "name_lists"
#: Kinds that are made of other kinds when a list does not have them itself.
COMPOSITE_KINDS = {"person": ("male", "female", "unisex"), "given": ("male", "female", "unisex"),
                   "male": ("male", "unisex"), "female": ("female", "unisex")}
_BOUNDARY = "#"


class _Model:
    """Counts for one order: context (``order`` characters) -> next character -> probability weight."""

    def __init__(self, words: list[str], order: int, prior: float, alphabet: list[str]):
        self.order = order
        counts: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for word in words:
            padded = _BOUNDARY * order + word + _BOUNDARY
            for i in range(len(padded) - order):
                counts[padded[i:i + order]][padded[i + order]] += 1
        self.chains: dict[str, tuple[list[str], list[float]]] = {}
        for context, nxt in counts.items():
            letters = alphabet if prior > 0 else list(nxt)
            self.chains[context] = (letters, [nxt.get(c, 0.0) + prior for c in letters])

    def pick(self, context: str, rng: random.Random) -> str | None:
        chain = self.chains.get(context)
        if chain is None:
            return None
        letters, weights = chain
        return rng.choices(letters, weights)[0]


class MarkovNameGenerator:
    """Makes new names in the style of the training names.

    ``order``: how many previous letters the next one depends on (2 = loose, 3 = default, 4-5 = close
    to the originals; with few names, a high order mostly copies them). ``prior``: a little chance for
    any letter to follow any seen context (0 turns it off). ``backoff``: when a context of ``order``
    letters was never seen, fall back to the shorter ones instead of stopping.
    """

    def __init__(self, names: Iterable[str], order: int = 3, prior: float = 0.0, backoff: bool = True):
        if order < 1:
            raise ValueError("order must be at least 1")
        names = [str(n) for n in names]
        self.training = sorted({_clean(n) for n in names if _clean(n)})
        #: words written in lower case inside the originals ("de", "al", "sur"): kept so in new names
        self.particles = {w for n in names for w in n.split()[1:] if w[:1].islower()}
        if not self.training:
            raise ValueError("no names to learn from")
        self.order, self.prior, self.backoff = order, prior, backoff
        self._known = set(self.training)
        alphabet = sorted({c for w in self.training for c in w} | {_BOUNDARY})
        orders = range(order, 0, -1) if backoff else (order,)
        self._models = [_Model(self.training, n, prior, alphabet) for n in orders]

    def _letter(self, word: str, rng: random.Random) -> str | None:
        for model in self._models:
            letter = model.pick(word[-model.order:], rng)
            if letter is not None:
                return letter
        return None

    def raw(self, rng: random.Random, max_length: int = 40) -> str:
        """One generated word, lower case, with no filtering."""
        word = _BOUNDARY * self.order
        while len(word) - self.order <= max_length:
            letter = self._letter(word, rng)
            if letter is None or letter == _BOUNDARY:
                break
            word += letter
        return word[self.order:]

    def generate(self, count: int = 10, *, min_length: int = 3, max_length: int = 14, starts_with: str = "",
                 ends_with: str = "", includes: str = "", excludes: str = "", pattern: str | None = None,
                 allow_existing: bool = False, seed: int | None = None, rng: random.Random | None = None,
                 max_tries: int | None = None) -> list[str]:
        """Up to ``count`` distinct names that pass the filters (fewer if the tries run out).

        Names in the training list are left out unless ``allow_existing``: the point is to invent.
        Filters are case-insensitive; ``excludes`` is a set of letters that must not appear;
        ``pattern`` is a regular expression the (lower-case) name must match.
        """
        rng = rng or random.Random(seed)
        starts_with, ends_with, includes = (_clean(x) for x in (starts_with, ends_with, includes))
        banned = set(_clean(excludes).replace(" ", ""))
        regex = re.compile(pattern) if pattern else None
        out: list[str] = []
        seen: set[str] = set()
        tries = max_tries if max_tries is not None else max(2000, count * 400)
        for _ in range(tries):
            if len(out) >= count:
                break
            word = self.raw(rng, max_length + 1).strip(" -'")
            if (word in seen or not (min_length <= len(word) <= max_length)
                    or (not allow_existing and word in self._known)
                    or not word.startswith(starts_with) or not word.endswith(ends_with) or includes not in word
                    or banned & set(word) or (regex and not regex.search(word)) or "  " in word):
                continue
            seen.add(word)
            out.append(title_case(word, self.particles))
        return out


def _clean(name: str) -> str:
    return " ".join(str(name).replace(_BOUNDARY, "").lower().split())


def title_case(word: str, particles: Iterable[str] = ()) -> str:
    """'saint-étienne sur mer' -> 'Saint-Étienne Sur Mer' ('Saint-Étienne sur Mer' if 'sur' is a
    particle). Letters after an apostrophe stay as they are; the first word is always capitalised."""
    keep = set(particles)
    words = word.split(" ")
    return " ".join(w if i and w in keep else re.sub(r"(^|-)(\w)", lambda m: m.group(1) + m.group(2).upper(), w)
                    for i, w in enumerate(words))


# ---------------------------------------------------------------------------------------------- data
def _read(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _setting_data_dir(settings_dir: Path, setting: str | None) -> Path | None:
    if not setting or not settings_dir.is_dir():
        return None
    for p in [settings_dir / setting, *sorted(settings_dir.iterdir())]:
        if p.is_dir() and p.name.lower() == setting.lower() and (p / "data").is_dir():
            return p / "data"
    return None


class NameBook:
    """The name lists of core (and of a setting), and the species that use them, with cached generators.

    A setting's list with the id of a core list replaces the fields it gives, and adds to or replaces
    its ``lists`` kind by kind (see :func:`merge_lists`). Lists are read the first time they are needed.
    """

    def __init__(self, data_dir: str | Path | None = None, setting: str | None = None,
                 settings_dir: str | Path | None = None, species: dict[str, dict] | None = None):
        self.data_dir = Path(data_dir) if data_dir else DEFAULT_DATA_DIR
        self.settings_dir = Path(settings_dir) if settings_dir else DEFAULT_SETTINGS_DIR
        self.setting = setting
        self.setting_data_dir = _setting_data_dir(self.settings_dir, setting)
        self._species = species
        self._lists: dict[str, dict] | None = None
        self._generators: dict[tuple, MarkovNameGenerator] = {}

    @classmethod
    def from_ruleset(cls, rules) -> "NameBook":
        """The same layers as a ``homebrew_rules.Ruleset`` (and its species)."""
        book = cls(rules.data_dir, None, rules.settings_dir, species=rules.species)
        book.setting, book.setting_data_dir = rules.setting, rules.setting_data_dir
        return book

    def _layers(self) -> list[Path]:
        return [d for d in (self.data_dir, self.setting_data_dir) if d is not None]

    @property
    def lists(self) -> dict[str, dict]:
        if self._lists is None:
            merged: dict[str, dict] = {}
            for layer in self._layers():
                for path in sorted((layer / FOLDER).glob("*.json")):
                    entry = _read(path)
                    merged[entry["id"]] = merge_lists(merged.get(entry["id"], {}), entry)
            self._lists = merged
        return self._lists

    @property
    def species(self) -> dict[str, dict]:
        if self._species is None:
            merged: dict[str, dict] = {}
            for layer in self._layers():
                for path in sorted((layer / "species").glob("*.json")):
                    entry = _read(path)
                    merged[entry["id"]] = {**merged.get(entry["id"], {}), **entry}
            self._species = merged
        return self._species

    def name_list(self, list_id: str) -> dict:
        if list_id not in self.lists:
            raise KeyError(f"no name list '{list_id}' (known: {', '.join(sorted(self.lists)) or 'none'})")
        return self.lists[list_id]

    def kinds(self, list_ids: str | Iterable[str]) -> list[str]:
        """The kinds of names the lists can make, including ``person`` when they have given names."""
        have: set[str] = set()
        for lid in _ids(list_ids):
            have |= {k for k, v in self.name_list(lid).get("lists", {}).items() if v}
        return sorted(have | {k for k, parts in COMPOSITE_KINDS.items() if have & set(parts)})

    def training(self, list_ids: str | Iterable[str], kind: str) -> list[str]:
        """The names of one kind in the given lists (``person`` = male + female + unisex)."""
        names: list[str] = []
        for lid in _ids(list_ids):
            lists = self.name_list(lid).get("lists", {})
            parts = (kind,) if lists.get(kind) and kind not in ("male", "female") else COMPOSITE_KINDS.get(kind, (kind,))
            for part in parts:
                names += lists.get(part, [])
        if not names:
            raise KeyError(f"name list(s) {', '.join(_ids(list_ids))} have no '{kind}' names "
                           f"(they have: {', '.join(self.kinds(list_ids)) or 'none'})")
        return names

    def options(self, list_ids: str | Iterable[str]) -> dict:
        """Generator options: the first list's ``generator`` block (order, prior, lengths)."""
        ids = _ids(list_ids)
        return dict(self.name_list(ids[0]).get("generator", {})) if ids else {}

    def generator(self, list_ids: str | Iterable[str], kind: str, order: int | None = None,
                  prior: float | None = None) -> MarkovNameGenerator:
        opts = self.options(list_ids)
        order = order or opts.get("order", 3)
        prior = opts.get("prior", 0.0) if prior is None else prior
        key = (tuple(_ids(list_ids)), kind, order, prior)
        if key not in self._generators:
            self._generators[key] = MarkovNameGenerator(self.training(list_ids, kind), order=order, prior=prior)
        return self._generators[key]

    def generate(self, list_ids: str | Iterable[str], kind: str = "person", count: int = 10, *,
                 order: int | None = None, prior: float | None = None, **filters) -> list[str]:
        """New names of one kind in the style of the given list(s). ``filters`` go to
        :meth:`MarkovNameGenerator.generate` (``min_length``, ``max_length``, ``starts_with``, ``seed``...)."""
        opts = self.options(list_ids)
        for k in ("min_length", "max_length"):
            if k in opts:
                filters.setdefault(k, opts[k])
        return self.generator(list_ids, kind, order, prior).generate(count, **filters)

    # ---- species
    def species_entry(self, species: str | dict) -> dict:
        if isinstance(species, dict):
            return species
        key = species.strip().lower()
        for s in self.species.values():
            if s["id"].lower() == key or s.get("name", "").lower() == key:
                return s
        raise KeyError(f"no species '{species}'")

    def species_lists(self, species: str | dict, kind: str = "person") -> list[str]:
        """The name list ids a species uses for one kind of name (``settlement_lists`` for settlements)."""
        naming = self.species_entry(species).get("naming") or {}
        if kind == "settlement" and naming.get("settlement_lists"):
            return _ids(naming["settlement_lists"])
        ids = _ids(naming.get("lists", []))
        if not ids:
            raise KeyError(f"species '{self.species_entry(species).get('id')}' has no name list (naming.lists)")
        return ids

    def for_species(self, species: str | dict, kind: str = "person", count: int = 10, **filters) -> list[str]:
        """New names for a species: ``person``, ``male``, ``female``, ``surname``, ``settlement``...
        The species' ``naming.order`` (if any) beats the list's own."""
        entry = self.species_entry(species)
        naming = entry.get("naming") or {}
        if naming.get("order") and "order" not in filters:
            filters["order"] = naming["order"]
        return self.generate(self.species_lists(entry, kind), kind, count, **filters)


def merge_lists(base: dict, override: dict) -> dict:
    """A setting's list over a core list with the same id: fields are replaced, except ``lists`` and
    ``generator``, which are merged kind by kind (so a setting can add settlement names to a core culture)."""
    out = {**base, **override}
    for key in ("lists", "generator"):
        if isinstance(base.get(key), dict) and isinstance(override.get(key), dict):
            out[key] = {**base[key], **override[key]}
    return out


def _ids(list_ids: str | Iterable[str]) -> list[str]:
    return [list_ids] if isinstance(list_ids, str) else list(list_ids)
