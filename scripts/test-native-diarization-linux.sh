#!/usr/bin/env bash
# Separate public-speech feasibility artifact, never a production service.
set -euo pipefail
root="$(cd "$(dirname "$0")/.." && pwd)"
decoder="${1:?locked Linux ARM64 Rust decoder required}"
grype="${2:?verified Grype binary required}"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir "$work/ctx" "$work/assets" "$work/assets/jfk"
chmod 755 "$work" "$work/assets"
fetch() { curl -fLSs --retry 3 --max-time 180 "$1" -o "$2"; }
release=https://github.com/k2-fsa/sherpa-onnx/releases/download
fetch "$release/v2.0.4/sherpa-onnx-v2.0.4-linux-aarch64-shared-cpu.tar.bz2" "$work/sherpa.tar.bz2"
echo "e17a7c8a8871863f7d6ea5521d33b1ac9700dbf5ee131772834fbe17a1eced4e  $work/sherpa.tar.bz2" | sha256sum -c -
fetch "$release/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2" "$work/segmentation.tar.bz2"
echo "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488  $work/segmentation.tar.bz2" | sha256sum -c -
# Extract only selected regular files, never archive paths or symlinks.
python3 - "$work" <<'PY'
from pathlib import Path
import shutil,sys,tarfile
root=Path(sys.argv[1])
with tarfile.open(root/"sherpa.tar.bz2") as t:
 for name in ("bin/sherpa-onnx-offline-speaker-diarization","lib/libonnxruntime.so"):
  m=t.getmember("sherpa-onnx-v2.0.4-linux-aarch64-shared-cpu/"+name)
  assert m.isfile()
  with t.extractfile(m) as source, (root/"ctx"/Path(name).name).open("wb") as dest: shutil.copyfileobj(source,dest)
with tarfile.open(root/"segmentation.tar.bz2") as t:
 for name in ("model.onnx","LICENSE"):
  m=t.getmember("sherpa-onnx-pyannote-segmentation-3-0/"+name); assert m.isfile()
  with t.extractfile(m) as source, (root/"assets"/name).open("wb") as dest: shutil.copyfileobj(source,dest)
PY
fetch "$release/speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx" "$work/assets/embedding.onnx"
fetch https://raw.githubusercontent.com/openai/whisper/86098128c0b4f24f0e2aa2994de830614b474227/tests/jfk.flac "$work/assets/jfk.flac"
fetch https://huggingface.co/datasets/FluidInference/fleurs-full/resolve/1cca811bb8ea4d370345f108f00518167040282c/fr_fr/fr_fr_0000.wav "$work/assets/french.wav"
(cd "$work/assets"; printf '%s\n' \
 '220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079  model.onnx' \
 '6928c40c3b5c695352998c261cb6f2250c4e52a991e324c0f63c2e10fe7c31f8  embedding.onnx' \
 '63a4b1e4c1dc655ac70961ffbf518acd249df237e5a0152faae9a4a836949715  jfk.flac' \
 'f3bcc73d77ba26bb9c312383cc1a56a84a2c3a8eaa93ff321783c2353c6f9790  french.wav' | sha256sum -c -)
# Main upstream sources are checked in addition to the image scan; not a
# complete embedded-dependency SBOM, which is still required for release.
for commit in 4d40f91e0ddedf4bc7937aee5a2ca5862785a745 33ca9628233dc8f002435e868d4c2e9f82766ca1; do
 curl -fsSL --retry 3 --max-time 60 https://api.osv.dev/v1/query -H 'Content-Type: application/json' -d "{\"commit\":\"$commit\"}" |
 python3 -c 'import json,sys; v=json.load(sys.stdin).get("vulns",[]); assert not v,v'
done
cp "$root/experiments/native-ct2-asr/"{Dockerfile.diarization-proof,pipeline-runtime.lock} "$work/ctx/"
docker build --platform linux/arm64 -f "$work/ctx/Dockerfile.diarization-proof" -t replaycue-diarization-proof:local "$work/ctx"
image="$(docker image inspect replaycue-diarization-proof:local --format '{{.Id}}')"
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges "$image" sh -ec '
 if command -v python || command -v python3 || apk info -e sqlite-libs; then exit 1; fi
 /lib/ld-linux-aarch64.so.1 --list /opt/diarization/bin/sherpa-onnx-offline-speaker-diarization
' > "$work/linkage.txt"
if grep -Ei 'libsqlite|libpython|libav(codec|format|util|filter|device)|libsw(resample|scale)|ffmpeg|not found' "$work/linkage.txt"; then exit 1; fi
"$grype" "docker:$image" --fail-on medium
"$decoder" "$work/assets/jfk.flac" "$work/assets/jfk" --max-seconds 600 --max-pcm-bytes 125829120 --resample-16k
python3 - "$work/assets" <<'PY'
from pathlib import Path
import array,sys,wave,json
root=Path(sys.argv[1])
def read(p):
 with wave.open(str(p)) as f:
  assert f.getframerate()==16000 and f.getsampwidth()==2 and f.getnchannels()==1
  return array.array("h",f.readframes(f.getnframes()))
l,r=(read(root/"jfk"/f"channel-{i}.wav") for i in (1,2))
a=array.array("h",((x+y)//2 for x,y in zip(l,r)));b=read(root/"french.wav")
expected=[];pos=0
with wave.open(str(root/"combined.wav"),"wb") as w:
 w.setparams((1,2,16000,0,"NONE","not compressed"))
 for label,data in (("A",a),("B",b),("A",a),("B",b)):
  expected.append((label,pos/16000,(pos+len(data))/16000))
  w.writeframes(data.tobytes());w.writeframes(bytes(32000));pos+=len(data)+16000
(root/"expected.json").write_text(json.dumps(expected))
PY
chmod -R a+rX "$work/assets"
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
 --memory 2g --cpus 2 --pids-limit 128 --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m \
 -v "$work/assets:/fixtures:ro" "$image" /opt/diarization/bin/sherpa-onnx-offline-speaker-diarization \
 --segmentation.pyannote-model=/fixtures/model.onnx --embedding.model=/fixtures/embedding.onnx \
 --clustering.num-clusters=-1 --segmentation.num-threads=2 --embedding.num-threads=2 /fixtures/combined.wav \
 2>&1 | tee "$work/result.log"
python3 - "$work" <<'PY'
from pathlib import Path
import re,json,sys
root=Path(sys.argv[1])
segments=[(float(s),float(e),v) for s,e,v in re.findall(r"(?m)^([0-9.]+) -- ([0-9.]+) (speaker_\d+)\s*$",(root/"result.log").read_text())]
labels={v for _,_,v in segments}
assert len(labels)==2,labels
mapping={}
for label,start,end in json.loads((root/"assets/expected.json").read_text()):
 scores={}
 for s,e,v in segments:scores[v]=scores.get(v,0)+max(0,min(e,end)-max(s,start))
 best=max(scores,key=scores.get);assert scores[best]>2 and scores[best]/sum(scores.values())>=.98
 assert mapping.setdefault(label,best)==best,"repeated speaker split"
assert len(set(mapping.values()))==2
print("ARM64 native mono diarization proof: 2 anonymous labels, all 4 interval identities consistent; not production-qualified")
PY
