# Mono meeting overlap quality — paired research, not a release

This is a reproducible **research diagnostic** stacked on the fixed-English native
candidate at `9af1099fc5fc6437ffdadc08fa78a678158fb826` (#93). It neither changes
the production decoder nor grants release qualification. Both the incumbent and
native candidate substantially miss simultaneous words in a mixed-mono recording.
Do not report automatic speaker labels, lower the confidence/alignment/partial
gates, or promote this diagnostic to a release receipt.

## Reproducible paired comparison

The AMI Meeting Corpus recordings and annotations are from the AMI Consortium and
University of Edinburgh, [CC BY 4.0](https://groups.inf.ed.ac.uk/ami/corpus/license.shtml).
Credit: Jean Carletta et al., *The AMI Meeting Corpus: A Pre-announcement*, MLMI
2005. Use the original [annotations 1.6.2](https://groups.inf.ed.ac.uk/ami/AMICorpusAnnotations/ami_public_manual_1.6.2.zip)
and pinned [public headset-mix mirror revision 722d889](https://huggingface.co/datasets/FluidInference/ami-corpus-mirror/tree/722d8891643e1e4dc62cfd0d198fa05a1646c3cc/sdm).
The official audio endpoint returned 503 during this run; the previously used
mirror's immutable source hashes were checked. Only public test audio was used.
No audio, transcripts, labels, or private user data are checked in or printed.

Place the four public `sdm/{meeting}.Mix-Headset.wav` files in an explicit fixture
folder named `{meeting}-source.wav`, and the official ZIP as `ami-annotations.zip`.
Use the same exact pinned Systran faster-whisper-small revision
[536b066](https://huggingface.co/Systran/faster-whisper-small/tree/536b0662742c02347bc0e980a01041f333bce120)
files under `assets/model/` and the existing official pinned Silero ONNX file
`assets/vad.onnx` as in the native meeting workflow. All immutable source, model,
and VAD SHA-256 hashes are enforced by the script; it never downloads inputs or
pulls Docker images. Use a disposable local ARM64 Linux environment, not a live
server. The benchmark containers are network-disabled, read-only, capability
dropped, limited to two CPUs, 2 GiB, 128 PIDs, and per-clip timeout 300 seconds.
The existing incumbent image is for offline comparison only, not a release image.

In this run the exact current incumbent image was exported without volumes or
runtime credentials: OCI index
`ec138da459d4dec31c92be6e6e6c8e16707a38c6fb910d5492b86f6e1b598ec0` →
linux/arm64 manifest
`32200839d64d7503c88c340d9b16edf75f497122c01e3a50ff11a15e34877993` →
local config/image
`sha256:b0bce655f1cdc4ed50b21112b247425d389bf8d085bacb606ebec149fbc65038`.
All eleven loaded rootfs diff IDs exactly matched the deployed image. The
candidate archive passed its existing SHA-256 manifest and loaded as
`sha256:d815e8401c8fd8496ebb6abb7fdbbfd0f5474d50b820939085a2b036272be641`.
Both used the exact incumbent's offline small-model SHA-256
`3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671` plus
identical config, tokenizer and vocabulary hashes. The incumbent path calls its
actual `WhisperASR._words(decode_audio(...))` method, not a stand-in with modified
thresholds. The secure candidate uses its fixed multilingual-small/en V3 CLI,
including strict timestamp/partial result validation.

```sh
python3 -B -m unittest discover -s scripts -p 'test_*.py'
python3 -B experiments/native-ct2-asr/test-meeting-coverage.py
python3 -B experiments/native-ct2-asr/paired-meeting-quality.py \
  --legacy-image sha256:<verified-local-incumbent-image-id> \
  --native-image sha256:<verified-local-native-image-id> \
  --fixtures /path/to/public/fixtures --assets /path/to/verified/assets
```

The four two-minute windows were preselected using only reference timing and
overlap counts, before running either engine. Calibration is TS3003a at 540s;
held-out **recording windows** (the earlier research used the 'a' meetings; these
are other sessions, but the same scenario groups/speakers may recur):

| Label | Meeting | Offset (seconds) | Normalized reference words | Overlapped words |
|---|---|---:|---:|---:|
| Calibration | TS3003a | 540 | 166 | 54 |
| Heavy overlap | IS1009b | 930 | 548 | 245 |
| No overlap | TS3003b | 300 | 283 | 0 |
| Natural | ES2004b | 60 | 256 | 22 |

Output is numeric aggregate evidence only. Normalization and one-to-one
same-token ±2s time recall match the preceding diagnostic; the additional
time-constrained chronological edit cost disallows a substitution/match when
midpoints differ by more than 2s. Both chronological WER metrics are
order-sensitive during overlap, not ORC-WER or speaker attribution quality.
Timing errors are conditional on matched words and do not measure missing
words. Unmatched reference words and explicit unclear-audio intervals are
reported separately; rejected clips count as full deletions, not removed.
A diagnostic exit 0 means requested clips had valid outputs, not release
qualification. All reports explicitly say `release_qualified:false`.

## Observed exact paired results, 1 January 2027

These are one Mac Docker Desktop ARM64 local run with the above caps, not
production VPS throughput. No held-out clip was used to select tuning variants.

| Condition | Incumbent chronological WER | Native chronological WER | Incumbent overlap recall | Native overlap recall |
|---|---:|---:|---:|---:|
| Heavy overlap | 31.02% | 30.29% | 50.20% | 48.16% |
| No overlap | 19.43% | 20.14% | N/A | N/A |
| Natural | 21.48% | 20.70% | 63.64% | 81.82% |
| **Three held-out windows (weighted)** | **25.76% (280/1087)** | **25.39% (276/1087)** | **51.31% (137/267)** | **50.94% (136/267)** |

Overall time-constrained word recall: 817/1087 (75.16%) incumbent versus
826/1087 (75.99%) native; nonoverlap recall 680/820 (82.93%) versus
690/820 (84.15%). Both produced complete responses for all three; zero
rejections, zero explicit unclear-audio gaps and no nonmonotonic word
timestamps. The largest per-window p95 matched timestamp error was 0.615s
for either engine. Total elapsed 138.91s incumbent versus 201.01s native on
360s source (approximate diagnostic RTF 0.39 vs 0.56), not a production
latency claim. This is near incumbent parity on this limited sample, **not**
acceptable full simultaneous-speech transcription: on the heavy window,
incumbent misses 122/245 overlap reference words and native misses 127/245.

The exact candidate's earlier isolated real HTTP upload/queue/report/ranged
playback tests and the rollback rehearsal remain separate evidence. This
paired benchmark tests the timed words at the real decoding entry point; it
does not independently rerun browser playback or demonstrate a new release.

### Calibration and bounded alternatives, not shipped

| Configuration | WER | Overlap word recall | All timed recall | Outcome |
|---|---:|---:|---:|---|
| Exact incumbent | 24.10% | 77.78% | 77.11% | Complete |
| Exact native candidate | 28.92% | 74.07% | 74.10% | Complete |
| Native wider 2.5s merge gap (from 1.25s) | 28.92% | 74.07% | 73.49% | Complete, worse coverage |
| Native beam 10 initially (existing recovery beam) | 28.92% | 74.07% | 74.10% | Complete, identical coverage |
| Native FLOAT32 instead of INT8 | 100% | 0% | 0% | Rejected: speech and ASR disagree |

Wider context and beam10 were compiled from the exact candidate runtime, using
the existing pinned public source/header hashes and compiler packages. The
runtime package closure, all four vendor library hashes, native loader and
the 17 existing context + 27 Hindi grammar checks passed. FLOAT32 also retained
the same runtime closure and rejected under the unchanged confidence contract,
not because of an OOM. No alternative passed calibration, so none was run on
held-out windows, shipped, or offered as a quality fix. The candidate WER gap is
not explained by simply forcing the same precision as the incumbent.

### Numeric diagnosis

Actual incumbent versions were faster-whisper 1.2.1 / CTranslate2 4.9.5;
the same float16 checkpoint resolves CPU FLOAT32. Its default VAD uses
2s minimum silence and 400ms speech padding, concatenates speech then restores
timestamps, conditions on previous transcription and has temperature fallback.
The native image is source-built CT2 4.9.4 with INT8, the pinned VAD's
350ms silence/250ms padding and bounded gap grouping, independent
no-timestamp decoding plus alignment; the existing production guards differ
intentionally. These differences are not release defects on their own.

The numeric calibration VAD trace from the exact pinned ONNX runtime and
candidate planning implementation (`vad-plan-trace.cpp`) found:

| Plan | Spans | Encoded speech seconds | Reference midpoints covered | Overlap midpoints covered |
|---|---:|---:|---:|---:|
| Incumbent | 9 | 65.33 | 162/166 | 54/54 |
| Native raw | 27 | 60.89 | 163/166 | 53/54 |
| Native combined | 14 | 68.31 | 166/166 | 54/54 |

All candidate combined chunks in this clip had disjoint ownership and no
overlapping inference seams. Therefore neither simple clipping of reference
midpoints nor a failed seam explains its misses in this example. The missed
words occur within the audio it is actually asked to transcribe; midpoint coverage alone does not prove sufficient acoustic context around every word.
The paired calibration rerun reproduced exactly the same normalized word counts,
WER and recall. Of 54 overlap reference words, 40 matched both decoders, 2
matched incumbent only, none matched native only, 12 matched neither. Of 112
nonoverlap words, 79 both, 7 incumbent only, 4 native only, 22 neither.
All **nine** incumbent-only matched words are more than 0.5s from the native
owned-window boundaries, inside its requested speech spans. At boundaries
(19 refs), both matched seven, native alone two, neither ten, incumbent alone
none. This resolves the initial suspicion of native-specific VAD/seam loss for
this sample: the gap is within-covered-speech recognition, and overlap is a
shared limitation of both single-stream engines. The detailed numeric report
and exact image IDs are stored in `paired-meeting-research-results.json`;
this is explicitly not a release receipt.

To reproduce the numeric trace, build the unchanged `vad-plan-trace.cpp`
helper with the **same** compiler build stage, headers, and vendor shared
libraries as `build-pipeline.sh`/`Dockerfile.pipeline`, using the same
C++17 include/link flags and exact candidate runtime. Copy only the resulting
research executable into a disposable derivative; no full compiler packages in
the runtime. Run it on the created `TS3003a-540-120.wav` and pinned VAD ONNX,
capture its numeric JSON. Pass the output to the paired benchmark with
`--condition calibration --calibration-plan-json /path/to/trace.json`; it
reports per-reference both/incumbent-only/candidate-only/neither counts by
overlap and distance to the native owned-window boundary, without logging words.

## Next actual quality mechanism: separated anonymous streams

Two overlapping speakers are physically mixed into one channel, and a
single-stream Whisper decoder cannot emit both simultaneous lexical timelines.
Even before recognition, the existing mono wire contract requires
nonoverlapping timestamps across that one stream. Do not loosen it. A separately
qualified two-stream research representation will allow words to overlap
**across** streams while preserving nonoverlap **within** each.

`anonymous_streams.py` is a dependency-free, benchmark-only validator for exactly
two duration-identical, explicitly named public fixture streams. It checks
source/separator/ASR provenance hashes, actual WAV hashes, 16k mono PCM,
120s/100k-word bounds, schema, and per-stream monotonicity. It never accepts a
speaker name, never promotes anonymous channel order into identity, and emits
separate raw and exact-acoustic-deduplicated hypotheses with no stream label.
Only one-to-one normalized lexical/time-range copies with identical, non-silent
PCM slice bytes can be suppressed in the separate diagnostic view. Concurrent
same-spelling words with different acoustics are preserved as ambiguous; raw
observations remain for metrics. No current API/worker/Compose/schema or
release gate imports this research helper.

### Candidate selection and practical resource qualification

1. [SpeechBrain SepFormer WHAMR16k](https://huggingface.co/speechbrain/sepformer-whamr16k)
   is an official Apache-2.0 two-output, 16k model card (319MB repository).
   Authors report 13.5dB SI-SNRi on WHAMR test mixtures, not real meeting WER.
   The published recipe uses Torch/Torchaudio; no ARM64 CPU latency/RSS or
   meeting qualification is established. Verify license and exact official
   checkpoint revision, load only verified weights in a disposable audited
   conversion environment, export a fixed-window ONNX graph from the
   official source, verify numerical parity and operator/provenance hashes.
   No new opaque third-party ONNX export or unsafe model deserialization in
   the release runtime.
2. [Microsoft NOTSOFAR-1 CSS](https://github.com/microsoft/NOTSOFAR1-Challenge)
   is a meeting-specific research reference: MIT code, data CC BY 4.0,
   official separation checkpoints with separate weight-license/size
   verification still required. Its source supports CPU fallback and local
   3s windows/1.5s hops with permutation-aware overlap stitching; it emits
   three candidate streams and the full reference pipeline depends on
   FFmpeg/PyTorch/NeMo. Do not import that environment into the secure
   release. Its block-stitching method is useful design evidence, not an
   ARM64 performance guarantee.
3. Smaller [author ConvTasNet Libri2Mix 16k clean model](https://huggingface.co/JorisCos/ConvTasNet_Libri2Mix_sepclean_16k)
   is a potential lower-cost comparison. It was trained on clean read-speech
   mixes, so transfer to reverberant office meetings is unproven; the author
   card's share-alike version must be verified at the exact revision before
   reuse. Do not assume the noisy variant's research-only source noise
   license permits commercial deployment. No new weights were fetched.

First qualify a source-verified separator on 2–3s public mono windows,
same 16k sample counts and time origin, one process at a time under the
existing 2GiB/2CPU budget. Stitch anonymous stream permutations using only
local overlapping waveform evidence, not voice identity/embeddings. Keep
original audio and timestamps unmodified; run the same native ASR on each
separated stream, sequentially, and score both raw and conservatively
deduplicated views with this benchmark. Reject any length/timestamp,
nonmonotonic or provenance failure; measure peak RSS, RTF, spool size,
seam leakage, false duplicate/insertions on no-overlap clips, and word
recall/chronological and time-constrained WER for all cases. A true
improvement on the held-out heavy-overlap reference without harming the
natural/no-overlap or other established gates is required before a
separate API/wire design review. If qualified, a new explicitly scoped
wire version may carry opaque per-recording stream indexes internally,
display only unverified text and original-time playback, and never
infer speaker identity or role metrics. That future release still requires
the original security scans, provenance checks, representative qualification,
actual end-to-end playback and rollback tests, and explicit deployment
approval. All existing full-feature and transcription-only release guards
remain unchanged.
