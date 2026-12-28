#!/usr/bin/env bash
# Non-production qualification only. Never reads .env or reuses a project/volume.
set -euo pipefail
test "$#" -eq 5 || test "$#" -eq 6 || { echo "usage: $0 APP_ID NATIVE_ID ASSETS MODEL_KIND LANGUAGE [LEGACY_ID]" >&2; exit 2; }
app="$1"; native="$2"; assets="$(cd "$3" && pwd)"; kind="$4"; language="$5"; previous="${6:-}"
for image in "$app" "$native"; do
  [[ "$image" =~ ^sha256:[0-9a-f]{64}$ ]]
  test "$(docker image inspect "$image" --format '{{.Id}}')" = "$image"
  test "$(docker image inspect "$image" --format '{{.Architecture}}')" = arm64
done
root="$(cd "$(dirname "$0")/.." && pwd)"
project="rc-qualify-$(date +%s)-$$-$RANDOM"
rollback_active=false
if [ -n "$previous" ]; then
  [[ "$previous" =~ ^sha256:[0-9a-f]{64}$ ]]
  test "$(docker image inspect "$previous" --format '{{.Id}}')" = "$previous"
  test "$kind" = multilingual-small
fi
# Use only synthetic defaults, even if the caller has real environment variables.
work="$(mktemp -d)"
compose() {
  env -i HOME="$HOME" PATH="$PATH" REPLAYCUE_APP_IMAGE="$app" REPLAYCUE_NATIVE_IMAGE="$native" \
    REPLAYCUE_ASSETS="$assets" REPLAYCUE_MODEL_KIND="$kind" REPLAYCUE_LANGUAGE="$language" \
    POSTGRES_PASSWORD=callsight-dev-only MINIO_ROOT_PASSWORD=callsight-dev-only \
    CALLSIGHT_SECRET_KEY=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef \
    CALLSIGHT_PUBLIC_URL=http://localhost:8000 \
    docker compose --env-file /dev/null --project-name "$project" \
      -f "$root/docker-compose.yml" -f "$root/docker-compose.prod.yml" -f "$root/docker-compose.native-candidate.yml" "$@"
}
# Fail before startup unless the rendered config matches the intended isolation.
compose config --format json | python3 -c '
import json, sys
c=json.load(sys.stdin); app,native,project,kind,language=sys.argv[1:]
assert c["name"]==project and c["networks"]["default"]["internal"]
s=c["services"]
for role in ("api","worker"):
 assert s[role]["image"]==app and not s[role].get("build") and s[role]["pull_policy"]=="never"
 assert not s[role].get("ports")
for role in ("native-asr","socket-init"):
 assert s[role]["image"]==native and s[role]["network_mode"]=="none" and s[role]["read_only"]
 assert not s[role].get("environment") and not s[role].get("ports")
assert s["native-asr"]["user"]=="65532:65532"
assert s["worker"]["environment"]["CALLSIGHT_ASR_PROVIDER"]=="native_ct2_full"
for role in ("api","worker"):
 assert s[role]["environment"]["CALLSIGHT_NATIVE_RELEASE_PROFILE"]==f"{kind}/{language}"
assert s["native-asr"]["command"][-3:-1]==[kind,language]
assert s["api"]["environment"]["CALLSIGHT_ASR_PROVIDER"]=="native_ct2_full"
assert s["api"]["environment"]["CALLSIGHT_DIARIZATION"]==""
assert s["worker"]["environment"]["CALLSIGHT_DATABASE_URL"]=="postgresql://callsight:callsight-dev-only@db:5432/callsight"
assert s["native-asr"]["command"][1]=="--socket-full"
assert s["native-asr"]["command"][-1]=="/spool"
assert [v["target"] for v in s["worker"]["volumes"]]==["/socket"]
assert not s["proxy"].get("ports")
assert s["worker"]["environment"]["CALLSIGHT_DIARIZATION"]==""
assert not s["db"].get("ports") and not s["minio"].get("ports")
assert all(not v.get("external") and v["name"].startswith(project+"_") for v in c["volumes"].values())
' "$app" "$native" "$project" "$kind" "$language"
rollback_compose() {
  env -i HOME="$HOME" PATH="$PATH" REPLAYCUE_LEGACY_IMAGE="$previous" \
    REPLAYCUE_ASSETS="$assets" docker compose --env-file /dev/null --project-name "$project" \
    -f "$root/docker-compose.yml" -f "$work/rollback.yml" "$@"
}
cleanup() {
  rc=$?; trap - EXIT
  if [ "$rc" != 0 ]; then compose logs --tail 50 db minio api worker native-asr || true; fi
  if "$rollback_active"; then rollback_compose down --volumes --remove-orphans >/dev/null || true; fi
  compose down --volumes --remove-orphans >/dev/null || true
  rm -rf "$work"
  exit "$rc"
}
trap cleanup EXIT
compose up -d --no-build --wait --wait-timeout 240 db minio api worker native-asr
for service in api worker native-asr; do
  container="$(compose ps -q "$service")"
  expected="$app"; if [ "$service" = native-asr ]; then expected="$native"; fi
  test "$(docker inspect "$container" --format '{{.Image}}')" = "$expected"
done
compose cp "$assets/phone.ogg" api:/tmp/native-qualification.ogg
compose cp "$assets/jfk.flac" api:/tmp/native-qualification-jfk.flac
compose cp "$root/scripts/native_release_smoke.py" api:/tmp/native-release-smoke.py
compose exec -T api python /tmp/native-release-smoke.py
compose exec -T native-asr sh -ec 'test -z "$(ls -A /spool)"; echo "Native spool empty after processing"; cat /sys/fs/cgroup/memory.peak'

if [ -n "$previous" ]; then
  # Snapshot only actual schema versions and synthetic test state.
  compose exec -T db psql -U callsight -d callsight -tAc     "SELECT json_agg(version ORDER BY version) FROM schema_migrations" > "$work/applied.json"
  compose cp api:/tmp/native-qualification-state.json "$work/state.json"
  revision="$(git -C "$root" rev-parse HEAD)"
  python3 "$root/scripts/native_release_preflight.py" "$revision" "$app" "$native"     --previous-api "$previous" --previous-worker "$previous" --applied "$work/applied.json" > "$work/plan.json"
  python3 - "$work/plan.json" <<'PYCODE'
import json, sys
plan=json.load(open(sys.argv[1]))["rollback_rehearsal"]
assert plan["qualification_only"] and plan["native_candidate_overlay_must_be_removed"]
assert not plan["automatic_live_rollback_allowed"]
print("Exact prior image IDs and all observed schema versions match rollback planner")
PYCODE
  compose stop worker api native-asr
  compose rm -f worker api native-asr socket-init
  # Same fresh database and object storage volumes, but original worker provider
  # and exact verified prior image, with no sidecar or socket mount.
  cat > "$work/rollback.yml" <<'YAML'
services:
  minio:
    ports: !reset []
  api:
    build: !reset null
    image: ${REPLAYCUE_LEGACY_IMAGE:?}
    pull_policy: never
    ports: !reset []
    environment:
      CALLSIGHT_ASR_PROVIDER: whisper
  worker:
    build: !reset null
    image: ${REPLAYCUE_LEGACY_IMAGE:?}
    pull_policy: never
    environment:
      CALLSIGHT_WHISPER_MODEL: /fixtures/model
      CALLSIGHT_ASR_PROVIDER: whisper
      CALLSIGHT_DIRECT_CT2_SOCKET: ""
    depends_on: !override
      db:
        condition: service_healthy
      minio:
        condition: service_healthy
    group_add: !reset []
    volumes: !override
      - whisper-cache:/home/appuser/.cache
      - type: bind
        source: ${REPLAYCUE_ASSETS:?}
        target: /fixtures
        read_only: true
        bind:
          create_host_path: false
networks:
  default:
    internal: true
YAML
  rollback_active=true
  rollback_compose up -d --no-build --wait --wait-timeout 240 db minio api worker
  for service in api worker; do
    container="$(rollback_compose ps -q "$service")"
    test "$(docker inspect "$container" --format '{{.Image}}')" = "$previous"
  done
  rollback_compose cp "$assets/phone.ogg" api:/tmp/native-qualification.ogg
  rollback_compose cp "$root/scripts/native_release_smoke.py" api:/tmp/native-release-smoke.py
  rollback_compose cp "$work/state.json" api:/tmp/native-qualification-state.json
  rollback_compose exec -T api python /tmp/native-release-smoke.py --verify-existing
  rollback_compose exec -T api python /tmp/native-release-smoke.py --legacy
  echo "Disposable rollback rehearse: prior worker completed a new upload and existing data survived"
fi
