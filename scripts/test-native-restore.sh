#!/usr/bin/env bash
# Exact-image forward and reverse rehearsal, using synthetic data only.
# Usage with 3 arguments keeps the original CI forward-restore test.
set -euo pipefail
if [ "$#" -ne 3 ] && [ "$#" -ne 8 ]; then
  echo "usage: $0 APP NATIVE PUBLIC_ASSETS [PREVIOUS_API PREVIOUS_WORKER LEGACY_MODEL_DIR DB_ID MINIO_ID]" >&2; exit 2
fi
exact=false
model_kind=english
if [ "$#" -eq 8 ]; then
  exact=true
  model_kind=multilingual-small
  old_api="$4"; old_worker="$5"; legacy_model="$(cd "$6" && pwd)"; db="$7"; minio="$8"
  for image in "$1" "$2" "$old_api" "$old_worker" "$db" "$minio"; do
    [[ "$image" =~ ^sha256:[0-9a-f]{64}$ ]]
    test "$(docker image inspect "$image" --format '{{.Id}}')" = "$image"
    test "$(docker image inspect "$image" --format '{{.Architecture}}')" = arm64
  done
  test -f "$legacy_model/model.bin" && test -f "$legacy_model/config.json" && test -f "$legacy_model/tokenizer.json"
fi
app="$(docker image inspect "$1" --format '{{.Id}}')"; native="$(docker image inspect "$2" --format '{{.Id}}')"
assets="$(cd "$3" && pwd)"; root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
source="rc-backup-src-$$-$RANDOM"; target="rc-backup-restore-$$-$RANDOM"; reverse="rc-backup-reverse-$$-$RANDOM"
chmod 700 "$work"
projects=("$source" "$target")
cp "$assets/jfk.flac" "$work/public.flac"
cp "$root/scripts/native_restore_drill.py" "$work/drill.py"
if "$exact"; then
  projects+=("$reverse")
  # Only an offline whisper/no-diarization predecessor is supported here.
  # Verify the actual incumbent configuration and local model assets separately.
  PYTHONPATH="$root/scripts" python3 - "$old_api" "$old_worker" "$app" "$native" "$(git -C "$root" rev-parse HEAD)" <<'PYCODE'
import sys
import release_preflight as legacy
import native_release_preflight as native
api,worker,app,sidecar,revision=sys.argv[1:]
old=legacy.pair(api,worker)
new=native.candidate(app,sidecar,revision)
assert set(new["migrations"])-set(old["migrations"])=={"0028_call_claim_heartbeat"}
assert all(new["migrations"].get(k)==v for k,v in old["migrations"].items())
print("Exact prior and candidate image/migration fingerprints verified")
PYCODE
  cat > "$work/store.yml" <<'YAML'
services:
  db:
    image: ${DRILL_DB_ID:?}
    pull_policy: never
    mem_limit: 1g
    cpus: 1
  minio:
    image: ${DRILL_MINIO_ID:?}
    pull_policy: never
    mem_limit: 768m
    cpus: 1
YAML
  cat > "$work/legacy.yml" <<'YAML'
services:
  api:
    image: ${DRILL_PREVIOUS_API:?}
    pull_policy: never
    mem_limit: 512m
    cpus: 1
    environment:
      CALLSIGHT_ASR_PROVIDER: whisper
      CALLSIGHT_NATIVE_RELEASE_PROFILE: ""
      CALLSIGHT_DIARIZATION: ""
  worker:
    image: ${DRILL_PREVIOUS_WORKER:?}
    pull_policy: never
    mem_limit: 2g
    cpus: 2
    environment:
      CALLSIGHT_ASR_PROVIDER: whisper
      CALLSIGHT_NATIVE_RELEASE_PROFILE: ""
      CALLSIGHT_DIARIZATION: ""
      CALLSIGHT_DIRECT_CT2_SOCKET: ""
      CALLSIGHT_WHISPER_MODEL: /legacy-model
    depends_on: !override
      db:
        condition: service_healthy
      minio:
        condition: service_healthy
    group_add: !reset []
    volumes: !override
      - whisper-cache:/home/appuser/.cache
      - type: bind
        source: ${DRILL_LEGACY_MODEL:?}
        target: /legacy-model
        read_only: true
        bind:
          create_host_path: false
YAML
fi
compose() {
  local project="$1"; shift
  local overlays=()
  if "$exact"; then
    overlays+=(-f "$work/store.yml")
    if [ "$project" != "$target" ]; then overlays+=(-f "$work/legacy.yml"); fi
  fi
  env -i HOME="$HOME" PATH="$PATH" REPLAYCUE_APP_IMAGE="$app" REPLAYCUE_NATIVE_IMAGE="$native" \
    DRILL_DB_ID="${db:-}" DRILL_MINIO_ID="${minio:-}" DRILL_PREVIOUS_API="${old_api:-}" \
    DRILL_PREVIOUS_WORKER="${old_worker:-}" DRILL_LEGACY_MODEL="${legacy_model:-}" \
    REPLAYCUE_ASSETS="$assets" REPLAYCUE_MODEL_KIND="$model_kind" REPLAYCUE_LANGUAGE=en \
    POSTGRES_PASSWORD=callsight-dev-only MINIO_ROOT_PASSWORD=callsight-dev-only \
    CALLSIGHT_SECRET_KEY=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef \
    CALLSIGHT_PUBLIC_URL=http://localhost:8000 docker compose --env-file /dev/null --project-name "$project" \
    -f "$root/docker-compose.yml" -f "$root/docker-compose.prod.yml" -f "$root/docker-compose.native-candidate.yml" "${overlays[@]}" "$@"
}
# Validate every isolated project before any startup or cleanup.
for p in "${projects[@]}"; do
 compose "$p" config --format json | python3 -c '
import json,sys
c=json.load(sys.stdin); p=sys.argv[1]
assert c["name"]==p and c["networks"]["default"]["internal"]
assert all(not v.get("external") and v["name"].startswith(p+"_") for v in c["volumes"].values())
assert all(not c["services"][role].get("ports") for role in ("db","minio","api","proxy","worker"))
assert all(not c["services"][role].get("container_name") for role in ("db","minio","api","worker"))
if sys.argv[2]=="true":
    roles=c["services"]
    assert roles["db"]["image"]==sys.argv[3] and roles["minio"]["image"]==sys.argv[4]
    for role in ("db","minio","api","worker"):
        assert roles[role]["pull_policy"]=="never"
    if p!=sys.argv[7]:
        for role,image in zip(("api","worker"),sys.argv[5:7]):
            assert roles[role]["image"]==image and roles[role]["environment"]["CALLSIGHT_ASR_PROVIDER"]=="whisper"
            assert not roles[role]["environment"]["CALLSIGHT_NATIVE_RELEASE_PROFILE"]
        assert "native-asr" not in roles["worker"]["depends_on"]
        assert set(v["target"] for v in roles["worker"]["volumes"])=={"/home/appuser/.cache","/legacy-model"}
    else:
        assert all(roles[role]["environment"]["CALLSIGHT_NATIVE_RELEASE_PROFILE"]=="multilingual-small/en" for role in ("api","worker"))
        assert roles["native-asr"]["command"][-3:-1]==["multilingual-small","en"]
' "$p" "$exact" "${db:-}" "${minio:-}" "${old_api:-}" "${old_worker:-}" "$target"
done
cleanup() {
 rc=$?; trap - EXIT
 for p in "${projects[@]}"; do
   if [ "$rc" != 0 ]; then compose "$p" logs --tail 40 db minio || true; fi
   compose "$p" down --volumes --remove-orphans >/dev/null 2>&1 || true
 done
 rm -rf "$work"; exit "$rc"
}
trap cleanup EXIT
compose "$source" up -d --no-build --wait --wait-timeout 180 db minio
source_action=source
if "$exact"; then source_action=source-incumbent; fi
compose "$source" run --rm -T --no-deps --user "$(id -u):$(id -g)" -v "$work:/exchange" api python /exchange/drill.py "$source_action"
compose "$source" exec -T db pg_dump -U callsight -d callsight --format=custom --no-owner --no-privileges > "$work/postgres.dump"
test -s "$work/postgres.dump"
(cd "$work"; sha256sum postgres.dump recording-backup.flac object-manifest.json > backup.sha256; sha256sum -c backup.sha256)
compose "$source" stop db minio
compose "$target" up -d --no-build --wait --wait-timeout 180 db minio
(cd "$work"; sha256sum -c backup.sha256)
compose "$target" exec -T db pg_restore -U callsight -d callsight --no-owner --no-privileges --exit-on-error < "$work/postgres.dump"
compose "$target" run --rm -T --no-deps --user "$(id -u):$(id -g)" -v "$work:/exchange" api python /exchange/drill.py restore
if "$exact"; then
  # Never start older binaries against the migrated schema. Restore the
  # untouched backup into a THIRD network and set of disposable volumes.
  compose "$target" stop db minio
  (cd "$work"; sha256sum -c backup.sha256)
  compose "$reverse" up -d --no-build --wait --wait-timeout 180 db minio
  compose "$reverse" exec -T db pg_restore -U callsight -d callsight --no-owner --no-privileges --exit-on-error < "$work/postgres.dump"
  compose "$reverse" run --rm -T --no-deps --user "$(id -u):$(id -g)" -v "$work:/exchange" api python /exchange/drill.py restore-incumbent
  compose "$reverse" up -d --no-build --wait --wait-timeout 240 db minio api worker
  for role in api worker; do
    expected="$old_api"; if [ "$role" = worker ]; then expected="$old_worker"; fi
    test "$(docker inspect "$(compose "$reverse" ps -q "$role")" --format '{{.Image}}')" = "$expected"
  done
  compose "$reverse" exec -T api mkdir /tmp/replaycue-rollback
  for file in drill.py public.flac object-manifest.json; do
    compose "$reverse" cp "$work/$file" "api:/tmp/replaycue-rollback/$file"
  done
  compose "$reverse" exec -T api python /tmp/replaycue-rollback/drill.py legacy-verify /tmp/replaycue-rollback
  python3 - "$old_api" "$old_worker" "$app" "$native" "$db" "$minio" <<'PYCODE'
import json,sys
keys=("previous_api","previous_worker","candidate_app","candidate_native","db","minio")
print(json.dumps({"exact_incumbent_rehearsal_passed":True,"synthetic_data_only":True,
                  "images":dict(zip(keys,sys.argv[1:])),"deployment_authorized":False},sort_keys=True))
PYCODE
fi
