"""Optional, offline five-utterance evaluation, not a readiness gate."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import resource
import time
import unicodedata

from direct import Engine, transcribe, verify

HINDI_FIXTURES = {
    801: "11e5c9a53a02ac71567980d3661cb7df36b56b5bd178386728223cfca014236f",
    802: "e33e3e08dd9a848687d4eb121b152d555bbba7658a15f7013af4fdfb8c2f9273",
    803: "33f961b235de0bd59f7441974b5676872dd0f175e94bb0b5600d82c457b571d5",
    804: "d38524322a4f26700b689dfcec642c43a7b0fe2b8c641566b1c683a8ae07016b",
    805: "52eb171932432e790039c20f146c77ec90ed2ea97f404c7ac0c1f2c1ac8fb1d9",
}
METADATA_HASH = "d890e46124889d91aa19203cb15323b3e0afc65205e98f71d94d7d53ac472607"
JFK_HASH = "63a4b1e4c1dc655ac70961ffbf518acd249df237e5a0152faae9a4a836949715"
JFK_TEXT = ("And so my fellow Americans ask not what your country can do for you "
            "ask what you can do for your country.")


def normalize(text):
    return "".join(
        c if unicodedata.category(c)[0] in "LMN" or c.isspace() else " "
        for c in unicodedata.normalize("NFC", text.casefold())
    ).split()


def distance(a, b):
    row = list(range(len(b) + 1))
    for x in a:
        next_row = [row[0] + 1]
        for j, y in enumerate(b, 1):
            next_row.append(min(next_row[-1] + 1, row[j] + 1, row[j - 1] + (x != y)))
        row = next_row
    return row[-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("assets", "model", "decoder"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--model-kind", choices=("multilingual-tiny", "multilingual-small"), required=True)
    args = parser.parse_args()
    root = args.assets
    verify(root / "metadata.tsv", METADATA_HASH, 1024 * 1024)
    verify(root / "jfk.flac", JFK_HASH, 2 * 1024 * 1024)
    for index, digest in HINDI_FIXTURES.items():
        verify(root / f"hi-{index}.mp3", digest, 1024 * 1024)
    with (root / "metadata.tsv").open(encoding="utf-8") as source:
        refs = {row["path"]: row["text"] for row in csv.DictReader(source, delimiter="\t")}
    engine = Engine(args.model, root / "vad.onnx", args.model_kind, "hi")
    for language, indices in (("hi", HINDI_FIXTURES), ("auto", HINDI_FIXTURES), ("en", [0])):
        engine.language = language
        errors = total_words = rejected = 0
        for index in indices:
            start = time.monotonic()
            path = root / (f"hi-{index}.mp3" if index else "jfk.flac")
            ref = refs[f"audio/cv_000{index}.mp3"] if index else JFK_TEXT
            try:
                words = transcribe(path, args.decoder, engine, index == 0)
                pred = "".join(w["word"] for w in words)
                n = len(normalize(ref))
                edits = distance(normalize(ref), normalize(pred))
                errors += edits
                total_words += n
                result = {"clip": index, "language": language, "edits": edits, "reference_words": n,
                          "seconds": round(time.monotonic() - start, 2),
                          "peak_rss": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss}
            except (ValueError, RuntimeError) as exc:
                rejected += 1
                result = {"clip": index, "language": language, "rejected": str(exc)}
            print(json.dumps(result, ensure_ascii=False), flush=True)
        print(json.dumps({"language": language, "accepted": len(indices)-rejected,
                          "rejected": rejected, "errors": errors, "reference_words": total_words,
                          "wer_accepted_only": errors / total_words if total_words else None}), flush=True)


if __name__ == "__main__":
    main()
