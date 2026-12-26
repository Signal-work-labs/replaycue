# Native Nemotron diarization: research only

This isolated experiment addresses the ongoing native ASR release's main quality
blocker. It does not modify the worker, production Compose, user data, existing
CI gates, or the release provider. NeMo-Speech.cpp v0.4.0 signed tag targets
`0ebf18b708e45a699177cb90814f81217eb0e598`; pinned ggml/llama.cpp submodule
`171527522610996f5f0acf12334e185156ca8f44`, and the shared ASR runtime
requires vendor-pinned SentencePiece `31646a467d2051eb904e0b45de3a73e91fe1c1e3`.
The workflow uses the upstream private static build script and verifies its
exact checkout and archive before configuring. Exact OSV queries returned no matches
on 2026-12-26. This does not replace a strict exact-runtime image scan. Source
build uses the standalone CPU preset, with microphone/network server disabled.
Model: NVIDIA Nemotron-3-Diarization Q8 GGUF, OpenMDW 1.1, public pinned revision
and SHA-256 in qualify.py. Fixtures are spoken audio and reference annotations
from the public CC BY 4.0 AMI corpus; raw audio/RTTM/text are never committed.

## Local Mac CPU screening (not the ARM64 Linux release image)

Exact #90 WeSpeaker/Sherpa diagnostic reproduced the earlier 39.51% DER,
59.43% overlap DER, only 3/4 known speakers, with 96.43s missed and 85.50s
confusion. Even oracle re-assignment separately per 120-second block leaves
30–35% DER, so the problem cannot be fixed solely by cross-block clustering.
NVIDIA official v0.4.0 Mac CPU archive (SHA-256
`84ba541819788123f6950afa125d37c878c1ddb2e31b533aea66e2e045eb7934`) improved
the same six-minute meeting with default settings to 26.20% / 42.89% DER /
overlap, all 4 speakers, only 3.66s confusion. Locked coverage-oriented
postprocessing selected on EN2002a only, then held-out ES2004a was evaluated
once without tuning:

| Clip | DER | Overlap DER | Speakers | Miss / false alarm / confusion |
| --- | ---: | ---: | ---: | --- |
| EN2002a first 360s | 19.64% | 27.89% | 4/4 | 56.19 / 30.06 / 6.18 s |
| ES2004a first 360s (held-out) | 20.43% | 27.13% | 4/4 | 35.91 / 11.15 / 1.46 s |
| IS1009a first 360s (untuned held-out) | 32.71% | 36.43% | 4/4 | 30.74 / 31.58 / 21.22 s |
| TS3003a first 360s (untuned held-out) | 19.55% | 49.30% | 4/4 | 49.21 / 10.19 / 5.04 s |

**Acceptance is NOT passed**. All three held-out groups fail at least one gate.
The two additional distinct groups were chosen before inference from the pinned
mirror, without changing settings or using held-out outcomes for tuning.
ARM64 Linux source build at `5a8f23ce95d6ce7c6a7163077c29f2487cee0912`
passed compilation and library checks (no FFmpeg/Python/SQLite linked); original
two meetings reproduced 19.34% / 27.29% and 20.30% / 27.32% DER / overlap.
These are exact run 51912695848 results, not a production image scan.
The stronger evidence rules out a release based on the narrow initial near-pass. No rounded comparisons, averaged-away
failures or changed thresholds. No release recommendation. The short tests
used about 291 MB peak RSS with 13–22s wall time on the Mac (not a VPS benchmark).
The separate ARM64 research job builds source and repeats the strict tests;
its intentional nonzero exit means the original gate is not met.

Future production work requires a source-built minimal image, strict fresh
dependency/image scans, a bounded stream adapter (not entire recordings loaded
into memory), long-recording cache/identity continuity and speaker-overlap
behavior, held-out multilingual/Hinglish and real meeting tests, exact-image
and database rollback, and requalification with the final UI. The public C API
compacts raw scores after ~20 minutes with default postprocessing; custom
postprocessing must be applied consistently across the entire stream before
use. Do not switch the current production provider merely because the
experimental CI screen is green.

Reproduce with an exact verified runtime and a fresh scratch directory:

```sh
python3 -B -m unittest discover -s experiments/nemotron-diarization -p 'test_*.py'
python3 -B experiments/nemotron-diarization/qualify.py \
  --bin /path/to/nemo-speech --assets /private/scratch --report /private/report.json
```
