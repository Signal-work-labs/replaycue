# FFmpeg-free local ASR (experiment only)

**Do not deploy or replace the existing transcription worker.** This experiment
is not integrated with ReplayCue, does not access user recordings, and has a
known security blocker.

## Result (2026-12-23)

On an Apple M4, the pinned decoder and whisper-cli processed seven synthetic
fixtures: stereo WAV, mono MP4/AAC, stereo M4A/AAC, mono MP3, stereo FLAC,
mono WebM/Opus and mono Ogg/Opus. All seven decoded after the timestamp
continuity check was added. In the earlier full transcription run, the
second stereo channel's speech began at 5.99s (WAV/FLAC) and 6.02s (M4A)
versus the deliberately inserted 6s start. Tiny English misheard "buyer"
as "bio": this is not an accuracy benchmark. Roughly 0.31–0.59s wall time
and 192MB peak RSS for a 10.5s fixture, on this Mac only. No word-level
timestamps or mono diarization, and no real Zoom/Meet samples tested.
Nine local contract and decoder tests passed, including truncated/corrupt
input, channel separation and timing boundary checks.

The Rust crate lock (31 registry packages) and upstream Opus commit returned
no matched OSV advisories. The exact whisper.cpp v1.9.6 commit returned
[CVE-2026-150756](https://osv.dev/vulnerability/CVE-2026-150756), medium
severity. The experiment excludes whisper-server and does not take a
user-provided offset, but this is not a patch or permission to release.
The dependency gate deliberately fails. No FFmpeg library linkage was
observed in the Mac decoder or CLI binaries. This does not prove the
remaining native libraries are vulnerability-free.

## Reproduce the non-ASR contract tests

Install Rust 1.96.0, Python >=3.12, CMake and a C/C++ compiler.

```sh
cd experiments/ffmpeg-free-asr
cargo +1.96.0 build --manifest-path decoder/Cargo.toml --release --locked --features opus
REPLAYCUE_DECODER="$PWD/decoder/target/release/replaycue-audio-decode" python3 -m unittest discover -v
python3 security_check.py
```

The decoder defaults to Rust codecs; optional Opus links the bundled
libopus 1.6.1 through opusic-sys 0.7.9. The upstream Opus tag commit is
22244de5a79bd1d6d623c32e72bf1954b56235be; vendored version is consistent, but
a full source-equivalence verification remains outstanding. The audit
fails closed on every returned advisory and on incomplete/unavailable
responses. It is not a substitute for native provenance and image scans.

## Historical local ASR test configuration

For reproduction only in an isolated environment with synthetic files:
whisper.cpp v1.9.6, commit
96ec4d9823e9d0211944172da35f9f29134af990, built only as whisper-cli,
BUILD_SHARED_LIBS=OFF, WHISPER_COMMON_FFMPEG=OFF, WHISPER_BUILD_SERVER=OFF,
GGML_METAL=OFF. CPU-only inference with VAD enabled. The checked model
artifacts were:

- [Tiny English](https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-tiny.en.bin),
  SHA256 921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f.
- [Silero VAD](https://huggingface.co/ggml-org/whisper-vad/resolve/9ffd54a1e1ee413ddf265af9913beaf518d1639b/ggml-silero-v6.2.0.bin),
  SHA256 2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987.

The standalone prototype accepts explicit paths to the local binaries,
recording and model files. It checks the model hashes, caps input and
decoded output, rejects unsupported/discontinuous formats and runs
children with limited environment variables and temporary directories.
The 100ms timestamp tolerance is experimental; it is not yet an
evidence-grade time-alignment guarantee. Inputs/models/binaries are not
stored in Git. The Python wrapper emits the existing transcript JSON shape
but is intentionally disconnected from production.

## Release gates still missing

- A patched ASR core, or separate evaluation of direct CTranslate2 with
  feature extraction and VAD but without the PyAV-dependent wrapper.
- Realistic authorized synthetic/consented format fixtures, multilingual
  quality evaluation, word-timing accuracy, mono diarization and failure
  recovery parity with the current worker.
- ARM64 Linux inference benchmarks and strict scans of the exact runnable
  image/native content; resource and concurrency limits on the 12GB host.
- An isolated worker with no network, no credentials, non-root user,
  read-only filesystem, bounded temporary storage, CPU/memory/process
  limits, no unnecessary capabilities, and explicit rollback evidence.
- Separate reviewable integration PR and deployment approval.

Production worker, locked requirements, Dockerfiles and application routes
are unchanged.
