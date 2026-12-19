"""Name lists and the Markov name generator (homebrew_rules.names)."""
import json
from pathlib import Path

import pytest

from homebrew_rules import schemas
from homebrew_rules.names import MarkovNameGenerator, NameBook, title_case

CORE_DATA = Path(__file__).resolve().parents[1] / "data"
TOWNS = ["Ashford", "Ashbury", "Bradford", "Bramley", "Burford", "Chesterfield", "Cranbury", "Dunford",
         "Elmbury", "Fairford", "Glenbury", "Hartford", "Henley", "Kingsbury", "Lambley", "Milford",
         "Newbury", "Oakley", "Oxford", "Radley", "Salford", "Shelley", "Stanford", "Westbury"]


def test_generator_invents_new_names_in_style():
    gen = MarkovNameGenerator(TOWNS, order=2)
    names = gen.generate(10, seed=1, min_length=4, max_length=12)
    assert len(names) == 10 and len(set(names)) == 10
    assert not {n.lower() for n in names} & {t.lower() for t in TOWNS}        # all new
    assert all(n[0].isupper() and 4 <= len(n) <= 12 for n in names)
    assert names == MarkovNameGenerator(TOWNS, order=2).generate(10, seed=1, min_length=4, max_length=12)


def test_generator_filters_and_backoff():
    gen = MarkovNameGenerator(TOWNS, order=3)
    assert all(n.endswith("ford") for n in gen.generate(5, seed=2, ends_with="ford"))
    assert all(n.startswith("B") for n in gen.generate(5, seed=2, starts_with="b", allow_existing=True))
    assert all("y" not in n.lower() for n in gen.generate(5, seed=2, excludes="y", allow_existing=True))
    assert len(MarkovNameGenerator(["ab"], order=4, backoff=False).generate(3, min_length=1, allow_existing=True)) == 1
    with pytest.raises(ValueError):
        MarkovNameGenerator([])


def test_title_case():
    assert title_case("saint-étienne sur mer") == "Saint-Étienne Sur Mer"
    assert title_case("o'neill") == "O'neill"
    assert title_case("râu de sus", {"de"}) == "Râu de Sus"
    assert MarkovNameGenerator(["Vila de Rei", "Vila Nova"]).particles == {"de"}


def _layer(root, rel, entry):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(entry), encoding="utf-8")


@pytest.fixture
def book(tmp_path):
    data, setting = tmp_path / "core" / "data", tmp_path / "settings" / "Test" / "data"
    _layer(data, "name_lists/townish.json", {"id": "townish", "name": "Townish",
                                             "lists": {"male": ["Albert", "Alfred", "Arthur", "Bernard", "Edward", "Edmund",
                                                                "Harold", "Herbert", "Leonard", "Richard", "Robert", "Walter"],
                                                       "female": ["Alice", "Agnes", "Beatrice", "Edith", "Eleanor", "Emma",
                                                                  "Florence", "Grace", "Harriet", "Mabel", "Matilda", "Rose"]}})
    _layer(setting, "name_lists/townish.json", {"id": "townish", "lists": {"settlement": TOWNS}, "generator": {"order": 2}})
    _layer(setting, "species/hobs.json", {"id": "hobs", "name": "Hobs", "naming": {"lists": ["townish"]}})
    _layer(setting, "species/nameless.json", {"id": "nameless", "name": "Nameless"})
    return NameBook(data, "Test", tmp_path / "settings")


def test_setting_list_extends_core_list(book):
    assert set(book.kinds("townish")) >= {"male", "female", "person", "settlement"}
    assert len(book.generate("townish", "settlement", 5, seed=3)) == 5
    core_only = NameBook(book.data_dir, None, book.settings_dir)
    with pytest.raises(KeyError, match="no 'settlement' names"):
        core_only.generate("townish", "settlement", 3)


def test_species_names(book):
    assert len(book.for_species("Hobs", "female", 4, seed=4)) == 4
    assert len(book.for_species("hobs", "settlement", 4, seed=4)) == 4
    with pytest.raises(KeyError, match="no name list"):
        book.for_species("nameless", "male", 3)


@pytest.mark.skipif(not (CORE_DATA / "name_lists").is_dir(), reason="no bundled name lists")
def test_bundled_lists_are_valid_and_generate():
    files = sorted((CORE_DATA / "name_lists").glob("*.json"))
    assert len(files) >= 50
    for path in files:
        entry = json.loads(path.read_text(encoding="utf-8"))
        assert entry["id"] == path.stem
        assert schemas.validate(entry, "name_list") is None, path.name
    book = NameBook(CORE_DATA, None)
    assert len(book.generate("italian", "female", 5, seed=5)) == 5
    assert len(book.generate(["japanese", "korean"], "settlement", 5, seed=5)) == 5
