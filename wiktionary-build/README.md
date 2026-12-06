# wiktionary-build/ — how the `wiktionary-*` releases are made

English-gloss StarDict dictionaries for every language Lichtung supports,
built from [kaikki.org](https://kaikki.org/dictionary/)'s machine-readable
extracts of English Wiktionary (made by
[wiktextract](https://github.com/tatuylonen/wiktextract)). They're published
as this repo's `wiktionary-YYYY-MM-DD` [Releases](../../../releases), never
committed to git.

Each release holds:

- `wiktionary-<code>-en.zip`: one StarDict folder (`.ifo`, `.idx`, `.dict`,
  `.syn`). The headword language is `<code>`, the definitions are English.
- `manifest.json`: the same shape as the WikDict mirror's manifest, with one
  entry per LingQ language code. Two codes can share one file: `srp` and
  `hrv` use `sh` (Serbo-Croatian), and `zh` and `zh-t` use `zh`.

## What's in a dictionary

- **Entries:** one sense per line, plain text (`sametypesequence=m`), in
  Wiktionary's order. Obsolete, archaic, dated, rare and historical senses
  come last. At most 20 senses per headword.
- **`.syn`:** maps the spellings a reader actually taps to their headwords:
  - inflected forms from Wiktionary's inflection tables;
  - "form of" and "alternative form of" entries;
  - copies with diacritics stripped where real text leaves them out
    (Arabic/Persian/Urdu/Hebrew vowel points, Cyrillic and South Slavic
    stress marks, Latin macrons).
- **`lichtung-sense-layout=lines`** in the `.ifo` tells Lichtung to split
  senses on newlines only. Other StarDict readers ignore the key, and the
  files work in them as normal dictionaries.

## Files here

- `build.py` builds every dictionary in `languages.json` plus
  `manifest.json`. It uses only the Python standard library:
  `python3 build.py --out dist --cache ~/.cache/kaikki`.
- `evaluate.py` reports what share of a language's frequent words each built
  dictionary can look up (coverage numbers are in the app repo's plan doc).
- `languages.json` maps each LingQ language code to its kaikki language
  name(s).

Like `sync.py`, these are copies kept for transparency. The pipeline runs
from the app repo (see `../CLAUDE.md`).

## License

The data is English Wiktionary content, **CC BY-SA 4.0**
(https://creativecommons.org/licenses/by-sa/4.0/). Attribution: English
Wiktionary (en.wiktionary.org) contributors, extracted by wiktextract via
kaikki.org. Every `.ifo` says so in its `description`. The scripts in this
folder are MIT, like the rest of the code here.
