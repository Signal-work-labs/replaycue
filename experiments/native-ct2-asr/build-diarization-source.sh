#!/usr/bin/env bash
# Build only the isolated source candidate. Never changes production Compose.
set -euo pipefail
src="$(cd "$(dirname "$0")" && pwd)"
native="${1:?native candidate image tag required}"
assets="${2:?public test assets directory required}"
ctx="$(mktemp -d)"
trap 'rm -rf "$ctx"' EXIT
mkdir -p "$assets"
python3 "$src/prepare-sherpa-source.py" "$ctx/sherpa-source"
while read -r digest name; do
  curl -fLSs --retry 2 --max-time 90 "https://raw.githubusercontent.com/microsoft/onnxruntime/fab30a46491a40f5e4c968b80e8a59acbbb91b53/include/onnxruntime/core/session/$name" -o "$ctx/$name"
  echo "$digest  $ctx/$name" | sha256sum -c -
done < "$src/onnx-headers.sha256"
# Keep the licensed and independently checksum-pinned test models unchanged.
release=https://github.com/k2-fsa/sherpa-onnx/releases/download
curl -fLSs --retry 3 --max-time 180 "$release/speaker-segmentation-models/sherpa-onnx-pyannote-segmentation-3-0.tar.bz2" -o "$ctx/seg.tar.bz2"
echo "24615ee884c897d9d2ba09bb4d30da6bb1b15e685065962db5b02e76e4996488  $ctx/seg.tar.bz2" | sha256sum -c -
curl -fLSs --retry 3 --max-time 120 "$release/speaker-recongition-models/wespeaker_en_voxceleb_resnet34.onnx" -o "$assets/diarization-embedding.onnx"
python3 - "$ctx" "$assets" <<'PY'
import sys,tarfile,shutil
from pathlib import Path
ctx,assets=map(Path,sys.argv[1:])
with tarfile.open(ctx/"seg.tar.bz2") as t:
 for name,out in (("model.onnx","diarization-segmentation.onnx"),("LICENSE","diarization-segmentation.LICENSE")):
  member=t.getmember("sherpa-onnx-pyannote-segmentation-3-0/"+name);assert member.isfile()
  with t.extractfile(member) as source,(assets/out).open("wb") as dest:shutil.copyfileobj(source,dest)
PY
(cd "$assets"; printf '%s\n' \
 '220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079  diarization-segmentation.onnx' \
 '6928c40c3b5c695352998c261cb6f2250c4e52a991e324c0f63c2e10fe7c31f8  diarization-embedding.onnx' | sha256sum -c -)
rm "$ctx/seg.tar.bz2"
cp "$src"/{Dockerfile.diarization-source,diarize.cpp} "$ctx/"
docker build --platform linux/arm64 --build-arg NATIVE="$native" -f "$ctx/Dockerfile.diarization-source" -t replaycue-native-diarized-source:local "$ctx"
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges replaycue-native-diarized-source:local sh -ec '
  /lib/ld-linux-aarch64.so.1 --list /opt/diarization/bin/replaycue-diarize
  /lib/ld-linux-aarch64.so.1 --list /usr/local/bin/native-asr
  test ! -e /opt/diarization/lib/libonnxruntime.so
  if command -v python || command -v python3 || apk info -e sqlite-libs; then exit 1; fi
' > "$ctx/linkage.txt"
cat "$ctx/linkage.txt"
if grep -Ei 'libsqlite|libpython|libav(codec|format|util|filter|device)|libsw(resample|scale)|ffmpeg|not found' "$ctx/linkage.txt"; then exit 1; fi
grep -F '/opt/ct2/lib/libonnxruntime.so.1' "$ctx/linkage.txt"
