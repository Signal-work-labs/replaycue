#!/usr/bin/env bash
# Disposable local/CI two-container test; never call the live compose stack.
set -euo pipefail
test "$#" -eq 3 || test "$#" -eq 4
asr_image="$1"
app_image="$2"
assets="$(cd "$3" && pwd)"
reference_image="${4:-$asr_image}"
native=false
prep_memory=512m
if [ "$#" -eq 4 ]; then native=true; prep_memory=1g; fi
root="$(cd "$(dirname "$0")/.." && pwd)"
name="replaycue-asr-smoke-$$-$RANDOM"
socket_volume="$name-socket"
sample_volume="$name-sample"
cleanup() {
  rc=$?
  trap - EXIT
  docker rm -f "$name" >/dev/null 2>&1 || true
  docker volume rm "$socket_volume" "$sample_volume" >/dev/null 2>&1 || true
  exit "$rc"
}
trap cleanup EXIT
docker volume create "$socket_volume" >/dev/null
docker volume create "$sample_volume" >/dev/null
docker run --rm --network none --read-only --user 0:0 \
  --mount "type=volume,src=$socket_volume,dst=/socket" \
  --mount "type=volume,src=$sample_volume,dst=/sample" "$asr_image" \
  sh -ec 'chown 65532:65532 /socket /sample; chmod 0750 /socket; chmod 0755 /sample'
# Decode only the pinned public phone fixture, into an empty private output directory.
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
  --memory "$prep_memory" --cpus 2 --pids-limit 128 --tmpfs /tmp:rw,nosuid,nodev,noexec,size=128m \
  --mount "type=bind,src=$assets,dst=/fixtures,readonly" \
  --mount "type=volume,src=$sample_volume,dst=/sample" -e REPLAYCUE_NATIVE_REFERENCE="$native" "$reference_image" python -c '
from pathlib import Path
import shutil, subprocess, tempfile, wave
from direct import verify, Engine, transcribe_result
root=Path("/fixtures")
verify(root/"phone.ogg","4aa8dbc00718617339a95f41727d74ae44db1df1e89ca781ecb23636de25224d",16*1024*1024)
verify(root/"jfk.flac","63a4b1e4c1dc655ac70961ffbf518acd249df237e5a0152faae9a4a836949715",2*1024*1024)
shutil.copyfile(root/"jfk.flac","/sample/jfk.flac")
with tempfile.TemporaryDirectory() as temp:
 subprocess.run(["/usr/local/bin/replaycue-audio-decode","/fixtures/phone.ogg",temp],check=True,capture_output=True)
 with wave.open(str(Path(temp)/"channel-1.wav"),"rb") as f:
  rate=f.getframerate()
  assert f.getnchannels()==1 and f.getsampwidth()==2
  f.setpos(27*rate); pcm=f.readframes(110*rate)
  assert len(pcm)==110*rate*2
  with wave.open("/sample/110s.wav","wb") as out:
   out.setparams((1,2,rate,0,"NONE","not compressed"));out.writeframes(pcm)
if __import__("os").environ.get("REPLAYCUE_NATIVE_REFERENCE") == "true":
 import json
 engine=Engine(root/"model",root/"vad.onnx")
 result=transcribe_result(Path("/sample/110s.wav"),Path("/usr/local/bin/replaycue-audio-decode"),engine)
 Path("/sample/reference.json").write_text(json.dumps(result))
 # Repeat only the already pinned public speech, to stress the long spoken
 # path and seam/offset accounting; this is not an independent quality corpus.
 with wave.open("/sample/110s.wav","rb") as source:
  params=source.getparams(); pcm=source.readframes(source.getnframes())
  assert params.nframes/params.framerate == 110
 for repeats in (5,6):
  with wave.open(f"/sample/{110*repeats}s.wav","wb") as target:
   target.setparams(params)
   for _ in range(repeats):
    target.writeframes(pcm)
 # Reuse the pinned existing test harness 600s stereo silence, decimated
 # 3:1 to fit the real 64 MiB encoded upload limit. No production audio.
 with wave.open(str(root/"silent-10min-stereo-48k.wav"),"rb") as source:
  assert (source.getnchannels(),source.getsampwidth(),source.getframerate(),source.getnframes()) == (2,2,48000,600*48000)
  with wave.open("/sample/600s.wav","wb") as target:
   target.setparams((2,2,16000,0,"NONE","not compressed"))
   for _ in range(600):
    pcm=source.readframes(48000)
    assert len(pcm)==48000*4 and not any(pcm)
    # All four bytes of each frame are zero; take one of every three frames.
    target.writeframes(pcm[:16000*4])
'
if "$native"; then
  asr_cmd=(/usr/local/bin/native-asr --socket /socket/asr.sock /fixtures/model /fixtures/vad.onnx)
else
  asr_cmd=(python -u sidecar.py --socket /socket/asr.sock --decoder /usr/local/bin/replaycue-audio-decode --model /fixtures/model --vad /fixtures/vad.onnx)
fi
docker run -d --name "$name" --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --memory 1g --cpus 2 --pids-limit 128 \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=256m \
  --mount "type=volume,src=$socket_volume,dst=/socket" \
  --mount "type=bind,src=$assets,dst=/fixtures,readonly" \
  "$asr_image" "${asr_cmd[@]}" >/dev/null
for try in $(seq 1 120); do
  if docker exec "$name" test -S /socket/asr.sock; then break; fi
  if [ "$(docker inspect "$name" --format '{{.State.Running}}')" != true ]; then docker logs "$name"; exit 1; fi
  sleep 1
done
docker exec "$name" test -S /socket/asr.sock
extra=(--env REPLAYCUE_SYNTHETIC_FIXTURES=)
if [ -n "${REPLAYCUE_SYNTHETIC_FIXTURES:-}" ]; then
  extra=(--mount "type=bind,src=$REPLAYCUE_SYNTHETIC_FIXTURES,dst=/synthetic,readonly" -e REPLAYCUE_SYNTHETIC_FIXTURES=/synthetic)
fi
docker run --rm --network none --read-only --group-add 65532 --cap-drop ALL \
  --security-opt no-new-privileges --memory 512m --cpus 1 --pids-limit 128 \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=64m \
  --mount "type=volume,src=$socket_volume,dst=/socket,readonly" \
  --mount "type=volume,src=$sample_volume,dst=/sample,readonly" \
  --mount "type=bind,src=$root/experiments/direct-ct2-asr/sidecar_smoke.py,dst=/smoke.py,readonly" \
  "${extra[@]}" "$app_image" python -u /smoke.py
if "$native"; then
  docker run --rm --network none --read-only --group-add 65532 --cap-drop ALL \
    --security-opt no-new-privileges --memory 512m --pids-limit 128 \
    --mount "type=volume,src=$socket_volume,dst=/socket,readonly" \
    --mount "type=volume,src=$sample_volume,dst=/sample,readonly" \
    --mount "type=bind,src=$root/experiments/native-ct2-asr/native-compare.py,dst=/compare.py,readonly" \
    "$app_image" python -u /compare.py
fi
docker exec "$name" cat /sys/fs/cgroup/memory.peak
docker stop "$name" >/dev/null
docker logs "$name"
