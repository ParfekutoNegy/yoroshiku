"""Create Japanese game explanations from JMdict glosses and a jawiktionary extract."""
import argparse
from collections import defaultdict
import gzip
import json
from pathlib import Path
import re
from urllib.parse import quote


ROOT = Path(__file__).resolve().parents[1]
HIRAGANA = str.maketrans({chr(i): chr(i - 96) for i in range(0x30A1, 0x30F7)})
JAPANESE = re.compile(r"[ぁ-ゖァ-ヺ一-龯々]")
ROMAN = re.compile(r"[A-Za-z]")
READING = re.compile(r"^（([ぁ-ゖァ-ヺー、・ /]+)）")
LOW_QUALITY = re.compile(r"^(?:参照|同じ|異表記|異体字|古い表記|旧字体)|[{}<>]")

def normalize(kana):
    return kana.translate(HIRAGANA)


def read_wiktionary(path, details):
    all_readings = defaultdict(set)
    for kana, (word, *_unused) in details.items():
        all_readings[word].add(kana)
    matches = {}
    with gzip.open(path, "rt", encoding="utf-8") as source:
        for line in source:
            entry = json.loads(line)
            word = entry.get("word")
            if entry.get("lang_code") != "ja" or entry.get("pos") != "noun" or word not in all_readings:
                continue
            forms = {normalize(form["form"]) for form in entry.get("forms", [])
                     if "transliteration" in form.get("tags", [])}
            for sense in entry.get("senses", []):
                if sense.get("alt_of") or sense.get("form_of") or set(sense.get("tags", [])) & {"archaic", "obsolete", "abbreviation", "misspelling"}:
                    continue
                for gloss in sense.get("glosses", []):
                    gloss = " ".join(gloss.split())
                    prefix = READING.match(gloss)
                    specific = set(re.split(r"[、・ /]+", normalize(prefix[1]))) if prefix else forms
                    gloss = gloss[prefix.end():].strip() if prefix else gloss
                    if not 3 <= len(gloss) <= 110 or not JAPANESE.search(gloss) or LOW_QUALITY.search(gloss):
                        continue
                    for kana in all_readings[word]:
                        if (specific and kana in specific) or (not specific and len(all_readings[word]) == 1):
                            matches.setdefault(kana, gloss)
    return matches


def translate(details, missing, model_path):
    import ctranslate2
    import sentencepiece

    model = ctranslate2.Translator(str(model_path / "model"), compute_type="int8", intra_threads=5)
    tokens = sentencepiece.SentencePieceProcessor(model_file=str(model_path / "sentencepiece.model"))
    meanings = [details[kana][1] for kana in missing]
    parts = [meaning.split("; ", 1) for meaning in meanings]
    prompts = [piece for row in parts for piece in row]
    results = model.translate_batch(
        tokens.encode(prompts, out_type=str),
        beam_size=3, max_batch_size=96, max_decoding_length=80,
    )
    translated = iter([tokens.decode(item.hypotheses[0]).strip() for item in results])
    answers = {}
    for kana, row in zip(missing, parts):
        japanese = [next(translated) for _ in row]
        candidates = [text.rstrip("。") for text in japanese if JAPANESE.search(text) and not ROMAN.search(text)]
        if candidates:
            answers[kana] = "／".join(dict.fromkeys(candidates))
        else:
            mixed = next((text for text in japanese if JAPANESE.search(text)), "")
            if mixed:
                answers[kana] = mixed
    return answers


def load_overrides():
    rows = {}
    for path in [ROOT / "scripts" / "definitions-ja-overrides.tsv"]:
        if path.exists():
            for line in path.read_text().splitlines():
                kana, meaning = line.split("\t")
                rows[kana] = meaning
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path, help="JMdict-derived word details")
    parser.add_argument("wiktionary", type=Path, help="Japanese Wiktextract gzip")
    parser.add_argument("model", type=Path, help="extracted Argos en_ja model directory")
    parser.add_argument("--cache", type=Path, help="optional disposable translation cache for the same sources")
    parser.add_argument("--omit-unresolved", action="store_true", help="omit new readings without a Japanese definition")
    args = parser.parse_args()
    details = json.loads(args.source.read_text())
    wiktionary = read_wiktionary(args.wiktionary, details)
    overrides = load_overrides()
    missing = [kana for kana, (_, _, language) in details.items()
               if language != "ja" and kana not in wiktionary and kana not in overrides]
    translated = json.loads(args.cache.read_text()) if args.cache and args.cache.exists() else {}
    pending = [kana for kana in missing if kana not in translated]
    if pending:
        print(f"Japanese dictionary matches: {len(wiktionary)}; translating {len(pending)}", flush=True)
        translated.update(translate(details, pending, args.model))
        if args.cache:
            args.cache.write_text(json.dumps(translated, ensure_ascii=False) + "\n")
    sources = set()
    unresolved = []
    for kana, (word, meaning, lang) in details.items():
        if lang == "ja":
            continue
        if kana in overrides:
            meaning = overrides[kana]
        elif kana in wiktionary:
            meaning = wiktionary[kana]
            sources.add(word)
        else:
            meaning = translated.get(kana, "")
            if not meaning or ROMAN.search(meaning):
                unresolved.append((kana, word, details[kana][1], meaning))
        details[kana] = [word, meaning, "ja"]

    if unresolved and not args.omit_unresolved:
        for row in unresolved:
            print("\t".join(row))
        raise SystemExit(f"{len(unresolved)} translations need review")
    if unresolved:
        nouns_path = ROOT / "nouns.json"
        nouns = json.loads(nouns_path.read_text())
        for kana, *_ in unresolved:
            del details[kana]
            del nouns[kana]
        nouns_path.write_text(json.dumps(nouns, ensure_ascii=False, separators=(",", ":")) + "\n")
        print(f"Omitted {len(unresolved)} readings without a Japanese definition.")
    (ROOT / "word-details.json").write_text(json.dumps(details, ensure_ascii=False, separators=(",", ":")) + "\n")
    credits = ["# ウィクショナリー語義の出典", "",
               "日本語版ウィクショナリーの下記ページをもとに、名詞の語義を抽出・整形しました。CC BY-SA 4.0。", ""]
    credits.extend(f"- [{word}](https://ja.wiktionary.org/wiki/{quote(word)}#日本語)" for word in sorted(sources))
    (ROOT / "WORD-SOURCES.md").write_text("\n".join(credits) + "\n")
    print(f"{len(details)} Japanese meanings: {len(sources)} Wiktionary source words, {len(translated)} machine translations before overrides.")

if __name__ == "__main__":
    main()
