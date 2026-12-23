# Direct CTranslate2 transcription experiment

**Non-production validation only.** This separate draft is based on the
security candidate, not the whisper.cpp experiment. It contains neither
whisper.cpp inference nor PyAV/faster-whisper runtime imports. Existing
ReplayCue API, workers, production requirements and deployment are unchanged.

## Measured results (2026-12-23, Apple M4)

All seven synthetic format tests passed in a network-denied sandbox: WAV,
MP4/AAC, M4A/AAC, MP3, FLAC, WebM/Opus, Ogg/Opus. Both channel-separated
speakers' words matched the known test phrases in all stereo recordings;
mono recordings contained the first speaker only. The same pinned
tiny.en model in the existing PyAV + faster-whisper implementation
misheard "buyer" as "bio" on six recordings; direct inference recovered it
all seven times. This demonstrates the pipeline, not general accuracy.

| Metric | Measured |
|---|---|
| Local tests | 12 passed including real public speech sample and silence |
| Fixture formats | 7/7 actual inference passed |
| Second channel expected onset | 6.0 s |
| Direct onset, WAV/FLAC | 5.798 s |
| Direct onset, M4A | 5.83 s |
| Existing baseline onset | 5.65 s |
| Maximum corresponding word-start delta vs baseline | 0.212 s across the seven fixtures |
| Local wall time, about 10.5 s synthetic clip | 0.62–1.00 s (model loaded each run) |
| Local peak RSS | 361–369 MB |
| Exact dependency/native/artifact OSV queries | 58, zero matches |
| FFmpeg dynamic linkage in checked Mac binaries | None observed |

The public Whisper JFK fixture (11s), unlike a split telephony recording,
contains virtually identical speech on both stereo tracks. Blindly
labeling channels as different speakers duplicated the entire transcript.
The candidate now rejects near-duplicate stereo tracks and requires an
explicit mono mix; the actual test succeeds in that mode. That heuristic
is not a replacement for general diarization.

## Architecture and provenance

File → pinned Symphonia 0.6.1 and optional libopus 1.6.1 adapter → bounded
PCM channels → band-limited resampling → Silero VAD (timeline preserved
rather than concatenating away silence) → NumPy Whisper log-Mel features →
CTranslate2 4.9.4 CPU INT8 generation and native token alignment.
The independent 21-package lock is extracted from the existing hashed
ReplayCue ASR lock. Only the model data file is extracted from the
existing hash-locked faster-whisper 1.2.1 wheel; that wheel is never
installed in the experimental inference image.

Model: [Systran/faster-whisper-tiny.en immutable revision](https://huggingface.co/Systran/faster-whisper-tiny.en/tree/0d3d19a32d3338f10357c0889762bd8d64bbdeba).
All four files' SHA256 values are verified before model loading by
`direct.py`. The exact upstream ONNXRuntime, CTranslate2, tokenizers,
NumPy, and libopus commits are audited separately alongside package
locks. Source-tag checks do not prove equivalence of all bundled wheel
or vendored native code. No known OSV match is not a security guarantee.
The public fixture is pinned to the [official OpenAI Whisper test asset](https://github.com/openai/whisper/blob/86098128c0b4f24f0e2aa2994de830614b474227/tests/jfk.flac)
and hash-checked in CI. Models, binaries, fixture files and virtual
environments remain outside Git.

## Reproduction and remaining release gates

See `.github/workflows/ct2-experiment.yml`: a separate ARM64 Linux job
builds the Rust decoder and pinned Ubuntu candidate; checks dynamic linkage;
runs actual inference with a non-root user, read-only filesystem, no
network/capabilities and memory/process limits; scans the exact candidate
image with Grype (medium or above blocks). Independent OSV audit fails on
every advisory, malformed response or network error.

Local validation passed, but ARM64 container CI and image scan must finish
before this is even considered a secure candidate. Important gaps:

- The POC only supports tiny English, recordings of at most 60 seconds,
  and speech intervals at most 28 seconds. Longer continuous speech fails
  closed rather than losing content. The existing default is multilingual
  small. Long-form chunking, multilingual model parity and real-world
  representative evaluation are mandatory before replacing it.
- The prototype emits word timestamps rather than the full production
  transcript/coaching workflow. Test full evidence timing, word splitting,
  overlap, long-form seeking, provider recovery and optional mono
  diarization. Stereo channel assumptions need explicit provider metadata.
- Require actual ARM64 throughput/peak memory with the intended model and
  load, signed artifact provenance/native wheel component inventory,
  independently verified hardening, security scans, and rollback.
- No cloud API, real user data, existing deployment, feature settings or
  production migration touched.

The prototype demonstrates that replacing the PyAV-dependent wrapper
is feasible without switching Whisper architecture. It is a credible
next integration path, not a production-ready implementation.
