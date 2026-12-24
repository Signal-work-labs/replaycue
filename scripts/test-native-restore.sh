#!/usr/bin/env bash
# Real predecessor backup & restore in two isolated Compose projects only.
set -euo pipefail
test "$#" -eq 3
app="$(docker image inspect "$1" --format '{{.Id}}')"; native="$(docker image inspect "$2" --format '{{.Id}}')"
assets="$(cd "$3" && pwd)"; root="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"; source="rc-backup-src-$$-$RANDOM"; target="rc-backup-restore-$$-$RANDOM"
chmod 700 "$work"
cp "$assets/jfk.flac" "$work/public.flac"
cp "$root/scripts/native_restore_drill.py" "$work/drill.py"
compose() {
 local project="$1"; shift
 env -i HOME="$HOME" PATH="$PATH" REPLAYCUE_APP_IMAGE="$app" REPLAYCUE_NATIVE_IMAGE="$native" \
  REPLAYCUE_ASSETS="$assets" REPLAYCUE_MODEL_KIND=english REPLAYCUE_LANGUAGE=en \
  POSTGRES_PASSWORD=callsight-dev-only MINIO_ROOT_PASSWORD=callsight-dev-only \
  CALLSIGHT_SECRET_KEY=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef \
  CALLSIGHT_PUBLIC_URL=http://localhost:8000 docker compose --env-file /dev/null --project-name "$project" \
  -f "$root/docker-compose.yml" -f "$root/docker-compose.prod.yml" -f "$root/docker-compose.native-candidate.yml" "$@"
}
cleanup() {
 rc=$?;trap - EXIT
 for p in "$source" "$target"; do
  if [ "$rc" != 0 ]; then compose "$p" logs --tail 40 db minio || true; fi
  compose "$p" down --volumes --remove-orphans >/dev/null 2>&1 || true
 done
 rm -rf "$work";exit "$rc"
}
trap cleanup EXIT
for p in "$source" "$target";do
 compose "$p" config --format json | python3 -c '
import json,sys
c=json.load(sys.stdin); p=sys.argv[1]
assert c["name"]==p and c["networks"]["default"]["internal"]
assert all(not v.get("external") and v["name"].startswith(p+"_") for v in c["volumes"].values())
assert not c["services"]["db"].get("ports") and not c["services"]["minio"].get("ports")
' "$p"
done
compose "$source" up -d --no-build --wait --wait-timeout 180 db minio
compose "$source" run --rm -T --no-deps --user "$(id -u):$(id -g)" -v "$work:/exchange" api python /exchange/drill.py source
compose "$source" exec -T db pg_dump -U callsight -d callsight --format=custom --no-owner --no-privileges > "$work/postgres.dump"
test -s "$work/postgres.dump"
(cd "$work"; sha256sum postgres.dump recording-backup.flac object-manifest.json > backup.sha256; sha256sum -c backup.sha256)
# Old source is untouched after the backup; the new database and bucket use
# distinct volumes and network. No old data is overwritten.
compose "$source" stop db minio
compose "$target" up -d --no-build --wait --wait-timeout 180 db minio
(cd "$work"; sha256sum -c backup.sha256)
compose "$target" exec -T db pg_restore -U callsight -d callsight --no-owner --no-privileges --exit-on-error < "$work/postgres.dump"
compose "$target" run --rm -T --no-deps --user "$(id -u):$(id -g)" -v "$work:/exchange" api python /exchange/drill.py restore
