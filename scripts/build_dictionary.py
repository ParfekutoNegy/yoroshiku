"""Build the playable common-noun lookup from a JMdict_e XML gzip."""
import gzip
import json
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from sys import argv
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
CARDS = json.loads((ROOT / "cards.json").read_text(encoding="utf-8"))
CAPACITY = tuple(values[0] for values in CARDS.values())
NOUN = {
    "noun (common) (futsuumeishi)",
    "noun (temporal) (jisoumeishi)",
    "adverbial noun (fukushitekimeishi)",
}
KANA = str.maketrans({chr(i): chr(i - 96) for i in range(0x30A1, 0x30F7)})
SMALL_KANA = {"つ": "っ", "や": "ゃ", "ゆ": "ゅ", "よ": "ょ"}


def reading_variants(reading):
    variants = [""]
    for kana in reading:
        alternatives = (kana, SMALL_KANA[kana]) if kana in SMALL_KANA else (kana,)
        variants = [prefix + variant for prefix in variants for variant in alternatives]
    return variants


PREFIXES = defaultdict(list)
for index, values in enumerate(CARDS.values()):
    variants = dict.fromkeys(variant for reading in values[1:] for variant in reading_variants(reading))
    for variant in variants:
        PREFIXES[variant[0]].append((variant, index))


@lru_cache(maxsize=None)
def playable(word):
    def match(offset, available, count):
        if offset == len(word):
            return count >= 2
        for reading, index in PREFIXES.get(word[offset], ()):
            if available[index] and word.startswith(reading, offset):
                remaining = available[:index] + (available[index] - 1,) + available[index + 1:]
                if match(offset + len(reading), remaining, count + 1):
                    return True
        return False

    return match(0, CAPACITY, 0)


def build(entries):
    words = defaultdict(dict)
    definitions = defaultdict(dict)
    for entry in entries:
        senses = []
        parts = set()
        for sense in entry.findall("sense"):
            parts = {tag.text for tag in sense.findall("pos")} or parts
            if parts & NOUN:
                senses.append((
                    {tag.text for tag in sense.findall("stagr")},
                    {tag.text for tag in sense.findall("stagk")},
                    [tag.text for tag in sense.findall("gloss") if tag.text and tag.get("{http://www.w3.org/XML/1998/namespace}lang", "eng") == "eng"],
                ))
        if not senses:
            continue
        spellings = [(item.findtext("keb"), item.findall("ke_pri")) for item in entry.findall("k_ele")]
        for item in entry.findall("r_ele"):
            reading = item.findtext("reb")
            kana = reading.translate(KANA)
            if not playable(kana):
                continue
            restrictions = {tag.text for tag in item.findall("re_restr")}
            variants = spellings if item.find("re_nokanji") is None and spellings else [(reading, [])]
            for spelling, priority in variants:
                if restrictions and spelling not in restrictions:
                    continue
                meanings = [glosses for rs, ks, glosses in senses if
                            (not rs or reading in rs) and (not ks or spelling in ks)]
                if not meanings:
                    continue
                common = any(tag.text in {"news1", "ichi1", "spec1", "gai1"} for tag in priority + item.findall("re_pri"))
                words[kana][spelling] = common or words[kana].get(spelling, False)
                glosses = next((group for group in meanings if group), [])
                if glosses:
                    definitions[kana].setdefault(spelling, "; ".join(glosses[:2]))
    return {
        kana: sorted(variants, key=lambda word: not variants[word])[:6]
        for kana, variants in sorted(words.items())
    }, definitions, words


with gzip.open(argv[1], "rb") as source:
    result, definitions, priorities = build(ElementTree.parse(source).getroot())
output = ROOT / "nouns.json"
output.write_text(json.dumps(result, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
print(f"{len(result)} readings, {output.stat().st_size} bytes")

# A Japanese explanation may also choose a familiar homophone from the valid spellings.
japanese = {}
for line in (ROOT / "scripts/definitions-ja.tsv").read_text(encoding="utf-8").splitlines():
    kana, spelling, meaning = line.split("\t")
    if spelling in result.get(kana, []):
        japanese[kana] = [spelling, meaning, "ja"]

details = {}
for kana, spellings in result.items():
    if kana in japanese:
        spelling, meaning, language = japanese[kana]
        details[kana] = [spelling, meaning, language, priorities[kana][spelling]]
        continue
    spelling = next((word for word in spellings if word in definitions[kana]), spellings[0])
    details[kana] = [spelling, definitions[kana].get(spelling, ""), "en", priorities[kana][spelling]]

details_file = Path(argv[2]) if len(argv) > 2 else ROOT / "word-details-source.json"
details_file.write_text(json.dumps(details, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
print(f"{len(japanese)} Japanese explanations, {sum(bool(v[1]) for v in details.values())} total")
