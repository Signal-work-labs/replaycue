"""Scan exact ARM64 candidate image IDs; no implicit ignore configuration."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from release_preflight import IMAGE, REV, REV_LABEL


def scan(evidence, revision, scanner):
    if not REV.fullmatch(revision) or evidence.get("revision") != revision:
        raise ValueError("candidate revision mismatch")
    app, worker, native = (evidence.get(role) for role in ("api", "worker", "native-asr"))
    if not all(isinstance(i, str) and IMAGE.fullmatch(i) for i in (app, worker, native)) or app != worker or app == native:
        raise ValueError("exact distinct app/native image IDs required")
    for image in (app, native):
        item, = json.loads(subprocess.check_output(["docker", "image", "inspect", image], text=True, timeout=30))
        if (item["Id"] != image or item["Os"] != "linux" or item["Architecture"] != "arm64"
                or (item["Config"].get("Labels") or {}).get(REV_LABEL) != revision):
            raise ValueError("image identity/platform/revision mismatch")
    env = {k: v for k, v in os.environ.items() if not k.startswith("GRYPE_")}
    env.update(GRYPE_DB_REQUIRE_UPDATE_CHECK="true", GRYPE_DB_VALIDATE_AGE="true")
    failures = []
    with tempfile.TemporaryDirectory(prefix="replaycue-exact-scan-") as tmp:
        config = Path(tmp) / "grype.yaml"
        config.write_text("ignore: []\n")
        for image, threshold in ((native, "medium"), (app, "high")):
            result = subprocess.run([str(scanner), f"docker:{image}", "--fail-on", threshold,
                                     "--config", str(config)], env=env, timeout=900)
            if result.returncode:
                failures.append((image, result.returncode))
    if failures:
        raise RuntimeError(f"exact image scan failed: {failures}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("revision")
    parser.add_argument("scanner", type=Path)
    args = parser.parse_args()
    scan(json.loads(args.evidence.read_text()), args.revision, args.scanner)
