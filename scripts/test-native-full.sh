#!/usr/bin/env bash
# V3 qualification: actual high-rate stereo public speech separated by silence.
# Host flac is only a test-fixture encoder; not installed in either image.
set -euo pipefail
test "$#" -eq 3 || test "$#" -eq 4
native="$(docker image inspect "$1" --format '{{.Id}}')"
app="$(docker image inspect "$2" --format '{{.Id}}')"
assets="$(cd "$3" && pwd)"
seconds=990
if [ "$#" -eq 4 ]; then test "$4" = --full-limit; seconds=28800; fi
root="$(cd "$(dirname "$0")/.." && pwd)"
name="replaycue-full-$$-$RANDOM"
socket="$name-socket"; spool="$name-spool"
work="$(mktemp -d)"
cleanup() {
  rc=$?; trap - EXIT
  if [ "$rc" != 0 ]; then docker logs "$name" >&2 || true; fi
  docker rm -f "$name" "$name-partial" >/dev/null 2>&1 || true
  docker volume rm "$socket" "$spool" >/dev/null 2>&1 || true
  rm -rf "$work"
  exit "$rc"
}
trap cleanup EXIT
command -v flac >/dev/null
mkdir "$work/decoded"
chmod 755 "$work"
echo "4aa8dbc00718617339a95f41727d74ae44db1df1e89ca781ecb23636de25224d  $assets/phone.ogg" | sha256sum -c -
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
  --user "$(id -u):$(id -g)" --memory 256m -v "$assets:/assets:ro" -v "$work/decoded:/out" \
  "$native" /usr/local/bin/replaycue-audio-decode /assets/phone.ogg /out
# 44.1 kHz original speech, encoded stereo FLAC whose source PCM exceeds the
# old 1 GiB cap for the full test. Stream raw bytes directly; no >4GB WAV.
rate="$(python3 -c 'import sys,wave; f=wave.open(sys.argv[1]); print(f.getframerate())' "$work/decoded/channel-1.wav")"
test "$rate" = 44100
python3 - "$work/decoded/channel-1.wav" "$seconds" <<'PY' | \
 flac -f -0 --silent --force-raw-format --endian=little --sign=signed --channels=2 --bps=16 \
 --sample-rate="$rate" --input-size="$((seconds*rate*4))" --output-name="$work/high-rate.flac" -
import sys,wave
with wave.open(sys.argv[1],"rb") as w:
 rate=w.getframerate()
 assert w.getnchannels()==1 and w.getsampwidth()==2
 w.setpos(27*rate); pcm=w.readframes(110*rate)
 assert len(pcm)==110*rate*2
def channel(pcm, left):
 buf=bytearray(len(pcm)*2)
 n=0 if left else 2
 buf[n::4]=pcm[0::2];buf[n+1::4]=pcm[1::2]
 return buf
sys.stdout.buffer.write(channel(pcm,True))
zero=bytes(rate*4)
for _ in range(int(sys.argv[2])-220):
 sys.stdout.buffer.write(zero)
sys.stdout.buffer.write(channel(pcm,False))
PY
# Verify output is a true compressed source below the upload ceiling.
test "$(wc -c < "$work/high-rate.flac")" -lt "$((500*1024*1024))"
chmod a+r "$work/high-rate.flac"
if [ "$seconds" = 28800 ]; then
  python3 - "$work/decoded/channel-1.wav" "$work/exact-500mib.wav" <<'PY'
import struct,sys,wave
size=500*1024*1024; data=size-44
with wave.open(sys.argv[1],"rb") as w:
 rate=w.getframerate(); w.setpos(27*rate); pcm=w.readframes(110*rate)
with open(sys.argv[2],"wb") as f:
 f.write(struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF",size-8,b"WAVE",b"fmt ",16,1,1,rate,rate*2,2,16,b"data",data))
 f.write(pcm); f.seek(size-len(pcm)); f.write(pcm)
PY
  chmod a+r "$work/exact-500mib.wav"
fi
docker volume create "$socket" >/dev/null
docker volume create "$spool" >/dev/null
docker run --rm --network none --read-only --user 0:0 --cap-drop ALL --cap-add CHOWN --cap-add FOWNER \
  --security-opt no-new-privileges -v "$socket:/socket" -v "$spool:/spool" "$native" sh -ec '
    test -z "$(ls -A /socket)"; test -z "$(ls -A /spool)"
    chmod 0750 /socket; chmod 0700 /spool; chown 65532:65532 /socket /spool
  '
# A foreign/unknown entry must never be removed, even alongside recognizable
# abandoned private files. Use only these synthetic isolated test volumes.
docker run --rm --network none --read-only --cap-drop ALL \
 -v "$spool:/spool" "$native" sh -ec '
   umask 077; mkdir /spool/rc-native-Ab12Cd; : > /spool/rc-native-Ab12Cd/recording.wav
   : > /spool/unknown-control
 '
if docker run --rm --network none --read-only --cap-drop ALL \
 --security-opt no-new-privileges --memory 2g --cpus 2 \
 -v "$socket:/socket" -v "$spool:/spool" -v "$assets:/fixtures:ro" "$native" \
 /usr/local/bin/native-asr --socket-full /socket/asr.sock /fixtures/model /fixtures/vad.onnx english en /spool; then
 echo "Unknown spool entry accepted"; exit 1
fi
docker run --rm --network none --read-only --cap-drop ALL -v "$spool:/spool" "$native" sh -ec '
 test -f /spool/rc-native-Ab12Cd/recording.wav; test -f /spool/unknown-control
 rm /spool/unknown-control
 '
# A dead process leaves a real Unix socket on the private mount.
docker run --rm --network none --read-only --user 65532:65532 --cap-drop ALL \
 -v "$socket:/socket" "$app" python -c 'import os,socket; s=socket.socket(socket.AF_UNIX); s.bind("/socket/asr.sock"); os.chmod("/socket/asr.sock",0o660); s.close()'
docker run -d --name "$name" --network none --read-only --cap-drop ALL \
  --security-opt no-new-privileges --memory 2g --cpus 2 --pids-limit 128 \
  --tmpfs /tmp:rw,nosuid,nodev,noexec,size=32m \
  -v "$socket:/socket" -v "$spool:/spool" -v "$assets:/fixtures:ro" \
  "$native" /usr/local/bin/native-asr --socket-full /socket/asr.sock /fixtures/model /fixtures/vad.onnx english en /spool >/dev/null
# A stale pathname is not readiness. Wait for this container's kernel
# AF_UNIX listener (SO_ACCEPTCON) and completed spool reclamation.
native_ready() {
  docker exec "$name" sh -ec 'test -S /socket/asr.sock && test -z "$(ls -A /spool)"' &&
    docker exec "$name" sh -ec '
      while read -r number ref protocol flags type state inode path; do
        if [ "$flags" = 00010000 ] && [ "$type" = 0001 ] && [ "$state" = 01 ] && [ "$path" = /socket/asr.sock ]; then exit 0; fi
      done < /proc/net/unix
      exit 1
    '
}
wait_for_native() {
  for try in $(seq 1 120); do
    if native_ready; then return 0; fi
    if [ "$(docker inspect "$name" --format '{{.State.Running}}')" != true ]; then
      docker logs "$name"; return 1
    fi
    sleep 1
  done
  echo "Native listener or private spool not ready" >&2
  return 1
}
wait_for_native
recovery_logs="$(docker logs "$name" 2>&1)"
grep -q 'Reclaimed abandoned native socket' <<<"$recovery_logs"
grep -q 'Reclaimed abandoned private native spool directories: 1' <<<"$recovery_logs"
echo "V3 stale socket and known spool recovered; unknown entry preserved"
# A second process may not clear any files while the first owns its directory.
if docker run --rm --network none --read-only --cap-drop ALL \
 --security-opt no-new-privileges --memory 2g --cpus 2 \
 -v "$socket:/socket" -v "$spool:/spool" -v "$assets:/fixtures:ro" "$native" \
 /usr/local/bin/native-asr --socket-full /socket/asr.sock /fixtures/model /fixtures/vad.onnx english en /spool; then
 echo "Concurrent native service accepted"; exit 1
fi
# Real SIGKILL recovery while a partial upload is being spooled. This is our
# disposable native container/client only; no live worker or user data.
docker run -d --name "$name-partial" --network none --read-only --group-add 65532 --cap-drop ALL \
 --security-opt no-new-privileges -v "$socket:/socket:ro" "$app" python -c '
import socket,struct,time
s=socket.socket(socket.AF_UNIX);s.connect("/socket/asr.sock")
s.sendall(struct.pack(">8s4sQ",b"RCASR003",b"FLAC",50000000)+b"fLaC"+bytes(65536-4))
time.sleep(120)
' >/dev/null
for try in $(seq 1 30); do
 if docker exec "$name" sh -ec 'for file in /spool/rc-native-*/recording.flac; do test -s "$file" && exit 0; done; exit 1'; then break; fi
 sleep 1
done
docker exec "$name" sh -ec 'for file in /spool/rc-native-*/recording.flac; do test -s "$file" && exit 0; done; exit 1'
docker kill --signal KILL "$name" >/dev/null
docker rm -f "$name-partial" >/dev/null
docker start "$name" >/dev/null
wait_for_native
recovery_logs="$(docker logs "$name" 2>&1)"
test "$(grep -c 'Reclaimed abandoned native socket' <<<"$recovery_logs")" -eq 2
test "$(grep -c 'Reclaimed abandoned private native spool directories: 1' <<<"$recovery_logs")" -eq 2
echo "V3 abandoned socket/spool recovery and exclusive lock verified"
docker run --rm -i --network none --read-only --group-add 65532 --cap-drop ALL \
  --security-opt no-new-privileges --memory 256m --pids-limit 128 \
  -v "$socket:/socket:ro" -v "$work:/sample:ro" -e TEST_SECONDS="$seconds" "$app" python - <<'PY'
import os,socket,time
from pathlib import Path
from callsight import asr_wire as wire
from callsight.config import Settings
from callsight.providers.asr_selection import create_worker_asr
for magic,size in ((wire.MAGIC,1),(wire.LONG_MAGIC,1),(wire.FULL_MAGIC,wire.LONG_MAX_UPLOAD+1)):
 try:
  with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as conn:
   conn.settimeout(10);conn.connect("/socket/asr.sock")
   conn.sendall(wire.HEADER.pack(magic,b"FLAC",size));conn.shutdown(socket.SHUT_WR)
   assert wire.receive_json(conn,time.monotonic()+10)=={"version":1,"error":"invalid_recording"}
 except (ConnectionResetError,BrokenPipeError):
  pass  # rejected and disconnected without a transcript
asr=create_worker_asr(Settings(asr_provider="native_ct2_full",direct_ct2_socket="/socket/asr.sock"))
source=Path("/sample/high-rate.flac")
expected=int(os.environ["TEST_SECONDS"])
out=asr.transcribe(str(source),"public-high-rate-long-stereo")
assert abs(out.duration_s-expected)<.001 and out.stereo
early=sum(len(s.text.split()) for s in out.segments if s.speaker=="Speaker 1" and s.start_s<110)
late=sum(len(s.text.split()) for s in out.segments if s.speaker=="Speaker 2" and s.start_s>=expected-110)
assert early>300 and late>300,(early,late)
assert {s.speaker for s in out.segments}=={"Speaker 1","Speaker 2"}
assert not any(120<s.start_s<expected-120 for s in out.segments)
assert out.segments[-1].start_s>expected-20
print(f"V3 high-rate stereo FLAC {source.stat().st_size} bytes, {expected} seconds; early {early}, late {late} words",flush=True)
if expected==28800:
 import wave
 exact=Path("/sample/exact-500mib.wav")
 assert exact.stat().st_size==wire.LONG_MAX_UPLOAD
 with wave.open(str(exact)) as w: duration=w.getnframes()/w.getframerate()
 out=asr.transcribe(str(exact),"public-exact-500mib-v3")
 assert abs(out.duration_s-duration)<.001 and not out.stereo
 early=sum(len(s.text.split()) for s in out.segments if s.start_s<110)
 late=sum(len(s.text.split()) for s in out.segments if s.start_s>=duration-111)
 assert early>300 and late>300
 assert not any(120<s.start_s<duration-120 for s in out.segments)
 print(f"V3 exact 500 MiB accepted {duration:.3f}s, early {early}, late {late} words",flush=True)
PY
docker exec "$name" sh -ec 'test -z "$(ls -A /spool)"; echo "V3 spool cleanup passed"; cat /sys/fs/cgroup/memory.peak'
docker stop "$name" >/dev/null
