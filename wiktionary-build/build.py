#!/usr/bin/env python3
"""Build English-gloss StarDict dictionaries from kaikki.org's Wiktionary extracts.

One dictionary per entry in languages.json. Each is a folder
``wiktionary-<slug>-en/`` holding ``.ifo``/``.idx``/``.dict``/``.syn``,
zipped as ``wiktionary-<slug>-en.zip``, plus one ``manifest.json`` for the
whole set in the same shape as the WikDict mirror's (``WikDictManifest`` in
LingQKit), so the app's catalog code reads both.

Entry format (``sametypesequence=m``): one sense per line, plain text, in
Wiktionary's own order with obsolete/archaic/rare senses moved last. The
``.ifo`` carries ``lichtung-sense-layout=lines`` so the app splits senses on
newlines only; older app versions ignore that key and still get usable
(comma-split) hints.

``.syn`` maps every spelling a reader might tap to its headword(s):
inflected forms from Wiktionary's inflection tables, "form of"/"alternative
form of" entries, and diacritic-folded copies (see ``FOLDS``) of headwords
and forms for scripts whose dictionary spellings carry marks running text
leaves out.

Stdlib only. Usage:
    python3 build.py --out dist/wiktionary [--cache DIR] [--only de,es]
See docs/wiktionary-dictionaries-plan.md.
"""
import argparse
import datetime
import gzip
import hashlib
import io
import json
import os
import struct
import sys
import unicodedata
import urllib.parse
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
KAIKKI = "https://kaikki.org/dictionary"
SENSE_LAYOUT_KEY = "lichtung-sense-layout"
MAX_SENSES = 20
MAX_TARGETS_PER_SYN = 8
# Fail the build rather than publish a dictionary whose form table an iPhone
# can't index at import (Finnish's possessive tables alone reach ~25M rows;
# see "excludeFormTags" in languages.json).
MAX_SYN_RECORDS = 6_000_000
LOW_PRIORITY_TAGS = {"obsolete", "archaic", "dated", "rare", "historical"}
SKIP_FORM_TAGS = {"table-tags", "inflection-template", "class", "romanization", "transliteration"}

LATIN_VOWELS = set("aeiouyAEIOUYæøåÆØÅ")
CYRILLIC_VOWELS = set("аеёиоуыэюяіїєѣАЕЁИОУЫЭЮЯІЇЄѢ")
SYLLABIC = set("rRрР")
# Marks stripped only when sitting on a vowel (or syllabic r), so lexical
# letters built from the same combining marks survive: Macedonian ѓ/ќ and
# Serbo-Croatian ć are consonant + U+0301, Czech/Slovene č is consonant + caron.
STRESS_MARKS = {"̀", "́", "̂", "̃", "̄", "̏", "̑"}
ARABIC_POINTS = {chr(c) for c in range(0x064B, 0x0660)} | {"ٰ"}
HEBREW_POINTS = ({chr(c) for c in range(0x0591, 0x05BE)} | {"ֿ", "ׁ", "ׂ", "ׄ", "ׅ", "ׇ"})


def fold_stress(text):
    out = []
    for ch in unicodedata.normalize("NFD", text):
        if ch in STRESS_MARKS and out and (out[-1] in LATIN_VOWELS or out[-1] in CYRILLIC_VOWELS or out[-1] in SYLLABIC):
            continue
        out.append(ch)
    return unicodedata.normalize("NFC", "".join(out))


def fold_points(text):
    return unicodedata.normalize(
        "NFC", "".join(ch for ch in unicodedata.normalize("NFD", text) if ch not in ARABIC_POINTS and ch not in HEBREW_POINTS))


def fold_macrons(text):
    return unicodedata.normalize(
        "NFC", "".join(ch for ch in unicodedata.normalize("NFD", text) if ch not in ("̄", "̆")))


FOLDS = {"stress": fold_stress, "points": fold_points, "macrons": fold_macrons}


def kaikki_url(name):
    folder = urllib.parse.quote(name)
    filename = urllib.parse.quote("kaikki.org-dictionary-" + name.replace(" ", "").replace("-", "") + ".jsonl")
    return f"{KAIKKI}/{folder}/{filename}"


def open_kaikki(name, cache_dir):
    """Yields JSONL lines for one kaikki language, caching the gzip body."""
    path = None
    if cache_dir:
        os.makedirs(cache_dir, exist_ok=True)
        path = os.path.join(cache_dir, name.replace(" ", "_") + ".jsonl.gz")
        if os.path.exists(path) and os.path.getsize(path) > 0:
            return gzip.open(path, "rt", encoding="utf-8")
    request = urllib.request.Request(kaikki_url(name), headers={"Accept-Encoding": "gzip", "User-Agent": "lichtung-dictionaries-build"})
    response = urllib.request.urlopen(request, timeout=120)
    if response.headers.get("Content-Encoding") != "gzip":
        raise RuntimeError(f"{name}: kaikki did not serve gzip")
    if path is None:
        return io.TextIOWrapper(gzip.GzipFile(fileobj=response), encoding="utf-8")
    tmp = path + ".part"
    with open(tmp, "wb") as fh:
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)
    os.replace(tmp, path)
    return gzip.open(path, "rt", encoding="utf-8")


def clean_gloss(text):
    return " ".join(text.replace("\n", " ").split()).strip()


def is_form_of(sense):
    tags = sense.get("tags", [])
    return "form_of" in sense or "alt_of" in sense or "form-of" in tags or "alt-of" in tags


def collect(lines, lemmas, forms, names, exclude_form_tags):
    """Fold one kaikki JSONL stream into ``lemmas`` (headword -> [glosses]),
    ``forms`` (spelling -> {headword}) and ``names`` (headwords whose every
    sense came from a proper-noun entry)."""
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        word = (entry.get("word") or "").strip()
        if not word or "\n" in word:
            continue
        normal, low = [], []
        for sense in entry.get("senses", []):
            if is_form_of(sense):
                for target in sense.get("form_of", []) + sense.get("alt_of", []):
                    target_word = (target.get("word") or "").strip()
                    if target_word and target_word != word:
                        forms.setdefault(word, set()).add(target_word)
                continue
            glosses = sense.get("glosses")
            if not glosses or "no-gloss" in sense.get("tags", []):
                continue
            gloss = clean_gloss(glosses[-1])
            if not gloss:
                continue
            (low if LOW_PRIORITY_TAGS & set(sense.get("tags", [])) else normal).append(gloss)
        is_name = entry.get("pos") == "name"
        if is_name:
            # Proper-noun senses never outrank a common word's: "Ran" (a
            # given name) and "Casas" (a surname) share a lookup key with
            # "ran"/"casas".
            normal, low = [], normal + low
        senses = normal + low
        if not senses:
            continue
        if is_name:
            if word not in lemmas:
                names.add(word)
        else:
            names.discard(word)
        bucket = lemmas.setdefault(word, [])
        for gloss in senses:
            if gloss not in bucket:
                bucket.append(gloss)
        for form in entry.get("forms", []):
            tags = set(form.get("tags", []))
            if SKIP_FORM_TAGS & tags or exclude_form_tags & tags:
                continue
            spelling = (form.get("form") or "").strip()
            if not spelling or spelling == word or " " in spelling or len(spelling) > 60 or spelling in ("-", "—"):
                continue
            forms.setdefault(spelling, set()).add(word)


def stardict_key(word):
    """StarDict's own sort order: ASCII-case-insensitive byte compare, then
    plain byte compare (stardict_strcmp). Other readers binary-search on it."""
    raw = word.encode("utf-8")
    return (raw.lower(), raw)


def build_one(spec, out_dir, cache_dir, snapshot):
    slug = spec["slug"]
    lemmas, forms, names = {}, {}, set()
    exclude_form_tags = set(spec.get("excludeFormTags", []))
    for name in spec["kaikki"]:
        with open_kaikki(name, cache_dir) as lines:
            collect(lines, lemmas, forms, names, exclude_form_tags)

    # A name-only headword whose lowercase spelling is also an ordinary word
    # or form would be a headword hit ahead of it at lookup (keys are
    # case-folded), so it goes. Names with no such clash stay ("Berlin").
    common = {w.lower() for w in lemmas if w not in names} | {f.lower() for f in forms}
    for word in [w for w in names if w.lower() in common]:
        del lemmas[word]

    headwords = sorted(lemmas, key=stardict_key)
    ordinal = {w: i for i, w in enumerate(headwords)}

    syn = {}

    def add_syn(spelling, target):
        if target not in ordinal or spelling == target:
            return
        targets = syn.setdefault(spelling, [])
        if ordinal[target] not in targets and len(targets) < MAX_TARGETS_PER_SYN:
            targets.append(ordinal[target])

    for spelling, targets in forms.items():
        for target in sorted(targets):
            if target in ordinal:
                add_syn(spelling, target)
            else:
                # "form of" pointing at another form of a headword (rare):
                # follow one hop.
                for hop in sorted(forms.get(target, ())):
                    add_syn(spelling, hop)

    for fold_name in spec.get("fold", []):
        fold = FOLDS[fold_name]
        for headword in headwords:
            folded = fold(headword)
            if folded != headword and folded not in ordinal:
                add_syn(folded, headword)
        for spelling, ordinals in list(syn.items()):
            folded = fold(spelling)
            if folded != spelling and folded not in ordinal:
                for o in ordinals:
                    add_syn(folded, headwords[o])

    base = f"wiktionary-{slug}-en"
    folder = os.path.join(out_dir, base)
    os.makedirs(folder, exist_ok=True)

    dict_bytes = bytearray()
    idx = bytearray()
    for headword in headwords:
        body = "\n".join(lemmas[headword][:MAX_SENSES]).encode("utf-8")
        idx += headword.encode("utf-8") + b"\0" + struct.pack(">II", len(dict_bytes), len(body))
        dict_bytes += body
    total_syn = sum(len(v) for v in syn.values())
    if total_syn > MAX_SYN_RECORDS:
        raise RuntimeError(f"{slug}: {total_syn} .syn records exceeds {MAX_SYN_RECORDS}; "
                           "add excludeFormTags in languages.json")
    syn_bytes = bytearray()
    syn_count = 0
    for spelling in sorted(syn, key=stardict_key):
        for o in syn[spelling]:
            syn_bytes += spelling.encode("utf-8") + b"\0" + struct.pack(">I", o)
            syn_count += 1

    names = " / ".join(spec["kaikki"])
    ifo = "\n".join([
        "StarDict's dict ifo file",
        "version=3.0.0",
        f"bookname=Wiktionary {spec['kaikki'][0]}-English",
        f"wordcount={len(headwords)}",
        f"synwordcount={syn_count}",
        f"idxfilesize={len(idx)}",
        "sametypesequence=m",
        f"{SENSE_LAYOUT_KEY}=lines",
        "author=Wiktionary contributors",
        "website=https://en.wiktionary.org",
        f"description=English Wiktionary entries for {names}, extracted by wiktextract (kaikki.org, snapshot {snapshot}) "
        "and converted for Lichtung (https://lichtung.xyz). License: CC BY-SA 4.0 "
        "https://creativecommons.org/licenses/by-sa/4.0/",
        f"date={snapshot}",
    ]) + "\n"

    with open(os.path.join(folder, base + ".ifo"), "w", encoding="utf-8") as fh:
        fh.write(ifo)
    for ext, data in ((".idx", idx), (".dict", dict_bytes), (".syn", syn_bytes)):
        with open(os.path.join(folder, base + ext), "wb") as fh:
            fh.write(data)

    zip_path = os.path.join(out_dir, base + ".zip")
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for ext in (".ifo", ".idx", ".dict", ".syn"):
            zf.write(os.path.join(folder, base + ext), f"{base}/{base}{ext}")
    with open(zip_path, "rb") as fh:
        sha256 = hashlib.sha256(fh.read()).hexdigest()
    stats = {"slug": slug, "headwords": len(headwords), "synEntries": syn_count,
             "senses": sum(min(len(v), MAX_SENSES) for v in lemmas.values()),
             "zipBytes": os.path.getsize(zip_path), "sha256": sha256, "filename": base + ".zip"}
    print(json.dumps(stats), flush=True)
    return stats


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True)
    parser.add_argument("--cache", help="keep kaikki downloads here for reruns")
    parser.add_argument("--languages", default=os.path.join(HERE, "languages.json"))
    parser.add_argument("--only", help="comma-separated slugs")
    parser.add_argument("--snapshot", default=datetime.date.today().isoformat(),
                        help="date stamped into each .ifo (the kaikki download date)")
    args = parser.parse_args()

    specs = json.load(open(args.languages, encoding="utf-8"))["dictionaries"]
    if args.only:
        wanted = set(args.only.split(","))
        specs = [s for s in specs if s["slug"] in wanted]
    os.makedirs(args.out, exist_ok=True)

    stats_path = os.path.join(args.out, "build-stats.json")
    stats = json.load(open(stats_path)) if os.path.exists(stats_path) else {}
    failures = []
    for spec in specs:
        try:
            stats[spec["slug"]] = build_one(spec, args.out, args.cache, args.snapshot)
        except Exception as error:  # one language failing shouldn't sink the rest
            print(f"{spec['slug']} FAILED: {error}", file=sys.stderr, flush=True)
            failures.append(spec["slug"])
        with open(stats_path, "w") as fh:
            json.dump(stats, fh, indent=1, sort_keys=True)

    all_specs = json.load(open(args.languages, encoding="utf-8"))["dictionaries"]
    pairs = []
    for spec in all_specs:
        s = stats.get(spec["slug"])
        if not s:
            continue
        for code in spec["codes"]:
            pairs.append({"source": code, "target": "en", "filename": s["filename"], "sizeBytes": s["zipBytes"],
                          "sha256": s["sha256"], "headwords": s["headwords"], "forms": s["synEntries"]})
    manifest = {
        "generatedAt": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "license": "CC BY-SA 4.0 (https://creativecommons.org/licenses/by-sa/4.0/)",
        "attribution": "Definitions from English Wiktionary (en.wiktionary.org) contributors, CC BY-SA 4.0, "
                       "extracted by wiktextract via kaikki.org.",
        "sourceListing": KAIKKI + "/",
        "pairs": pairs,
    }
    with open(os.path.join(args.out, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)
    if failures:
        print("FAILED: " + ",".join(failures), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
