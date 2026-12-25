"""Fail closed unless every preflight image is scanned on the deployment architecture."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from release_preflight import IMAGE, REV, REV_LABEL


def scan_images(evidence, revision, scanner):
    if not REV.fullmatch(revision) or evidence.get("revision") != revision:
        raise ValueError("candidate revision does not match checkout")
    images = []
    for role in ("api", "worker"):
        image = evidence.get(role)
        if not isinstance(image, str) or not IMAGE.fullmatch(image):
            raise ValueError(f"{role} must be an exact image ID")
        if image not in images:
            images.append(image)
    for image in images:
        # The evidence itself isn't sufficient: re-read Docker identity and
        # platform before the scan, and never scan a mutable tag.
        item, = json.loads(subprocess.check_output(
            ["docker", "image", "inspect", image], text=True, timeout=30))
        if (item["Id"] != image or item["Os"] != "linux" or item["Architecture"] != "arm64"
                or (item["Config"]["Labels"] or {}).get(REV_LABEL) != revision):
            raise ValueError("image identity, revision or ARM64 platform mismatch")
    failures = []
    # Do not auto-discover repository or user scan exceptions. The pinned
    # scanner gets an explicit empty ignore list and a fresh DB requirement.
    env = {key: value for key, value in os.environ.items() if not key.startswith("GRYPE_")}
    env.update(GRYPE_DB_REQUIRE_UPDATE_CHECK="true", GRYPE_DB_VALIDATE_AGE="true")
    with tempfile.TemporaryDirectory(prefix="replaycue-security-") as tmp:
        config = Path(tmp) / "grype.yaml"
        config.write_text("ignore: []\n")
        for image in images:
            # Scan every image even if the first has findings; any scanner error,
            # absent database or high/critical finding fails the entire check.
            result = subprocess.run([str(scanner), f"docker:{image}", "--fail-on", "high",
                                     "--config", str(config)], env=env, timeout=900)
            if result.returncode:
                failures.append((image, result.returncode))
    if failures:
        raise RuntimeError(f"candidate image security scan failed: {failures}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence", type=Path)
    parser.add_argument("revision")
    parser.add_argument("scanner", type=Path)
    args = parser.parse_args()
    scan_images(json.loads(args.evidence.read_text()), args.revision, args.scanner)


if __name__ == "__main__":
    main()
