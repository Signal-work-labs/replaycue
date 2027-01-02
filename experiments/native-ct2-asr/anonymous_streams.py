"""Research-only anonymous two-stream evidence, not an ASR wire version.

Used only to evaluate a future local separator on explicit public mono fixtures.
It does not infer speaker identity, accept uploads, edit the V3/V4 protocol,
or authorize release. Raw observations and exact-acoustic-deduplicated views
are separate; coincident spelling alone is never deletion authority.
"""
import hashlib
from pathlib import Path
import re
import unicodedata
import wave

SCHEMA = "replaycue-research-anonymous-streams-v1"
RATE = 16000
MAX_DURATION_MS = 120_000
MAX_WORDS = 100_000
MAX_WAV_BYTES = MAX_DURATION_MS * 32 + 65536
DIGEST = re.compile(r"[a-f0-9]{64}")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def check_keys(row, keys):
    require(type(row) is dict and set(row) == set(keys), "unexpected evidence fields")


def checked_digest(value):
    require(type(value) is str and DIGEST.fullmatch(value), "invalid SHA-256")
    return value


def checked_int(value, low, high):
    require(type(value) is int and low <= value <= high, "invalid integer bound")
    return value


def read_pcm(path, expected_sha, duration_ms):
    path = Path(path)
    checked_digest(expected_sha)
    require(path.is_file() and path.stat().st_size <= MAX_WAV_BYTES, "bounded fixture required")
    with path.open("rb") as file:
        require(hashlib.file_digest(file, "sha256").hexdigest() == expected_sha, "fixture digest mismatch")
        file.seek(0)
        with wave.open(file, "rb") as wav:
            require((wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getcomptype())
                    == (1, 2, RATE, "NONE"), "fixture must be mono 16k PCM")
            frames = duration_ms * (RATE // 1000)
            require(wav.getnframes() == frames, "source/stream duration mismatch")
            pcm = wav.readframes(frames)
            require(len(pcm) == frames * 2, "truncated PCM")
    return pcm


def word_key(text):
    # Conservative lexical normalization. Different punctuation/case forms
    # can be one repeated token, but distinct lexical spellings remain distinct.
    return tuple(re.findall(r"[^\W_]+(?:'[^\W_]+)*", unicodedata.normalize("NFKC", text).casefold()))


def validate_bundle(bundle, source_wave, separated_waves, *,
                    expected_source_sha256, expected_separator_sha256, expected_asr_image_sha256):
    """Return both anonymized evaluation hypotheses; never a production result.

    Expected hashes must be independently verified by the caller. Evidence hashes
    alone do not prove the separator executed. Only the caller-specified local
    public fixture paths are opened; no paths may be supplied by the document.
    """
    check_keys(bundle, ("schema", "source_sha256", "separator_sha256",
                        "asr_image_sha256", "duration_ms", "streams"))
    require(bundle["schema"] == SCHEMA, "not a research evidence bundle")
    for key, expected in (("source_sha256", expected_source_sha256),
                          ("separator_sha256", expected_separator_sha256),
                          ("asr_image_sha256", expected_asr_image_sha256)):
        require(checked_digest(bundle[key]) == checked_digest(expected), "provenance mismatch")
    duration = checked_int(bundle["duration_ms"], 1, MAX_DURATION_MS)
    require(type(bundle["streams"]) is list and len(bundle["streams"]) == 2
            and len(separated_waves) == 2, "exactly two anonymous streams required")
    read_pcm(source_wave, bundle["source_sha256"], duration)
    rows = []
    for index, stream in enumerate(bundle["streams"]):
        check_keys(stream, ("sha256", "words"))
        pcm = read_pcm(separated_waves[index], stream["sha256"], duration)
        words = stream["words"]
        require(type(words) is list and len(rows) + len(words) <= MAX_WORDS,
                "word count outside bound")
        previous_end = 0
        previous_start = 0
        for word in words:
            check_keys(word, ("start_ms", "end_ms", "word"))
            start = checked_int(word["start_ms"], 0, duration)
            end = checked_int(word["end_ms"], start, duration)
            require(start >= previous_start and start >= previous_end - 2,
                    "nonmonotonic timestamps within a stream")
            text = word["word"]
            require(type(text) is str and 0 < len(text) <= 4096
                    and any(not c.isspace() for c in text)
                    and not any(unicodedata.category(c) in ("Cs", "Cc") or c == "\ufffd" for c in text),
                    "invalid word text")
            samples = pcm[start * 32:end * 32]  # exact 16k signed int16 time slice
            # Zero-length or wholly silent slices provide no duplicate evidence.
            acoustic = hashlib.sha256(samples).digest() if any(samples) else None
            rows.append((start, end, text, index, word_key(text), acoustic))
            previous_start, previous_end = start, end
    require(rows, "empty hypothesis")
    rows.sort(key=lambda x: (x[0], x[1], x[3]))
    prior_by_key = {}
    suppressed = 0
    ambiguous = 0
    kept = []
    for row in rows:
        start, end, text, index, key, acoustic = row
        exact_time_key = (start, end, key)
        # Only suppress duplicate observations from *different* streams when
        # spelling, full time range and non-silent PCM slice hash all agree.
        # The undiscarded raw hypothesis remains available for metrics.
        other = prior_by_key.get(exact_time_key, {}).get(1 - index, [])
        if key and other:
            if acoustic is not None and acoustic in other:
                other.remove(acoustic)  # one observation may suppress at most one copy
                suppressed += 1
                continue
            ambiguous += 1
        if key:
            prior_by_key.setdefault(exact_time_key, {}).setdefault(index, []).append(acoustic)
        kept.append(row)

    def anonymous(items):
        return [{"start_ms": a, "end_ms": b, "word": t} for a,b,t,_,_,_ in items]

    return {
        "schema": SCHEMA,
        "release_qualified": False,
        "speaker_attribution": False,
        "duration_ms": duration,
        "source_sha256": bundle["source_sha256"],
        "separator_sha256": bundle["separator_sha256"],
        "asr_image_sha256": bundle["asr_image_sha256"],
        "raw_words": anonymous(rows),
        "exact_acoustic_deduplicated_words": anonymous(kept),
        "exact_acoustic_duplicates_suppressed": suppressed,
        "ambiguous_same_time_same_word_preserved": ambiguous,
    }
