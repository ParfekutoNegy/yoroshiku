"""Create Japanese game explanations from JMdict glosses and a jawiktionary extract."""
import argparse
from collections import defaultdict
import csv
import gzip
import json
from pathlib import Path
import re
from urllib.parse import quote
from unicodedata import normalize as unicode_normalize


ROOT = Path(__file__).resolve().parents[1]
HIRAGANA = str.maketrans({chr(i): chr(i - 96) for i in range(0x30A1, 0x30F7)})
JAPANESE = re.compile(r"[ぁ-ゖァ-ヺ一-龯々]")
ROMAN = re.compile(r"[A-Za-z]")
READING = re.compile(r"^（([ぁ-ゖァ-ヺー、・ /]+)）")
LOW_QUALITY = re.compile(r"^(?:参照|同じ|異表記|異体字|古い表記|旧字体)|[{}<>]")
KATAKANA_LABEL = re.compile(r"[ァ-ヺー・\s()（）]+")
GLOSS_SEPARATOR = re.compile(r"[／/;；]")

def normalize(kana):
    return kana.translate(HIRAGANA)


def review_reason(word, reading, meaning, *, dictionary_gloss=False):
    """Flag glosses that only repeat, transliterate, or list labels."""
    if not JAPANESE.search(meaning) or (ROMAN.search(meaning) and not (dictionary_gloss and meaning.endswith("。"))):
        return "日本語の説明が不足"
    text = unicode_normalize("NFKC", meaning).strip()
    compact = normalize(re.sub(r"[\W_]+", "", text))
    if compact in {reading, normalize(re.sub(r"[\W_]+", "", word))}:
        return "見出しの繰り返し"
    if GLOSS_SEPARATOR.search(text):
        return "訳語の羅列"
    if KATAKANA_LABEL.fullmatch(text.rstrip("。.")):
        return "カタカナだけの言い換え"
    if LOW_QUALITY.search(text):
        return "参照・表記情報"
    return ""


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
                    if not 3 <= len(gloss) <= 110 or review_reason(word, normalize(word), gloss, dictionary_gloss=True):
                        continue
                    for kana in all_readings[word]:
                        if (specific and kana in specific) or (not specific and len(all_readings[word]) == 1):
                            if normalize(gloss.rstrip("。")) != kana:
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
    path = ROOT / "scripts" / "definitions-ja-overrides.tsv"
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            kana, meaning = line.split("\t")
            rows[kana] = meaning
    return rows


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path, help="JMdict-derived word details")
    parser.add_argument("wiktionary", type=Path, help="Japanese Wiktextract gzip")
    parser.add_argument("model", type=Path, help="extracted Argos en_ja model directory")
    parser.add_argument("--cache", type=Path, help="optional disposable translation cache for the same sources")
    parser.add_argument("--previous", type=Path, help="reuse older Japanese candidates for matching readings and spellings")
    parser.add_argument("--review-output", type=Path, help="write a TSV of Japanese explanations that need review")
    parser.add_argument("--omit-unresolved", action="store_true", help="omit new readings without a Japanese definition")
    args = parser.parse_args()
    details = json.loads(args.source.read_text(encoding="utf-8"))
    wiktionary = read_wiktionary(args.wiktionary, details)
    overrides = load_overrides()
    previous = json.loads(args.previous.read_text(encoding="utf-8")) if args.previous else {}
    reused = {kana: previous[kana][1] for kana, (word, *_) in details.items()
              if kana in previous and previous[kana][0] == word and previous[kana][1]
              and previous[kana][2] == "ja"}
    missing = [kana for kana, (_, _, language, *_) in details.items()
               if language != "ja" and kana not in wiktionary and kana not in overrides and kana not in reused]
    translated = json.loads(args.cache.read_text(encoding="utf-8")) if args.cache and args.cache.exists() else {}
    pending = [kana for kana in missing if kana not in translated]
    if pending:
        print(f"Japanese dictionary matches: {len(wiktionary)}; translating {len(pending)}", flush=True)
        translated.update(translate(details, pending, args.model))
        if args.cache:
            args.cache.write_text(json.dumps(translated, ensure_ascii=False) + "\n", encoding="utf-8")
    sources = set()
    unresolved = []
    review = []
    for kana, (word, original, lang, *metadata) in details.items():
        is_common = bool(metadata and metadata[0] is True)
        quality = "reviewed_common" if is_common else "reviewed"
        if kana in overrides:
            meaning = overrides[kana]
        elif lang == "ja":
            meaning = original
        elif kana in wiktionary:
            meaning = wiktionary[kana]
            sources.add(word)
        else:
            meaning = reused.get(kana) or translated.get(kana, "")
            reason = review_reason(word, kana, meaning)
            quality = "needs_review" if reason else "draft"
            if reason:
                review.append((not is_common, kana, word, original, meaning, reason))
            if not JAPANESE.search(meaning) or ROMAN.search(meaning):
                unresolved.append(kana)
        details[kana] = [word, "" if quality == "needs_review" else meaning, "ja", quality]

    if args.review_output:
        with args.review_output.open("w", encoding="utf-8", newline="") as report:
            writer = csv.writer(report, delimiter="\t", lineterminator="\n")
            writer.writerow(["読み", "表記", "英語の語義", "訳の候補", "要確認の理由"])
            for _, kana, word, original, meaning, reason in sorted(review):
                writer.writerow([kana, word, original, meaning, reason])
    if args.omit_unresolved and unresolved:
        nouns_path = ROOT / "nouns.json"
        nouns = json.loads(nouns_path.read_text(encoding="utf-8"))
        for kana in unresolved:
            del details[kana]
            del nouns[kana]
        nouns_path.write_text(json.dumps(nouns, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
        print(f"Omitted {len(unresolved)} readings without a Japanese definition.")
    (ROOT / "word-details.json").write_text(json.dumps(details, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    credits = ["# ウィクショナリー語義の出典", "",
               "日本語版ウィクショナリーの下記ページをもとに、名詞の語義を抽出・整形しました。CC BY-SA 4.0。", ""]
    credits.extend(f"- [{word}](https://ja.wiktionary.org/wiki/{quote(word)}#日本語)" for word in sorted(sources))
    (ROOT / "WORD-SOURCES.md").write_text("\n".join(credits) + "\n", encoding="utf-8")
    print(f"{len(details)} readings. Flagged {len(review)} translations for review. Used {len(sources)} Wiktionary source words.")

if __name__ == "__main__":
    main()
