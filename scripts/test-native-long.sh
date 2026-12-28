#!/usr/bin/env bash
# Isolated V2 qualification. Creates and removes only fresh disposable volumes.
set -euo pipefail
test "$#" -eq 3 || test "$#" -eq 4 || { echo "usage: $0 NATIVE_IMAGE APP_IMAGE ASSETS [--full-limit]" >&2; exit 2; }
full_limit=false
if [ "$#" -eq 4 ]; then test "$4" = --full-limit; full_limit=true; fi
native="$(docker image inspect "$1" --format '{{.Id}}')"
app="$(docker image inspect "$2" --format '{{.Id}}')"
assets="$(cd "$3" && pwd)"
root="$(cd "$(dirname "$0")/.." && pwd)"
name="replaycue-long-$$-$RANDOM"
socket="$name-socket"; spool="$name-spool"; sample="$name-sample"
cleanup() {
  rc=$?; trap - EXIT
  if [ "$rc" != 0 ]; then docker logs "$name" >&2 || true; fi
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker volume rm "$socket" "$spool" "$sample" >/dev/null 2>&1 || true
  exit "$rc"
}
trap cleanup EXIT
for v in "$socket" "$spool" "$sample"; do docker volume create "$v" >/dev/null; done
docker run --rm --network none --read-only --user 0:0 --cap-drop ALL --cap-add CHOWN --cap-add FOWNER \
  --security-opt no-new-privileges \
  -v "$socket:/socket" -v "$spool:/spool" -v "$sample:/sample" "$native" sh -ec '
    test -z "$(ls -A /spool)" && test -z "$(ls -A /sample)" && test -z "$(ls -A /socket)"
    chmod 0700 /spool; chmod 0750 /socket; chmod 0755 /sample
    chown 65532:65532 /spool /socket /sample
  '
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
  --memory 256m --pids-limit 64 -v "$assets:/fixtures:ro" -v "$sample:/sample" "$native" sh -ec '
    echo "4aa8dbc00718617339a95f41727d74ae44db1df1e89ca781ecb23636de25224d  /fixtures/phone.ogg" | sha256sum -c -
    echo "63a4b1e4c1dc655ac70961ffbf518acd249df237e5a0152faae9a4a836949715  /fixtures/jfk.flac" | sha256sum -c -
    cp /fixtures/jfk.flac /sample/jfk.flac
    mkdir /sample/raw
    /usr/local/bin/replaycue-audio-decode /fixtures/phone.ogg /sample/raw
  '
docker run --rm -i --network none --user 65532:65532 --read-only --cap-drop ALL --security-opt no-new-privileges \
  --memory 256m --pids-limit 64 -e FULL_LIMIT="$full_limit" -v "$sample:/sample" "$app" python - <<'PYCODE'
import os, struct, wave
from pathlib import Path
with wave.open("/sample/raw/channel-1.wav","rb") as source:
 rate=source.getframerate()
 assert source.getnchannels()==1 and source.getsampwidth()==2
 source.setpos(27*rate)
 pcm=source.readframes(110*rate)
 assert len(pcm)==220*rate
def create(path,repeats,quiet=0):
 with wave.open(str(path),"wb") as f:
  f.setparams((1,2,rate,0,"NONE","not compressed"))
  for i in range(repeats):
   if i and quiet:
    for _ in range(quiet): f.writeframesraw(bytes(rate*2))
   f.writeframesraw(pcm)
create(Path("/sample/110s.wav"),1)
create(Path("/sample/660s.wav"),6)
create(Path("/sample/990s-gap.wav"),2,770)
# Construct stereo channel controls exclusively from the pinned spoken excerpt.
def stereo_file(path, left, right):
 assert len(left)==len(right)
 interleaved=bytearray(2*len(left))
 interleaved[0::4]=left[0::2]; interleaved[1::4]=left[1::2]
 interleaved[2::4]=right[0::2]; interleaved[3::4]=right[1::2]
 with wave.open(str(path),"wb") as f:
  f.setparams((2,2,rate,0,"NONE","not compressed")); f.writeframes(interleaved)
# Each active channel has its own separate 20 seconds of the public recording.
part=pcm[:40*rate]; silence=bytes(len(part))
stereo_file(Path("/sample/distinct-stereo.wav"),part+silence,silence+part)
# A lengthy duplicate speech recording with a short independent channel at
# its end must not be treated as a harmless dual mono recording.
tail=pcm[2*rate:2*rate+rate//2]
stereo_file(Path("/sample/ambiguous-stereo.wav"),pcm+bytes(len(tail)),pcm+tail)
if os.environ["FULL_LIMIT"] == "true":
 # Sparse PCM file at the exact existing 500 MiB API boundary. Public
 # speech early and late; middle is zero-valued silence, not fabricated speech.
 size=500*1024*1024
 data=size-44
 with open("/sample/500mib.wav","wb") as f:
  f.write(struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF",size-8,b"WAVE",b"fmt ",16,1,1,rate,rate*2,2,16,b"data",data))
  f.write(pcm)
  f.seek(size-len(pcm))
  f.write(pcm)
 assert Path("/sample/500mib.wav").stat().st_size == size
Path("/sample/raw/channel-1.wav").unlink()
Path("/sample/raw").rmdir()
PYCODE
docker run -d --name "$name" --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --memory 1g --cpus 2 --pids-limit 128 \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m \
  -v "$socket:/socket" -v "$spool:/spool" -v "$assets:/fixtures:ro" \
  "$native" /usr/local/bin/native-asr --socket-long /socket/asr.sock /fixtures/model /fixtures/vad.onnx english en /spool >/dev/null
for try in $(seq 1 120); do
  if docker exec "$name" test -S /socket/asr.sock; then break; fi
  if [ "$(docker inspect "$name" --format '{{.State.Running}}')" != true ]; then docker logs "$name"; exit 1; fi
  sleep 1
done
docker exec "$name" test -S /socket/asr.sock
docker run --rm --network none --read-only --group-add 65532 --cap-drop ALL \
  --security-opt no-new-privileges --memory 256m --cpus 1 --pids-limit 128 \
  -v "$socket:/socket:ro" -v "$sample:/sample:ro" \
  -e FULL_LIMIT="$full_limit" -v "$root/experiments/native-ct2-asr/long-compare.py:/compare.py:ro" "$app" python -u /compare.py
docker exec "$name" sh -ec 'test -z "$(ls -A /spool)"; echo "Spool cleanup passed"; cat /sys/fs/cgroup/memory.peak'
docker stop "$name" >/dev/null
