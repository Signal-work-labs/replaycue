# Four recorded headset tracks (research only)

This is a failed calibration diagnostic, not a source separator or a release qualification. It tests whether simply transcribing four synchronized original AMI close-talking microphone tracks and merging their anonymous word observations is enough to improve overlap coverage. The 120-second TS3003a 540–660s window was preselected in the existing paired mixed-mono research, before any new channel inference. All four channels were used; none were selected using the reference.

The [AMI Meeting Corpus](https://groups.inf.ed.ac.uk/ami/corpus/) is by the AMI Consortium, [CC BY 4.0](https://groups.inf.ed.ac.uk/ami/corpus/license.shtml). The [official four public headset files](https://groups.inf.ed.ac.uk/ami/AMICorpusMirror/amicorpus/TS3003a/audio/) were each verified as mono PCM16/16kHz via a bounded HTTP range 0–65535. WAV data starts at byte 44, so the requested byte range 17280044–21120043 contains exactly the preselected 120s. The range response was HTTP 206 with matching Content-Range and the source ETag from the header request (If-Match); each excerpt was written as a standard mono PCM WAV and hashed in `tracks.json`. No audio or transcript text is committed. The original mixed-mono fixture, reference annotations and model/VAD hashes come from the prior paired benchmark. Reproduce using those exact assets and the four excerpts named `track-0.wav` to `track-3.wav` in a separate local directory. The manifest hash is enforced by the runner.

On 2 Jan 2027, the exact previously built secure native ARM64 INT8 image `0692c4948f398c6e6d4a88436c5f3599ccca748c473a495bc8081f499104080f` passed a new Grype 0.124.0 medium+ scan with zero matches (valid DB built 06:18:27 UTC); no scan ignore rules, no production mounts, and no separator execution. The runner calls the existing fail-closed scan, uses single WAV read-only mounts, non-root, network-none, 2 CPU / 2GB memory+swap, and verifies each native wire response before scoring. Five real native runs completed without unclear audio.

| Condition | Tokens | Overlap recall (54 refs) | Nonoverlap recall (112 refs) | Chronological WER | Time-constrained WER | p95 same-token timestamp error | Sequential latency |
|---|---:|---:|---:|---:|---:|---:|---:|
| Mixed mono | 140 | 40/54 (74.07%) | 83/112 (74.11%) | 28.92% | 30.12% | 0.961s | 86.22s |
| Four anonymous track raw merge | 376 | 37/54 (68.52%) | 85/112 (75.89%) | 156.63% | 160.24% | 1.469s | 314.44s |

Peak per-process cgroup memory was 1,156,714,496 bytes. The raw approach failed: lower overlap recall, much higher insertion/edit error, slower than the 300s research budget. Original headset channels are not perfectly isolated signals; cross-talk/duplicate and incorrectly timed observations are plausible causes, not measured speaker attribution. The metric uses chronological ordering; no claim is made about optimal reference combination or diarization DER. Do not publish the raw merged transcript, discard coincident identical tokens based on spelling alone, or enable auto speaker labels. Keep the existing mono release and separation gates unchanged. This motivates source-aware cancellation/separation with independently verified models and blinded held-out measurement instead of simply decoding more tracks.

To rerun (from repo root; all paths refer to locally verified public research inputs):

```sh
python3 -B experiments/sepformer-whamr16k/track-calibration/track_recovery.py \
  --repo . --scanner /path/to/verified/grype --db /path/to/fresh/db \
  --assets /path/to/native-assets --annotations /path/to/ami-annotations.zip \
  --mix /path/to/TS3003a-540-120.wav --tracks /path/to/public-track-excerpts \
  --manifest experiments/sepformer-whamr16k/track-calibration/tracks.json
```

`benchmark.jsonl` contains aggregate scores/counts, timing, exact hashes and security receipts only. No private data, speaker claims or release authorization. Do not substitute this for the pending real mono source-separation calibration.
