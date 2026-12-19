#!/usr/bin/env python3
"""Builds the culture name lists in ``core/data/name_lists/`` from two open datasets.

    python Homebrew/tools/name_lists/build_name_lists.py            # downloads the sources
    python Homebrew/tools/name_lists/build_name_lists.py --cache DIR --max-settlements 3000

Sources (both are downloaded from raw.githubusercontent.com):

* Given names, split into male / female / unisex, for 53 countries and regions: Jörg Michael's
  first-name dictionary (``nam_dict.txt`` from c't magazine 17/2007, about 48,000 names),
  as CSV in https://github.com/MatthiasWinkelmann/firstname-database. License: GNU Free
  Documentation License 1.2 or later.
* Settlement names by country: GeoNames (https://www.geonames.org), "all cities with a population
  > 1000 or seats of admin divisions", as JSON in https://github.com/lutangar/cities.json.
  License: Creative Commons Attribution 4.0.

One list is written per country column of the name dictionary, named after the culture (``italian``,
``japanese``, ``arabic_persian``...), with the settlements of the matching countries. Files that
already exist keep the fields you added by hand (description, more lists, generator options):
only ``lists.male``, ``lists.female``, ``lists.unisex``, ``lists.settlement`` and ``sources`` are
replaced. Lists of your own (another id) are never touched.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import random
import re
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_OUT = HERE.parents[1] / "core" / "data" / "name_lists"
FIRSTNAMES_URL = "https://raw.githubusercontent.com/MatthiasWinkelmann/firstname-database/master/firstnames.csv"
CITIES_URL = "https://raw.githubusercontent.com/lutangar/cities.json/master/cities.json"

SOURCES = {
    "given": {"name": "Jörg Michael's first-name dictionary (c't 17/2007), CSV by Matthias Winkelmann",
              "url": "https://github.com/MatthiasWinkelmann/firstname-database",
              "license": "GNU Free Documentation License 1.2 or later",
              "license_url": "https://www.gnu.org/licenses/old-licenses/fdl-1.2.html"},
    "settlement": {"name": "GeoNames gazetteer (cities over 1,000 people), JSON by lutangar/cities.json",
                   "url": "https://www.geonames.org",
                   "license": "Creative Commons Attribution 4.0",
                   "license_url": "https://creativecommons.org/licenses/by/4.0/"},
}

#: name-dictionary column -> (list id, display name, ISO country codes for settlements, real-world note)
CULTURES: dict[str, tuple[str, str, tuple[str, ...], str]] = {
    "Great Britain": ("english", "English", ("GB",), "Great Britain"),
    "Ireland": ("irish", "Irish", ("IE",), "Ireland"),
    "U.S.A.": ("american", "American", ("US",), "the United States"),
    "Italy": ("italian", "Italian", ("IT",), "Italy"),
    "Malta": ("maltese", "Maltese", ("MT",), "Malta"),
    "Portugal": ("portuguese", "Portuguese", ("PT",), "Portugal"),
    "Spain": ("spanish", "Spanish", ("ES",), "Spain"),
    "France": ("french", "French", ("FR",), "France"),
    "Belgium": ("belgian", "Belgian", ("BE",), "Belgium"),
    "Luxembourg": ("luxembourgish", "Luxembourgish", ("LU",), "Luxembourg"),
    "the Netherlands": ("dutch", "Dutch", ("NL",), "the Netherlands"),
    "East Frisia": ("frisian", "East Frisian", ("NL", "DE"), "East Frisia (settlements: the Netherlands and Germany)"),
    "Germany": ("german", "German", ("DE",), "Germany"),
    "Austria": ("austrian", "Austrian", ("AT",), "Austria"),
    "Swiss": ("swiss", "Swiss", ("CH",), "Switzerland"),
    "Iceland": ("icelandic", "Icelandic", ("IS",), "Iceland"),
    "Denmark": ("danish", "Danish", ("DK",), "Denmark"),
    "Norway": ("norwegian", "Norwegian", ("NO",), "Norway"),
    "Sweden": ("swedish", "Swedish", ("SE",), "Sweden"),
    "Finland": ("finnish", "Finnish", ("FI",), "Finland"),
    "Estonia": ("estonian", "Estonian", ("EE",), "Estonia"),
    "Latvia": ("latvian", "Latvian", ("LV",), "Latvia"),
    "Lithuania": ("lithuanian", "Lithuanian", ("LT",), "Lithuania"),
    "Poland": ("polish", "Polish", ("PL",), "Poland"),
    "Czech Republic": ("czech", "Czech", ("CZ",), "the Czech Republic"),
    "Slovakia": ("slovak", "Slovak", ("SK",), "Slovakia"),
    "Hungary": ("hungarian", "Hungarian", ("HU",), "Hungary"),
    "Romania": ("romanian", "Romanian", ("RO",), "Romania"),
    "Bulgaria": ("bulgarian", "Bulgarian", ("BG",), "Bulgaria"),
    "Bosnia and Herzegovina": ("bosnian", "Bosnian", ("BA",), "Bosnia and Herzegovina"),
    "Croatia": ("croatian", "Croatian", ("HR",), "Croatia"),
    "Kosovo": ("kosovar", "Kosovar", ("XK",), "Kosovo"),
    "Macedonia": ("macedonian", "Macedonian", ("MK",), "North Macedonia"),
    "Montenegro": ("montenegrin", "Montenegrin", ("ME",), "Montenegro"),
    "Serbia": ("serbian", "Serbian", ("RS",), "Serbia"),
    "Slovenia": ("slovenian", "Slovenian", ("SI",), "Slovenia"),
    "Albania": ("albanian", "Albanian", ("AL",), "Albania"),
    "Greece": ("greek", "Greek", ("GR", "CY"), "Greece and Cyprus"),
    "Russia": ("russian", "Russian", ("RU",), "Russia"),
    "Belarus": ("belarusian", "Belarusian", ("BY",), "Belarus"),
    "Moldova": ("moldovan", "Moldovan", ("MD",), "Moldova"),
    "Ukraine": ("ukrainian", "Ukrainian", ("UA",), "Ukraine"),
    "Armenia": ("armenian", "Armenian", ("AM",), "Armenia"),
    "Azerbaijan": ("azerbaijani", "Azerbaijani", ("AZ",), "Azerbaijan"),
    "Georgia": ("georgian", "Georgian", ("GE",), "Georgia"),
    "Kazakhstan/Uzbekistan,etc.": ("central_asian", "Central Asian", ("KZ", "UZ", "KG", "TJ", "TM"),
                                   "Kazakhstan, Uzbekistan, Kyrgyzstan, Tajikistan and Turkmenistan"),
    "Turkey": ("turkish", "Turkish", ("TR",), "Turkey"),
    "Arabia/Persia": ("arabic_persian", "Arabic and Persian",
                      ("SA", "YE", "OM", "AE", "QA", "KW", "BH", "JO", "SY", "LB", "IQ", "IR", "EG", "LY", "TN", "DZ", "MA"),
                      "the Arab world and Iran"),
    "Israel": ("hebrew", "Hebrew", ("IL",), "Israel"),
    "China": ("chinese", "Chinese", ("CN", "TW"), "China and Taiwan"),
    "India/Sri Lanka": ("indian", "Indian", ("IN", "LK"), "India and Sri Lanka"),
    "Japan": ("japanese", "Japanese", ("JP",), "Japan"),
    "Korea": ("korean", "Korean", ("KR", "KP"), "Korea"),
    "Vietnam": ("vietnamese", "Vietnamese", ("VN",), "Vietnam"),
}
GENDER = {"M": "male", "?M": "male", "1M": "male", "F": "female", "?F": "female", "1F": "female", "?": "unisex"}

#: Words that mark administrative units or modern places rather than a settlement's own name.
ADMIN_WORDS = {
    "township", "county", "district", "municipality", "colonia", "fraccionamiento", "ejido", "barrio",
    "base", "station", "estates", "subdivision", "village of", "city of", "census", "unorganized",
    "shi", "xian", "qu", "zhen", "xiang", "cun", "jiedao", "gun", "si", "thi tran", "thị trấn", "huyện",
}


def fetch(url: str, cache: Path | None) -> bytes:
    if cache:
        local = cache / url.rsplit("/", 1)[1]
        if local.is_file():
            return local.read_bytes()
    with urllib.request.urlopen(url, timeout=120) as r:
        data = r.read()
    if cache:
        cache.mkdir(parents=True, exist_ok=True)
        (cache / url.rsplit("/", 1)[1]).write_bytes(data)
    return data


def given_names(raw: bytes) -> dict[str, dict[str, list[str]]]:
    """column -> {"male": [...], "female": [...], "unisex": [...]}, most frequent first."""
    rows = list(csv.reader(io.StringIO(raw.decode("utf-8")), delimiter=";"))
    head = rows[0]
    out: dict[str, dict[str, list[tuple[int, str]]]] = {c: {"male": [], "female": [], "unisex": []} for c in head[2:]}
    for row in rows[1:]:
        if len(row) < 3 or row[1] not in GENDER:
            continue
        name = " ".join(row[0].replace("+", " ").split())
        if not name:
            continue
        for col, freq in zip(head[2:], row[2:]):
            if freq.strip():
                out[col][GENDER[row[1]]].append((-int(freq), name))
    return {c: {g: [n for _, n in sorted(v)] for g, v in kinds.items()} for c, kinds in out.items()}


def good_settlement(name: str) -> bool:
    low = name.lower()
    if not name or len(name) > 24 or len(name.split()) > 3 or re.search(r"[\d(),/\\.\"]", name):
        return False
    words = set(low.split())
    return not (words & ADMIN_WORDS or any(w in low for w in ADMIN_WORDS if " " in w))


def settlements(raw: bytes) -> dict[str, list[str]]:
    by_country: dict[str, list[str]] = {}
    for city in json.loads(raw.decode("utf-8")):
        name = " ".join(str(city.get("name", "")).split())
        if good_settlement(name):
            by_country.setdefault(city["country"], []).append(name)
    return by_country


def build(out_dir: Path, cache: Path | None, max_settlements: int, seed: int = 1) -> list[Path]:
    given = given_names(fetch(FIRSTNAMES_URL, cache))
    towns = settlements(fetch(CITIES_URL, cache))
    out_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for column, (lid, label, countries, where) in CULTURES.items():
        lists = {k: v for k, v in given.get(column, {}).items() if v}
        places = sorted({n for cc in countries for n in towns.get(cc, [])})
        if len(places) > max_settlements:
            places = sorted(random.Random(f"{seed}:{lid}").sample(places, max_settlements))
        if places:
            lists["settlement"] = places
        path = out_dir / f"{lid}.json"
        entry = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        kept_lists = {k: v for k, v in entry.get("lists", {}).items() if k not in ("male", "female", "unisex", "settlement")}
        entry = {
            "id": lid,
            "name": entry.get("name", label),
            "summary": entry.get("summary", f"Real-world {label} names, as used today in {where}."),
            **{k: v for k, v in entry.items() if k not in ("id", "name", "summary", "lists", "sources")},
            "lists": {**lists, **kept_lists},
            "sources": [dict(SOURCES["given"], note=f"column '{column}'"),
                        *([dict(SOURCES["settlement"], note="countries " + ", ".join(countries))] if places else [])],
        }
        path.write_text(json.dumps(entry, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        written.append(path)
    return written


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="folder for the lists (default: core/data/name_lists)")
    ap.add_argument("--cache", type=Path, help="keep the downloaded sources here and reuse them")
    ap.add_argument("--max-settlements", type=int, default=2000, help="most settlement names kept per culture")
    args = ap.parse_args(argv)
    for p in build(args.out, args.cache, args.max_settlements):
        e = json.loads(p.read_text(encoding="utf-8"))
        print(f"{p.name:24} " + ", ".join(f"{k} {len(v)}" for k, v in e["lists"].items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
