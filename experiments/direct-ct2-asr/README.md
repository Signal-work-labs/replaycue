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
ReplayCue ASR lock. Voice activity uses the official MIT-licensed
[Silero VAD v6.3 16 kHz ONNX artifact](https://github.com/snakers4/silero-vad/blob/63d4a2a7bfce8cd9bb39ed8fa0afcb5236d73e01/src/silero_vad/data/silero_vad_16k_op15.onnx)
(Silero Team), pinned by exact commit and SHA256. It uses sequential
512-sample windows with recurrent state and 64-sample context, reset per
recording/channel. No faster-whisper wheel or Torch is used.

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

- The POC only supports tiny English and its file entry point still
  limits recordings to 60 seconds. At the inference layer, long speech
  now uses bounded (at most 28 seconds) overlapping chunks. Neighboring
  hypotheses must agree on two nearby words and permit a non-overlapping
  timestamp splice; ambiguous joins fail closed. This has not established
  long-call word accuracy or general seam reliability. The existing
  default is multilingual small. File-duration/resource validation,
  multilingual model parity and representative evaluation are mandatory.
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


## Added voice activity and seam regressions (2026-12-24)

The previous detector retained only 0.982 seconds of a 110-second
phone-quality speech interval in a prior whole-recording VAD diagnostic.
With v6.3, the current regression resets state and runs on the extracted
110-second interval; on Linux x86_64 it retained 109.342 seconds and
produced 331 monotonically timed words after reconciliation. Silence
and state reset passed. This is not a word-error-rate evaluation.

Fixture: Pete Trabucco, [“DayBreak” with Jay Young on the USA Radio
Network](https://commons.wikimedia.org/wiki/File:%22DayBreak%22_with_Jay_Young_on_the_USA_Radio_Network.ogg),
[CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/).
The hash-checked original Ogg (SHA256
`4aa8dbc00718617339a95f41727d74ae44db1df1e89ca781ecb23636de25224d`)
is decoded by the locked Symphonia decoder inside the isolated test,
then trimmed to the 27–137 second interval and resampled to mono 16 kHz
PCM using the candidate's own resampler. Neither the original nor
derivative is committed; the derivative follows the same license.
No FFmpeg is required for this regression. The CI tests measure coverage, reset,
silence, chunk coverage, seam reconciliation, and monotonic word
timestamps. They do not certify an accurate transcript, multilingual
support, speaker labels, or production readiness.

The strict native and container security gates remain unchanged. The
last ARM64 runtime scan had 65 distinct medium OS advisories, no high or
critical advisories; this change does not resolve those advisories.

## Wolfi ARM64 runtime candidate (separate experiment)

The original Ubuntu runtime failed the unchanged medium-or-higher
Grype gate with 65 distinct medium OS advisories. The first complete
Wolfi Python 3.12 image retained six medium advisories (five Python,
one SQLite), zero high/critical; the actual offline ARM64 suite passed
16/16. A base-only scan of the official Wolfi Python 3.14 package
`3.14.11_git20261223-r0` returned one medium SQLite advisory and no
high/critical findings. The existing runtime lock includes ARM64 CPython
3.14 wheels for CTranslate2, ONNX Runtime, NumPy and tokenizers.

The candidate pins the ARM64 Wolfi base manifest digest and direct
vendor packages, with repository signatures left enabled. The 42-entry
`wolfi-arm64.lock` records the entire resolved APK package closure;
the build fails if any package differs. APK records remain intact for
vulnerability analysis. The build-only virtual environment installs
hash-locked tools; the separate runtime environment installs only the
hash-locked runtime dependencies and is copied to the final image.
Wolfi's own `py3-pip-wheel` package remains in the APK database because
it is a vendor dependency. The runtime virtual environment contains
neither pip, setuptools, PyAV nor faster-whisper.

CI runs the same decoder and actual speech fixtures with the container
network disabled, non-root, read-only, dropped capabilities, and
constrained resources. Since Wolfi does not ship ldd by default, the
verification uses the glibc loader's --list mode for each native
library. It rejects missing libraries and any FFmpeg linkage.
The strict medium+ scan remains mandatory with no exceptions.
The legacy Ubuntu Dockerfile remains a reference, but the experimental
workflow on this branch builds only the Wolfi candidate. The standard
production CI is not changed: its inherited PyAV/FFmpeg image remains
blocked. The SQLite package is not yet fixed; update the vendor package
and reviewed lock only through a separate change, then rerun the full
scan and parity tests. No provider wiring, server changes or release.

Local ARM64 Docker validation on the Mac, 2026-12-24:

| Exact image | Distinct critical | High | Medium | Offline regression |
|---|---:|---:|---:|---|
| Ubuntu (PR #80 CI) | 0 | 0 | 65 | 16/16 |
| Wolfi Python 3.12 | 0 | 0 | 6 | 16/16 |
| Wolfi Python 3.14 | 0 | 0 | 1 | 16/16 |

Python 3.14 final image ID
`sha256:dced12deb5c48e120395eee3dc31a505f9bcf645cafb1ecfa822bedbed704990`,
259,495,587 bytes, ARM64; 16 tests completed in 38.164 seconds, including
actual public phone-speech inference and original decoder tests. Loader
checks found no FFmpeg links or unresolved native dependencies. Grype
0.124.0, freshly updated database: one medium
[SQLite CVE-2026-152923](https://osv.dev/vulnerability/CVE-2026-152923)
and one negligible Python CVE-2026-19552. The exact image scan still
returns exit 2 at the existing medium gate. No advisory was suppressed.
The unmodified production image still has its inherited FFmpeg findings.
