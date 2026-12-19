# Culture name lists and the name generator

Species name their people and settlements in the style of a culture. A **name list**
(`<layer>/name_lists/<id>.json`, schema `core/schemas/name_list.schema.json`) holds the names of one
culture, real or invented, by kind. A **species** picks its lists in its `naming` field. The generator in
`core/homebrew_rules/names.py` learns from the lists and makes new names in the same style.

```json
// settings/Elerin/data/species/kasun.json (extract)
"naming": {
  "lists": ["romanian", "hungarian"],          // people: the two cultures blended
  "settlement_lists": ["romanian"],            // optional: settlements from other lists
  "order": 3,                                  // optional: overrides the lists' own
  "notes": "A given name, then the family's: *Mira of the Varga*."
}
```

```python
from homebrew_rules.names import NameBook, MarkovNameGenerator

book = NameBook(setting="Elerin")                       # core/data + settings/Elerin/data
book.for_species("kasun", "settlement", count=5)        # ['Bănicești', 'Reciu', ...]
book.for_species("kasun", "female", count=5, seed=7)    # same seed, same names
book.generate("japanese", "male", 5, starts_with="ta", max_length=8)
book.generate(["norwegian", "icelandic"], "settlement", 5)   # blend two lists
book = NameBook.from_ruleset(rules)                     # same layers and species as a Ruleset

MarkovNameGenerator(["Ashford", "Bradford", ...], order=2).generate(10, ends_with="ford")
```

Kinds: `male`, `female`, `unisex`, `surname`, `settlement`, `region`, plus any key you add to a list
(`river`, `tavern`, `clan`...). `person` mixes male, female and unisex names; `male` and `female` also
use the unisex ones. A setting's list with the id of a core list adds to it kind by kind, so
`settings/Elerin/data/name_lists/romanian.json` with only `{"id": "romanian", "lists": {"river": [...]}}`
gives the Romanian culture river names in Elerin only.

Generator options (in a list's `generator`, or as arguments): `order` (letters of memory: 2 loose,
3 default, 4-5 close to the originals; a list of a few dozen names needs 2), `prior` (a little noise,
default 0), `min_length`, `max_length`. Filters: `starts_with`, `ends_with`, `includes`, `excludes`
(letters), `pattern` (regex), `allow_existing` (by default names already in the list are left out),
`seed`.

## The bundled lists

`build_name_lists.py` writes 54 real-world cultures to `core/data/name_lists/` (about 2.4 MB):

```bash
python Homebrew/tools/name_lists/build_name_lists.py                   # downloads the sources
python Homebrew/tools/name_lists/build_name_lists.py --max-settlements 4000
```

It keeps what you add to its files by hand (description, other kinds, generator options) and never
touches lists with other ids. The cultures follow the columns of the given-name dictionary:

english, irish, american, italian, maltese, portuguese, spanish, french, belgian, luxembourgish, dutch,
frisian, german, austrian, swiss, icelandic, danish, norwegian, swedish, finnish, estonian, latvian,
lithuanian, polish, czech, slovak, hungarian, romanian, bulgarian, bosnian, croatian, kosovar,
macedonian, montenegrin, serbian, slovenian, albanian, greek, russian, belarusian, moldovan, ukrainian,
armenian, azerbaijani, georgian, central_asian, turkish, arabic_persian, hebrew, chinese (unisex given
names only), indian, japanese, korean, vietnamese.

Each has male, female and (where there are any) unisex given names, and up to 2,000 settlement names.
Small countries have few settlements (Iceland 34, Montenegro 41, Kosovo 64, Malta 69): blend them with a
neighbour, or use `order: 2`.

| Source | What | License |
| --- | --- | --- |
| [Jörg Michael's first-name dictionary](https://github.com/MatthiasWinkelmann/firstname-database) (c't 17/2007, CSV by Matthias Winkelmann) | about 46,000 given names, male / female / unisex, with their frequency in 53 countries and regions | GNU Free Documentation License 1.2+ |
| [GeoNames](https://www.geonames.org), via [lutangar/cities.json](https://github.com/lutangar/cities.json) | every place with over 1,000 people, by country | CC BY 4.0 |

Each list names its sources and licenses in `sources`, which the editor shows. Both licenses allow
copying and changes. CC BY asks for credit to GeoNames; the GFDL asks that copies you hand on to
others keep the license notice (and a copy of the license text). For a home campaign nothing more is needed.

## Other sources looked at

| Source | Why not bundled |
| --- | --- |
| [Tw1ddle/markov-namegen](https://github.com/Tw1ddle/MarkovNameGenerator) presets | 150 lists (Roman places, English towns, Norse gods, Tolkienesque names, Icelandic, Japanese...), good for fantasy flavour, but given names are not split by sex and the lists' own license is unclear (library MIT, demo CC BY-NC). Fine to paste into a list of your own for personal use. |
| [sigpwned/popular-names-by-country-dataset](https://github.com/sigpwned/popular-names-by-country-dataset) | CC0, forenames and surnames for 106 countries, but only about 20 names each: too few to train on. A good start for a `surname` list. |
| [ftomassetti/namegen-data](https://github.com/ftomassetti/namegen-data) | city names for 8 countries, a few dozen given names for 8 cultures. Covered by the bundled sources. |
| [philipperemy/name-dataset](https://github.com/philipperemy/name-dataset) | 491 million names by country, taken from a leak of Facebook data. Not used. |
| [uinames](https://github.com/thm/uinames) | 59 regions with male, female and surnames, but under exclusive copyright. |
| Behind the Name, Fantasy Name Generators | not free to copy. |

## The generator

No Python library fitted: [markovname](https://pypi.org/project/markovname), [namemaker](https://pypi.org/project/namemaker),
[markov-word-generator](https://github.com/ggouzi/markov-word-generator) and [markovify](https://pypi.org/project/markovify/)
(word level, for sentences) are small or unmaintained, and the best design, Sam Twidale's
[markov-namegen](https://github.com/Tw1ddle/markov-namegen-lib) (MIT), is written in Haxe. `names.py` is a
standard-library Python version of the same method, from Jeffrey Lund's article
[Names from a high order Markov Process and a simplified Katz back-off scheme](https://roguebasin.com/index.php/Names_from_a_high_order_Markov_Process_and_a_simplified_Katz_back-off_scheme):
character models of order *n* down to 1, each asked in turn until one knows the last letters, and an
optional Dirichlet prior. Words that are lower case inside the originals ("de", "al", "sur") stay lower
case in new names.
