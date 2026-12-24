"""Evaluate a local FUNSD testing_data directory without logging any form text."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import statistics
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.verify_live_reader import extract
from scripts.reader_client import reader_client
from runtime_build import BUILD


def word_f1(expected, actual):
    def tokens(text):
        return Counter(re.findall(r"[a-z0-9]+", text.lower()))

    a, b = tokens(expected), tokens(actual)
    return 2 * sum((a & b).values()) / max(1, sum(a.values()) + sum(b.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    photos = sorted((args.folder / "images").glob("*.png"))
    if not photos:
        parser.error("Expected testing_data/images/*.png")
    client = reader_client(args.live)
    scores = []
    for index, path in enumerate(photos):
        annotation = args.folder / "annotations" / (path.stem + ".json")
        reference = json.loads(annotation.read_text(encoding="utf8"))
        target = " ".join(entry["text"] for entry in reference["form"])
        result = extract(client, path, "en")
        scores.append(word_f1(target, result["originalText"]))
        print(json.dumps(dict(index=index, word_f1=scores[-1])), flush=True)
    print(json.dumps(dict(build=BUILD, count=len(scores), macro_word_f1=statistics.mean(scores))))
