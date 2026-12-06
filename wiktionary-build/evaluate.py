#!/usr/bin/env python3
"""Coverage check for built StarDict dictionaries, the way the app looks words up.

For each dictionary, reads ``.idx`` + ``.syn`` and asks: of a language's
frequency-ranked words, what share resolve to an entry? Keys are compared
lowercased + NFC, which approximates ``VocabStore.matchKey``. Reports the
share of running text covered, and type coverage per frequency band with
words that are also common English left out (names and code-switching
noise). The 5k-20k band is the one that matters most: roughly what an
intermediate reader taps.

Frequency lists are ``word<TAB>frequency`` files, highest first, named
``<code>.tsv`` (one is needed for English, ``en.tsv``). The numbers in
docs/wiktionary-dictionaries-plan.md came from wordfreq's ``best`` lists:
    python3 -c "import wordfreq; ..."   # see the plan doc's Reproduce section

Usage: python3 evaluate.py --dist dist/wiktionary --freq DIR [--only de,es]
"""
import argparse
import json
import os
import unicodedata

BANDS = [(0, 1000), (1000, 5000), (5000, 20000), (20000, 50000)]
# Dictionary slug -> the frequency list to test it against.
FREQ_CODE = {"sh": "sh", "no": "nb", "tl": "fil", "hk": None}


def words(path, tail):
    data = open(path, "rb").read()
    out, i = [], 0
    while i < len(data):
        j = data.index(b"\0", i)
        out.append(data[i:j].decode("utf-8", "replace"))
        i = j + 1 + tail
    return out


INVISIBLE = dict.fromkeys(c for c in range(0x110000) if unicodedata.category(chr(c)) == "Cf")


def key(text):
    """Approximates VocabStore.matchKey: NFC, lowercase, curly apostrophe
    folded, format characters (ZWNJ, ZWJ, ...) stripped. Also writes a
    word-final Greek sigma as ς, as page text does (frequency lists case-fold
    it to σ)."""
    text = unicodedata.normalize("NFC", text).lower().replace("\u2019", "'").translate(INVISIBLE)
    return text[:-1] + "ς" if text.endswith("σ") else text


def evaluate(folder, freq_path, english):
    base = os.path.basename(folder)
    keys = {key(w) for w in words(os.path.join(folder, base + ".idx"), 8)}
    syn_path = os.path.join(folder, base + ".syn")
    if os.path.exists(syn_path):
        keys |= {key(w) for w in words(syn_path, 4)}
    order, freq = [], {}
    for line in open(freq_path, encoding="utf-8"):
        w, f = line.rstrip("\n").split("\t")
        k = key(w)
        if k not in freq:
            order.append(k)
            freq[k] = 0.0
        freq[k] += float(f)
    total = sum(freq.values())
    result = {"running_text": round(sum(freq[k] for k in order if k in keys) / total, 3)}
    for lo, hi in BANDS:
        band = [k for k in order[lo:hi] if k not in english]
        if band:
            result[f"{lo // 1000}k-{hi // 1000}k"] = round(sum(1 for k in band if k in keys) / len(band), 3)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist", required=True)
    parser.add_argument("--freq", required=True)
    parser.add_argument("--only")
    args = parser.parse_args()
    english = set()
    en_path = os.path.join(args.freq, "en.tsv")
    if os.path.exists(en_path):
        for i, line in enumerate(open(en_path, encoding="utf-8")):
            if i >= 30000:
                break
            english.add(line.split("\t")[0].lower())
    only = set(args.only.split(",")) if args.only else None
    results = {}
    for name in sorted(os.listdir(args.dist)):
        folder = os.path.join(args.dist, name)
        if not (name.startswith("wiktionary-") and os.path.isdir(folder)):
            continue
        slug = name[len("wiktionary-"):-len("-en")]
        if only and slug not in only:
            continue
        code = FREQ_CODE.get(slug, slug)
        freq_path = os.path.join(args.freq, f"{code}.tsv") if code else None
        if not freq_path or not os.path.exists(freq_path):
            continue
        results[slug] = evaluate(folder, freq_path, english if slug != "en" else set())
        print(slug, json.dumps(results[slug]), flush=True)
    return results


if __name__ == "__main__":
    main()
