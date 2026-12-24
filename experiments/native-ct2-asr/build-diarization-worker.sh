#!/usr/bin/env bash
# Verified vendor native libraries. No model executable or Python runtime.
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
native="${1:?native image tag required}"
assets="${2:?dedicated synthetic fixture directory required}"
ctx="$(mktemp -d)"
trap 'rm -rf "$ctx"' EXIT
mkdir -p "$ctx/sherpa-onnx/c-api" "$assets"
release=https://github.com/k2-fsa/sherpa-onnx/releases/download
curl -fLSs --retry 3 --max-time 180 "$release/v2.0.4/sherpa-onnx-v2.0.4-linux-aarch64-shared-cpu-lib.tar.bz2" -o "$ctx/libs.tar.bz2"
echo "1d2aa0aa974438cca101bb7cbf54995bf305ac0f6992d058f2b3fe29b5c2008c  $ctx/libs.tar.bz2" | sha256sum -c -
curl -fLSs --retry 3 --max-time 180 "$release/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2" -o "$ctx/seg.tar.bz2"
echo "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488  $ctx/seg.tar.bz2" | sha256sum -c -
curl -fLSs --retry 3 --max-time 120 "$release/speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx" -o "$assets/diarization-embedding.onnx"
curl -fLSs --retry 3 --max-time 90 https://raw.githubusercontent.com/k2-fsa/sherpa-onnx/4d40f91e0ddedf4bc7937aee5a2ca5862785a745/sherpa-onnx/c-api/c-api.h -o "$ctx/sherpa-onnx/c-api/c-api.h"
python3 - "$ctx" "$assets" <<'PY'
import sys,tarfile,shutil
from pathlib import Path
ctx,assets=map(Path,sys.argv[1:])
with tarfile.open(ctx/"libs.tar.bz2") as t:
 for name in ("libsherpa-onnx-c-api.so","libonnxruntime.so"):
  member=t.getmember("sherpa-onnx-v2.0.4-linux-aarch64-shared-cpu-lib/lib/"+name)
  assert member.isfile()
  with t.extractfile(member) as src,(ctx/name).open("wb") as dst:shutil.copyfileobj(src,dst)
with tarfile.open(ctx/"seg.tar.bz2") as t:
 for name,out in (("model.onnx","diarization-segmentation.onnx"),("LICENSE","diarization-segmentation.LICENSE")):
  member=t.getmember("sherpa-onnx-pyannote-segmentation-3-0/"+name);assert member.isfile()
  with t.extractfile(member) as src,(assets/out).open("wb") as dst:shutil.copyfileobj(src,dst)
PY
(cd "$assets"; printf '%s\n' \
 '220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079  diarization-segmentation.onnx' \
 '6928c40c3b5c695352998c261cb6f2250c4e52a991e324c0f63c2e10fe7c31f8  diarization-embedding.onnx' | sha256sum -c -)
# Direct upstream source advisories are checked; this does not yet certify
# every dependency statically embedded in the vendor C API release.
for commit in 4d40f91e0ddedf4bc7937aee5a2ca5862785a745 33ca9628233dc8f002435e868d4c2e9f82766ca1; do
 curl -fsSL --retry 3 --max-time 60 https://api.osv.dev/v1/query -H 'Content-Type: application/json' -d "{\"commit\":\"$commit\"}" |
 python3 -c 'import json,sys; v=json.load(sys.stdin).get("vulns",[]); assert not v,v'
done
cp "$src"/{Dockerfile.diarization-worker,diarize.cpp} "$ctx/"
docker build --platform linux/arm64 --build-arg NATIVE="$native" -f "$ctx/Dockerfile.diarization-worker" -t replaycue-native-diarized:local "$ctx"
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges replaycue-native-diarized:local sh -ec '
 /lib/ld-linux-aarch64.so.1 --list /opt/diarization/bin/replaycue-diarize
 /lib/ld-linux-aarch64.so.1 --list /usr/local/bin/native-asr
 if command -v python || command -v python3 || apk info -e sqlite-libs; then exit 1; fi
' > "$ctx/linkage.txt"
cat "$ctx/linkage.txt"
if grep -Ei 'libsqlite|libpython|libav(codec|format|util|filter|device)|libsw(resample|scale)|ffmpeg|not found' "$ctx/linkage.txt"; then exit 1; fi
