"""Read-only release evidence for the exact app/native images; never deploys.

This is deliberately separate from legacy preflight until the supported
recording/language/diarization contract has been qualified.
"""
import argparse
import json
from pathlib import Path

import release_preflight as legacy

ROLES = ("api", "worker", "native-asr")


def inspect_native(image, revision):
    if not legacy.IMAGE.fullmatch(image):
        raise ValueError("native image must be a complete local sha256 ID")
    item, = json.loads(legacy.command("docker", "image", "inspect", image))
    config = item["Config"]
    if (item["Id"] != image or item["Architecture"] != "arm64"
            or config["User"] != "65532:65532"
            or (config.get("Labels") or {}).get(legacy.REV_LABEL) != revision):
        raise ValueError("native image ID, revision, architecture or runtime user mismatch")
    legacy.command("docker", "run", "--rm", "--pull=never", "--network=none",
                   "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                   image, "sh", "-ec", '''
if [ ! -x /usr/local/bin/native-asr ] || [ ! -x /usr/local/bin/replaycue-audio-decode ] || [ ! -s /lib/apk/db/installed ]; then exit 1; fi
if [ ! -x /usr/bin/sha256sum ] || [ -e /bin/busybox ]; then exit 1; fi
if command -v python || command -v python3 || apk info -e sqlite-libs || apk info -e busybox; then exit 1; fi
for binary in native-asr replaycue-audio-decode; do
  libs=$(/lib/ld-linux-aarch64.so.1 --list /usr/local/bin/$binary)
  if echo "$libs" | grep -Ei 'libsqlite|libpython|libav(codec|format|util|filter|device)|libsw(resample|scale)|ffmpeg|not found'; then exit 1; fi
done
''')
    return image


def candidate(app, native, revision):
    if not legacy.REV.fullmatch(revision):
        raise ValueError("full source commit required")
    a = legacy.inspect_image(app, "api", candidate=True)
    w = legacy.inspect_image(app, "native-worker", candidate=True)
    if a["revision"] != revision or w["revision"] != revision or a["migrations"] != w["migrations"]:
        raise ValueError("candidate source revision or migration mismatch")
    inspect_native(native, revision)
    return {"revision": revision, "api": app, "worker": app, "native-asr": native,
            "migrations": a["migrations"]}


def rollback_plan(previous, proposed, applied):
    """Generate data for a rollback rehearsal, NOT an executable live deployment."""
    for role in ("api", "worker"):
        if not legacy.IMAGE.fullmatch(previous.get(role, "")):
            raise ValueError("rollback needs exact prior image IDs")
    for role in ROLES:
        if not legacy.IMAGE.fullmatch(proposed.get(role, "")):
            raise ValueError("candidate needs all three exact image IDs")
    if proposed["api"] != proposed["worker"]:
        raise ValueError("API and worker must use the same app image")
    override = legacy.rollback(previous, proposed, applied)
    return {
        "qualification_only": True,
        "stop_before_restore": ["worker", "api", "native-asr"],
        "native_candidate_overlay_must_be_removed": True,
        "restore_with_original_legacy_configuration": override,
        "preserve": ["db-data", "minio-data", "whisper-cache"],
        "automatic_live_rollback_allowed": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision")
    parser.add_argument("app")
    parser.add_argument("native")
    parser.add_argument("--previous-api")
    parser.add_argument("--previous-worker")
    parser.add_argument("--applied", type=Path)
    args = parser.parse_args()
    evidence = candidate(args.app, args.native, args.revision)
    if any((args.previous_api, args.previous_worker, args.applied)):
        if not all((args.previous_api, args.previous_worker, args.applied)):
            parser.error("rollback requires both verified prior IDs and observed schema versions")
        previous = legacy.pair(args.previous_api, args.previous_worker)
        evidence["rollback_rehearsal"] = rollback_plan(previous, evidence, json.loads(args.applied.read_text()))
    print(json.dumps(evidence, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
