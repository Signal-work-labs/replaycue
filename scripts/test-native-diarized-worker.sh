#!/usr/bin/env bash
# Actual private worker/HTTP/Postgres/MinIO qualification, synthetic only.
set -euo pipefail
test "$#" -eq 6
app="$(docker image inspect "$1" --format '{{.Id}}')"
native="$(docker image inspect "$2" --format '{{.Id}}')"
assets="$(cd "$3" && pwd)"; model="$(cd "$4" && pwd)"; corpus="$(cd "$5" && pwd)"; grype="$6"
root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"; project="rc-diarized-$(date +%s)-$$-$RANDOM"
mkdir "$work/assets" "$work/assets/jfk"
chmod 755 "$work" "$work/assets" "$work/assets/jfk"
cp -R "$model" "$work/assets/model"
cp "$assets/vad.onnx" "$work/assets/vad.onnx"
compose() {
 env -i HOME="$HOME" PATH="$PATH" REPLAYCUE_APP_IMAGE="$app" REPLAYCUE_NATIVE_IMAGE="$native" \
  REPLAYCUE_ASSETS="$work/assets" REPLAYCUE_MODEL_KIND=multilingual-small REPLAYCUE_LANGUAGE=auto \
  POSTGRES_PASSWORD=callsight-dev-only MINIO_ROOT_PASSWORD=callsight-dev-only \
  CALLSIGHT_SECRET_KEY=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef \
  CALLSIGHT_PUBLIC_URL=http://localhost:8000 \
  docker compose --env-file /dev/null --project-name "$project" \
   -f "$root/docker-compose.yml" -f "$root/docker-compose.prod.yml" -f "$root/docker-compose.native-candidate.yml" \
   -f "$root/docker-compose.native-diarization.yml" "$@"
}
cleanup() {
 rc=$?; trap - EXIT
 if [ "$rc" != 0 ]; then compose logs --tail 60 db minio api worker native-asr || true; fi
 compose down --volumes --remove-orphans >/dev/null 2>&1 || true
 rm -rf "$work"
 exit "$rc"
}
trap cleanup EXIT
cp "$assets/"diarization-{segmentation,embedding}.onnx "$work/assets/"
echo "63a4b1e4c1dc655ac70961ffbf518acd249df237e5a0152faae9a4a836949715  $assets/jfk.flac" | sha256sum -c -
echo "f3bcc73d77ba26bb9c312383cc1a56a84a2c3a8eaa93ff321783c2353c6f9790  $corpus/fr_fr_0000.wav" | sha256sum -c -
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
 --user "$(id -u):$(id -g)" --memory 256m -v "$assets:/source:ro" -v "$work/assets/jfk:/out" "$native" \
 /usr/local/bin/replaycue-audio-decode /source/jfk.flac /out --max-seconds 600 --max-pcm-bytes 125829120 --resample-16k
python3 - "$work/assets" "$corpus/fr_fr_0000.wav" <<'PY'
from pathlib import Path
import array,json,sys,wave
root=Path(sys.argv[1])
def pcm(p):
 with wave.open(str(p)) as f:
  assert f.getnchannels()==1 and f.getframerate()==16000 and f.getsampwidth()==2
  return array.array("h",f.readframes(f.getnframes()))
l,r=(pcm(root/"jfk"/f"channel-{i}.wav") for i in (1,2))
a=array.array("h",((x+y)//2 for x,y in zip(l,r)));b=pcm(sys.argv[2])
for filename,starts in (("short.wav",[0,12,24,36]),("cross-window.wav",[0,15,130,145])):
 expected=[];pos=0
 with wave.open(str(root/filename),"wb") as f:
  f.setparams((1,2,16000,0,"NONE","not compressed"))
  for start,(label,clip) in zip(starts,(("A",a),("B",b),("A",a),("B",b))):
   assert start*16000>=pos
   f.writeframes(bytes(2*(start*16000-pos))); f.writeframes(clip.tobytes())
   pos=start*16000+len(clip);expected.append([label,start,pos/16000])
 (root/(filename+".json")).write_text(json.dumps(expected))
PY
chmod -R a+rX "$work/assets"
# Exercise four artificial processing windows with real speech and assert
# cross-block speaker identity without reference to any real person's name.
docker run --rm --network none --read-only --cap-drop ALL --security-opt no-new-privileges \
 --memory 2g --cpus 2 --pids-limit 128 -v "$work/assets:/fixtures:ro" "$native" \
 /opt/diarization/bin/replaycue-diarize /fixtures/diarization-segmentation.onnx /fixtures/diarization-embedding.onnx /fixtures/short.wav 12 > "$work/spans"
python3 - "$work" <<'PY'
import json,sys
from pathlib import Path
p=Path(sys.argv[1])
spans=[(float(a),float(b),int(c)) for a,b,c in (s.split() for s in (p/"spans").read_text().splitlines())]
m={}
for who,a,b in json.loads((p/"assets/short.wav.json").read_text()):
 counts={}
 for x,y,label in spans: counts[label]=counts.get(label,0)+max(0,min(y,b)-max(x,a))
 best=max(counts,key=counts.get)
 assert best>0 and counts[best]>2 and counts[best]/sum(counts.values())>=.90,counts
 assert m.setdefault(who,best)==best,m
assert len(set(m.values()))==2,m
print("Cross-window native speaker continuity passed")
PY
"$grype" "docker:$native" --fail-on medium
# Exact rendered worker mode and filesystem/network boundaries before startup.
compose config --format json | python3 -c '
import json,sys
c=json.load(sys.stdin);s=c["services"];app,native,project=sys.argv[1:]
assert c["name"]==project and c["networks"]["default"]["internal"]
assert all(s[x]["image"]==app and not s[x].get("ports") for x in ("api","worker"))
assert all(s[x]["image"]==native and s[x]["network_mode"]=="none" and s[x]["read_only"] for x in ("native-asr","socket-init"))
assert not s["native-asr"].get("environment") and s["native-asr"]["user"]=="65532:65532"
assert s["worker"]["environment"]["CALLSIGHT_ASR_PROVIDER"]=="native_ct2_diarized"
assert s["worker"]["environment"]["CALLSIGHT_DIARIZATION"]=="sherpa"
assert all(not s[role]["environment"]["CALLSIGHT_NATIVE_RELEASE_PROFILE"] for role in ("api","worker"))
assert s["native-asr"]["command"][1]=="--socket-diarized"
assert all(not v.get("external") and v["name"].startswith(project+"_") for v in c["volumes"].values())
' "$app" "$native" "$project"
compose up -d --no-build --wait --wait-timeout 240 db minio api worker native-asr
for role in api worker native-asr; do
 expected="$app"; if [ "$role" = native-asr ]; then expected="$native"; fi
 test "$(docker inspect "$(compose ps -q "$role")" --format '{{.Image}}')" = "$expected"
done
compose cp "$work/assets/cross-window.wav" api:/tmp/diarization.wav
compose cp "$work/assets/cross-window.wav.json" api:/tmp/diarization.json
compose cp "$root/scripts/native_diarized_smoke.py" api:/tmp/native-diarized-smoke.py
compose exec -T api python /tmp/native-diarized-smoke.py
compose exec -T native-asr sh -ec 'test -z "$(ls -A /spool)"; echo "V4 private spool clean"; cat /sys/fs/cgroup/memory.peak'
